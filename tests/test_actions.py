import json
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from agent_cognition import actions, contract, events, schema, workspace
from agent_cognition.actions import Action, Change, Outcome, Tool, Toolbox
from agent_cognition.models import Scripted
from agent_cognition.settings import SettingsError
from agent_cognition.snapshots import SnapshotError
from agent_cognition.workspace import Workspace

ALL = (*actions.LOOKING, *actions.CHANGING)


def toolbox(folder: Path, allowed: Change = "nothing", *more: Tool) -> Toolbox:
    (folder / "a.txt").write_text("one\ntwo\n")
    return Toolbox(Workspace(folder), [*ALL, *more], allowed)


def used(box: Toolbox, tool: str, log: events.Writer | None = None, **arguments: Any) -> Outcome:
    action = Action(tool, arguments, box.tools[tool].changes)
    outcome = box.act(action, log)
    assert schema.problems(action.record(), schema.published("action")) == []
    assert schema.problems(outcome.record(), schema.published("outcome")) == []
    return outcome


def commands(folder: Path, text: str) -> list[Tool]:
    path = folder / "cognition.toml"
    path.write_text(text, encoding="utf-8")
    return actions.load(path)


def command(code: str, *more: str) -> str:
    return f"[tools.go]\ndescription = 'Goes.'\nrun = {json.dumps([sys.executable, '-c', code, *more])}\n"


def test_an_agent_may_only_look_at_first(tmp_path: Path) -> None:
    box = toolbox(tmp_path)
    assert used(box, "read", path="a.txt").text == "one\ntwo\n"
    assert used(box, "list").text == "a.txt"
    assert used(box, "list", files="*.py").text == "no file has such a name; there are these:\na.txt"
    for number in range(40):
        (tmp_path / f"{number:02}.md").write_text("")
    told = used(box, "list", files="*.py").text
    assert told.endswith("28.md\n29.md\n(and 11 more)")
    assert used(box, "search", text="two").text == "a.txt:2: two"
    assert used(box, "search", text="2", files="a.*").text == "no line holds it, in 1 file"
    assert used(box, "search", text="two", files="src").text == "no line holds it, in 0 files"
    for outcome in (
        used(box, "write", path="a.txt", text=""),
        used(box, "replace", path="a.txt", old="one", new="1"),
        used(box, "delete", path="a.txt"),
    ):
        assert (outcome.answer, "can change files, and that is not allowed here" in outcome.text) == ("refused", True)
    assert (tmp_path / "a.txt").read_text() == "one\ntwo\n"


def test_files_that_were_not_searched_are_named(tmp_path: Path) -> None:
    for number in range(7):
        (tmp_path / f"{number}.bin").write_bytes(b"one\xff")
    text = used(toolbox(tmp_path), "search", text="one").text
    assert text.startswith("a.txt:1: one\n(not searched, because")
    assert text.endswith(": 0.bin, 1.bin, 2.bin, 3.bin, 4.bin and 2 more)")


def test_a_folder_that_is_closed_is_listed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    box = toolbox(tmp_path)
    monkeypatch.setattr(box.workspace, "names", lambda pattern: ["a.txt", "b/"])
    assert used(box, "list").text == "a.txt\nb/\n(a name with / at its end is a folder that can't be opened)"


def test_a_long_list_and_a_line_that_a_model_writes_with_a_point(tmp_path: Path) -> None:
    box = toolbox(tmp_path)
    for number in range(actions.LISTED):
        (tmp_path / f"{number:03}.py").write_text("")
    assert used(box, "list", files="*.py").text.count("\n") == actions.LISTED - 1
    assert used(box, "list").text.endswith("499.py\n(and 1 more, so ask for fewer with 'files')")
    assert used(box, "read", path="a.txt", line=2.0).text == "(lines 2 to 3 of 3)\ntwo\n"


def test_an_agent_that_may_change_files(tmp_path: Path) -> None:
    box = toolbox(tmp_path, "undoable")
    assert used(box, "write", path="b.txt", text="x").answer == "done"
    assert used(box, "replace", path="b.txt", old="x", new="y").answer == "done"
    assert (tmp_path / "b.txt").read_text() == "y"
    assert used(box, "delete", path="b.txt").answer == "done"
    assert used(box, "delete", path="b.txt").answer == "failed"
    assert used(box, "write", path="../b.txt", text="x").answer == "refused"
    assert not (tmp_path / "b.txt").exists() and not (tmp_path.parent / "b.txt").exists()


