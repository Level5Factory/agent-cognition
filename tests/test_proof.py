import json
import shutil
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from agent_cognition import checks, cli, events, loop, models, schema
from agent_cognition.actions import Action, Approval, Outcome
from agent_cognition.loop import Result
from agent_cognition.models import Scripted
from agent_cognition.points import Part, Points, Say
from agent_cognition.proof import TEST, ChangedTests, Proof
from agent_cognition.snapshots import Snapshots

CHECKS = f"""
[models.small]
url = "http://localhost:1/v1/chat/completions"
model = "m"

[roles.writer]
allowed = "permanent"

[roles.half]
allowed = "permanent"
paths = ["a.txt"]

[roles.careful]
allowed = "undoable"
asks = "permanent"

[roles.reader]
asks = "undoable"

[checks.lines]
run = [{json.dumps(sys.executable)}, "-c", "import sys; print('a.txt is too short'); sys.exit(CODE)"]
not_checked = [5]
"""
SHORT = "len(open('a.txt').readlines()) < 2"


def said(**action: Any) -> str:
    return f"```json\n{json.dumps(action)}\n```"


DONE = said(tool="done", reached=True, text="It is.")
LONGER = said(tool="write", path="a.txt", text="one\ntwo\n")


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    (tmp_path / "tests").mkdir()
    for name in ("a.txt", "tests/test_a.py", "b_test.go", "latest.txt"):
        (tmp_path / name).write_text("one\n")
    return tmp_path


def ran(
    folder: Path, answers: Sequence[str], code: str = SHORT, role: str = "writer", **more: Any
) -> tuple[Result, Scripted, list[Any]]:
    settings = folder / "cognition.toml"
    settings.write_text(CHECKS.replace("CODE", code))
    script, log = Scripted(*answers), folder / "log"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(models, "connect", lambda *_: script)
        found = loop.start("a.txt has two lines.", settings, "small", role, log=log, **more)
    assert schema.problems(found.record(), schema.published("run-end")) == []
    reports = [event.data for event in events.read(log).events if event.kind == "check"]
    assert all(schema.problems(one, schema.published("check-report")) == [] for one in reports)
    return found, script, [one["answer"] for one in reports]


def test_work_that_fails_a_check_is_not_done(folder: Path) -> None:
    found, script, reports = ran(folder, [DONE, LONGER, DONE])
    assert (found.ending, found.proof, reports) == ("reached", "pass", ["fail", "pass"])
    shown = script.asked[1][-1]["content"]
    assert "refused: it is not done yet: fail" in shown and "    a.txt is too short" in shown
    assert "fail: lines failed." in shown


@pytest.mark.parametrize("role", ["writer", "half"])
def test_an_agent_can_not_get_rid_of_a_failure_by_breaking_the_check(folder: Path, role: str) -> None:
    code = f"5 if not open('a.txt').read() else {SHORT}"
    broken = said(tool="write", path="a.txt", text="")
    found, script, reports = ran(folder, [DONE, broken, DONE, DONE, LONGER, DONE], code, role)
    assert (found.ending, found.proof, reports) == ("reached", "pass", ["fail", "not checked", "not checked", "pass"])
    shown = script.asked[3][-1]["content"]
    assert "refused: it is not done yet: not checked" in shown and ("too short" in shown) == (role == "writer")
    assert "Before that, lines failed. That has to pass now, or say that the goal is not reached." in shown


def test_a_failure_still_counts_when_the_run_goes_on_with_less_rights(folder: Path) -> None:
    found, _, _ = ran(folder, [DONE], run_id="one")
    assert found.ending == "broken off"
    found, _, reports = ran(folder, [DONE, said(tool="done", reached=False, text="No.")], role="", run_id="one")
    assert (found.ending, reports) == ("not reached", ["fail", "not checked"])


def test_an_agent_may_give_up_whatever_the_checks_say(folder: Path) -> None:
    found, _, reports = ran(folder, [DONE, said(tool="done", reached=False, text="I can't.")])
    assert (found.ending, found.proof, reports) == ("not reached", None, ["fail"])


def test_what_can_not_be_checked_is_told(folder: Path) -> None:
    found, _, reports = ran(folder, [DONE], code="5")
    assert (found.ending, found.proof, reports) == ("reached", "not checked", ["not checked"])


def test_the_checks_can_be_left_out(folder: Path) -> None:
    found, _, reports = ran(folder, [DONE], prove=False)
    assert (found.ending, found.proof, reports) == ("reached", None, [])


