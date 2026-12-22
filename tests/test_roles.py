import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from agent_cognition import actions, events, roles, schema
from agent_cognition.actions import Action, Approval, Outcome, Tool, Toolbox
from agent_cognition.roles import Role
from agent_cognition.settings import SettingsError
from agent_cognition.snapshots import SnapshotError
from agent_cognition.workspace import Refused, Workspace

ALL = [*actions.LOOKING, *actions.CHANGING]


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    for name in ("src/a.py", "tests/test_a.py", "docs/a.md"):
        (tmp_path / name).parent.mkdir()
        (tmp_path / name).write_text("1\n")
    (tmp_path / "cognition.toml").write_text("")
    return tmp_path


def used(box: Toolbox, tool: str, log: events.Writer | None = None, **arguments: Any) -> Outcome:
    return box.act(box.action({"tool": tool, **arguments}), log)


def command(folder: Path, changes: str, code: str) -> Tool:
    run = json.dumps([sys.executable, "-c", code])
    path = folder / "tools.toml"
    path.write_text(f"[tools.go]\ndescription = 'Goes.'\nchanges = '{changes}'\nrun = {run}\n")
    (tool,) = actions.load(path)
    path.unlink()
    return tool


def test_a_role_sees_and_changes_only_its_files(folder: Path) -> None:
    role = Role("builder", allowed="undoable", paths=("src/**", "tests/**"), change=("src/**", "docs/**"))
    box = role.toolbox(Workspace(folder), ALL)
    assert used(box, "list").text == "src/a.py\ntests/test_a.py"
    assert used(box, "read", path="tests/test_a.py").answer == "done"
    for path, why in (
        ("tests/test_a.py", "may not be changed by this agent"),
        ("docs/a.md", "may not be shown to this agent"),
        ("cognition.toml", "belongs to the rules"),
    ):
        for outcome in (
            used(box, "write", path=path, text="2"),
            used(box, "replace", path=path, old="1", new="2"),
            used(box, "delete", path=path),
        ):
            assert (outcome.answer, why in outcome.text) == ("refused", True), outcome.text
        with pytest.raises(Refused):
            box.workspace.put(path, b"2")
    assert used(box, "write", path="src/b.py", text="2").answer == "done"
    assert used(box, "replace", path="src/a.py", old="1", new="2").answer == "done"
    assert used(box, "delete", path="src/a.py").answer == "done"
    assert (folder / "tests/test_a.py").read_text() == (folder / "docs/a.md").read_text() == "1\n"


def test_a_role_never_sees_more_than_its_vendor_may() -> None:
    files = Workspace(Path("."), ["src/**", "docs/**"]).only(["src/**", "tests/**"]).only(change=["src/a/**"])
    assert files.place("src/a/x")[1] == "src/a/x"
    for name in ("docs/x", "tests/x"):
        with pytest.raises(Refused, match="shown"):
            files.place(name)
    files.place("src/a/x", change=True)
    with pytest.raises(Refused, match="changed"):
        files.place("src/x", change=True)
    less = Workspace(Path(".")).only(["src/**", "docs/**"]).only(change=["src/**", "tests/**"])
    assert less.fixed("src/x") == "" and less.fixed("docs/x") == "docs/x may not be changed by this agent"
    assert less.fixed("tests/x") == "a file that it is not shown may not be changed by this agent"
    assert Workspace(Path("."), ["src/**"]).fixed("docs/x") == ""  # what a vendor may not see can still be changed


def test_what_a_command_may_not_change_is_taken_back(folder: Path) -> None:
    code = "open('src/a.py', 'w').write('2'); open({!r}, 'a').write('2'); print('went')"
    role = Role("builder", allowed="permanent", change=("src/**", "*.toml"))
    log = events.Writer(folder / ".agent-cognition/log.jsonl")
    for path, why in (("tests/new", "may not be changed"), ("cognition.toml", "belongs to the rules")):
        box = role.toolbox(Workspace(folder), [command(folder, "undoable", code.format(path))])
        outcome = used(box, "go", log)
        assert (outcome.answer, outcome.changed, outcome.after) == ("failed", (), outcome.before)
        assert "went" in outcome.text and f"were taken back: {path} {why}" in outcome.text
        assert outcome.detail and outcome.detail.endswith(f"was taken back: {', '.join(sorted((path, 'src/a.py')))}")
        assert schema.problems(outcome.record(), schema.published("outcome")) == []
        assert (folder / "src/a.py").read_text() == "1\n"
    assert not (folder / "tests/new").exists()
    assert (folder / "cognition.toml").read_text() == ""
    box = role.toolbox(Workspace(folder), [command(folder, "undoable", code.format("src/new"))])
    assert (used(box, "go").answer, (folder / "src/a.py").read_text()) == ("done", "2")
    box = role.toolbox(Workspace(folder), [command(folder, "permanent", code.format("docs/a.md"))])
    outcome = used(box, "go")  # it did more than change files, so they must show what is true
    assert (outcome.answer, outcome.changed) == ("done", ["docs/a.md"])