def test_a_change_is_taken_back(tmp_path: Path) -> None:
    (tmp_path / ".gitignore").write_text("a.txt\nc.txt\n")
    box, log = toolbox(tmp_path, "undoable"), events.Writer(tmp_path / ".agent-cognition/log.jsonl")
    first = used(box, "replace", path="./a.txt", old="one", new="1", log=log)  # a file that Git ignores
    second = used(box, "write", path="c.txt", text="c", log=log)
    assert (first.changed, second.changed) == (["a.txt"], ["c.txt"])
    assert first.after and second.before and first.after.split("-")[0] == second.before.split("-")[0]
    assert first.before and sorted(box.undo(first.before, log)) == ["a.txt", "c.txt"]
    assert (tmp_path / "a.txt").read_text() == "one\ntwo\n" and not (tmp_path / "c.txt").exists()
    last = events.read(log.path).events[-1]
    assert (last.kind, last.data["changed"]) == ("undo", ["a.txt", "c.txt"])
    assert schema.problems(last.data, schema.published("undo")) == []
    box.undo(last.data["from"])
    assert (tmp_path / "a.txt").read_text() == "1\ntwo\n" and (tmp_path / "c.txt").read_text() == "c"


def test_a_large_file_that_is_deleted_comes_back(tmp_path: Path) -> None:
    (tmp_path / ".gitignore").write_text("ignored\n")
    box, held = toolbox(tmp_path, "undoable"), b"1" * (workspace.LARGEST + 1)
    for name in ("large", "ignored"):
        (tmp_path / name).write_bytes(held)
        outcome = used(box, "delete", path=name)
        assert (outcome.answer, (tmp_path / name).exists()) == ("done", False)
        assert outcome.before and box.undo(outcome.before) == [name]
        assert (tmp_path / name).read_bytes() == held


def test_a_folder_in_place_of_a_file(tmp_path: Path) -> None:
    box = toolbox(tmp_path, "undoable")
    (tmp_path / ".gitignore").write_text("out/\n")
    (tmp_path / "out").mkdir()
    (tmp_path / "out/log").write_text("not asked for")
    asked: dict[str, Any] = {"write": {"text": "x"}, "replace": {"old": "x", "new": "y"}, "delete": {}}
    for tool, given in asked.items():
        outcome = used(box, tool, path="out", **given)
        assert outcome.answer == "failed" and "out" in outcome.text and "Git" not in outcome.text
    assert "out/log" not in box.copies._git("ls-files")


def test_a_file_in_a_repository_inside(tmp_path: Path) -> None:
    box = toolbox(tmp_path, "undoable")
    subprocess.run(["git", "init", "-q", str(tmp_path / "sub")], check=True)
    first = used(box, "write", path="b.txt", text="b")
    outcome = used(box, "write", path="sub/new", text="x")
    assert outcome.answer == "failed" and "sub/new is in sub, a repository inside" in outcome.text
    assert not (tmp_path / "sub/new").exists()
    assert first.before and box.undo(first.before) == ["b.txt"]


def test_a_tool_can_name_its_files_one_by_one(tmp_path: Path) -> None:
    (tmp_path / ".gitignore").write_text("*.txt")
    write = replace(actions.CHANGING[0], files=lambda files, given: (name for name in [given["path"]]))
    box = Toolbox(Workspace(tmp_path), [write], "undoable")
    assert used(box, "write", path="b.txt", text="b").changed == ["b.txt"]


def test_nothing_is_changed_without_a_copy(tmp_path: Path) -> None:
    box = toolbox(tmp_path, "undoable")
    first = used(box, "write", path="b.txt", text="b")
    lock = box.copies.store / "index.lock"
    lock.write_text("")
    outcome = used(box, "write", path="b.txt", text="x")
    assert (outcome.answer, outcome.before, (tmp_path / "b.txt").read_text()) == ("failed", None, "b")
    assert "index.lock" in outcome.text and tmp_path.as_posix() not in outcome.text.replace("\\", "/")
    lock.unlink()

    def locks(files: Workspace, given: object) -> str:
        lock.write_text("")
        return "Done."

    box.tools["locks"] = Tool("locks", "Locks.", locks, "undoable")
    outcome = used(box, "locks")
    assert (outcome.answer, outcome.before, outcome.after) == ("failed", first.after, None)
    assert "which files it changed is not known" in outcome.text


