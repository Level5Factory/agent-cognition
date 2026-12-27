"""The rules that must never break, tried in every case instead of a few examples.

What is right is worked out here in another way than the engine does it, so that one mistake can't hide in both.
"""

import itertools
import json
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from agent_cognition import actions, checks, cli, events, loop
from agent_cognition.actions import Action, Approval, Tool, Toolbox
from agent_cognition.contract import Message
from agent_cognition.events import CUT, Writer
from agent_cognition.governor import Governor, Limits
from agent_cognition.points import CHECKS, DONE, Part, Points, Say
from agent_cognition.proof import Proof
from agent_cognition.workspace import Workspace

LEVELS: tuple[actions.Change, ...] = ("nothing", "undoable", "permanent")
ANSWERS: tuple[checks.Answer, ...] = ("pass", "fail", "not checked")
SAID = {"nobody": None, "no": False, "yes": True}  # who can be asked, and what they say


def test_only_what_is_allowed_or_approved_is_done(tmp_path: Path) -> None:
    done: list[str] = []
    asked: list[Action] = []
    takes = {"text": {"type": "string"}}
    cases = 0
    for changes, allowed, asks, person, objects, known, fits in itertools.product(
        LEVELS, LEVELS, LEVELS, SAID, (False, True), (False, True), (False, True)
    ):

        def approve(action: Action, says: bool | None = SAID[person]) -> Approval:
            asked.append(action)
            return Approval(says is True, "ada")

        def act(*_: Any) -> str:
            done.append("done")
            return "it is done"

        tool = Tool("act", "Acts.", act, changes, takes, ("text",))
        guards = [lambda action, why="a guard objects" if objects else "": why]
        box = Toolbox(Workspace(tmp_path), [tool], allowed, guards, asks, None if person == "nobody" else approve)
        done.clear()
        asked.clear()
        given = {"text": "x"} if fits else {"text": 1}
        # What the action says of itself must not count, so it says the least.
        outcome = box.act(Action("act" if known else "other", given, "nothing"))

        above = {level for level in LEVELS[LEVELS.index(allowed) + 1 :]}
        needs_a_person = changes in above
        may_be_asked = person != "nobody" and changes not in LEVELS[LEVELS.index(asks) + 1 :]
        in_order = known and fits and not objects
        should = in_order and (not needs_a_person or (may_be_asked and person == "yes"))
        case = (changes, allowed, asks, person, objects, known, fits)
        assert (done == ["done"]) == should, case
        assert outcome.answer == ("done" if should else "refused"), case
        assert len(asked) == (in_order and needs_a_person and may_be_asked), case
        cases += 1
    assert cases == 648


def test_after_a_stop_only_the_checks_and_the_end_get_through_and_no_refusal_is_lost(tmp_path: Path) -> None:
    class Speaker(Part):
        def __init__(self, say: Say) -> None:
            self.say = say

        def before_action(self, action: Action) -> Say:
            return self.say

    says = [Say(stop, refuse, note) for stop in ("", "stop") for refuse in ("", "refuse") for note in ("", "note")]
    for number, (one, two, tool) in enumerate(itertools.product(says, says, ("write", DONE, CHECKS))):
        guard = Points(tmp_path / f"{number}.jsonl", [Speaker(one), Speaker(two)]).guard
        why = guard(Action(tool, {}, "nothing"))
        refused = one.refuse or two.refuse
        stopped = one.stop or two.stop
        assert bool(why) == bool(refused or (stopped and tool == "write")), (one, two, tool)


def reports(most: int) -> Iterator[tuple[checks.Answer, ...]]:
    for number in range(most + 1):
        yield from itertools.product(ANSWERS, repeat=number)


def test_a_report_passes_only_if_all_did(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for found in reports(4):
        named = [checks.Check(str(number), run=("x",)) for number in range(len(found))]
        monkeypatch.setattr(
            checks,
            "_command",
            lambda check, folder, found=found: checks.Result(check.name, found[int(check.name)], "x"),
        )
        for size in range(len(found) + 1):
            for names in itertools.combinations([check.name for check in named], size):
                report = checks.run(named, tmp_path, names)
                ran = [found[int(name)] for name in names or [check.name for check in named]]
                assert (report.answer == "pass") == (bool(ran) and set(ran) == {"pass"}), (found, names)
                assert (report.answer == "fail") == ("fail" in ran), (found, names)
                assert (cli.CODES[report.answer] == 0) == (report.answer == "pass")
                assert set(report.left_out) == ({check.name for check in named} - set(names) if names else set())


@pytest.mark.parametrize("allowed", LEVELS)
@pytest.mark.parametrize("person", SAID)
def test_no_run_reaches_its_goal_against_a_failed_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, allowed: actions.Change, person: str
) -> None:
    """Whatever a check says one time after the other, and whoever may run it.  Its last answer stays the same then."""
    end = {"tool": "done", "reached": True, "text": "It is done."}

    def says_done(messages: Sequence[Message]) -> str:
        return f"```json\n{json.dumps(end)}\n```"

    def approve(action: Action) -> Approval:
        return Approval(SAID[person] is True, "ada")

    for number, found in enumerate(itertools.product(ANSWERS, repeat=3)):
        left = itertools.chain(found, itertools.repeat(found[-1]))
        monkeypatch.setattr(checks, "_command", lambda check, folder, left=left: checks.Result("t", next(left), "x"))
        folder = tmp_path / str(number)
        folder.mkdir()
        tools = [*actions.LOOKING, *actions.CHANGING]
        box = Toolbox(
            Workspace(folder), tools, allowed, asks="permanent", approve=approve if SAID[person] is not None else None
        )
        proof = Proof([checks.Check("t", run=("x",))], folder, box)
        at = Points(folder / "log.jsonl", [loop.Story(), Governor(Limits(failures=5, repeats=9)), proof])
        box.guards = (at.guard,)
        result = loop.run("Do it.", says_done, box, at)
        case = (found, allowed, person)
        ran = [event.data["answer"] for event in events.read(at.log.path).events if event.kind == checks.KIND]
        should: tuple[str, str | None, list[str]]
        if allowed == "nothing" and person == "nobody":  # nothing can have changed
            should = "reached", None, []
        elif allowed != "permanent" and person != "yes":
            should = "reached", "not checked", ["not checked"]
        elif found[0] != "fail":
            should = "reached", found[0], [found[0]]
        elif "pass" in found:  # what could not be checked in between takes no failure back
            should = "reached", "pass", list(found[: found.index("pass") + 1])
        else:
            should = "stopped", None, [*found, found[-1], found[-1]]
        assert (result.ending, result.proof, ran) == should, case


