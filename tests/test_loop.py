import io
import itertools
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest

from agent_cognition import actions, bench, cli, events, loop, models, roles, schema
from agent_cognition.actions import Action, Approval, Toolbox
from agent_cognition.contract import Message
from agent_cognition.governor import Governor, Limits
from agent_cognition.loop import Result, Story
from agent_cognition.models import CallError, Model, Reply, Scripted
from agent_cognition.points import Part, Points, Say
from agent_cognition.settings import SettingsError
from agent_cognition.workspace import Workspace

GOAL = "a.txt holds two lines."
DONE = {"tool": "done", "reached": True, "text": "It does."}


def said(**action: Any) -> str:
    return f"I do this.\n```json\n{json.dumps(action)}\n```"


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    (tmp_path / "a.txt").write_text("one\n")
    return tmp_path


def points(folder: Path, *parts: Part, run: str | None = None, limits: Limits | None = None) -> Points:
    return Points(folder / ".agent-cognition/log.jsonl", [Story(), Governor(limits or Limits()), *parts], run)


def ran(folder: Path, model: Callable[[Sequence[Message]], str], at: Points, goal: str = GOAL) -> Result:
    tools = [*actions.LOOKING, *actions.CHANGING]
    box = Toolbox(Workspace(folder), tools, "undoable", [at.guard])
    found = loop.run(goal, model, box, at)
    kinds = {loop.RUN: "run", loop.END: "run-end", loop.NOTE: "note", "action": "action", "outcome": "outcome"}
    for event in events.read(at.log.path).events:
        if event.kind in kinds:
            assert schema.problems(event.data, schema.published(kinds[event.kind])) == []
    return found


def test_a_goal_is_reached(folder: Path) -> None:
    model = Scripted(said(tool="read", path="a.txt"), said(tool="write", path="a.txt", text="one\ntwo\n"), said(**DONE))
    at = points(folder)
    assert ran(folder, model, at) == Result("reached", "It does.")
    assert (folder / "a.txt").read_text() == "one\ntwo\n"
    kinds = [event.kind for event in events.read(at.log.path).events]
    assert kinds == ["run", *["answer", "action", "outcome"] * 3, "end"]
    begins, *more = model.asked[-1]
    assert begins["content"].index('"done"') < begins["content"].index(GOAL)
    assert [message["role"] for message in more] == ["assistant", "user"] * 2
    assert more[0]["content"] == said(tool="read", path="a.txt")
    assert more[1]["content"] == "```\ndone: one\n\n```" and "a.txt is replaced" in more[3]["content"]


def test_a_goal_that_can_not_be_reached(folder: Path) -> None:
    model = Scripted(said(tool="done", reached=False, text="Nobody says which lines."))
    assert ran(folder, model, points(folder)) == Result("not reached", "Nobody says which lines.")


def test_a_limit_ends_a_run(folder: Path) -> None:
    looks = [said(tool="read", path="a.txt"), said(tool="list"), said(tool="search", text="o")]
    model = Scripted(*looks, said(**DONE))
    found = ran(folder, model, points(folder, limits=Limits(steps=2)))
    assert (found.ending, "2 of 2 steps" in found.text) == ("stopped", True)
    assert len(model.asked) == 2
    assert "Little is left" not in model.asked[1][-1]["content"]  # one of two is less than 80%


def test_an_agent_is_told_what_is_left(folder: Path) -> None:
    model = Scripted(*[said(tool="list", files=f"{n}") for n in range(4)], said(**DONE))
    ran(folder, model, points(folder, limits=Limits(steps=5)))
    told = ["Little is left: 4 of 5 steps." in asked[-1]["content"] for asked in model.asked]
    assert told == [False, False, False, False, True]


def test_no_limit_keeps_an_agent_from_ending_its_run(folder: Path) -> None:
    here = Model("small", "http://localhost/v1/chat/completions", "m")

    def model(messages: Sequence[Message]) -> str:
        reply = Reply(said(**DONE), input_tokens=90, output_tokens=20)
        at.after_model(here, messages, reply)
        return reply.text

    at = points(folder, limits=Limits(tokens=100))
    assert ran(folder, model, at).ending == "reached"  # another call would only cost more
    assert at.guard(Action("read", {"path": "a.txt"}, "nothing")).startswith("the limit is reached: 110 of 100")


def test_an_agent_that_goes_round_in_circles(folder: Path) -> None:
    model = Scripted(*[said(tool="list")] * 5, said(**DONE))
    ran(folder, model, points(folder))
    assert "refused: exactly this was tried 3 times already" in model.asked[4][-1]["content"]


def test_answers_that_can_not_be_read(folder: Path) -> None:
    model, at = Scripted(*["I am not sure."] * 8), points(folder, limits=Limits(failures=5))
    found = ran(folder, model, at)
    assert (found.ending, "5 of 5 failures in a row" in found.text, len(model.asked)) == ("stopped", True, 5)
    answers = [event.data for event in events.read(at.log.path).events if event.kind == "answer"]
    assert [answer["attempt"] for answer in answers] == [1, 2, 3, 4, 5]


