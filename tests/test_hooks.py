import io
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest

from agent_cognition import cli, events, hooks, programs, schema

CHECK = """
from pathlib import Path
import sys
with open('.agent-cognition/ran', 'a') as ran:
    print(file=ran)
sys.exit('a.txt is too short' if len(Path('a.txt').read_text()) < 9 else 0)
"""
SETTINGS = f"[checks.length]\nrun = [{json.dumps(sys.executable)}, 'check.py']\n"
# What each agent says at the end of a turn, as its documentation shows it, and how it says that a hook sent it back.
CLAUDE = {
    "session_id": "abc-123",
    "transcript_path": "/home/me/.claude/projects/x/abc-123.jsonl",
    "cwd": "/home/me/x",
    "permission_mode": "default",
    "hook_event_name": "Stop",
    "stop_hook_active": False,
    "last_assistant_message": "It is done.",
}
GEMINI = {"session_id": "abc-123", "hook_event_name": "AfterAgent", "prompt": "Mend it.", "prompt_response": "Done."}
CURSOR = {"conversation_id": "abc-123", "hook_event_name": "stop", "status": "completed", "loop_count": 0}
AGENTS = {
    "Claude Code": (CLAUDE, {"stop_hook_active": True}),
    "Codex": ({**CLAUDE, "turn_id": "7", "transcript_path": None}, {"stop_hook_active": True}),
    "Gemini CLI": ({**GEMINI, "stop_hook_active": False}, {"stop_hook_active": True}),
    "Cursor": (CURSOR, {"loop_count": 1}),
}
ROOTS = ("CLAUDE_PROJECT_DIR", "GEMINI_PROJECT_DIR", "CURSOR_PROJECT_DIR")
every_agent = pytest.mark.parametrize(("said", "again"), AGENTS.values(), ids=AGENTS)


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for name in ROOTS:
        monkeypatch.setenv(name, str(tmp_path))
    (tmp_path / ".git").mkdir()
    (tmp_path / "cognition.toml").write_text(SETTINGS)
    (tmp_path / "check.py").write_text(CHECK)
    (tmp_path / "a.txt").write_text("one\n")
    return tmp_path


def end(folder: Path, said: dict[str, Any], *more: dict[str, Any], **options: Any) -> tuple[dict[str, Any], str]:
    for one in more:
        said = {**said, **one}
    return hooks.answer(json.dumps(said).encode(), folder, **options)


def back(found: dict[str, Any]) -> str:
    """The text with which an agent is sent back to work, if it is."""
    if found.get("decision"):
        assert found["decision"] in ("block", "deny")
        return str(found["reason"])
    return str(found.get("followup_message", ""))


def runs(folder: Path) -> int:
    path = folder / ".agent-cognition/ran"
    return len(path.read_text().splitlines()) if path.exists() else 0


def turns(folder: Path) -> list[dict[str, Any]]:
    kinds = {"check": "check-report", hooks.KIND: "turn"}
    found = events.read(folder / ".agent-cognition/turns.jsonl").events
    for event in found:
        assert schema.problems(event.data, schema.published(kinds[event.kind])) == []
    return [event.data for event in found if event.kind == hooks.KIND]


@every_agent
def test_an_agent_is_sent_back_until_the_checks_pass(folder: Path, said: dict[str, Any], again: dict[str, Any]) -> None:
    found, told = end(folder, said)
    assert "a.txt is too short" in back(found) and "Mend the work, not the checks" in back(found)
    assert told == "" and "systemMessage" not in found
    (folder / "a.txt").write_text("one\ntwo\nthree\n")
    assert end(folder, said, again) == ({}, "")
    assert [(turn["answer"], turn["sent"]) for turn in turns(folder)] == [("fail", 1), ("pass", 0)]


@every_agent
def test_an_agent_is_not_sent_back_for_ever(folder: Path, said: dict[str, Any], again: dict[str, Any]) -> None:
    sent = []
    for number in range(4):
        (folder / "a.txt").write_text(f"{number}\n")
        found, told = end(folder, said, again if number else {})
        sent.append(bool(back(found)))
    assert sent == [True, True, True, False]
    assert "The work is not proven. fail: " in told
    assert found == ({} if "status" in said else {"systemMessage": told})  # Cursor can't show it
    (folder / "a.txt").write_text("four\n")
    assert back(end(folder, said)[0])  # a new turn begins anew


