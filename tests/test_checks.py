import io
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from agent_cognition import checks, cli, events, process, schema
from agent_cognition.settings import SettingsError

PYTHON = json.dumps(sys.executable)


@pytest.fixture(autouse=True)
def soon(monkeypatch: pytest.MonkeyPatch) -> None:
    """A check that hangs should not hold up the tests for ten minutes."""
    monkeypatch.setattr(checks, "TIMEOUT", 30.0)


def settings(folder: Path, text: str) -> Path:
    path = folder / "cognition.toml"
    path.write_text(text, encoding="utf-8")
    return path


def command(code: str, more: str = "") -> str:
    """A check called c that runs a line of Python."""
    return f"[checks.c]\nrun = [{PYTHON}, '-c', {json.dumps(code)}]\n{more}\n"


def report(folder: Path, text: str, *names: str) -> checks.Report:
    path = settings(folder, text)
    found = checks.run(checks.load(path), folder, names)
    assert schema.problems(found.record(), schema.published("check-report")) == []
    return found


@pytest.mark.parametrize(
    ("text", "answer", "reason"),
    [
        (command("print('fine')"), "pass", "exit code 0"),
        (command("print('wrong'); raise SystemExit(3)"), "fail", "exit code 3"),
        (command("raise SystemExit(5)", "not_checked = [5]"), "not checked", "nothing was checked"),
        (command("import time; time.sleep(60)", "timeout = 0.5"), "not checked", "stopped after 0.5 seconds"),
        ("[checks.c]\nrun = ['no-such-command']", "not checked", "was not found"),
        ("[checks.c]\nrun = ['./cognition.toml']", "not checked", ""),
        ("[checks.c]\nrun = ['./missing/tool']", "not checked", "was not found"),
    ],
)
def test_a_command(tmp_path: Path, text: str, answer: str, reason: str) -> None:
    found = report(tmp_path, text)
    assert (found.answer, found.checks[0].answer) == (answer, answer)
    assert reason in found.checks[0].reason


def test_a_command_gets_no_secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("SOME_API_KEY", "KEPT_TOKEN", "PLAIN"):
        monkeypatch.setenv(name, "a mark")
    monkeypatch.setenv("DATABASE_URL", "postgres://me:pass@host/a mark")
    text = command("import os; print(*sorted(n.upper() for n in os.environ if 'a mark' in os.environ[n]))")
    assert report(tmp_path, text).checks[0].output == "PLAIN"
    assert report(tmp_path, f"{text}keep = ['Kept_Token', 'DATABASE_URL']").checks[0].output == (
        "DATABASE_URL KEPT_TOKEN PLAIN"
    )


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no signals that stop a process")
def test_a_command_stopped_by_a_signal_proves_nothing(tmp_path: Path) -> None:
    found = report(tmp_path, command("import os; os.kill(os.getpid(), 9)"))
    assert (found.answer, found.checks[0].exit_code) == ("not checked", None)


def test_a_command_runs_in_the_folder_of_the_settings(tmp_path: Path) -> None:
    found = report(tmp_path, command("import os; print(os.getcwd())"))
    assert os.path.samefile(found.checks[0].output, tmp_path)


def test_a_command_finds_nobody_to_ask(tmp_path: Path) -> None:
    found = report(tmp_path, command("import sys; print(sys.stdin.isatty(), repr(sys.stdin.read()))"))
    assert found.checks[0].output == "False ''"


def test_the_end_of_the_output_is_kept(tmp_path: Path) -> None:
    code = "import sys; sys.stdout.buffer.write(b'\\xff' + b'x' * 50000 + '\\u0d86 end'.encode()); sys.exit(1)"
    result = report(tmp_path, command(code)).checks[0]
    assert (len(result.output), result.output_cut, result.output[-5:]) == (process.SHOWN, True, "\u0d86 end")


def alive(marker: Path) -> bool:
    """Whether the process that writes to the file is still at it."""
    before = marker.read_bytes()
    time.sleep(0.5)
    return marker.read_bytes() != before


BEAT = "import sys, time\nwhile True: open(sys.argv[1], 'a').write('x'); time.sleep(0.05)"
PARENT = "import subprocess, sys\nsubprocess.run([sys.executable, '-c', {beat!r}, {path!r}])"


def test_nothing_is_left_when_time_runs_out(tmp_path: Path) -> None:
    marker = tmp_path / "beat"
    text = command(PARENT.format(beat=BEAT, path=str(marker)), "timeout = 3")
    assert report(tmp_path, text).answer == "not checked"
    assert not alive(marker)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows ends a process without telling it")
@pytest.mark.parametrize("name", ["SIGTERM", "SIGHUP", "SIGINT"])
def test_nothing_is_left_when_the_check_itself_is_stopped(tmp_path: Path, name: str) -> None:
    marker = tmp_path / "beat"
    settings(tmp_path, command(PARENT.format(beat=BEAT, path=str(marker))))
    running = subprocess.Popen([sys.executable, "-m", "agent_cognition", "check"], cwd=tmp_path)
    while not marker.exists() or not marker.stat().st_size:
        time.sleep(0.05)
    running.send_signal(getattr(signal, name))
    assert running.wait(10) == cli.NOT_CHECKED
    assert not alive(marker)