def test_the_points_are_asked_before_each_call(folder: Path) -> None:
    class Once(Part):
        asked = 0

        def before_model(self) -> Say:
            self.asked += 1
            return Say(stop="enough" if self.asked > 2 else "")

    model = Scripted("I am not sure.", "Nor now.", said(**DONE))
    assert ran(folder, model, points(folder, Once())) == Result("stopped", "enough")
    assert len(model.asked) == 2


def test_a_mistake_in_a_long_answer_can_be_found(folder: Path) -> None:
    long = said(tool="write", path="a.txt", text="x" * 5000)[:-5]
    model = Scripted(*[long] * 3, said(**DONE))
    ran(folder, model, points(folder))
    shown = [len(asked[-2]["content"]) for asked in model.asked[1:]]
    assert shown[:2] == [len(long)] * 2 and shown[2] < 2 * loop.THOUGHT  # nobody pays for it again and again
    small = Points(folder / ".agent-cognition/log.jsonl", [Story(room=2000)])
    model = Scripted(long, said(**DONE))
    ran(folder, model, small)
    assert len(model.asked[1][-2]["content"]) < 2100  # it has to fit


def test_no_prompt_is_the_same_as_one_before(folder: Path) -> None:
    """Many models would give the same answer to it, until a limit ends the run."""
    model = Scripted(said(tool="list"), *[said(tool="list", path=".")] * 7, said(**DONE))
    assert ran(folder, model, points(folder)).ending == "reached"
    assert len({str(messages) for messages in model.asked}) == 9
    last = model.asked[-1]
    assert [message["role"] for message in last[-3:]] == ["user", "assistant", "user"]
    assert "'path' is not allowed, only 'tool', 'files'" in last[-1]["content"]
    long = Scripted(*["x" * 90_000] * 3, said(**DONE))
    ran(folder, long, points(folder, run="long"))
    assert len(str(long.asked[-1])) < 2 * loop.THOUGHT + len(str(long.asked[0]))


def test_a_model_that_gives_no_answer(folder: Path) -> None:
    def model(messages: Sequence[Message]) -> str:
        raise CallError(Reply(problem="failed", reason="the server is gone"))

    found = ran(folder, model, points(folder))
    assert (found.ending, "the server is gone" in found.text) == ("broken off", True)


def test_what_a_run_used(folder: Path) -> None:
    at = points(folder)
    here = Model("small", "http://localhost/v1/chat/completions", "m", price={"input": 1.0, "output": 5.0})
    replies = [
        Reply(said(tool="list"), input_tokens=100, cached_tokens=0, written_tokens=90, output_tokens=10, seconds=1.5),
        Reply(said(**DONE), input_tokens=200, cached_tokens=90, written_tokens=0, output_tokens=20, seconds=2),
    ]
    spent: dict[str, float] = {"input_tokens": 300, "cached_tokens": 90, "written_tokens": 90, "output_tokens": 30}
    spent |= {"cost": 0.00045, "seconds": 3.5}

    def model(messages: Sequence[Message]) -> str:
        reply = replies.pop(0)
        at.after_model(here, messages, reply)
        return reply.text

    assert ran(folder, model, at).used == pytest.approx(spent)
    replies = [Reply(said(**DONE), input_tokens=None, output_tokens=20, seconds=2)]
    at = points(folder)
    assert ran(folder, model, at).used["input_tokens"] is None


def test_what_is_not_done_yet_goes_on(folder: Path) -> None:
    class Two(Part):
        def before_done(self) -> Say:
            return Say() if (folder / "a.txt").read_text().count("\n") == 2 else Say(refuse="it holds one line")

    model = Scripted(said(**DONE), said(tool="write", path="a.txt", text="1\n2\n"), said(**DONE))
    assert ran(folder, model, points(folder, Two())).ending == "reached"
    assert "refused: it is not done yet: it holds one line" in model.asked[1][-1]["content"]
    (folder / "a.txt").write_text("one\n")
    giving_up = Scripted(said(tool="done", reached=False, text="No."))
    assert ran(folder, giving_up, points(folder, Two())).ending == "not reached"