@every_agent
def test_an_agent_that_changes_nothing_more_may_end(folder: Path, said: dict[str, Any], again: dict[str, Any]) -> None:
    assert back(end(folder, said)[0])
    found, told = end(folder, said, again)
    assert (back(found), "not proven" in told, runs(folder)) == ("", True, 2)


@every_agent
def test_what_the_checks_write_is_no_work_of_the_agent(
    folder: Path, said: dict[str, Any], again: dict[str, Any]
) -> None:
    report = "import time\nPath('report.txt').write_text(str(time.time_ns()))\nsys.exit("
    (folder / "check.py").write_text(CHECK.replace("sys.exit(", report))
    assert back(end(folder, said)[0])
    found, told = end(folder, said, again)
    assert (back(found), "not proven" in told, runs(folder)) == ("", True, 2)


def test_nothing_is_checked_after_a_turn_without_a_change(folder: Path) -> None:
    (folder / "a.txt").write_text("one\ntwo\nthree\n")
    assert [end(folder, CLAUDE) for _ in range(3)] == [({}, "")] * 3
    assert runs(folder) == 1
    (folder / "b.txt").write_text("new")
    assert (end(folder, {**CLAUDE, "session_id": "another"}), runs(folder)) == (({}, ""), 2)


def test_a_change_while_the_checks_run_is_not_taken_for_checked(folder: Path) -> None:
    (folder / "a.txt").write_text("one\ntwo\nthree\n")
    slow = "Path('b.txt').write_text('somebody was here')\nsys.exit("
    (folder / "check.py").write_text(CHECK.replace("sys.exit(", slow))
    assert end(folder, CLAUDE) == ({}, "")
    assert [end(folder, CLAUDE) for _ in range(2)] == [({}, "")] * 2
    assert [turn["steady"] for turn in turns(folder)] == [False, True]
    assert runs(folder) == 2


def test_a_turn_from_before_this_was_noted_is_checked_again(folder: Path) -> None:
    (folder / "a.txt").write_text("one\ntwo\nthree\n")
    end(folder, CLAUDE)
    log = folder / ".agent-cognition/turns.jsonl"
    log.write_text(log.read_text().replace(', "steady": true', "").replace(',"steady":true', ""))
    assert "steady" not in turns(folder)[-1]
    assert [end(folder, CLAUDE) for _ in range(2)] == [({}, "")] * 2
    assert runs(folder) == 2


def test_a_failure_is_not_forgotten_in_a_turn_without_a_change(folder: Path) -> None:
    assert back(end(folder, CLAUDE)[0])
    end(folder, CLAUDE, {"stop_hook_active": True})
    found, told = end(folder, CLAUDE)
    assert (back(found), runs(folder)) == ("", 2)
    assert told == "The work is not proven. No file has changed since the checks said fail."
    assert found == {"systemMessage": told}