def test_an_agent_is_not_told_which_file_git_could_not_copy(tmp_path: Path) -> None:
    box = toolbox(tmp_path, "undoable")

    def locks(files: Workspace, given: object) -> str:
        (box.copies.store / "index.lock").write_text("")
        return "Done."

    box.tools["locks"] = Tool("locks", "Locks.", locks, "undoable")
    for paths, told in ((None, True), (["*.txt"], False)):
        box.workspace = box.workspace.only(paths)
        (box.copies.store / "index.lock").unlink(missing_ok=True)
        assert used(box, "write", path="b.txt", text="b").detail is None
        for outcome in (used(box, "locks"), used(box, "write", path="b.txt", text="x")):  # after it, and before it
            assert ("index.lock" in outcome.text) is told and "index.lock" in (outcome.detail or outcome.text)


def test_a_log_that_goes_back_with_the_files(tmp_path: Path) -> None:
    box, log = toolbox(tmp_path, "undoable"), events.Writer(tmp_path / "log.jsonl")
    outcome = box.act(Action("write", {"path": "a.txt", "text": "new"}, "undoable"), log)
    assert outcome.before
    with pytest.raises(SnapshotError, match="the files are back, but the log can't say so") as failed:
        box.undo(outcome.before, log)
    assert (tmp_path / "a.txt").read_text() != "new"
    box.undo(str(failed.value).split()[-1].strip(")"))
    assert (tmp_path / "a.txt").read_text() == "new"


def test_looking_needs_no_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", os.devnull)
    box = toolbox(tmp_path, "undoable")
    assert used(box, "read", path="a.txt").record().keys() == {"v", "answer", "text", "seconds"}
    assert "git" in used(box, "delete", path="a.txt").text and (tmp_path / "a.txt").exists()


def test_what_a_tool_does_not_say_counts_as_the_worst(tmp_path: Path) -> None:
    done: list[int] = []

    def act(files: Workspace, given: object) -> str:
        done.append(1)
        return ""

    silent = Tool("silent", "Says nothing.", act)
    for allowed in actions.CHANGES[:2]:
        box = toolbox(tmp_path, allowed, silent)
        assert used(box, "silent").text == "silent can change something for good, and that is not allowed here"
    assert done == []
    assert box.act(Action("silent", {}, "nothing")).answer == "refused"  # whatever the action says of itself
    assert used(toolbox(tmp_path, "permanent", silent), "silent").answer == "done"
    assert done == [1]


def test_a_model_is_offered_only_what_it_may_do(tmp_path: Path) -> None:
    def offered(box: Toolbox) -> list[str]:
        return [one["properties"]["tool"]["const"] for one in box.contract().schema["oneOf"]]

    assert offered(toolbox(tmp_path)) == ["list", "read", "search"]
    assert offered(toolbox(tmp_path, "undoable")) == ["list", "read", "search", "write", "replace", "delete"]
    told = toolbox(tmp_path).contract().asks()
    assert '- "read": Shows a file.\n  - "path": a text\n  - "line", may be left out: a whole number. Where' in told
    assert '"path": "README.md"' in told
    sends = Tool("sends", "Sends.", lambda files, given: "", "permanent")
    with pytest.raises(ValueError, match="as little as is allowed here, which is nothing"):
        Toolbox(Workspace(tmp_path), [sends]).contract()


def test_a_model_picks_an_action(tmp_path: Path) -> None:
    box = toolbox(tmp_path)
    model = Scripted('{"tool": "delete", "path": "a.txt"}', "```json\n{'tool': 'read', 'path': 'a.txt',}\n```")
    log = events.Writer(tmp_path / ".agent-cognition" / "log.jsonl")
    answer = contract.ask(model, "What is in a.txt?", box.contract(), log=log)
    assert '$.tool: "delete" is not one of "list", "read", "search"' in model.asked[1][-1]["content"]
    assert answer.value is not None
    action = box.action(answer.value)
    assert (action.tool, action.arguments, action.changes) == ("read", {"path": "a.txt"}, "nothing")
    outcome = box.act(action, log)
    found = events.read(log.path).events
    assert [event.kind for event in found] == ["answer", "answer", "action", "outcome"]
    assert [event.data for event in found[2:]] == [action.record(), {**outcome.record(), "action": found[2].seq}]
    assert schema.problems(found[3].data, schema.published("outcome")) == []