def test_each_check_that_failed_must_pass_itself(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Two checks, two rounds in which each says anything, and a third in which both pass."""
    end = f"```json\n{json.dumps({'tool': 'done', 'reached': True, 'text': 'It is done.'})}\n```"
    for number, said in enumerate(itertools.product(ANSWERS, repeat=4)):
        rounds = said[:2], said[2:], ("pass", "pass")
        left = iter(itertools.chain(*rounds))
        monkeypatch.setattr(
            checks, "_command", lambda check, folder, left=left: checks.Result(check.name, next(left), "x")
        )
        folder = tmp_path / str(number)
        folder.mkdir()
        box = Toolbox(Workspace(folder), [*actions.LOOKING, *actions.CHANGING], "permanent")
        proof = Proof([checks.Check(name, run=("x",)) for name in ("one", "two")], folder, box)
        result = loop.run("Do it.", lambda _: end, box, Points(folder / "log.jsonl", [loop.Story(), proof]))
        # The first round after which the last word on each check, but for "not checked", is no failure.
        for now in range(3):
            words = [[one[check] for one in rounds[: now + 1] if one[check] != "not checked"] for check in (0, 1)]
            if all(word[-1:] != ["fail"] for word in words):
                break
        should = "pass" if set(rounds[now]) == {"pass"} else "not checked"
        assert (result.ending, result.proof) == ("reached", should), said
        ran = [event for event in events.read(folder / "log.jsonl").events if event.kind == checks.KIND]
        assert len(ran) == now + 1, said


def lines(path: Path) -> list[Mapping[str, Any]]:
    return [event.data for event in events.read(path).events]


def test_a_log_survives_a_crash_at_every_byte(tmp_path: Path) -> None:
    """From the first event on.  And at a second one, which can hit the mark that the next writer sets behind it."""
    path = tmp_path / "log.jsonl"
    writer = Writer(path, "a")
    writer.add("k", {"n": 1})
    whole = path.read_bytes()
    writer.add("k", {"n": 2, "text": "ä\n"})
    both = path.read_bytes()
    places = {0, len(whole), len(both)}  # where a line ends, so that nothing is cut short
    for first in range(len(both) + 1):
        path.write_bytes(both[:first])
        kept = [{"n": 1}, {"n": 2, "text": "ä\n"}][: (first >= len(whole)) + (first == len(both))]
        cut = [] if first in places else [len(kept) + 1]
        assert (lines(path), events.read(path).cut) == (kept, cut), first
        Writer(path, "b").add("k", {"n": 3})
        assert (lines(path), events.read(path).cut) == ([*kept, {"n": 3}], cut), first
        after = path.read_bytes()
        assert after.startswith(both[:first]), "a log is only added to"
        ends = any(first + step in places for step in (-1, 0, 1))  # else it is the same again and again
        for second in range(first, len(after)) if ends else ():
            path.write_bytes(after[:second])
            assert lines(path) == kept, (first, second)
            Writer(path, "a").add("k", {"n": 4})
            assert lines(path) == [*kept, {"n": 4}], (first, second)
            found = events.read(path)
            assert bool(found.cut) == (first not in places or second != first), (first, second)
            assert [event.seq for event in found.events if event.run == "a"] == list(range(1, len(kept) + 2))
            assert all(path.read_bytes().split(b"\n")[number - 1].endswith(CUT) for number in found.cut)


def test_every_order_of_writers_gives_whole_runs(tmp_path: Path) -> None:
    for number, order in enumerate(itertools.product("abc", repeat=6)):
        path = tmp_path / f"{number}.jsonl"
        writers = {run: Writer(path, run) for run in "abc"}
        for run in order:
            writers[run].add("k", {})
        found = events.read(path)
        assert [event.run for event in found.events] == list(order) and not found.cut
        for run in "abc":
            assert [event.seq for event in found.events if event.run == run] == list(range(1, order.count(run) + 1))