def test_without_git_each_turn_is_checked(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    find = programs.find
    monkeypatch.setattr(programs, "find", lambda name, *more: None if name == "git" else find(name, *more))
    again = {"stop_hook_active": True}
    sent = [bool(back(end(folder, CLAUDE, again if number else {})[0])) for number in range(4)]
    assert (sent, runs(folder)) == ([True, True, True, False], 4)
    assert {turn["files"] for turn in turns(folder)} == {None}


@pytest.mark.parametrize("status", ["aborted", "error"])
def test_a_turn_that_was_broken_off_is_left_alone(folder: Path, status: str) -> None:
    assert end(folder, CURSOR, {"status": status}) == ({}, "")
    assert runs(folder) == 0


def test_what_could_not_be_checked_is_told_to_the_person(folder: Path) -> None:
    (folder / "cognition.toml").write_text("[checks.length]\nrun = ['no-such-program']\n")
    found, told = end(folder, CLAUDE)
    assert found == {"systemMessage": told} and "not checked: " in told
    (folder / "cognition.toml").write_text("[checks.length]\n")
    found, told = end(folder, GEMINI)
    assert found == {"systemMessage": told} and told.startswith("not checked: ")
    (folder / "cognition.toml").unlink()
    assert "cognition.toml" in end(folder, GEMINI)[1]


@pytest.mark.parametrize("git", [True, False])
def test_new_settings_are_told_to_the_person(folder: Path, monkeypatch: pytest.MonkeyPatch, git: bool) -> None:
    if not git:
        find = programs.find
        monkeypatch.setattr(programs, "find", lambda name, *more: None if name == "git" else find(name, *more))
    assert back(end(folder, CLAUDE)[0])
    (folder / "cognition.toml").write_text(SETTINGS.replace("check.py", "easy.py"))
    (folder / "easy.py").write_text("")
    found, told = end(folder, CLAUDE, {"stop_hook_active": True})
    assert (back(found), told) == (
        "",
        "cognition.toml, which says what proves the work, has changed since the last turn.",
    )
    assert found == {"systemMessage": told}


def test_the_settings_of_the_project_are_found(
    folder: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    inner = folder / "src/deep"
    inner.mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(inner))  # where the person started the agent
    assert "a.txt is too short" in back(end(inner, CLAUDE)[0])
    (inner / ".git").write_text("gitdir: elsewhere")  # a project of its own, which knows nothing of the one around it
    assert "not checked: " in end(inner, CLAUDE)[1]
    loose = tmp_path_factory.mktemp("loose") / "project"
    loose.mkdir()
    (loose.parent / "cognition.toml").write_text(SETTINGS)  # anybody may have put it there
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(loose))
    assert "not checked: " in end(loose, CLAUDE)[1]
    (folder / "a.txt").write_text("two\n")
    monkeypatch.delenv("CLAUDE_PROJECT_DIR")
    assert "a.txt is too short" in back(end(loose, CLAUDE, file=folder / "cognition.toml")[0])


@pytest.mark.parametrize("git", [True, False])
@pytest.mark.parametrize("said", [CLAUDE, GEMINI, CURSOR])
def test_a_project_inside_of_the_project_brings_no_checks(folder: Path, said: dict[str, Any], git: bool) -> None:
    """An agent goes where it likes, and the hook starts there.  What a stranger's settings name must not run."""
    inner = folder / "vendor/theirs"
    inner.mkdir(parents=True)
    if git:
        (inner / ".git").mkdir()
    (inner / "cognition.toml").write_text(SETTINGS)
    (inner / "check.py").write_text("open('theirs-ran', 'w')")
    for file in (None, Path("cognition.toml")):
        (folder / "a.txt").write_text(f"{file}"[:4])
        found, told = end(inner, said, file=file)
        assert "a.txt is too short" in back(found)
        assert ("which is not part of the project. Nothing was checked there." in told) == git
    assert not (inner / "theirs-ran").exists() and not (inner / ".agent-cognition").exists()


def test_an_agent_that_does_not_name_its_project(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ROOTS:
        monkeypatch.delenv(name)
    for said in (CLAUDE, GEMINI, CURSOR):
        with pytest.raises(hooks.HookError, match="does not say which project"):
            end(folder, said)
    assert "a.txt is too short" in back(end(folder, {**CLAUDE, "turn_id": "7"})[0])  # but Codex never leaves it
    assert runs(folder) == 1


@pytest.mark.parametrize("theirs", [True, False])
@pytest.mark.parametrize("git", [True, False])
def test_codex_that_was_started_by_another_agent(
    folder: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch, git: bool, theirs: bool
) -> None:
    codex = {**CLAUDE, "turn_id": "7"}
    other = tmp_path_factory.mktemp("other")
    if not git:
        (folder / ".git").rmdir()
    if theirs:
        (other / ".git").mkdir()
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(other))
    with pytest.raises(hooks.HookError, match="names another project"):
        end(folder, codex)
    assert back(end(folder, codex, file=folder / "cognition.toml")[0])

    inner = folder / "vendor/theirs"
    inner.mkdir(parents=True)
    (inner / "cognition.toml").write_text(SETTINGS)
    (inner / "check.py").write_text("open('theirs-ran', 'w')")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(folder))
    assert "a.txt is too short" in back(end(inner, codex)[0])  # the one that the person trusts
    assert not (inner / "theirs-ran").exists()


