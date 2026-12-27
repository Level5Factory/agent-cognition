import itertools
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from agent_cognition import actions, contract, events, governor, models, points
from agent_cognition.actions import Action, Toolbox
from agent_cognition.governor import Governor, Limits
from agent_cognition.settings import SettingsError
from agent_cognition.workspace import Workspace


def seen(limits: Limits, *kinds: tuple[str, dict[str, Any]]) -> Governor:
    found = Governor(limits)
    for number, (kind, data) in enumerate(kinds, 1):
        found.see(events.Event(1, "run", number, "", kind, data))
    return found


def call(**more: Any) -> tuple[str, dict[str, Any]]:
    data: dict[str, Any] = {
        "name": "deep",
        "sent": [],
        "said": "",
        "problem": None,
        "tries": 1,
        "seconds": 1,
        "cost": 0.5,
        "output_most": 10,
    }
    return models.KIND, {**data, "input_tokens": 90, "output_tokens": 10, **more}


def outcome(answer: str = "done", **more: Any) -> tuple[str, dict[str, Any]]:
    return actions.OUTCOME, {"answer": answer, "text": "", "seconds": 2, "action": 1, **more}


ACT = (actions.ACTION, {"tool": "list", "arguments": {}, "changes": "nothing"})
SENT = [{"role": "user", "content": "äa"}]
UNREAD = (contract.KIND, {"value": None})
READ: tuple[str, dict[str, Any]] = (contract.KIND, {"value": {}})


@pytest.mark.parametrize(
    ("limits", "before", "last", "said"),
    [
        (Limits(steps=2), [ACT, outcome()], ACT, "2 of 2 steps"),
        (Limits(tokens=200), [call()], call(), "200 of 200 tokens"),
        (Limits(cost=0.75), [call()], call(), "1 of 0.75 of the cost"),
        (Limits(time=3), [call()], outcome(), "3 of 3 seconds"),
        (Limits(failures=3), [ACT, outcome("failed"), UNREAD, READ], outcome("refused"), "3 of 3 failures in a row"),
        (Limits(failures=1), [], call(problem="failed"), "1 of 1 failures in a row"),
        (Limits(cost=9), [call(cost=0)], call(cost=None), "nobody can tell what 'deep' costs"),
        (Limits(tokens=16), [call(tries=0, sent=SENT, input_tokens=None, output_tokens=None)],
         call(sent=SENT, said="b", input_tokens=None, output_tokens=None, output_most=3), "16 of 16"),
        (Limits(tokens=99), [call(output_tokens=None, output_most=0)],
         call(output_tokens=None, output_most=9), "189 of 99"),
    ],
)  # fmt: skip
def test_a_limit_stops_a_run(limits: Limits, before: list[Any], last: Any, said: str) -> None:
    assert seen(limits, *before).stop() == ""
    assert said in seen(limits, *before, last).stop()


def test_an_outcome_counts_for_the_action_that_it_names() -> None:
    other = (actions.ACTION, {"tool": "read", "arguments": {"path": "a"}, "changes": "nothing"})
    guard = seen(Limits(repeats=1), ACT, other, outcome(action=1))
    assert guard.repeated(Action("list", {}, "nothing")) != ""
    assert guard.repeated(Action("read", {"path": "a"}, "nothing")) == ""


def test_after_an_action_that_nobody_can_follow_the_files_may_be_others() -> None:
    known = outcome(before="a-1", after="a-1")
    look = Action("list", {}, "nothing")
    assert seen(Limits(repeats=1), ACT, known).repeated(look) != ""
    assert seen(Limits(repeats=1), ACT, known, outcome(before="a-1", action=9)).repeated(look) == ""


def test_what_goes_well_ends_a_row_of_failures() -> None:
    bad = outcome("failed")
    assert seen(Limits(failures=3), bad, bad, outcome(), bad, bad).stop() == ""
    assert seen(Limits(failures=3), UNREAD, UNREAD, READ, UNREAD, UNREAD).stop() == "", "a run without actions"


def test_without_a_limit_on_the_cost_no_price_is_needed() -> None:
    assert seen(Limits(), call(cost=None)).stop() == ""


def test_an_agent_is_told_when_little_is_left() -> None:
    assert seen(Limits(steps=10), *[ACT] * 7).near() == ""
    near = seen(Limits(steps=10, time=10), *[ACT] * 8, *[outcome()] * 4)
    assert near.near() == "Little is left: 8 of 10 steps, and 8 of 10 seconds."
    row = seen(Limits(failures=5), *[outcome("failed")] * 4).near()
    assert (
        row
        == "Little is left: 4 of 5 failures in a row. An action that shows and changes nothing new is a failure too."
    )