def test_an_agent_that_can_only_look_has_no_work_to_prove(folder: Path) -> None:
    for role in ("", "reader"):  # nobody is there whom the reader could ask
        found, _, reports = ran(folder, [DONE], role=role)
        assert (found.ending, found.proof, reports) == ("reached", None, [])
    found, _, reports = ran(folder, [DONE], role="reader", approve=lambda action: Approval(True, "ana"))
    assert (found.ending, found.proof, reports) == ("reached", "not checked", ["not checked"])


def test_a_check_may_run_only_if_the_agent_may_do_that(folder: Path) -> None:
    def reasons(answers: Sequence[str], reason: str = "", yes: bool = True) -> list[str]:
        def approve(action: Action) -> Approval:
            asked.append((action.tool, action.changes, *action.arguments))
            return Approval(yes, "ana", reason)

        found, _, _ = ran(folder, answers, role="careful", approve=approve if asked is not None else None)
        kinds = {"check": "check-report", "approval": "approval"}
        held = [event for event in events.read(folder / "log").events if event.kind in kinds]
        assert all(schema.problems(event.data, schema.published(kinds[event.kind])) == [] for event in held)
        (folder / "log").unlink()
        told = [event.data["checks"][0]["reason"] if event.kind == "check" else event.data["reason"] for event in held]
        return [found.ending, str(found.proof), *told]

    asked: Any = None
    why = "it runs what the agent wrote, and "
    end = "the checks can change something for good, and that is not allowed here"
    assert reasons([DONE]) == ["reached", "not checked", why + end]
    asked = []
    end = "the person who was asked said no: not now"
    assert reasons([DONE], "not now", yes=False) == ["reached", "not checked", "not now", why + end]
    assert asked == [("the checks", "permanent", "lines")]
    assert reasons([LONGER, DONE]) == ["reached", "pass", "", "exit code 0"]


def test_a_rule_of_the_project_holds_for_the_checks_but_no_limit(folder: Path) -> None:
    class Careful(Part):
        def before_action(self, action: Action) -> Say:
            return Say(stop="that is enough", refuse="nothing for good" if action.changes == refused else "")

    refused = "permanent"
    found, _, reports = ran(folder, [DONE], parts=[Careful()])
    assert (found.ending, found.proof, reports) == ("reached", "not checked", ["not checked"])
    refused = ""
    found, _, reports = ran(folder, [DONE], code="0", run_id="two", parts=[Careful()])
    assert (found.ending, found.proof, reports[-1]) == ("reached", "pass", "pass")