@pytest.mark.parametrize(
    ("tool", "arguments", "why"),
    [
        ("fly", {}, "there is no tool 'fly'"),
        ("read", {}, "'path' is missing"),
        ("read", {"path": 5}, "5 is not of type string"),
        ("read", {"path": "a.txt", "line": "2"}, '"2" is not of type integer'),
        ("read", {"path": "a.txt", "force": True}, "'force' is not allowed"),
    ],
)
def test_an_action_that_does_not_fit(tmp_path: Path, tool: str, arguments: dict[str, Any], why: str) -> None:
    outcome = toolbox(tmp_path).act(Action(tool, arguments, "nothing"))
    assert (outcome.answer, why in outcome.text) == ("refused", True), outcome


def test_the_log_learns_of_an_action_before_it_happens(tmp_path: Path) -> None:
    log = events.Writer(tmp_path / "log")

    def crash(files: Workspace, given: object) -> str:
        raise KeyboardInterrupt

    box = toolbox(tmp_path, "permanent", Tool("crash", "Crashes.", crash))
    with pytest.raises(KeyboardInterrupt):
        used(box, "crash", log)
    assert [event.kind for event in events.read(log.path).events] == ["action"]


def test_an_outcome_names_its_action(tmp_path: Path) -> None:
    log = events.Writer(tmp_path / "log")

    def calls(files: Workspace, given: object) -> str:
        log.add("note", {})
        return used(box, "list", log).text

    box = toolbox(tmp_path, "nothing", Tool("calls", "Calls another.", calls, "nothing"))
    used(box, "calls", log)
    found = events.read(log.path).events
    assert [event.kind for event in found] == ["action", "note", "action", "outcome", "outcome"]
    assert [event.data["action"] for event in found[3:]] == [3, 1]


def test_the_log_takes_the_label_of_the_tool(tmp_path: Path) -> None:
    log = events.Writer(tmp_path / "log")
    box = toolbox(tmp_path, "permanent", Tool("send", "Sends.", lambda files, given: "sent"))
    assert box.act(Action("send", {}, "nothing"), log).answer == "done"
    assert events.read(log.path).events[0].data["changes"] == "permanent"


def test_what_could_not_be_read_is_told_without_the_path_of_the_machine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    box = toolbox(tmp_path)
    read = Path.read_bytes

    def closed(path: Path) -> bytes:
        if path.name == "a.txt":
            raise PermissionError(13, "Permission denied", str(path))
        return read(path)

    monkeypatch.setattr(Path, "read_bytes", closed)
    why = "(not searched, because they are too large, closed or not text in UTF-8: a.txt)"
    assert used(box, "search", text="one").text == f"no line holds it, in 0 files\n{why}"
    assert used(box, "read", path="a.txt").text == "Permission denied"


def test_an_error_of_the_system_is_told(tmp_path: Path) -> None:
    def full(files: Workspace, given: object) -> str:
        raise OSError("the disk is full")

    box = toolbox(tmp_path, "permanent", Tool("full", "Fills.", full, "nothing"))
    assert used(box, "full").record() | {"seconds": 0} == {
        "v": 1,
        "answer": "failed",
        "text": "the disk is full",
        "seconds": 0,
    }


def test_a_command_of_the_project(tmp_path: Path) -> None:
    code = "import sys, pathlib; print(sys.argv[1:], pathlib.Path('a.txt').read_text().split())"
    text = (
        command(code, "--name={name}", "{path}") + "changes = 'nothing'\ntakes = { name = 'Whose.', path = 'Where.' }"
    )
    box = toolbox(tmp_path, "nothing", *commands(tmp_path, text))
    outcome = used(box, "go", name="--x; {path}", path="a b")
    assert (outcome.answer, outcome.text) == ("done", "exit code 0\n['--name=--x; {path}', 'a b'] ['one', 'two']")
    assert used(box, "go", name="x").text == "the arguments do not fit: $: 'path' is missing"
    outcome = used(box, "go", name="x", path="-rf")
    assert (outcome.answer, "may not begin with '-'" in outcome.text) == ("refused", True)
    assert used(box, "go", name="x", path="/S").answer == ("refused" if sys.platform == "win32" else "done")
    for odd in ("x\0", "\ud800"):
        assert used(box, "go", events.Writer(tmp_path / "log"), name=odd, path="x").answer == "failed"


@pytest.mark.parametrize(
    ("folder", "file", "answer"),
    [("", "-rf", "refused"), ("-", "rf", "refused"), ("", "", "done"), ("a-", "-b", "done")],
)
def test_two_arguments_make_no_option(tmp_path: Path, folder: str, file: str, answer: str) -> None:
    text = command("import sys; print(sys.argv[1:])", "{folder}{file}") + "changes = 'nothing'\n"
    box = toolbox(tmp_path, "nothing", *commands(tmp_path, f"{text}takes = {{ folder = 'Where.', file = 'Which.' }}"))
    outcome = used(box, "go", folder=folder, file=file)
    assert outcome.answer == answer
    assert (f"['{folder}{file}']" in outcome.text) == (answer == "done")