def test_a_command_may_not_change_what_may_hold_a_secret(folder: Path) -> None:
    (folder / ".env").write_text("KEY=1")
    for role in (Role("x", allowed="undoable"), Role("x", allowed="undoable", paths=("**",), change=("**",))):
        for code in ("open('.env', 'w').write('KEY=2')", "import os; os.remove('.env')", "open('new.pem', 'w')"):
            outcome = used(role.toolbox(Workspace(folder), [command(folder, "undoable", code)]), "go")
            assert (outcome.answer, "a file that it is not shown may not be" in outcome.text) == ("failed", True)
            assert ".env" not in outcome.text and ".pem" not in outcome.text
            assert (folder / ".env").read_text() == "KEY=1" and not (folder / "new.pem").exists()


def test_what_somebody_else_changed_meanwhile_is_not_lost(folder: Path) -> None:
    def goes(files: Workspace, given: object) -> str:
        (folder / "docs/a.md").write_text("Written by a person.")
        (folder / "tests/test_a.py").write_text("")
        return "Done."

    box = Role("x", allowed="undoable", change=("src/**",)).toolbox(
        Workspace(folder), [Tool("go", "", goes, "undoable")]
    )
    outcome = used(box, "go")
    assert (outcome.answer, (folder / "docs/a.md").read_text()) == ("failed", "1\n")
    assert outcome.detail and "docs/a.md, tests/test_a.py" in outcome.detail
    box.undo(outcome.detail.split()[2])
    assert (folder / "docs/a.md").read_text() == "Written by a person."

    def meanwhile(files: Workspace, given: Any) -> str:
        goes(files, given)
        return actions.CHANGING[0].act(files, given)

    (folder / "docs/a.md").write_text("1\n")
    box.tools["write"] = replace(actions.CHANGING[0], act=meanwhile)
    outcome = used(box, "write", path="src/a.py", text="2")  # it can't have been the engine's own tool
    assert (outcome.answer, outcome.changed) == ("done", ["docs/a.md", "src/a.py"])
    assert (folder / "docs/a.md").read_text() == "Written by a person."


