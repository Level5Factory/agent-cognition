import itertools
import json
import sys
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

import pytest

from agent_cognition import actions, cli, events, loop, models, schema
from agent_cognition.actions import Toolbox
from agent_cognition.contract import Message
from agent_cognition.events import Event, Writer
from agent_cognition.loop import Result, Story
from agent_cognition.models import Model as Named
from agent_cognition.models import Reply, Scripted
from agent_cognition.points import AGAIN
from agent_cognition.proof import Proof
from agent_cognition.settings import SettingsError
from agent_cognition.workspace import Workspace

Model = Callable[[Sequence[Message]], str]
SETTINGS = f"""
[models.small]
url = "http://localhost:1/v1/chat/completions"
model = "m"

[roles.writer]
allowed = "permanent"

[limits]
LIMITS

[checks.lines]
run = [{json.dumps(sys.executable)}, "check.py"]
not_checked = [5]
"""
CHECK = """import sys
print("a.txt is wrong")
text = open("a.txt").read()
sys.exit(text != "right" if text else 5)
"""
GOAL = "a.txt is right."


def said(**action: Any) -> str:
    return f"```json\n{json.dumps(action)}\n```"


def wrote(text: str) -> str:
    return said(tool="write", path="a.txt", text=text)


DONE = said(tool="done", reached=True, text="It is.")
LOST = said(tool="read", path="b.txt")  # there is none
LOOK = said(tool="read", path="a.txt")
UNCHANGED = [wrote("wrong"), wrote("old")]


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    (tmp_path / "a.txt").write_text("old")
    (tmp_path / "check.py").write_text(CHECK)
    return tmp_path


def ran(
    folder: Path, model: Sequence[str] | Model, attempts: str, limits: str = "failures = 3", **given: Any
) -> tuple[Result, list[list[Message]], list[Event]]:
    settings = folder / "cognition.toml"
    settings.write_text(f"{SETTINGS.replace('LIMITS', limits)}\n{attempts and '[attempts]'}\n{attempts}")
    script = model if callable(model) else Scripted(*model)
    log = given.pop("log", folder / ".agent-cognition/log.jsonl")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(models, "connect", lambda *_: script)
        found = loop.start(GOAL, settings, "small", "writer", log=log, **given)
    written = events.read(log).events
    for event in written:
        if event.kind == AGAIN:
            assert schema.problems(event.data, schema.published("again")) == []
    assert schema.problems(found.record(), schema.published("run-end")) == []
    return found, script.asked if isinstance(script, Scripted) else [], written


def lefts(log: Sequence[Event]) -> list[str]:
    """What names the files that the attempts before the last one left."""
    return [event.data["left"] for event in log if event.kind == AGAIN]


def reports(log: Sequence[Event]) -> list[str]:
    return [event.data["report"] for event in log if event.kind == AGAIN]


def undo(folder: Path) -> None:
    """A person takes all changes of the run back, while it is stopped."""
    log = folder / ".agent-cognition/log.jsonl"
    start = next(event.data["before"] for event in events.read(log).events if "before" in event.data)
    Toolbox(Workspace(folder), []).undo(start, Writer(log, "r"))


@contextmanager
def cut_off(monkeypatch: pytest.MonkeyPatch, at: str) -> Iterator[None]:
    """What runs inside breaks off before the log learns of the first event of a kind, or outcome with an answer."""
    add = Writer.add

    def adds(log: Writer, kind: str, data: dict[str, Any]) -> Event:
        if at == (data["answer"] if kind == actions.OUTCOME else kind):
            raise OSError("cut off")
        return add(log, kind, data)

    with monkeypatch.context() as patch, pytest.raises(OSError, match="cut off"):
        patch.setattr(Writer, "add", adds)
        yield