def test_an_agent_is_told_before_its_last_failure() -> None:
    for most, first in {2: 1, 3: 2, 4: 3, 5: 4, 8: 7, 10: 8, 20: 16}.items():
        told = [bool(seen(Limits(failures=most), *[outcome("failed")] * row).near()) for row in range(most)]
        assert told == [row >= first for row in range(most)], most
    assert seen(Limits(failures=1)).near() == ""
    assert seen(Limits(steps=3), ACT, ACT).near() == ""  # the other limits are told of from 80% on


def test_going_round_in_circles(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("1")
    guard = Governor(Limits(repeats=2, failures=3))
    log = events.Writer(tmp_path / ".agent-cognition/log", watch=[guard.see])
    tools = [*actions.LOOKING, *actions.CHANGING]
    box = Toolbox(Workspace(tmp_path), tools, "undoable", guards=[guard.repeated])

    def done(tool: str, **arguments: str) -> actions.Outcome:
        return box.act(box.action({"tool": tool, **arguments}), log)

    assert [done("read", path="a.txt").answer for _ in range(3)] == ["done", "done", "refused"]
    assert done("list").answer == "done"  # something else
    first = done("write", path="a.txt", text="2")
    assert done("read", path="a.txt").answer == "done"  # the file is another one now
    assert done("write", path="a.txt", text="1").answer == "done"
    again = done("read", path="a.txt")  # all is as it was, and this was read twice then
    assert (again.answer, "tried 3 times already" in again.text) == ("refused", True)
    assert done("write", path="a.txt", text="2").answer == "done"
    assert done("write", path="a.txt", text="1").answer == "done"
    assert done("write", path="a.txt", text="2").answer == "refused"  # to and fro is a circle too
    assert done("write", path="a.txt", text="3").answer == "done"
    assert first.before
    box.undo(first.before, log)
    assert done("read", path="a.txt").answer == "refused"
    assert done("list").answer == "done"
    assert done("read", path="a.txt").answer == "refused"
    assert done("read", path="a.txt").answer == "refused"
    assert guard.stop() == ""
    assert done("read", path="a.txt").answer == "refused"
    assert "3 of 3 failures in a row" in guard.stop()

    later = Governor(guard.limits)
    for event in events.read(log.path).events:
        later.see(event)
    assert (later.used, later.stop()) == (guard.used, guard.stop())
    assert later.repeated(Action("read", {"path": "a.txt"}, "nothing")) != ""


def rows(first: int, last: int) -> str:
    return "\n".join(f"This is line {number} of a long file." for number in range(first, last))


def looked(*texts: str, limits: Limits = Limits(repeats=2, failures=3), **more: Any) -> str:  # noqa: B008
    """Why a run stops in which each action differs from the others, and shows one of these texts."""
    steps: list[Any] = []
    for number, text in enumerate(texts):
        steps += [(actions.ACTION, {"tool": "read", "arguments": {"line": number}, "changes": "nothing"})]
        steps += [outcome(text=text, action=2 * number + 1, **more)]
    return seen(limits, *steps).stop()


def test_to_see_the_same_again_is_no_progress() -> None:
    parts = [f"(lines {first} to 40 of 40)\n{rows(first, 41)}" for first in range(1, 9)]
    assert looked(*parts[:4]) == "" and "3 of 3 failures in a row" in looked(*parts[:5])
    assert looked(*parts[:4], rows(41, 47), *parts[4:6]) == ""  # something new, although it is short
    assert looked(*parts[:4], f"{parts[4]}\n{rows(41, 47)}", *parts[5:7]) == ""  # or only a part of what is shown
    assert looked(*[rows(1, 41)] * 4, limits=Limits(failures=2)) == ""


def test_how_much_of_a_long_text_has_to_be_new() -> None:
    known = rows(100, 260)
    assert len(known) > 5000
    for new, stops in ((150, True), (250, False)):
        texts = [f"{known}\n{chr(97 + number) * new}" for number in range(5)]
        assert bool(looked(*texts)) == stops, new


def test_a_text_that_was_never_shown_is_new() -> None:
    for line, times in {"x": 1000, "ok": 100, " " * 100 + "x": 50, "": 1000}.items():
        text = "\n".join([line] * times)
        assert looked(*[text] * 2, limits=Limits(repeats=2, failures=1)) == ""
        assert looked(*[text] * 3, limits=Limits(repeats=2, failures=1)) != ""


def test_a_person_is_told_that_nothing_new_came() -> None:
    text, limits = rows(1, 41), Limits(repeats=2, failures=3)
    assert looked(*[text] * 5).endswith("3 of 3 failures in a row; 3 of them showed and changed nothing new")
    looks = [ACT, outcome(text=text)] * 3
    assert seen(Limits(steps=3, repeats=2), *looks).stop() == "the limit is reached: 3 of 3 steps"
    assert (
        seen(limits, *looks, outcome("failed"), outcome("refused"))
        .stop()
        .endswith("; 1 of them showed and changed nothing new")
    )
    assert (
        seen(limits, *looks, ACT, outcome(text="new"), *[outcome("failed")] * 3).stop().endswith("3 failures in a row")
    )
    assert seen(limits, *looks, (points.AGAIN, {"attempt": 2}), *[outcome("failed")] * 3).stop().endswith("in a row")


def test_the_same_short_answer_can_be_news() -> None:
    assert looked(*["ok"] * 20) == looked(*[""] * 20) == ""
    same = [ACT, outcome(text="ok")] * 5
    assert "3 of 3 failures" in seen(Limits(repeats=2, failures=3), *same).stop()  # but not to the same question


def test_a_new_attempt_has_seen_nothing() -> None:
    text, limits, anew = rows(1, 41), Limits(repeats=2, failures=2), (points.AGAIN, {"attempt": 2})
    looks, changes = [ACT, outcome(text=text)] * 2, [ACT, outcome(text=text, before="a-1", after="b-1")] * 2
    assert "2 of 2 failures in a row" in seen(limits, *looks, *looks).stop()
    assert seen(limits, *looks, anew, *looks).stop() == ""
    assert "2 of 2 failures in a row" in seen(limits, *looks, *changes, *changes).stop()
    assert seen(limits, *changes, anew, *looks, *changes).stop() == ""


def test_a_change_is_progress_unless_it_goes_to_and_fro() -> None:
    def changed(*copies: str) -> str:
        steps: list[Any] = []
        for before, after in itertools.pairwise(copies):
            steps += [ACT, outcome(text=rows(1, 41), before=f"{before}-1", after=f"{after}-1", action=len(steps) + 1)]
        return seen(Limits(repeats=2, failures=3), *steps).stop()

    assert changed(*"abcdefghijk") == "" and changed(*"abababa") == "" and "3 of 3" in changed(*"abababab")
    assert "3 of 3" in changed(*"aaaaaa")  # these change nothing


def test_what_nobody_can_follow_may_be_progress() -> None:
    assert looked(*[rows(1, 41)] * 9, before="a-1") == ""


def test_the_settings(tmp_path: Path) -> None:
    path = tmp_path / "cognition.toml"
    path.write_text("")
    assert governor.load(path) == Limits()
    path.write_text("[limits]\nsteps = 5\ncost = 2\n")
    assert governor.load(path) == Limits(steps=5, cost=2)
    for text, why in {
        "steps = 0": "steps",
        "steps = 1.5": "steps",
        "time = inf": "JSON",
        "tries = 2": "'tries' is not allowed",
        "cost = 2026-12-22": "not JSON",
    }.items():
        path.write_text(f"[limits]\n{text}")
        with pytest.raises(SettingsError, match=why):
            governor.load(path)
    path.write_text("limits = 3")
    with pytest.raises(SettingsError, match="must be a table"):
        governor.load(path)


def test_the_guide(tmp_path: Path) -> None:
    text = (Path(__file__).parent.parent / "docs" / "LIMITS.md").read_text(encoding="utf-8")
    (tmp_path / "cognition.toml").write_text(text.split("```toml\n")[1].split("```")[0], encoding="utf-8")
    assert governor.load(tmp_path / "cognition.toml") == Limits(cost=2.5)
    assert all(f"| {most:,.0f} |" in text for most in (Limits.steps, Limits.tokens, Limits.failures, Limits.repeats))
    assert "| 3600 |" in text
    assert Limits.time == 3600
    code = text.split("```python\n")[1].split("```")[0]
    done = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, capture_output=True, text=True, check=True)
    assert done.stdout == "\n\n"