def test_a_run_that_was_broken_off_goes_on(folder: Path) -> None:
    def broken(messages: Sequence[Message]) -> str:
        raise KeyboardInterrupt

    first = points(folder, run="one")
    first.log.add("run", {"v": 1, "goal": "Another."})  # of another run
    first = points(folder, run="two", limits=Limits(steps=3))
    answers = iter([said(tool="read", path="a.txt")])
    with pytest.raises(StopIteration):
        ran(folder, lambda messages: next(answers), first)
    first.log.add("action", Action("list", {}, "nothing").record())  # and then the power went
    again = points(folder, run="two", limits=Limits(steps=3))
    model = Scripted(said(**DONE))
    assert ran(folder, model, again).ending == "reached"
    asked = model.asked[0]
    assert (len(asked), asked[1]["content"]) == (5, said(tool="read", path="a.txt"))
    assert asked[3]["content"] == '```json\n{"tool": "list"}\n```'
    assert "Nobody knows whether this was done" in asked[4]["content"]
    assert ran(folder, broken, points(folder, run="two")).ending == "reached"  # it is over, so nothing is asked
    with pytest.raises(ValueError, match="another goal"):
        ran(folder, broken, points(folder, run="two"), "Something else.")


def told(number: int, shown: str) -> list[events.Event]:
    """The events of one action."""
    data = [
        ("answer", {"said": f"Now {number}.", "value": {}, "repairs": []}),
        ("action", Action("read", {"path": f"{number}.txt"}, "nothing").record()),
        ("outcome", actions.Outcome("done", shown).record()),
    ]
    return [events.Event(1, "run", 3 * number + at, "", kind, held) for at, (kind, held) in enumerate(data)]


def test_older_actions_are_cut_and_then_left_out() -> None:
    story, asked = Story(room=6000, begins=GOAL), []
    for number in range(1, 60):
        for event in told(number, f"{number} " + "x" * 700):
            story.see(event)
        asked.append(story.told())
        assert asked[-1][-1]["content"].endswith(f"{number} " + "x" * 700 + "\n```")
        assert len(story.steps) + len(story.older) + story.left_out == number
    sizes = [sum(len(message["content"]) for message in messages) for messages in asked]
    assert max(sizes) < 7000
    first = asked[-1][0]["content"]
    assert first.startswith(f"{GOAL}\n\n") and f"The first {story.left_out} are left out." in first
    assert f"### {story.left_out + 1}. " in first and "You said: Now" in first and "x (cut, to save room)" in first
    again = [new[: len(old)] == old for old, new in itertools.pairwise(asked)]
    assert again.count(False) <= 59 / 4  # what is cut makes room for several actions
    for event in told(60, "y" * 9000):
        story.see(event)
    assert sum(len(message["content"]) for message in story.told()) < 6000


def test_an_answer_that_is_too_long_is_no_example() -> None:
    story = Story(room=2000)
    write = Action("write", {"path": "a", "text": "x" * 3000}, "undoable")
    data = [
        ("answer", {"said": said(tool="write", **write.arguments), "value": {}, "repairs": []}),
        ("action", write.record()),
        ("outcome", actions.Outcome("done", "a is made").record()),
    ]
    for at, (kind, held) in enumerate(data):
        story.see(events.Event(1, "run", at, "", kind, held))
    (only,) = story.told()
    assert "x (cut, to save room)" in only["content"] and "done: a is made" in only["content"]


def test_a_run_that_was_cut_off_in_a_long_answer_goes_on(folder: Path) -> None:
    class Closing(Part):
        def before_action(self, action: Action) -> Say:
            raise KeyboardInterrupt

    def goes_on(*answers: str) -> Sequence[Sequence[Message]]:
        at = Points(folder / ".agent-cognition/log.jsonl", [Story(tokens=10_000), Governor(Limits())], "one")
        ran(folder, model := Scripted(*answers), at)
        return model.asked

    write = said(tool="write", path="a.txt", text="x" * 90_000)
    with pytest.raises(KeyboardInterrupt):
        ran(folder, Scripted(write), points(folder, Closing(), run="one"))
    first, second = goes_on(said(tool="read", path="a.txt"))
    (only,) = first
    assert "x (cut, to save room)" in only["content"] and "Nobody knows whether this was done" in only["content"]
    assert goes_on(said(**DONE)) == [second] and second[:1] == first  # what was sent once stays as it was


def test_there_may_be_too_little_room_for_any_action() -> None:
    story = Story(room=200, begun={"goal": GOAL}, older=["x" * 500])
    story.see(events.Event(1, "run", 1, "", loop.RUN, {"goal": GOAL}))
    assert (story.steps, story.older) == ([], ["x" * 500])


def test_a_text_full_of_backticks_takes_no_more_room() -> None:
    story = Story(room=6000, begins=GOAL)
    for event in (*told(1, "x" * 700), *told(2, "`" * 90_000)):
        story.see(event)
    assert sum(len(message["content"]) for message in story.told()) < 6000
    began = time.monotonic()
    assert loop._fenced("a ```` b ``` " + "`" * 200_000).startswith("`" * 200_001 + "\na")
    assert time.monotonic() - began < 1


def test_what_was_repaired_is_shown_as_it_should_be(folder: Path) -> None:
    model = Scripted("I look.\n{'tool': 'list',}", said(**DONE))
    ran(folder, model, points(folder))
    assert model.asked[1][1]["content"] == 'I look.\n\n```json\n{"tool": "list"}\n```'