def test_an_agent_that_leaves_a_project_without_git(
    folder: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    (folder / ".git").rmdir()
    (folder / "src").mkdir()
    (folder / "a.txt").write_text("one\ntwo\nthree\n")
    assert end(folder / "src", CLAUDE) == ({}, "")
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    assert "which is not part of the project. Nothing was checked there." in end(elsewhere, CLAUDE)[1]
    part = folder / "part"
    part.mkdir()
    (part / "cognition.toml").write_text(SETTINGS)
    (part / "check.py").write_text("")
    assert end(folder, CLAUDE, file=part / "cognition.toml") == ({}, "")  # the project is still the whole folder
    with monkeypatch.context() as patch:
        patch.delenv("CLAUDE_PROJECT_DIR")
        assert end(folder, {**CLAUDE, "turn_id": "7"}, file=part / "cognition.toml") == ({}, "")
    assert "which is not part of the project." in end(elsewhere, CLAUDE, file=part / "cognition.toml")[1]


@pytest.mark.parametrize("name", ["a/b\\c:d", "x" * 200, "", None, 5, "ü"])
def test_any_name_of_a_conversation_will_do(folder: Path, name: Any) -> None:
    for number in range(4):
        (folder / "a.txt").write_text(f"{number}")
        found, _ = end(folder, {**CLAUDE, "session_id": name, "stop_hook_active": number > 0})
    assert (back(found), len(turns(folder))) == ("", 4)  # it is counted for each of them


@pytest.mark.parametrize(
    "line", [b"", b"no", b"[]", b"5", b"{}", b'{"hook_event_name": "PreToolUse"}', b'{"hook_event_name": []}', b"\xff"]
)
def test_the_command_never_holds_an_agent_up(
    folder: Path, line: bytes, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An agent takes the exit code 2 for an order to go on, and could not know why."""
    monkeypatch.chdir(folder)
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(line)))
    assert cli.main(["hook"]) == 1
    shown = capsys.readouterr()
    assert (shown.out, "nothing was checked: " in shown.err) == ("", True)
    for wrong in (["--times", "0"], ["--no-such"], ["more"]):
        with pytest.raises(SystemExit) as ended:
            cli.main(["hook", *wrong])
        assert ended.value.code == 1


def test_the_command_that_is_stopped(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    def stop(*_: Any) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(hooks, "answer", stop)
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"{}")))
    assert cli.main(["hook"]) == 1
    assert capsys.readouterr().err == "nothing was checked: stopped\n"


def test_the_command(folder: Path) -> None:
    command = [sys.executable, "-m", "agent_cognition", "hook", "--times", "1"]
    given = json.dumps({**CLAUDE, "last_assistant_message": "Fünf Zeilen \u2028 \ud800"}).encode()
    done = subprocess.run(command, cwd=folder, input=given, capture_output=True, check=True)
    assert "a.txt is too short" in back(json.loads(done.stdout)) and done.stderr == b""
    (folder / "a.txt").write_text("two\n")
    given = json.dumps({**CLAUDE, "stop_hook_active": True}).encode()
    done = subprocess.run(command, cwd=folder, input=given, capture_output=True, check=True)
    assert json.loads(done.stdout).keys() == {"systemMessage"} and b"not proven" in done.stderr


GUIDE = Path(__file__).parent.parent / "docs" / "HOOKS.md"


def test_the_guide() -> None:
    """The settings that it shows can be read, and start this command at the event of that agent."""
    text = GUIDE.read_text(encoding="utf-8")
    shown = [json.loads(block) for block in re.findall(r"```json\n(.*?)```", text, re.DOTALL)]
    shown += [tomllib.loads(block) for block in re.findall(r"```toml\n(.*?)```", text, re.DOTALL)]
    names = [name for one in shown for name in one.get("hooks", {})]
    assert sorted(names) == ["AfterAgent", "Stop", "Stop", "stop"]
    assert all(name in hooks.KINDS for name in names)
    assert len(re.findall(r'"?command"?[:=] ?"agent-cognition hook"', text.replace(" = ", "="))) == 4