def test_a_command_that_nobody_can_follow_is_taken_back(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fails(*_: Any) -> None:
        raise SnapshotError("a file can't be read")

    for changes, answer, text in (("undoable", "failed", "1\n"), ("permanent", "done", "2")):
        go = command(folder, changes, "open('tests/test_a.py', 'w').write('2')")
        box = Role("x", allowed="permanent", change=("src/**",)).toolbox(Workspace(folder), [go])
        monkeypatch.setattr(box.copies, "take_again", fails)
        outcome = used(box, "go")
        assert (outcome.answer, (folder / "tests/test_a.py").read_text()) == (answer, text)
        assert "which files it changed is not known: a file can't be read" in outcome.text
        assert ("were taken back" in outcome.text) is (changes == "undoable")
    monkeypatch.setattr(box.copies, "restore", fails)
    box.tools["go"] = command(folder, "undoable", "open('tests/test_a.py', 'w').write('3')")
    outcome = used(box, "go")
    assert (outcome.answer, "could not be taken back: a file can't be read" in outcome.text) == ("failed", True)


def test_what_can_not_be_taken_back_is_said(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fails(before: str) -> None:
        raise SnapshotError("the disk is full")

    role = Role("builder", allowed="permanent", change=("src/**",))
    box = role.toolbox(Workspace(folder), [command(folder, "undoable", "open('new', 'w'); print('went')")])
    monkeypatch.setattr(box.copies, "restore", fails)
    outcome = used(box, "go")
    assert (outcome.answer, outcome.changed) == ("failed", ["new"]) and outcome.after != outcome.before
    assert "new may not be changed by this agent, but its changes could not be taken back: the disk is" in outcome.text


def test_a_role_has_only_its_tools(folder: Path) -> None:
    offered = Role("reader", tools=("read", "write")).toolbox(Workspace(folder), ALL)
    assert [tool["properties"]["tool"]["const"] for tool in offered.contract().schema["oneOf"]] == ["read"]
    assert used(offered, "write", path="src/a.py", text="").answer == "refused"
    assert offered.act(Action("list", {}, "nothing")).text == "there is no tool 'list'"
    assert list(Role("none", tools=()).toolbox(Workspace(folder), ALL).tools) == []
    with pytest.raises(SettingsError, match="two tools have the name 'read'"):
        Role("x").toolbox(Workspace(folder), [*ALL, actions.LOOKING[1]])
    with pytest.raises(SettingsError, match="the role 'x': there is no tool 'fly'"):
        Role("x", tools=("read", "fly")).toolbox(Workspace(folder), ALL)


def test_a_person_is_asked(folder: Path) -> None:
    asked: list[Action] = []
    answers = [Approval(True, "Ana"), Approval(False, "Ben", "not today"), Approval(False, "Cem")]

    def approve(action: Action) -> Approval:
        asked.append(action)
        return answers[len(asked) - 1]

    log = events.Writer(folder / ".agent-cognition/log.jsonl")
    role = Role("builder", allowed="nothing", asks="undoable")
    box = role.toolbox(Workspace(folder), [*ALL, command(folder, "permanent", "pass")], approve)
    offered = [tool["properties"]["tool"]["const"] for tool in box.contract().schema["oneOf"]]
    assert offered == [tool.name for tool in ALL]
    assert used(box, "read", path="src/a.py").answer == "done"
    assert "not allowed here" in used(box, "go").text
    assert "the arguments do not fit" in used(box, "write", path="src/a.py").text
    assert asked == []  # not for what may be done at once, what is never allowed, or what is no action
    assert used(box, "write", log, path="src/a.py", text="2").answer == "done"
    no = "the person who was asked said no"
    assert box.act(Action("delete", {"path": "src/a.py"}, "nothing"), log).text == f"{no}: not today"
    assert used(box, "delete", log, path="src/a.py").text == no
    assert [action.changes for action in asked] == ["undoable"] * 3
    assert (folder / "src/a.py").read_text() == "2"
    logged = events.read(log.path).events
    assert [event.kind for event in logged] == ["action", "approval", "outcome"] * 3
    for event, answer in zip(logged[1::3], answers, strict=True):
        assert event.data == answer.record()
        assert schema.problems(event.data, schema.published("approval")) == []


def test_nobody_is_asked_for_more_than_the_settings_say(folder: Path) -> None:
    tools = [*ALL, command(folder, "permanent", "pass")]
    box = Role("x", allowed="undoable").toolbox(Workspace(folder), tools, lambda _: Approval(True, "Ana"))
    assert "'go'" not in repr(box.contract().schema)
    assert used(box, "go").answer == "refused"


def test_nobody_to_ask(folder: Path) -> None:
    box = Role("builder", asks="permanent").toolbox(Workspace(folder), ALL)
    assert [tool["properties"]["tool"]["const"] for tool in box.contract().schema["oneOf"]] == [
        "list",
        "read",
        "search",
    ]
    assert used(box, "delete", path="src/a.py").answer == "refused"


def test_only_a_clear_yes_counts(folder: Path) -> None:
    said: Any = ["no", 1, None]
    told: list[events.Event] = []
    log = events.Writer(folder / "log.jsonl", watch=[told.append])
    box = Role("x", asks="undoable").toolbox(Workspace(folder), ALL, lambda _: Approval(said.pop(), "Ana"))
    assert [used(box, "delete", log, path="src/a.py").answer for _ in range(3)] == ["refused"] * 3
    answers = [event.data for event in told if event.kind == actions.APPROVAL]
    assert [answer["approved"] for answer in answers] == [False] * 3
    assert not any(schema.problems(answer, schema.published("approval")) for answer in answers)


def test_a_guard_comes_before_a_person(folder: Path) -> None:
    def approve(action: Action) -> Approval:
        raise AssertionError(action)

    role = Role("x", asks="undoable")
    box = role.toolbox(Workspace(folder), ALL, approve, guards=[lambda action: f"no {action.tool}"])
    assert used(box, "delete", path="src/a.py").text == "no delete"


def test_the_settings(tmp_path: Path) -> None:
    path = tmp_path / "cognition.toml"
    path.write_text("""
[roles.reader]
[roles.builder]
tools = ["read", "write"]
allowed = "undoable"
asks = "permanent"
paths = ["src/**", "tests/**"]
change = ["src/**"]
""")
    assert roles.load(path) == {
        "reader": Role("reader"),
        "builder": Role("builder", ("read", "write"), "undoable", "permanent", ("src/**", "tests/**"), ("src/**",)),
    }
    for text, why in {
        "tool = []": "'tool' is not allowed",
        "allowed = 'all'": "allowed",
        "allowed = 'undoable'\nasks = 'undoable'": "'asks' must name more than 'allowed'",
        "paths = 'src'": "paths",
        "change = ['']": "change",
    }.items():
        path.write_text(f"[roles.x]\n{text}")
        with pytest.raises(SettingsError, match=why):
            roles.load(path)