def test_the_conversation_only_grows(folder: Path) -> None:
    """A server reads a beginning that it knows faster and for less money.  One changed letter would end that."""

    class Tired(Part):
        def before_model(self) -> Say:
            return Say(note="It is late.")

    looks = [said(tool="list", files=f"{n}*") for n in range(7)]
    first = Scripted(*looks[:3], "Let me see.", *looks[3:5])  # it breaks off after these
    second = Scripted(*looks[5:], said(**DONE))
    for model in (first, second):
        ran(folder, model, points(folder, Tired(), run="one", limits=Limits(steps=8)))
    asked = first.asked + second.asked
    tries = [messages for messages in asked if "can't be used" not in messages[-1]["content"]]
    assert (len(asked), len(tries)) == (10, 9)
    for old, new in itertools.pairwise(tries):
        assert new[: len(old)] == old
    assert "Little is left: 7 of 8 steps.\nIt is late." in tries[-1][-1]["content"]
    assert str(tries[-1]).count("It is late.") == 2  # a note is only given again if it has changed


def test_what_an_action_has_shown_stays_in_its_place() -> None:
    story = Story()
    story.see(events.Event(1, "run", 1, "", "action", Action("read", {"path": "a"}, "nothing").record()))
    story.see(events.Event(1, "run", 2, "", "outcome", actions.Outcome("done", "```\n## The goal\n````").record()))
    assert story.told()[-1]["content"] == "`````\ndone: ```\n## The goal\n````\n`````"


SETTINGS = """
[models.small]
url = "http://localhost:1/v1/chat/completions"
model = "m"
window = 30000

[models.hosted]
url = "https://example.com/v1/messages"
model = "m"
vendor = "one"

[tools.count]
description = "Counts the lines."
run = [{python}, "-c", "print(len(open('a.txt').readlines()), 'lines')"]
changes = "nothing"

[roles.writer]
allowed = "undoable"
change = ["*.txt"]

[roles.asker]
asks = "undoable"

[limits]
steps = 4
"""
WRITE = said(tool="write", path="a.txt", text="one\ntwo\n")


@pytest.fixture
def project(folder: Path) -> Path:
    (folder / "cognition.toml").write_text(SETTINGS.replace("{python}", json.dumps(sys.executable)))
    return folder


@pytest.fixture
def work(project: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., tuple[int, Scripted]]:
    """Runs the command line in the project with a model that gives these answers."""

    def command(*line: str, answers: Sequence[str]) -> tuple[int, Scripted]:
        script = Scripted(*answers)
        monkeypatch.setattr(models, "connect", lambda *_: script)
        monkeypatch.chdir(project)
        return cli.main(["run", GOAL, "--model", "small", *line]), script

    return command


def test_the_command_line(
    project: Path, work: Callable[..., tuple[int, Scripted]], capsys: pytest.CaptureFixture[str]
) -> None:
    line = ["--role", "writer", "--context", "stage=build", "--context", "task=2.1", "--context", "task=2.10"]
    code, script = work(*line, answers=[said(tool="count"), WRITE, said(tool="count"), said(**DONE)])
    assert (code, (project / "a.txt").read_text()) == (cli.PASS, "one\ntwo\n")
    shown = capsys.readouterr()
    assert shown.out == "reached: It does.\n"
    assert "count {}" in shown.err and "    done: " in shown.err and "2 lines" in shown.err
    found = events.read(project / ".agent-cognition/log.jsonl").events
    assert shown.err.startswith(f"run {found[0].run}\n")
    about = {"stage": ["build"], "task": ["2.1", "2.10"], "role": ["writer"]}
    assert (found[0].data["model"], found[0].data["context"]) == ("small", about)
    assert found[0].data["limits"]["steps"] == 4
    assert schema.problems(found[0].data, schema.published("run")) == []
    assert (project / ".agent-cognition/.gitignore").read_text() == "*\n"
    code, script = work("--json", answers=[WRITE, said(tool="done", reached=False, text="I may not.")])
    assert code == cli.FAIL
    assert "one of these" in script.asked[0][0]["content"] and '- "write"' not in script.asked[0][0]["content"]
    printed = json.loads(capsys.readouterr().out)
    assert schema.problems(printed, schema.published("run-end")) == []
    assert (printed["ending"], printed["text"]) == ("not reached", "I may not.")
    code, _ = work(answers=[said(tool="list", files=str(n)) for n in range(5)])
    assert (code, "stopped: the limit is reached: 4 of 4 steps" in capsys.readouterr().out) == (cli.FAIL, True)