def test_an_attempt_that_failed_is_taken_back(folder: Path) -> None:
    first = [wrote("wrong"), said(tool="write", path="new.txt", text="n"), DONE, wrote("wronger"), DONE]
    found, asked, log = ran(folder, [*first, wrote("right"), DONE], "most = 2")
    assert (found.ending, found.proof, found.attempts) == ("reached", "pass", 2)
    assert (folder / "a.txt").read_text() == "right" and not (folder / "new.txt").exists()
    before, after = asked[4], asked[5]
    assert len(before) == 9 and len(after) == 1  # nothing that it said before is in sight
    assert after[0]["content"].startswith(before[0]["content"].partition("## Your next action")[0])  # for the cache
    assert "## Attempt 2 of 2" in after[0]["content"] and "its checks failed 2 of 2 times" in after[0]["content"]
    assert "a.txt is wrong" in after[0]["content"]
    [data] = [event.data for event in log if event.kind == AGAIN]
    assert "a.txt is wrong" in data["report"]
    [undone] = [event.data for event in log if event.kind == actions.UNDO]
    assert undone["changed"] == ["a.txt", "new.txt"]
    assert log[0].data["attempts"] == {"most": 2, "checks": 2, "tell": "report"}
    assert schema.problems(log[0].data, schema.published("run")) == []


def test_the_model_may_be_told_nothing(folder: Path) -> None:
    answers = [wrote("wrong"), DONE, wrote("right"), DONE]
    found, asked, _ = ran(folder, answers, 'most = 2\nchecks = 1\ntell = "nothing"')
    assert found.ending == "reached" and asked[2] == asked[0]


def test_without_the_setting_the_model_goes_on(folder: Path) -> None:
    found, asked, _ = ran(folder, [wrote("wrong"), DONE, DONE, wrote("right"), DONE], "")
    assert (found.ending, found.attempts, len(asked[-1])) == ("reached", 1, 9)


def test_a_check_that_failed_in_an_earlier_attempt_must_pass_too(folder: Path) -> None:
    answers = [wrote("wrong"), DONE, wrote(""), DONE, wrote("right"), DONE]
    found, asked, _ = ran(folder, answers, "most = 2\nchecks = 1")
    assert (found.ending, found.proof, found.attempts) == ("reached", "pass", 2)
    assert "not checked" in asked[4][-1]["content"] and "Before that, lines failed." in asked[4][-1]["content"]


def test_no_attempt_is_left(folder: Path) -> None:
    answers = [wrote("wrong"), DONE, wrote("wronger"), DONE]
    found, _, _ = ran(folder, answers, "most = 2\nchecks = 1")
    assert (found.ending, found.attempts) == ("stopped", 2)
    assert found.text == "the last of 2 attempts has failed: its checks failed 1 of 1 times"
    assert (folder / "a.txt").read_text() == "wronger"  # a person can look at it


def test_an_attempt_that_brings_nothing_new_is_the_last(folder: Path) -> None:
    answers = [wrote("wrong"), DONE, wrote("wronger"), DONE, wrote("wrong"), DONE]
    found, _, _ = ran(folder, answers, "most = 9\nchecks = 1")
    assert (found.ending, found.attempts) == ("stopped", 3)
    assert found.text.startswith("attempt 3 ended with the same files as one before it")


@pytest.mark.parametrize("first", [[DONE], [LOST] * 3])
@pytest.mark.parametrize("second", [[DONE], [wrote("wrong"), wrote("old"), DONE], [LOST] * 3])
def test_two_attempts_that_change_nothing(folder: Path, first: list[str], second: list[str]) -> None:
    found, _, _ = ran(folder, [*first, *second], "most = 9\nchecks = 1")
    assert (found.ending, found.attempts) == ("stopped", 2) and "the same files" in found.text


def test_failures_in_a_row_end_an_attempt(folder: Path) -> None:
    answers = [wrote("wrong"), LOST, "What?", LOST, LOST, wrote("right"), DONE]
    found, asked, log = ran(folder, answers, "most = 2")
    assert (found.ending, found.attempts) == ("reached", 2)  # one more failure is no end, for they are counted anew
    begins = asked[4][0]["content"]
    assert "3 answers and actions in a row came to nothing" in begins and "The last thing" not in begins
    assert [event.data["report"] for event in log if event.kind == AGAIN] == [""]


def test_each_attempt_is_told_only_of_the_one_before(folder: Path) -> None:
    closed = said(tool="write", path="cognition.toml", text="")
    answers = [wrote("wrong"), DONE, closed, closed, LOST, LOST, LOST, wrote("right"), DONE]
    found, asked, log = ran(folder, answers, "most = 3")
    assert found.attempts == 3
    first, second = [event.data["report"] for event in log if event.kind == AGAIN]
    assert "a.txt is wrong" in first and second == ""  # no other refusal, and nothing from before that
    assert "Attempt 2" not in asked[7][0]["content"]