JSON_CHECK = "[checks.c]\njson = ['data/*.json']\nschema = 'schema.json'\ntimeout = 2"


@pytest.mark.parametrize(
    ("files", "rules", "answer", "says"),
    [
        ({"a": '{"n": 1}', "b": '{"n": 2}'}, '{"required": ["n"]}', "pass", "2 file(s)"),
        ({"a": '{"n": 1}', "b": "{}"}, '{"required": ["n"]}', "fail", "data/b.json: $: 'n' is missing"),
        ({"a": '{"n": 1'}, "{}", "fail", "data/a.json: it is not JSON"),
        ({}, "{}", "not checked", "no file matches"),
        ({"a": "{}"}, None, "not checked", "schema.json can't be used"),
        ({"a": "9" * 5000}, "{}", "not checked", "too long"),
        ({"a": '"' + "a" * 60 + '!"'}, '{"pattern": "^(a+)+$"}', "not checked", "stopped after 2 seconds"),
        ({"a": "{}"}, '{"properties": {"n": {"format": "date"}}}', "not checked", "'format'"),
    ],
)
def test_json_files(tmp_path: Path, files: dict[str, str], rules: str | None, answer: str, says: str) -> None:
    (tmp_path / "data").mkdir()
    for name, text in files.items():
        (tmp_path / "data" / f"{name}.json").write_text(text, encoding="utf-8")
    if rules is not None:
        (tmp_path / "schema.json").write_text(rules, encoding="utf-8")
    result = report(tmp_path, JSON_CHECK).checks[0]
    assert result.answer == answer
    assert says in f"{result.reason}\n{result.output}"


def test_the_comparison_gets_no_secrets(data: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    given: dict[str, Any] = {}
    run = process.run
    monkeypatch.setenv("SOME_API_KEY", "a mark")
    monkeypatch.setattr(process, "run", lambda *held, **more: given.update(more) or run(*held, **more))
    assert report(data.parent, JSON_CHECK).answer == "pass"
    assert given["environment"] and "SOME_API_KEY" not in given["environment"]


LINKS = pytest.mark.skipif(sys.platform == "win32", reason="Windows lets only some accounts make links")


@pytest.fixture
def data(tmp_path: Path) -> Path:
    """A folder with one file that matches a schema of numbers, and one level down another that does not."""
    (tmp_path / "schema.json").write_text('{"type": "number"}', encoding="utf-8")
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "bad.json").write_text("null", encoding="utf-8")
    (tmp_path / "data" / "deep").mkdir(parents=True)
    (tmp_path / "data" / "good.json").write_text("1", encoding="utf-8")
    return tmp_path / "data"


@pytest.mark.parametrize(
    ("pattern", "answer"),
    [
        ("data/*.json", "pass"),
        ("data/good.json", "pass"),
        ("./data/**/*.json", "pass"),
        ("data/[g]ood.*", "pass"),
        ("**/*.json", "fail"),
        ("*/bad.json", "fail"),
        ("elsewhere/**", "fail"),
        ("data/deep/../../elsewhere/*", "fail"),
        ("data/*.txt", "not checked"),
        ("data", "not checked"),
        (".", "not checked"),
    ],
)
def test_patterns(data: Path, pattern: str, answer: str) -> None:
    text = f"[checks.c]\njson = [{json.dumps(pattern)}]\nschema = 'schema.json'"
    (data.parent / "schema.json").rename(data.parent / "schema.txt")
    assert report(data.parent, text.replace("schema.json", "schema.txt")).answer == answer


@LINKS
@pytest.mark.parametrize(
    ("place", "target", "answer"),
    [("b.json", "missing", "not checked"), ("deep/link", "../../elsewhere", "fail"), ("deep/loop", "..", "pass")],
)
def test_links(data: Path, place: str, target: str, answer: str) -> None:
    (data / place).symlink_to(target)
    assert report(data.parent, "[checks.c]\njson = ['data/**/*.json']\nschema = 'schema.json'").answer == answer


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="nothing is closed to this account")
@pytest.mark.parametrize("pattern", ["data/**/*.json", "data/*/x.json", "data/deep/x.json"])
@pytest.mark.parametrize("mode", [0o000, 0o400])
def test_what_is_closed_is_not_passed_over(data: Path, pattern: str, mode: int) -> None:
    (data / "deep" / "x.json").write_text("null", encoding="utf-8")
    (data / "deep").chmod(mode)
    try:
        text = f"[checks.c]\njson = ['data/good.json', '{pattern}']\nschema = 'schema.json'"
        assert report(data.parent, text).answer == "not checked"
    finally:
        (data / "deep").chmod(0o700)


def test_a_failure_counts_more_than_a_gap(tmp_path: Path) -> None:
    good, bad, gap = (f"[checks.{n}]\nrun = [{c}]\n" for n, c in [("a", PYTHON), ("b", f"{PYTHON}, '?'"), ("c", "'?'")])
    assert report(tmp_path, good).answer == "pass"
    assert report(tmp_path, good + gap).answer == "not checked"
    assert report(tmp_path, good + gap + bad).answer == "fail"
    assert report(tmp_path, "").answer == "not checked"