def test_a_check_that_runs_nothing_needs_no_right(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (folder / "rules.json").write_text('{"type": "array"}')
    (folder / "a.json").write_text("{}")
    more = '[checks.rules]\nschema = "rules.json"\njson = ["a.json"]\n'
    monkeypatch.setitem(globals(), "CHECKS", CHECKS + more)
    mend = said(tool="write", path="a.json", text="[]")
    found, script, reports = ran(folder, [DONE, mend, DONE], role="careful")
    assert (found.proof, reports) == ("not checked", ["fail", "not checked"])
    shown = script.asked[1][-1]["content"]
    assert "fail: rules failed." in shown and "not checked  lines  it runs what the agent wrote" in shown
    monkeypatch.setitem(globals(), "CHECKS", CHECKS[: CHECKS.index("[checks")] + more)
    found, _, reports = ran(folder, [DONE], role="careful", run_id="two")
    assert (found.proof, reports[-1]) == ("pass", "pass")


def test_an_agent_that_may_not_see_all_is_not_shown_what_a_check_prints(folder: Path) -> None:
    _, script, reports = ran(folder, [DONE], role="half")
    shown = script.asked[1][-1]["content"]
    assert (reports, "fail: lines failed. What the checks printed is left out" in shown) == (["fail"], True)
    assert "too short" not in shown


def test_what_an_agent_changed_is_proven_whoever_goes_on(folder: Path) -> None:
    found, _, _ = ran(folder, [LONGER], role="reader", run_id="one", approve=lambda action: Approval(True, "ana"))
    assert found.ending == "broken off"
    found, _, reports = ran(folder, [DONE], role="reader", run_id="one")  # and now nobody is there
    assert (found.ending, found.proof, reports) == ("reached", "not checked", ["not checked"])


def test_a_person_may_take_time_to_answer(folder: Path) -> None:
    def approve(action: Action) -> Approval:
        time.sleep(2)
        return Approval(True, "ana")

    ran(folder, [LONGER, DONE], role="careful", approve=approve)
    held = {event.kind: event.data for event in events.read(folder / "log").events}
    assert held["outcome"]["seconds"] < held["check"]["checks"][0]["seconds"] + 1


def test_an_earlier_check_says_nothing_of_the_end(folder: Path) -> None:
    found, _, _ = ran(folder, [DONE], run_id="one")
    assert (found.ending, found.proof) == ("broken off", None)
    found, _, reports = ran(folder, [DONE], run_id="one", prove=False)
    assert (found.ending, found.proof, reports) == ("reached", None, ["fail"])


def test_changed_tests_are_told(folder: Path) -> None:
    def write(path: str, text: str = "") -> str:
        return said(tool="write", path=path, text=text)

    gone = said(tool="delete", path="b_test.go")
    found, _, _ = ran(folder, [LONGER, write("tests/test_a.py"), write("tests/test_new.py"), gone, DONE])
    assert found.changed_tests == ("b_test.go", "tests/test_a.py")
    found, _, _ = ran(
        folder, [LONGER, write("tests/test_a.py", "x"), write("latest.txt"), write("tests/test_a.py"), DONE]
    )
    assert found.changed_tests == ()  # it is as it was
    found, _, _ = ran(folder, [DONE])
    assert found.changed_tests == ()


def test_tests_that_the_checks_change_are_told(folder: Path) -> None:
    rewrites = "open('tests/test_a.py', 'w').close()"
    found, _, reports = ran(folder, [DONE], code=rewrites)
    assert (found.proof, reports, found.changed_tests) == ("pass", ["pass"], ("tests/test_a.py",))
    (folder / "tests/test_a.py").write_text("one\n")
    code = f"__import__('os').remove('b_test.go') or 1 if __import__('os').path.exists('b_test.go') else {rewrites}"
    found, _, reports = ran(folder, [DONE, LONGER, DONE], code=code, run_id="two")
    assert (found.proof, reports[-2:]) == ("pass", ["fail", "pass"])
    assert found.changed_tests == ("b_test.go", "tests/test_a.py")


def test_tests_that_a_check_changed_before_the_run_was_cut_off(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def cut(*_: Any, **__: Any) -> None:
        (folder / "b_test.go").unlink()
        raise KeyboardInterrupt

    with monkeypatch.context() as patch, pytest.raises(KeyboardInterrupt):
        patch.setattr(checks, "run", cut)
        ran(folder, [DONE], run_id="one")
    begun = [event.data for event in events.read(folder / "log").events if event.kind == checks.BEGIN]
    assert [schema.problems(data, schema.published("checking")) for data in begun] == [[]]
    found, _, _ = ran(folder, [DONE], run_id="one", prove=False)
    assert (found.ending, found.changed_tests) == ("reached", None)  # it may have changed more than is known


def test_an_action_that_never_began_changed_no_test(folder: Path) -> None:
    long = said(tool="write", path="x" * 300, text="")
    found, script, _ = ran(folder, [long, LONGER, DONE])
    assert "failed: a name in the path is too long" in script.asked[1][-1]["content"]
    assert found.changed_tests == ()
    outcomes = [event.data for event in events.read(folder / "log").events if event.kind == "outcome"]
    assert all(schema.problems(data, schema.published("outcome")) == [] for data in outcomes)
    assert [data.get("begun", True) for data in outcomes] == [False, True, True]


def test_the_end_of_a_run_in_an_older_log(folder: Path) -> None:
    story = loop.Story()
    older = {"v": 1, "ending": "reached", "text": "It is.", "used": {}}
    assert schema.problems(older, schema.published("run-end")) == []
    events.Writer(folder / "log", watch=[story.see]).add(loop.END, older)
    assert story.result == Result("reached", "It is.", changed_tests=None)


@pytest.mark.parametrize(
    ("name", "test"),
    [
        ("tests/helper.py", True),
        ("src/__tests__/a.js", True),
        ("test_a.py", True),
        ("a_test.go", True),
        ("a.test.ts", True),
        ("models/user_spec.rb", True),
        ("a.spec.ts", True),
        ("src/FooTest.java", True),
        ("FooTests.cs", True),
        ("conftest.py", True),
        ("a/__snapshots__/a.snap", True),
        ("spec/spec_helper.rb", True),
        ("app.e2e-spec.ts", True),
        ("pkg/testdata/a.json", True),
        ("latest.txt", False),
        ("docs/SPEC.md", False),
        ("inspec/a.rb", False),
        ("contest/entry.py", False),
        ("attestation.py", False),
    ],
)
def test_the_names_of_tests(name: str, test: bool) -> None:
    assert bool(TEST.search(name)) == test


def test_nobody_can_tell_without_the_copies(folder: Path) -> None:
    class Losing(Part):
        def before_done(self) -> Say:
            shutil.rmtree(folder / ".agent-cognition/undo.git", ignore_errors=True)
            return Say()

    found, _, _ = ran(folder, [LONGER, DONE], parts=[Losing()])
    assert (found.ending, found.changed_tests) == ("reached", None)


def test_a_run_ends_also_if_the_copies_can_not_be_opened(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_: Any, **__: Any) -> str:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Snapshots, "take", broken)
    monkeypatch.setattr(Snapshots, "changed", broken)
    found, _, reports = ran(folder, [DONE], code="0")
    assert (found.ending, found.proof, reports, found.changed_tests) == ("reached", "pass", ["pass"], None)


def test_changed_tests_after_a_change_of_which_nobody_knows_the_end(folder: Path) -> None:
    first = Snapshots(folder).take()
    (folder / "tests/test_a.py").write_text("two")
    then = Snapshots(folder).take()
    begun, looked = ("action", {"changes": "undoable"}), ("action", {"changes": "nothing"})
    ended, unknown = ("outcome", {"before": first, "after": then}), ("outcome", {"before": first})
    changed = ("tests/test_a.py",)
    cases: Any = (
        ([begun, ended], changed),
        ([begun, ended, looked, ("outcome", {})], changed),
        ([begun, ("outcome", {"answer": "refused"}), looked], ()),
        ([begun, ("outcome", {}), looked], None),  # the tool is not one of the engine's, and nobody took copies
        ([begun, ended, ("undo", {"to": first, "changed": []})], ()),
        ([begun, unknown], None),
        ([begun, unknown, looked, ("outcome", {})], None),
        ([begun, unknown, begun, ended], changed),
        ([begun, ("outcome", {"answer": "failed", "begun": False})], ()),
        ([("checking", {"before": first}), ("check", {"before": first, "after": then})], changed),
        ([("checking", {"before": first})], None),
        ([begun, ("checking", {"before": then}), ("check", {"before": then, "after": then})], None),
        ([("checking", {"before": first}), begun, ended], changed),
        ([begun], None),  # it was cut off
        ([begun, looked, ("outcome", {})], None),
        ([begun, begun, ended], None),  # and nobody knows how the tests were before that
    )
    for happened, told in cases:
        tests = ChangedTests(folder)
        for number, (kind, data) in enumerate(happened, 1):
            tests.see(events.Event(1, "run", number, "", kind, {"answer": "done"} | data))
        assert tests.changed() == told, happened


def test_in_a_loop_of_your_own(folder: Path) -> None:
    def proof(code: str) -> Proof:
        return Proof([checks.Check("lines", (sys.executable, "-c", f"import sys; sys.exit({code})"))], folder)

    at = Points(folder / "log", [good := proof("0"), ChangedTests(folder)])
    assert (good.answer, at.before_done(), good.answer) == (None, Say(), "pass")
    before = Snapshots(folder).take()
    at.before_action(Action("shell", {}, "permanent"))
    (folder / "tests/test_a.py").unlink()
    at.after_action(Outcome("done", "", before=before, after=Snapshots(folder).take()))
    assert good.answer is None  # to what was done since then
    assert at.before_done() == Say(note="These tests were changed or removed: tests/test_a.py.")
    at = Points(folder / "log", [proof("0"), tests := ChangedTests(folder)])
    at.before_action(Action("shell", {}, "permanent"))
    at.after_action(Outcome("done", ""))  # nobody took copies
    assert at.before_done() == Say(note="Nobody can tell whether tests were changed.")
    assert tests.changed() is None
    assert "fail: lines failed." in Points(folder / "log", [proof("1")]).before_done().refuse
    missing = Proof([checks.Check("lines", ("no-such-command",))], folder)
    assert Points(folder / "log", [missing]).before_done() == Say(
        note="not checked: lines: the command 'no-such-command' was not found."
    )
    assert missing.answer == "not checked"
    assert Points(folder / "log", [Proof([], folder)]).before_done() == Say()


def test_the_command_line(folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.chdir(folder)
    line = ["run", "a.txt has two lines.", "--model", "small", "--role", "writer"]
    answers = [LONGER, said(tool="delete", path="b_test.go"), DONE]
    for code, more, exit_code, out in (
        (SHORT, [], cli.PASS, "reached (the checks passed): It is.\n"),
        ("5", [], cli.NOT_CHECKED, "reached (it could not be checked): It is.\n"),
        ("1", ["--unproven"], cli.PASS, "reached: It is.\n"),
    ):
        (folder / "cognition.toml").write_text(CHECKS.replace("CODE", code))
        (folder / "a.txt").write_text("one\n")
        (folder / "b_test.go").write_text("one\n")
        monkeypatch.setattr(models, "connect", lambda *_: Scripted(*answers))
        assert cli.main([*line, *more]) == exit_code
        shown = capsys.readouterr()
        assert shown.out == out
        assert shown.err.endswith("look at the tests that it changed: b_test.go\n")