def test_a_new_attempt_sees_no_older_note(folder: Path) -> None:
    answers = [wrote("wrong"), *[LOST] * 6, DONE, DONE, DONE]
    _, asked, _ = ran(folder, answers, 'most = 9\nchecks = 1\ntell = "nothing"', "steps = 10\nfailures = 9")
    second, third = asked[8][0]["content"], asked[9][0]["content"]
    assert "8 of 10 steps" in second and "9 of 10 steps" in third and "8 of 10 steps" not in third


def test_the_same_action_may_be_tried_in_each_attempt(folder: Path) -> None:
    answers = [LOOK, LOOK, wrote("wrong"), DONE, LOOK, LOOK, wrote("right"), DONE]
    found, _, log = ran(folder, answers, "most = 2\nchecks = 1")
    assert found.ending == "reached"
    assert [event.data["answer"] for event in log if event.kind == actions.OUTCOME].count("refused") == 1


def test_the_limits_hold_for_all_attempts_together(folder: Path) -> None:
    answers = [wrote("wrong"), DONE, wrote("wronger"), DONE]
    found, _, _ = ran(folder, answers, "most = 9\nchecks = 1", "failures = 3\nsteps = 4")
    assert (found.ending, found.attempts) == ("stopped", 2) and "4 of 4 steps" in found.text
    assert (folder / "a.txt").read_text() == "wronger"  # nothing is taken back if no other attempt can begin


def test_nobody_knows_how_the_files_were(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Proof, "_copy", lambda _: "")
    found, _, _ = ran(folder, [DONE], "most = 2\nchecks = 1")
    assert found.text.endswith("no other can begin: nobody knows how the files were at the start")