def test_what_was_left_out_is_said(tmp_path: Path) -> None:
    text = f"[checks.a]\nrun = [{PYTHON}]\n[checks.b]\nrun = ['?']"
    found = report(tmp_path, text, "a")
    assert (found.answer, found.reason, found.left_out) == ("pass", "1 of 2 checks passed", ("b",))


@pytest.mark.parametrize(
    "text",
    [
        "checks = 1",
        "[check.tests]\nrun = ['x']",
        "[checks]\nc = 1",
        "[checks.c]",
        "[checks.c]\nrun = 'pytest -q'",
        "[checks.c]\nrun = []",
        "[checks.c]\nrun = ['x', 1]",
        '[checks.c]\nrun = ["x", "a\\u0000b"]',
        "[checks.c]\nrun = ['x']\ntime = 5",
        "[checks.c]\nrun = ['x']\ntimeout = 0",
        "[checks.c]\nrun = ['x']\ntimeout = nan",
        "[checks.c]\nrun = ['x']\nnot_checked = [0]",
        "[checks.c]\nrun = ['x']\nkeep = 'DATABASE_URL'",
        "[checks.c]\nrun = ['x']\njson = ['x']",
        "[checks.c]\njson = ['x']\nschema = 'y'\nkeep = ['DATABASE_URL']",
        "[checks.c]\njson = ['x']",
        "[checks.c",
    ],
)
def test_a_mistake_in_the_settings_is_not_a_pass(tmp_path: Path, text: str) -> None:
    with pytest.raises(SettingsError):
        checks.load(settings(tmp_path, text))
    assert cli.main(["check", "--settings", str(tmp_path / "cognition.toml")]) == cli.NOT_CHECKED


def test_settings_from_the_input(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = settings(tmp_path, "this is not TOML")
    held = f"[checks.here]\nrun = [{json.dumps(sys.executable)}, '-c', 'open(\"seen\", \"w\")']"
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(held.encode())))
    assert cli.main(["check", "--stdin", "--settings", str(path)]) == cli.PASS
    assert (tmp_path / "seen").exists()  # it ran in the folder of the file


def test_the_command_line(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path, log = settings(tmp_path, command("print('oh no'); raise SystemExit(1)")), tmp_path / "log.jsonl"
    arguments = ["check", "--settings", str(path), "--log", str(log)]
    assert cli.main([*arguments, "--json"]) == cli.FAIL
    printed: dict[str, Any] = json.loads(capsys.readouterr().out)
    assert (printed["answer"], printed["checks"][0]["output"]) == ("fail", "oh no")
    assert [(event.kind, event.data) for event in events.read(log).events] == [("check", printed)]
    assert cli.main(arguments) == cli.FAIL
    assert "    oh no\nfail: c failed.\n" in capsys.readouterr().out
    assert cli.main([*arguments, "no-such-check"]) == cli.NOT_CHECKED


@pytest.mark.skipif(sys.platform == "win32", reason="the pipe is closed in another way there")
def test_a_report_that_nobody_reads_is_still_logged(tmp_path: Path) -> None:
    settings(tmp_path, command("raise SystemExit(1)"))
    ours, theirs = os.pipe()
    os.close(ours)
    line = [sys.executable, "-m", "agent_cognition", "check", "--log", "log"]
    done = subprocess.run(line, cwd=tmp_path, stdout=theirs, stderr=subprocess.PIPE)
    os.close(theirs)
    assert (done.returncode, done.stderr) == (cli.FAIL, b"")
    assert len(events.read(tmp_path / "log").events) == 1


@pytest.mark.skipif(sys.platform == "win32", reason="it needs a script that starts by itself")
def test_a_command_from_a_relative_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "tool").write_text("#!/bin/sh\n", encoding="utf-8")
    (tmp_path / "bin" / "tool").chmod(0o755)
    (tmp_path / "sub").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", "bin", prepend=os.pathsep)
    assert report(tmp_path / "sub", "[checks.c]\nrun = ['tool']").answer == "pass"


def test_a_command_that_can_not_be_stopped_is_said(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(process, "stop", lambda running: running.kill() or bool(running.wait() and False))
    found = report(tmp_path, command("import time; time.sleep(60)", "timeout = 0.5"))
    assert (found.answer, found.checks[0].reason) == ("not checked", "it still runs after 0.5 seconds")


def test_a_fault_of_our_own_is_not_an_answer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_: Any) -> None:
        raise RuntimeError("planted")

    monkeypatch.setattr(checks, "run", broken)
    assert cli.main(["check", "--settings", str(settings(tmp_path, ""))]) == cli.NOT_CHECKED


def test_a_log_that_can_not_be_written_does_not_change_the_answer(tmp_path: Path) -> None:
    path = settings(tmp_path, command("pass"))
    assert cli.main(["check", "--settings", str(path), "--log", str(tmp_path)]) == cli.PASS