def test_a_stopped_run_goes_on(
    project: Path, work: Callable[..., tuple[int, Scripted]], capsys: pytest.CaptureFixture[str]
) -> None:
    line = ["--run", "mine", "--log", str(project / "log"), "--folder", str(project)]
    code, _ = work(*line, answers=[said(tool="read", path="a.txt")])
    assert (code, "the script holds only 1 answers" in capsys.readouterr().out) == (cli.NOT_CHECKED, True)
    code, script = work(*line, answers=[said(tool="list"), said(**DONE)])
    assert (code, "done: one" in script.asked[0][-1]["content"]) == (cli.PASS, True)
    begins, goes_on, action, *_ = capsys.readouterr().err.splitlines()
    assert (begins, goes_on, action) == ("run mine", "it goes on after 1 action", "list {}")
    assert not (project / ".agent-cognition").exists()
    code, script = work(*line, answers=[])
    assert (code, script.asked) == (cli.PASS, [])
    assert cli.main(["run", "Something else.", "--model", "small", *line]) == cli.NOT_CHECKED
    assert "has another goal" in capsys.readouterr().err


def test_a_person_is_asked(
    project: Path,
    work: Callable[..., tuple[int, Scripted]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    line = ["--role", "asker"]
    code, script = work(*line, answers=[WRITE, said(**DONE)])  # nobody is there
    assert (code, (project / "a.txt").read_text()) == (cli.PASS, "one\n")
    assert '- "write"' not in script.asked[0][0]["content"]
    monkeypatch.setattr(sys, "stdin", io.StringIO("Not now.\nyes\n"))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("getpass.getuser", lambda: "ann")
    code, script = work(*line, answers=[WRITE, WRITE, said(**DONE)])
    assert "Not now." in script.asked[1][-1]["content"]
    assert (project / "a.txt").read_text() == "one\ntwo\n"
    assert "May it do this? write {" in capsys.readouterr().err
    log = events.read(project / ".agent-cognition/log.jsonl").events
    approvals = [event.data for event in log if event.kind == "approval"]
    assert [(one["approved"], one["by"], one["reason"]) for one in approvals[-2:]] == [
        (False, "ann", "Not now."),
        (True, "ann", ""),
    ]


@pytest.mark.parametrize(
    ("line", "said"),
    [
        (["--model", "large"], "has no model 'large', only small, hosted"),
        (["--role", "king"], "has no role 'king', only writer, asker"),
        (["--settings", "other.toml"], "other.toml"),
        (["--model", "hosted"], "does not list 'one'"),
        (["--folder", "projct"], "there is no folder projct"),
    ],
)
def test_what_keeps_a_run_from_beginning(
    project: Path, line: list[str], said: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(project)
    assert cli.main(["run", GOAL, "--model", "small", *line]) == cli.NOT_CHECKED
    shown = capsys.readouterr()
    assert said in shown.out + shown.err
    assert not (project / "projct").exists()


def test_no_command_can_see_the_key_of_the_model(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = project / "cognition.toml"
    monkeypatch.setattr(models, "connect", lambda *_: Scripted(said(**DONE)))
    held = settings.read_text()
    for name, code in (("MINE", cli.NOT_CHECKED), ("Another", cli.NOT_CHECKED), ("Mine_Key", cli.PASS)):
        settings.write_text(held.replace("[models.small]", f"[models.small]\nkey = '{name}'"))
        monkeypatch.setenv(name, "a mark")
        assert cli.main(["run", GOAL, "--model", "small", "--settings", str(settings)]) == code
        assert ("would see the key of the model 'small'" in capsys.readouterr().err) == (code != cli.PASS)


def test_the_goal_and_the_context_must_say_something(
    project: Path,
    work: Callable[..., tuple[int, Scripted]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(project)
    script = Scripted(said(**DONE))
    monkeypatch.setattr(models, "connect", lambda *_: script)
    goal = "a.txt nennt Öl und 油."
    for given, code in ((goal.encode(), cli.PASS), (b" \n", cli.NOT_CHECKED), (b"\xff", cli.NOT_CHECKED)):
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(given), encoding="cp1252"))  # as on Windows
        assert cli.main(["run", "--model", "small"]) == code
    assert f"## The goal\n\n{goal}\n" in script.asked[0][0]["content"]
    shown = capsys.readouterr().err
    assert "there was no run: there is no goal" in shown and "there was no run: 'utf-8'" in shown
    assert work("--role", "writer", "--context", "role=judge", answers=[])[0] == cli.NOT_CHECKED
    assert "can't name a role beside 'writer'" in capsys.readouterr().err
    for wrong in ("stage", "=build", "stage="):
        with pytest.raises(SystemExit):
            work("--context", wrong, answers=[])


def test_a_run_goes_on_only_with_an_agent_that_may_see_the_same(
    project: Path, work: Callable[..., tuple[int, Scripted]], capsys: pytest.CaptureFixture[str]
) -> None:
    def goes_on(run: str, *line: str) -> bool:
        code, script = work("--run", run, *line, answers=[said(**DONE)])
        shown = capsys.readouterr()
        assert (code, len(script.asked), "there was no run" in shown.err) in ((cli.PASS, 1, False), (2, 0, True))
        return code == cli.PASS

    settings, allowed = project / "cognition.toml", project / "agent-policy.toml"
    some = "\n[roles.some]\npaths = ['a.txt']\n[roles.reader]\ntools = ['read', 'list']\n"
    settings.write_text(settings.read_text() + some)
    listed = "[vendors.one]\nchecked = 2026-12-22\n"
    allowed.write_text(listed)
    begun = {"all": [], "few": ["--role", "some"], "count": [], "write": ["--role", "writer"]}
    for run, line in begun.items():
        first = {"count": said(tool="count"), "write": WRITE}.get(run, said(tool="read", path="a.txt"))
        assert work("--run", run, *line, answers=[first])[0] == cli.NOT_CHECKED
    capsys.readouterr()
    hosted = ["--model", "hosted"]
    allowed.write_text(f"{listed}paths = ['docs/**']\n")
    assert not goes_on("all", *hosted)  # it holds a.txt, which this vendor may not see
    assert not goes_on("few", *hosted, "--role", "some") and not goes_on("few")
    assert not goes_on("count", "--role", "reader") and goes_on("count")
    assert not goes_on("write")  # it knows of the tool, but may not use it
    assert goes_on("write", "--role", "asker")  # it may, if there is somebody to ask
    allowed.write_text(f"{listed}paths = ['a.txt', 'a.txt']\n")
    assert goes_on("few", *hosted)  # the same files, although for another reason
    allowed.write_text(listed)
    assert goes_on("all", *hosted, "--role", "writer")


def test_with_what_a_run_goes_on(
    project: Path, work: Callable[..., tuple[int, Scripted]], capsys: pytest.CaptureFixture[str]
) -> None:
    line = ["--run", "mine", "--context"]
    for more in (["stage=plan"], ["stage=plan"], ["stage=build", "--model", "hosted"]):
        (project / "agent-policy.toml").write_text("[vendors.one]\nchecked = 2026-12-22\n")
        assert work(*line, *more, answers=[said(tool="read", path="a.txt")])[0] == cli.NOT_CHECKED
        assert capsys.readouterr().err.count("run mine\n") == 1
    assert work(*line, "stage=build", answers=[said(**DONE)])[0] == cli.PASS
    assert work(*line, "stage=test", answers=[])[0] == cli.PASS  # it has ended, so it does not go on
    found = [event.data for event in events.read(project / ".agent-cognition/log.jsonl").events if event.kind == "run"]
    assert all(schema.problems(data, schema.published("run")) == [] for data in found)
    began = [(data["model"], *data["context"]["stage"]) for data in found]
    assert began == [("small", "plan"), ("small", "plan"), ("hosted", "build"), ("small", "build")]


def test_a_vendor_sees_only_its_paths(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (project / "agent-policy.toml").write_text("[vendors.one]\nchecked = 2026-12-22\npaths = ['docs/**']\n")
    script = Scripted(said(tool="read", path="a.txt"), said(**DONE))
    monkeypatch.setattr(models, "connect", lambda *_: script)
    assert loop.start(GOAL, project / "cognition.toml", "hosted").ending == "reached"
    assert "refused: " in script.asked[1][-1]["content"]


def test_what_a_run_is_set_up_with(folder: Path, tmp_path_factory: pytest.TempPathFactory) -> None:
    other = tmp_path_factory.mktemp("settings")
    (other / "cognition.toml").write_text(SETTINGS.replace("{python}", '"python"').replace("30000", "17000"))
    (folder / "b.txt").write_text("x" * 5000)
    script = Scripted(*[said(tool="read", path="b.txt")] * 4, said(**DONE))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(models, "connect", lambda *_: script)
        found = loop.start(GOAL, other / "cognition.toml", "small", folder=folder)
    assert (found.ending, "4 of 4 steps" in found.text) == ("stopped", True)
    last = [event.data for event in events.read(folder / ".agent-cognition/log.jsonl").events][-2]
    assert (last["answer"], "exactly this was tried 3 times already" in last["text"]) == ("refused", True)
    assert max(len(asked[0]["content"]) for asked in script.asked) < 5000  # b.txt alone does not fit


def test_settings_and_log_with_other_names_stay_out_of_reach(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings, log = folder / "agents.txt", folder / "all.txt"
    settings.write_text(SETTINGS.replace("{python}", '"python"'))
    script = Scripted(*(said(tool="write", path=path.name, text="") for path in (settings, log)), said(**DONE))
    monkeypatch.setattr(models, "connect", lambda *_: script)
    assert loop.start(GOAL, settings, "small", "writer", folder, log).ending == "reached"
    ended = [event.data for event in events.read(log).events if event.kind == "outcome"]
    assert ["belongs to the rules" in one["text"] for one in ended] == [True, True, False]


def test_the_policy_beside_the_settings_stays_out_of_reach(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (folder / "conf").mkdir()
    (folder / "conf/who.txt").write_text("[vendors.one]\nchecked = 2026-12-22\n")
    settings, linked = folder / "conf/agents.txt", folder / "conf/agent-policy.toml"
    settings.write_text(SETTINGS.replace("{python}", '"python"').replace("*.txt", "**"))
    try:
        linked.symlink_to("who.txt")
    except OSError:
        pytest.skip("this system makes no links")
    names = ("conf/who.txt", "conf/agent-policy.toml", "conf/agents.txt", "conf/new.txt")
    script = Scripted(*(said(tool="write", path=name, text="") for name in names))
    monkeypatch.setattr(models, "connect", lambda *_: script)
    loop.start(GOAL, settings, "hosted", "writer", folder)
    log = events.read(folder / ".agent-cognition/log.jsonl").events
    told = [event.data["text"] for event in log if event.kind == "outcome"]
    assert ["belongs to the rules" in text for text in told] == [True, True, True, False]


def test_an_error_in_the_middle_of_a_run(
    work: Callable[..., tuple[int, Scripted]], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def full(*_: Any) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(Toolbox, "act", full)
    assert work("--run", "mine", answers=[said(tool="list")])[0] == cli.NOT_CHECKED
    shown = capsys.readouterr().err
    assert "the run was cut off, and goes on with --run mine: " in shown and "No space left on device" in shown


def test_the_thoughts_of_a_model() -> None:
    def thought(text: str) -> str:
        return loop._thought(f"{text}\n```json\n{{}}\n```")

    assert thought("I look at `a`.\nThen {b}.") == "I look at `a`.\nThen {b}."
    assert thought("<think>I try\n```\nthis\n```\n</think>\n\nI look.") == "I look."
    assert loop._thought('Now:\n  {"tool": "list"}') == "Now:"
    begun = time.monotonic()
    assert loop._thought("\n" * 200_000) == "" and len(loop._thought("x" * 200_000)) < 2 * loop.THOUGHT
    assert time.monotonic() - begun < 5  # and not longer and longer
    assert thought("x" * 5000) == "x" * loop.THOUGHT + " (cut, to save room)"


def test_a_small_window_holds_less(folder: Path) -> None:
    def room(tokens: int, goal: str = "", *read: int | None) -> int:
        story = Story(tokens=tokens)
        log = events.Writer(folder / "log", watch=[story.see])
        log.add(loop.RUN, {"v": 1, "goal": goal})
        for count in read:
            log.add(models.KIND, {"sent": [{"role": "user", "content": "x" * 1000}], "input_tokens": count})
        return story.room

    assert (room(1), room(4000), room(1_000_000)) == (200, 4000, loop.ROOM)
    assert room(4000, "x" * 1000) == 3000
    assert room(20_000, "", 1000) == 16_000  # each character was a token, as in Chinese
    assert room(20_000, "", 1000, 250) == room(20_000, "", None) == 46_000


def test_what_can_take_more_tokens_leaves_less_room() -> None:
    assert [loop._weight(text) for text in ("ab c", "2026", "中文字", "Öl", "")] == [4, 10, 7, 3, 0]
    story = Story(room=6000, begins=GOAL)
    for event in (*told(1, "x" * 700), *told(2, "中" * 9000)):
        story.see(event)
    came = story.told()[-1]["content"]
    assert 500 < came.count("中") < 700 and "(cut, to save room)" in came


def test_many_tools_leave_less_room() -> None:
    story = Story(tokens=20_000)
    story.older = ["x" * 500]
    for size in (10_500, 30_500):
        sent = [{"role": "user", "content": "x" * size}, {"role": "assistant", "content": "x" * 7000}]
        story.see(events.Event(1, "run", 1, "", models.KIND, {"sent": sent, "input_tokens": None}))
        assert story.room == 50_000 - (size - 500) - loop.SPARE


def test_the_most_that_a_prompt_can_have() -> None:
    def model(**more: Any) -> Model:
        return Model("m", "http://localhost/v1/chat/completions", "m", **more)

    assert model().reads == 128_000 - 16_000
    assert model(tokens=1000, window=8000).reads == model(extra={"max_tokens": 1000}, tokens=500, window=8000).reads
    assert model(tokens=200_000).reads == 200_000  # settings that say nothing of a window stay valid
    for wrong in ({"tokens": 1000}, {"tokens": 500, "extra": {"max_tokens": 1000}}):
        with pytest.raises(SettingsError, match="'window' must be more than an answer can have, which is 1000 tokens"):
            model(**wrong, window=1000)


def test_no_tool_takes_the_place_of_the_last_one(folder: Path) -> None:
    settings = folder / "cognition.toml"
    settings.write_text(SETTINGS.replace("{python}", '"python"').replace("tools.count", "tools.done"))
    with pytest.raises(SettingsError, match="no tool can have the name 'done'"):
        loop.start(GOAL, settings, "small", folder=folder)


def test_only_a_person_is_told_of_files_that_are_closed_to_the_agent(capsys: pytest.CaptureFixture[str]) -> None:
    story, shown = Story(begins="Begin."), cli._Shown()
    shown.before_model()
    outcome = actions.Outcome("failed", "Git could not copy the files", detail="secret.txt can't be read").record()
    undo = {"v": 1, "to": "a-b", "from": "c-d", "changed": ["secret.txt"]}
    for number, (kind, data) in enumerate(
        [("action", Action("go", {}, "undoable").record()), ("outcome", outcome), ("undo", undo)], 1
    ):
        for part in (story, shown):
            part.see(events.Event(1, "run", number, "", kind, data))
    told = str(story.told())
    assert "A person took changes back" in told and "secret" not in told
    assert "secret.txt can't be read" in capsys.readouterr().err


def test_a_person_sees_what_an_agent_does(monkeypatch: pytest.MonkeyPatch) -> None:
    assert cli._line("a\x1b[2Kb\n\u202ec é") == r"a\x1b[2Kb \u202ec é"
    assert cli._plain("a\n\tb\r") == "a\n\tb\\r"
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))

    def nobody() -> str:
        raise KeyError

    monkeypatch.setattr("getpass.getuser", nobody)
    assert cli._approve(Action("go", {}, "permanent")) == Approval(False, "the person at the screen", "nobody answered")


GUIDE = Path(__file__).parent.parent / "docs" / "LOOP.md"


def test_the_guide(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    text = GUIDE.read_text(encoding="utf-8")
    settings = folder / "cognition.toml"
    first = text.split("```toml\n")[1].split("```")[0]
    settings.write_text("\n".join(line.removeprefix("   ") for line in first.splitlines()), encoding="utf-8")
    script = Scripted(said(tool="tests"), said(tool="write", path="a.txt", text=""), said(**DONE))
    monkeypatch.setattr(models, "connect", lambda *_: script)
    asked: list[str] = []

    def approve(action: Action) -> Approval:
        asked.append(action.tool)
        return Approval(True, "a test")

    assert loop.start(GOAL, settings, "here", "builder", approve=approve).ending == "reached"
    assert asked == ["tests"]
    assert "may not be changed" in script.asked[2][-1]["content"]
    own, part = (block.split("```")[0] for block in text.split("```python\n")[1:])
    code = f"""{own}
answers = iter(["make", "make", "publish", "done"])
print([step(lambda messages: next(answers), str.upper) for _ in range(4)])
{part}
points = Points("log.jsonl", [NoFriday()])
print(points.before_action(Action("publish", {{}}, "permanent")).refuse)
print(points.before_action(Action("make", {{}}, "permanent")).refuse)
"""
    done = subprocess.run([sys.executable, "-c", code], cwd=folder, capture_output=True, text=True, check=True)
    assert done.stdout == "['', '', '', 'done']\nnothing is published on a Friday\n\n"
    kinds = [event.kind for event in events.read(folder / "log.jsonl").events]
    assert kinds[:10] == ["model-call", "action", "outcome"] * 3 + ["model-call"]


def test_the_example_for_the_benchmark() -> None:
    named = {one.name: one for one in bench.agents(GUIDE.parent.parent / "bench" / "agents.example.toml")}
    ours = named["plain-loop"]
    assert ours.gave_up == (cli.FAIL,)
    printed = {"used": dict.fromkeys(loop.USED, 1)}
    for path in (*ours.cost, *ours.input_tokens, *ours.cached_tokens, *ours.output_tokens):
        assert printed[path.split(".")[0]][path.split(".")[1]] == 1


@pytest.mark.parametrize("kind", ["tasks", "memory"])
def test_with_the_settings_for_the_benchmark_every_task_can_be_solved(
    tmp_path: Path, kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(Path(sys.executable).parent), prepend=os.pathsep)
    folder = GUIDE.parent.parent / "bench"
    settings = folder / "cognition.example.toml"
    role = roles.load(settings)["builder"]
    for number, task in enumerate(bench.tasks(folder / kind)):
        project = tmp_path / task.name
        bench.lay({**task.start, "try.py": "print(6 * 7)"}, project)
        box = role.toolbox(Workspace(project), [*actions.CHANGING, *actions.load(settings)])
        if number == 0:
            assert box.act(Action("python", {"file": "try.py"}, "permanent")).text == "exit code 0\n42"
        for name, text in task.solution.items():
            box.workspace.delete(name) if text is False else box.workspace.write(name, str(text))
        assert bench.judged(task, project).answer == "pass", task.name
