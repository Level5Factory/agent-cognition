import json
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from agent_cognition import cli, events, loop, models, schema
from agent_cognition.actions import Approval, Toolbox
from agent_cognition.loop import Result
from agent_cognition.models import Scripted
from agent_cognition.points import Part, Say
from agent_cognition.workspace import Workspace

CHECKS = f"""
[models.small]
url = "http://localhost:1/v1/chat/completions"
model = "m"

[roles.writer]
allowed = "undoable"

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
    assert (found.ending, reports) == ("broken off", ["fail"])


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
    shutil.rmtree(folder / ".agent-cognition", ignore_errors=True)
    found, _, _ = ran(folder, [DONE])
    assert found.changed_tests == ()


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
        ("latest.txt", False),
        ("docs/SPEC.md", False),
        ("contest/entry.py", False),
        ("attestation.py", False),
    ],
)
def test_the_names_of_tests(name: str, test: bool) -> None:
    assert bool(loop.TEST.search(name)) == test


def test_nobody_can_tell_without_the_copies(folder: Path) -> None:
    class Losing(Part):
        def before_done(self) -> Say:
            shutil.rmtree(folder / ".agent-cognition/undo.git", ignore_errors=True)
            return Say()

    found, _, _ = ran(folder, [LONGER, DONE], parts=[Losing()])
    assert (found.ending, found.changed_tests) == ("reached", None)


def test_changed_tests_after_a_change_of_which_nobody_knows_the_end(folder: Path) -> None:
    box = Toolbox(Workspace(folder), [])
    first = box.copies.take()
    (folder / "tests/test_a.py").write_text("two")
    then = box.copies.take()
    begun, looked = ("action", {"changes": "undoable"}), ("action", {"changes": "nothing"})
    ended, unknown = ("outcome", {"before": first, "after": then}), ("outcome", {"before": first})
    changed = ("tests/test_a.py",)
    cases: Any = (
        ([begun, ended], changed),
        ([begun, ended, looked, ("outcome", {})], changed),
        ([begun, ("outcome", {}), looked], ()),  # it was refused
        ([begun, ended, ("undo", {"to": first, "changed": []})], ()),
        ([begun, unknown], None),
        ([begun, unknown, looked, ("outcome", {})], None),
        ([begun, unknown, begun, ended], changed),
        ([begun], None),  # it was cut off
        ([begun, looked, ("outcome", {})], None),
        ([begun, begun, ended], None),  # and nobody knows how the tests were before that
    )
    for happened, told in cases:
        story = loop.Story()
        for number, (kind, data) in enumerate(happened, 1):
            more = {"tool": "go", "arguments": {}} if kind == "action" else {"answer": "done", "text": ""}
            story.see(events.Event(1, "run", number, "", kind, more | data))
        assert story.changed_tests(box) == told, happened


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