def test_a_command_that_fails(tmp_path: Path) -> None:
    made = commands(tmp_path, command("print('x' * 9000 + 'oh no'); raise SystemExit(3)"))
    assert [tool.changes for tool in made] == ["permanent"]
    outcome = used(toolbox(tmp_path, "permanent", *made), "go")
    assert (outcome.answer, outcome.text[:42], outcome.text[-6:]) == (
        "failed",
        "exit code 3\n(only the end is shown)\nxxxxxx",
        "xoh no",
    )
    slow = commands(tmp_path, command("import time; time.sleep(60)") + "timeout = 0.5")
    assert "it was stopped after 0.5 seconds" in used(toolbox(tmp_path, "permanent", *slow), "go").text
    gone = commands(tmp_path, "[tools.go]\ndescription = 'Goes.'\nrun = ['no-such-command']")
    assert used(toolbox(tmp_path, "permanent", *gone), "go").text == "there is no command 'no-such-command'"


def test_a_command_gets_no_secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "SOME_API_KEY",
        "Github_Token",
        "DB_PASSWORD",
        "SSH_AUTH_SOCK",
        "KEPT_TOKEN",
        "PLAIN",
        "DB_PASS",
        "A_PAT",
        "AUTHORIZATION",
        "SOME_AUTHOR_NAME",
    ):
        monkeypatch.setenv(name, "a mark")
    monkeypatch.setenv("DATABASE_URL", "postgres://me:pass@host/a mark")
    monkeypatch.setenv("PLAIN_URL", "postgres://me@host:80/a mark")
    text = command("import os; print(*sorted(n.upper() for n in os.environ if 'a mark' in os.environ[n]))")
    box = toolbox(tmp_path, "permanent", *commands(tmp_path, f"{text}keep = ['Kept_Token']"))
    assert used(box, "go").text == "exit code 0\nKEPT_TOKEN PLAIN PLAIN_URL SOME_AUTHOR_NAME"
    assert os.environ["SOME_API_KEY"] == "a mark"


def test_a_batch_file_gets_no_argument(tmp_path: Path) -> None:
    batch = tmp_path / "go.bat"
    batch.write_text("echo hi\n")
    batch.chmod(0o755)
    line = "[tools.go]\ndescription = 'Goes.'\nrun = ['./go.bat', '{x}']\ntakes = { x = 'Any.' }"
    outcome = used(toolbox(tmp_path, "permanent", *commands(tmp_path, line)), "go", x='" & calc')
    assert (outcome.answer, "is a batch file" in outcome.text) == ("refused", True)


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("[tools.x]\nrun = ['x']", "'description' is missing"),
        ("[tools.x]\ndescription = 'X.'\nrun = 'x'", "is not of type array"),
        ("[tools.x]\ndescription = 'X.'\nrun = []", "has fewer items than 1"),
        ("[tools.x]\ndescription = 'X.'\nrun = ['x']\nchanges = 'little'", '"little" is not one of'),
        ("[tools.x]\ndescription = 'X.'\nrun = ['x']\nchange = 'nothing'", "'change' is not allowed"),
        ("[tools.x]\ndescription = 'X.'\nrun = ['x']\ntimeout = 0", "0 is not more than 0"),
        ("[tools.x]\ndescription = 'X.'\nrun = ['x']\ntimeout = nan", "not JSON compliant"),
        ("[tools.x]\ndescription = 'X.'\nrun = ['x', '{y}']", "under 'takes'"),
        ("[tools.x]\ndescription = 'X.'\nrun = ['x']\ntakes = { y = 'Y.' }", "under 'takes'"),
        ("[tools.x]\ndescription = 'X.'\nrun = ['x', '{tool}']\ntakes = { tool = 'Y.' }", "'tool' is taken"),
        ("[tools.x]\ndescription = 'X.'\nrun = ['{y}']\ntakes = { y = 'Y.' }", "must name its program itself"),
        ("[tools.read]\ndescription = 'X.'\nrun = ['x']", "the name of a tool that the engine brings"),
        ("[tools]\nx = 1", "must hold a table for each name"),
    ],
)
def test_a_mistake_in_the_settings(tmp_path: Path, text: str, why: str) -> None:
    with pytest.raises(SettingsError) as found:
        commands(tmp_path, text)
    assert why in str(found.value)