def test_a_change_that_was_cut_off_may_have_changed_the_files(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with cut_off(monkeypatch, "done"):
        ran(folder, [LOST, LOST, wrote("wrong")], "most = 2", run_id="r")
    found, _, _ = ran(folder, ["What?"], "most = 2", run_id="r")
    assert found.text.endswith("no other can begin: nobody knows how the files were at the start")


@pytest.mark.parametrize(("undone", "attempts"), [(False, 4), (True, 2)])
def test_a_later_change_that_was_cut_off(
    folder: Path, monkeypatch: pytest.MonkeyPatch, undone: bool, attempts: int
) -> None:
    ran(folder, UNCHANGED, "most = 9", run_id="r")
    for _ in range(1 if undone else 2):
        ran(folder, [LOST] * 3, "most = 9", run_id="r")
        with cut_off(monkeypatch, "done"):
            ran(folder, [wrote("wrong")], "most = 9", run_id="r")
    if undone:  # then it is known again how the files are
        undo(folder)
    found, _, written = ran(folder, [*[LOST] * 3, wrote("right"), DONE], "most = 9", run_id="r")
    assert found.attempts == attempts
    assert "the same files" in found.text if undone else lefts(written)[1:] == ["", ""]


def test_a_run_that_was_cut_off_again_and_again_before_its_new_attempt(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for answers in ([wrote("wrong"), DONE], [], []):
        with cut_off(monkeypatch, AGAIN):
            ran(folder, answers, "most = 9\nchecks = 1", run_id="r")
    found, _, log = ran(folder, [DONE, wrote("wrong"), DONE], "most = 9\nchecks = 1", run_id="r")
    assert (found.ending, found.attempts) == ("stopped", 3) and "the same files" in found.text
    assert [event.kind for event in log].count(actions.UNDO) == 5  # three of them before the run was cut off


def test_what_an_attempt_left_before_a_person_took_it_back(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with cut_off(monkeypatch, "refused"):
        ran(folder, [wrote("wrong"), DONE], "most = 9\nchecks = 1", run_id="r")
    undo(folder)
    found, _, _ = ran(folder, [DONE, wrote("wrong"), DONE], "most = 9\nchecks = 1", run_id="r")
    assert (found.ending, found.attempts) == ("stopped", 3)
    assert found.text.startswith("attempt 3 ended with the same files as one before it")


@pytest.mark.parametrize(("first", "then"), [("# one", "# two"), (None, "# two"), ("# one", None)])
def test_what_a_person_changed_in_the_settings_stays(folder: Path, first: str | None, then: str | None) -> None:
    allowed, settings = folder / "agent-policy.toml", folder / "cognition.toml"
    if first:
        allowed.write_text(first)
    found, _, _ = ran(folder, [wrote("wrong"), DONE], "most = 1\nchecks = 1", run_id="r")
    assert found.text.startswith("the last of 1 attempts has failed")
    allowed.write_text(then) if then else allowed.unlink()
    answers = [wrote("wronger"), DONE, wrote("right"), DONE]
    found, _, log = ran(folder, answers, "most = 3\nchecks = 1", run_id="r")
    assert (found.ending, found.attempts) == ("reached", 3)
    assert "most = 3" in settings.read_text() and (allowed.read_text() if allowed.exists() else None) == then
    assert [event.data["changed"] for event in log if event.kind == actions.UNDO] == [["a.txt"]] * 2


@pytest.mark.parametrize(("before", "attempts"), [([], 1), ([LOOK], 2), ([DONE], 3)])
def test_a_model_that_gives_no_answer_ends_no_attempt(folder: Path, before: list[str], attempts: int) -> None:
    given: dict[str, Any] = {"attempts": "most = 9\nchecks = 1", "run_id": "r"}
    ran(folder, [wrote("wrong")], **given)
    small = Named("small", "http://localhost:1/v1/chat/completions", "m")
    log = Writer(folder / ".agent-cognition/log.jsonl", "r")
    log.add(models.KIND, Reply(problem="failed", reason="the server is gone").record(small, []))
    found, _, _ = ran(folder, [*before, *[LOST] * 3, wrote("right"), DONE], **given)
    assert (found.ending, found.attempts) == ("reached" if before else "stopped", attempts)
    if not before:
        assert "3 of 3 failures in a row" in found.text and (folder / "a.txt").read_text() == "wrong"


def test_a_new_attempt_is_told_what_the_checks_said_last(folder: Path) -> None:
    answers = [wrote("wrong"), *[DONE] * 4, wrote("right"), DONE]
    found, asked, log = ran(folder, answers, "most = 2\nchecks = 9", "failures = 4\nrepeats = 1")
    assert found.ending == "reached" and "exactly this was tried" in asked[4][-1]["content"]
    assert "a.txt is wrong" in reports(log)[0] and "exactly this" not in asked[5][0]["content"]


def test_a_check_that_could_not_run_has_not_failed(folder: Path) -> None:
    answers = [wrote("wrong"), DONE, wrote(""), DONE, LOST, LOST, wrote("right"), DONE]
    found, _, log = ran(folder, answers, "most = 3\nchecks = 1")
    assert (found.ending, found.attempts, reports(log)[1]) == ("reached", 3, "")


def test_the_run_was_cut_off_before_the_agent_was_told_of_its_checks(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with cut_off(monkeypatch, "refused"):
        ran(folder, [wrote("wrong"), DONE], "most = 2", run_id="r")
    found, _, log = ran(folder, [*[LOST] * 3, wrote("right"), DONE], "most = 2", run_id="r")
    assert (found.ending, reports(log)) == ("reached", [""])


@pytest.mark.parametrize("window", [8000, 32_000])
def test_a_new_attempt_fits_into_the_window_of_the_model(window: int) -> None:
    story, number = Story(tokens=window, begins=GOAL), itertools.count(1)

    def happens(kind: str, data: dict[str, Any]) -> None:
        story.see(Event(1, "r", next(number), "", kind, data))

    happens(loop.RUN, {"goal": GOAL})
    about = {"v": 1, "most": 9, "why": "its checks failed", "left": "", "report": "x" * 90_000}
    for attempt in (2, 3):
        happens(AGAIN, {**about, "attempt": attempt})
        for step in range(40):
            sent = story.told()
            read = sum(len(message["content"]) for message in sent) // 2  # tokens, of two characters each
            assert read <= window, (attempt, step)
            call: dict[str, Any] = {"sent": sent, "input_tokens": read, "output_tokens": 1, "cost": 0, "seconds": 1}
            happens(models.KIND, call)
            happens(actions.ACTION, {"tool": "read", "arguments": {"path": "a"}, "changes": "nothing"})
            happens(actions.OUTCOME, {"answer": "done", "text": "x" * 3000})


def test_the_command_line(folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    def command(*answers: str) -> tuple[int, str]:
        script = Scripted(*answers)
        monkeypatch.setattr(models, "connect", lambda *_: script)
        end = cli.main(["run", GOAL, "--model", "small", "--role", "writer", "--run", "r"])
        return end, capsys.readouterr().err

    settings, why = folder / "cognition.toml", "because the one before has failed: its checks failed 1 of 1 times\n"
    ran(folder, [], "most = 2\nchecks = 1")  # it writes the settings
    monkeypatch.chdir(folder)
    end, shown = command(wrote("wrong"), DONE, wrote("wronger"), DONE)
    assert end == cli.FAIL and shown.count("attempt ") == 1 and f"\nattempt 2 of 2 begins, {why}" in shown
    settings.write_text(settings.read_text().replace("most = 2", "most = 3"))
    end, shown = command(LOOK)
    assert shown.startswith(f"run r\nit goes on after 4 actions\nattempt 3 of 3 begins, {why}read ")
    assert shown.count("attempt ") == 1
    end, shown = command(wrote("right"), DONE)
    assert end == cli.PASS and "attempt " not in shown  # it has begun before


def test_a_log_from_before_there_were_attempts() -> None:
    story = Story()
    story.see(Event(1, "r", 1, "", loop.END, {"ending": "reached", "text": "", "used": {}}))
    assert story.result and (story.result.attempts, story.result.changed_tests) == (1, None)


def test_a_log_among_the_files_would_go_back_with_them(folder: Path) -> None:
    with pytest.raises(SettingsError, match="log would go back with the files"):
        ran(folder, [], "most = 2", log=folder / "log")


def test_a_run_goes_on_wherever_it_was_cut_off(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The model does the right thing only in its second attempt, whatever was lost of the run before."""

    def model(messages: Sequence[Message]) -> str:
        new, done = "Attempt 2" in messages[0]["content"], any("is replaced" in one["content"] for one in messages)
        return DONE if done else wrote("right" if new else "wrong")

    adds, add = itertools.count(1), Writer.add

    def cut_off(log: Writer, kind: str, data: dict[str, Any]) -> Event:
        if next(adds) == at:
            raise OSError("cut off")
        return add(log, kind, data)

    monkeypatch.setattr(Writer, "add", cut_off)
    names: set[str] = set()
    for at in itertools.count(1):
        adds = itertools.count(1)
        (folder / "a.txt").write_text("old")
        run, log = f"r{at}", folder / ".agent-cognition/log.jsonl"
        found = None
        with suppress(OSError):
            found, _, _ = ran(folder, model, "most = 2\nchecks = 1", run_id=run)
        whole = found and found.ending == "reached" and next(adds) <= at
        if not whole:
            found, _, _ = ran(folder, model, "most = 2\nchecks = 1", run_id=run)
        assert found
        if at == 4:  # the first change was lost, so nobody knows how the files were before it
            assert found.text.endswith("nobody knows how the files were at the start")
            continue
        whole_log = [event for event in events.read(log).events if event.run == run]
        kinds = [event.kind for event in whole_log]
        names |= set(lefts(whole_log))
        assert (found.ending, found.attempts, kinds.count(AGAIN)) == ("reached", 2, 1), at
        assert (folder / "a.txt").read_text() == "right"
        if whole:
            assert at > 15 and len(names) == 1 and "" not in names  # each time it is known what the first one left
            break


@pytest.mark.parametrize(
    ("attempts", "why"),
    [
        ("checks = 1", "'most' is missing"),
        ("# nothing yet", "'most' is missing"),
        ("most = 0", "most"),
        ("most = 2\ntell = 'all'", "tell"),
        ("most = 2\nmore = 1", "more"),
        ("most = 2026-12-27", "date"),
    ],
)
def test_settings_that_can_not_be_used(folder: Path, attempts: str, why: str) -> None:
    with pytest.raises(SettingsError, match=f"attempts: .*{why}"):
        ran(folder, [], attempts)
