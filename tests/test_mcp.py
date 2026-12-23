import io
import json
import os
import queue
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from agent_cognition import mcp, schema

SETTINGS = f"""
[checks.good]
run = [{json.dumps(sys.executable)}, "-c", "print('fine')"]

[checks.bad]
run = [{json.dumps(sys.executable)}, "-c", "import sys; print('it is broken'); sys.exit(1)"]

[checks.slow]
run = [{json.dumps(sys.executable)}, "slow.py"]
"""
SLOW = "import time\nopen('begun', 'w').close()\ntime.sleep(2)\nopen('ended', 'w').close()\n"
META = {"io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientCapabilities": {}}


class Client:
    """Talks to a server that runs in a thread."""

    def __init__(self, folder: Path) -> None:
        said, self.said = os.pipe()
        heard, out = os.pipe()
        self.lines: queue.Queue[bytes] = queue.Queue()  # what it has said; an empty line is its end
        self.ear = threading.Thread(target=self._listen, args=(os.fdopen(heard, "rb"),))
        self.ear.start()
        self.server = mcp.Server(folder / "cognition.toml", os.fdopen(out, "wb"), folder / "log.jsonl")
        self.thread = threading.Thread(target=self._serve, args=(os.fdopen(said, "rb"),))
        self.thread.start()

    def _serve(self, said: io.BufferedReader) -> None:
        with said, self.server.out:
            self.server.serve(said)

    def _listen(self, heard: io.BufferedReader) -> None:
        with heard:
            for line in heard:
                self.lines.put(line)
        self.lines.put(b"")

    def say(self, line: bytes) -> None:
        os.write(self.said, line + b"\n")

    def ask(self, method: str, number: Any = 1, **params: Any) -> None:
        self.say(json.dumps({"jsonrpc": "2.0", "id": number, "method": method, "params": params}).encode())

    def hears(self) -> dict[str, Any]:
        line = self.lines.get(timeout=30)
        assert line, "the server has closed its side"
        found: dict[str, Any] = json.loads(line)
        assert found.pop("jsonrpc") == "2.0"
        return found

    def shake(self, revision: str = "2025-11-25") -> dict[str, Any]:
        self.ask("initialize", 0, protocolVersion=revision, capabilities={}, clientInfo={"name": "t", "version": "1"})
        self.say(b'{"jsonrpc": "2.0", "method": "notifications/initialized"}')
        result: dict[str, Any] = self.hears()["result"]
        return result

    def check(self, *names: str, number: Any = 1, **params: Any) -> None:
        self.ask("tools/call", number, name="check", arguments={"names": names} if names else {}, **params)

    def close(self) -> None:
        if self.thread.is_alive():
            os.close(self.said)
            self.thread.join(20)
        assert not self.thread.is_alive()
        self.ear.join(20)


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    (tmp_path / "cognition.toml").write_text(SETTINGS, encoding="utf-8")
    (tmp_path / "slow.py").write_text(SLOW, encoding="utf-8")
    return tmp_path


@pytest.fixture
def client(folder: Path) -> Iterator[Client]:
    one = Client(folder)
    yield one
    one.close()


def until(true: Callable[[], bool]) -> None:
    end = time.monotonic() + 20
    while not true():
        assert time.monotonic() < end
        time.sleep(0.01)


def text(answer: dict[str, Any]) -> str:
    (part,) = answer["result"]["content"]
    assert part["type"] == "text"
    return str(part["text"])


def test_a_client_of_the_newest_revision(client: Client) -> None:
    client.ask("server/discover", "a", _meta=META)
    found = client.hears()
    assert found["id"] == "a"
    assert found["result"]["supportedVersions"][0] == "2026-07-28"
    assert found["result"]["capabilities"] == {"tools": {}}
    client.ask("tools/list", 2, _meta=META)
    listed = client.hears()["result"]
    assert [tool["name"] for tool in listed["tools"]] == ["check"]
    client.check("good", number=3, _meta=META)
    done = client.hears()
    assert (done["id"], done["result"]["isError"]) == (3, False)
    assert "pass: 1 of 3 checks passed. Left out: bad, slow." in text(done)
    for result in (found["result"], listed, done["result"]):
        assert result["resultType"] == "complete"
        assert result["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "agent-cognition"
    for result in (found["result"], listed):
        assert result["ttlMs"] > 0
        assert result["cacheScope"] == "private"


def test_an_older_client(client: Client) -> None:
    found = client.shake("2025-06-18")
    assert found["protocolVersion"] == "2025-06-18"
    assert found["serverInfo"]["name"] == "agent-cognition"
    client.ask("ping")
    assert client.hears() == {"id": 1, "result": {}}
    client.ask("tools/list", 2)
    assert list(client.hears()["result"]) == ["tools"]
    client.check("bad", number=3)
    done = client.hears()
    assert list(done["result"]) == ["content", "isError"]
    assert not done["result"]["isError"]  # the tool did its work, and the work that it looked at is wrong
    assert "it is broken" in text(done)
    assert "fail: bad failed." in text(done)


@pytest.mark.parametrize(
    ("wanted", "agreed"),
    [
        ("2024-11-05", "2024-11-05"),
        ("2025-03-26", "2025-03-26"),
        ("2025-01-01", "2024-11-05"),
        ("2025-11-25", "2025-11-25"),
        ("2099-01-01", "2025-11-25"),
        ("2001-01-01", "2025-11-25"),
        (None, "2025-11-25"),
    ],
)
def test_which_older_revision_is_agreed(client: Client, wanted: Any, agreed: str) -> None:
    assert client.shake(wanted)["protocolVersion"] == agreed


def test_several_messages_at_once(client: Client) -> None:
    client.shake("2025-03-26")
    notice = {"method": "notifications/cancelled", "params": {"requestId": 9}}
    call = {"id": 2, "method": "tools/call", "params": {"name": "check", "arguments": {"names": ["good"]}}}
    client.say(json.dumps([{"id": 1, "method": "ping"}, notice, call, [], {"id": 3, "method": "ping"}]).encode())
    heard = [client.hears() for _ in range(4)]
    assert [one["id"] for one in heard if "result" in one] == [1, 3, 2]
    assert [one["error"]["code"] for one in heard if "error" in one] == [-32600]
    client.say(b"[]")
    assert client.hears()["error"]["code"] == -32600
    client.shake("2025-06-18")  # from this one on, a line holds one message
    client.say(b'[{"id": 1, "method": "ping"}]')
    assert client.hears()["error"]["code"] == -32600


def test_both_kinds_of_client_at_once(client: Client) -> None:
    client.shake()
    client.ask("tools/list", 1)
    client.ask("tools/list", 2, _meta=META)
    assert "resultType" not in client.hears()["result"]
    assert "resultType" in client.hears()["result"]


@pytest.mark.parametrize(
    ("line", "code", "number"),
    [
        (b"{", -32700, None),
        (b'{"id": 1, "id": 2, "method": "ping"}', -32700, None),
        (b"\xff", -32700, None),
        (b"[]", -32600, None),
        (b'{"id": 1}', -32600, None),
        (b'{"id": null, "method": "ping"}', -32600, None),
        (b'{"id": true, "method": "ping"}', -32600, None),
        (b'{"id": 1.5, "method": "ping"}', -32600, None),
        (b'{"id": 1, "method": "ping", "params": []}', -32602, 1),
        (b'{"id": 1, "method": "resources/list"}', -32601, 1),
        (b'{"id": 1, "method": "server/discover"}', -32601, 1),
        (b'{"id": 1, "method": "tools/call"}', -32602, 1),
        (b'{"id": 1, "method": "tools/call", "params": {"name": "rm"}}', -32602, 1),
    ],
)
def test_a_wrong_message(client: Client, line: bytes, code: int, number: int | None) -> None:
    client.shake()
    client.say(line)
    found = client.hears()
    assert (found["error"]["code"], found.get("id", None)) == (code, number)
    assert ("id" in found) == (number is not None)
    client.ask("ping", "after")
    assert client.hears()["id"] == "after"


def test_what_the_newest_revision_refuses(client: Client) -> None:
    client.ask("tools/list")  # neither a revision nor a handshake
    assert client.hears()["error"]["code"] == -32602
    client.ask("tools/list", _meta={**META, "io.modelcontextprotocol/protocolVersion": "1900-01-01"})
    error = client.hears()["error"]
    assert (error["code"], error["data"]["requested"]) == (-32022, "1900-01-01")
    assert "2026-07-28" in error["data"]["supported"]
    client.ask("tools/list", _meta={"io.modelcontextprotocol/protocolVersion": "2026-07-28"})
    assert client.hears()["error"]["code"] == -32602
    for method in ("ping", "initialize"):
        client.ask(method, _meta=META)
        assert client.hears()["error"]["code"] == -32601


def test_a_notification_gets_no_answer(client: Client) -> None:
    client.shake()
    for method in ("notifications/initialized", "tools/list", "nonsense"):
        client.say(json.dumps({"jsonrpc": "2.0", "method": method}).encode())
    numbers: tuple[Any, ...] = (1, "x", None, [], {})
    for number in numbers:
        client.say(json.dumps({"method": "notifications/cancelled", "params": {"requestId": number}}).encode())
    client.say(b'{"method": "notifications/cancelled", "params": []}')
    client.say(b"")
    client.ask("ping", 7)
    assert client.hears()["id"] == 7


def test_the_tool_names_the_checks(client: Client) -> None:
    client.shake()
    client.ask("tools/list")
    takes = client.hears()["result"]["tools"][0]["inputSchema"]
    assert schema.problems({"names": ["good", "slow"]}, takes) == []
    assert takes["properties"]["names"]["items"]["enum"] == ["good", "bad", "slow"]
    wrong: tuple[Any, ...] = ({"names": ["other"]}, {"names": "good"}, {"name": ["good"]}, [])
    for arguments in wrong:
        client.ask("tools/call", name="check", arguments=arguments)
        found = client.hears()["result"]
        assert found["isError"]
    client.ask("tools/call", name="check", arguments={"names": ["other", "--json"]})
    assert '"other" is not one of "good", "bad", "slow"' in text(client.hears())


def test_all_checks_run_without_names(client: Client, folder: Path) -> None:
    client.shake()
    client.ask("tools/call", name="check")
    said = text(client.hears())
    assert said.endswith("fail: bad failed.")
    assert (folder / "ended").exists()
    assert (folder / "log.jsonl").read_text(encoding="utf-8").count('"check"') == 1


@pytest.mark.parametrize("before", ["", None, "[checks.good]\nrun = 1\n"])
def test_settings_that_prove_nothing(tmp_path: Path, before: str | None) -> None:
    if before is not None:
        (tmp_path / "cognition.toml").write_text(before, encoding="utf-8")
    client = Client(tmp_path)
    client.shake()
    client.ask("tools/list")
    assert "enum" not in client.hears()["result"]["tools"][0]["inputSchema"]["properties"]["names"]["items"]
    client.check()
    assert "not checked: " in text(client.hears())
    for name in ("--help", "a\0b", "\ud800"):  # any name is let through as long as none is known
        client.check(name)
        assert "not checked: " in text(client.hears())
    client.close()


@pytest.mark.parametrize("change", ["other", "gone"])
def test_an_agent_cant_change_what_proves_its_work(client: Client, folder: Path, change: str) -> None:
    client.shake()
    if change == "gone":
        (folder / "cognition.toml").unlink()
    else:
        (folder / "cognition.toml").write_text(SETTINGS.replace("sys.exit(1)", "sys.exit(0)"), encoding="utf-8")
    client.check("bad")
    assert text(client.hears()).startswith("not checked: cognition.toml has changed")
    (folder / "cognition.toml").write_text(SETTINGS, encoding="utf-8")
    client.check("bad")
    assert text(client.hears()).startswith("not checked: cognition.toml has changed")  # only a new start helps


def test_settings_that_change_while_the_checks_run(tmp_path: Path) -> None:
    run = json.dumps([sys.executable, "-c", "open('cognition.toml', 'a').write('#')"])
    before = f"[checks.sly]\nrun = {run}\n"
    (tmp_path / "cognition.toml").write_text(before, encoding="utf-8")
    client = Client(tmp_path)
    client.shake()
    for _ in range(2):
        client.check()
        assert text(client.hears()).startswith("not checked: cognition.toml has changed")
        (tmp_path / "cognition.toml").write_text(before, encoding="utf-8")
    client.close()


def test_the_checks_go_by_what_the_settings_held(client: Client, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client.server, "_differs", lambda: False)  # as if they were put back before each look
    (folder / "cognition.toml").write_text(SETTINGS.replace("sys.exit(1)", "sys.exit(0)"), encoding="utf-8")
    client.shake()
    client.check("bad")
    assert "fail: bad failed" in text(client.hears())


def test_settings_that_come_later(tmp_path: Path) -> None:
    client = Client(tmp_path)
    client.shake()
    client.check()
    assert text(client.hears()).startswith("not checked: there was no cognition.toml")
    (tmp_path / "cognition.toml").write_text(SETTINGS, encoding="utf-8")
    client.check("good")
    assert text(client.hears()).startswith("not checked: cognition.toml has changed")
    client.close()


def test_a_file_of_the_project_is_not_taken_for_a_part_of_python(folder: Path) -> None:
    for name in ("argparse.py", "json.py"):
        (folder / name).write_text("raise SystemExit('wrong')", encoding="utf-8")
    said = json.dumps({"id": 1, "method": "tools/call", "params": {"name": "check", "_meta": META}})
    command = [sys.executable, "-P", "-m", "agent_cognition", "mcp"]
    with subprocess.Popen(command, cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as server:
        assert server.stdin
        assert server.stdout
        server.stdin.write(said.encode() + b"\n")
        server.stdin.flush()
        assert "fail: bad failed." in text(json.loads(server.stdout.readline()))
        server.stdin.close()
        assert server.stdout.read() == b""
    assert server.returncode == 0


def test_a_long_check_shows_that_it_still_runs(client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mcp, "WAIT", 0.2)
    client.shake()
    client.check("slow", _meta={"progressToken": "t"})
    seen = []
    while "result" not in (found := client.hears()):
        assert found["method"] == "notifications/progress"
        assert found["params"]["progressToken"] == "t"
        seen.append(found["params"]["progress"])
    assert len(seen) > 2
    assert seen == sorted(set(seen))
    client.check("slow", _meta={"progressToken": True})  # not a token
    assert "result" in client.hears()


def test_a_call_that_waits_for_another_gets_signs_too(client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mcp, "WAIT", 0.2)
    client.shake()
    client.check("slow", number="a", _meta={"progressToken": "first"})
    client.check("good", number="b", _meta={"progressToken": "second"})
    seen: dict[str, list[dict[str, Any]]] = {"first": [], "second": []}
    while "result" not in (found := client.hears()):
        seen[found["params"]["progressToken"]].append(found["params"])
    assert {one["message"] for one in seen["first"]} == {"the checks still run"}
    assert {one["message"] for one in seen["second"]} == {"it waits for an earlier call"}
    while "result" not in (found := client.hears()):
        seen["second"].append(found["params"])
    assert all([one["progress"] for one in some] == sorted({one["progress"] for one in some}) for some in seen.values())


def test_a_call_that_nobody_waits_for(client: Client, folder: Path) -> None:
    client.shake()
    client.check("slow", number="a")
    client.check("bad", number="b")
    client.check("good", number="c")
    until((folder / "begun").exists)
    client.check("good", number="a")
    assert client.hears()["error"]["code"] == -32600  # that id waits for an answer
    for number in ("a", "b"):
        client.say(json.dumps({"method": "notifications/cancelled", "params": {"requestId": number}}).encode())
    client.check("good", number="a")
    assert [client.hears()["id"], client.hears()["id"]] == ["c", "a"]
    time.sleep(2)
    assert not (folder / "ended").exists()


def test_the_checks_get_time_to_stop_their_command(
    client: Client, folder: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(mcp, "WAIT", 0.001)  # so that it looks at once whether they have ended
    client.shake()
    client.check("slow")
    until((folder / "begun").exists)
    work = client.server.open[1].work
    assert work
    client.say(b'{"method": "notifications/cancelled", "params": {"requestId": 1}}')
    client.check("good", number=2)
    assert "pass: " in text(client.hears())
    assert work.returncode == (1 if sys.platform == "win32" else 2)  # it ended by itself, and was not killed
    assert capfd.readouterr().err == ""
    time.sleep(2)
    assert not (folder / "ended").exists()


def test_checks_that_do_not_end(
    client: Client, folder: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(mcp, "WAIT", 0.1)
    monkeypatch.setattr(mcp, "GRACE", 0.2)
    monkeypatch.setattr(mcp, "_end", lambda work: None)
    (folder / "slow.py").write_text(SLOW.replace("sleep(2)", "sleep(4)"), encoding="utf-8")
    client.shake()
    client.check("slow")
    until((folder / "begun").exists)
    work = client.server.open[1].work
    assert work
    client.say(b'{"method": "notifications/cancelled", "params": {"requestId": 1}}')
    client.check("good", number=2)
    assert "pass: " in text(client.hears())
    assert work.returncode == (1 if sys.platform == "win32" else -9)
    assert "what they ran may still run" in capfd.readouterr().err
    until((folder / "ended").exists)  # as it does here


def test_the_checks_end_with_the_client(client: Client, folder: Path) -> None:
    client.shake()
    client.check("slow")
    client.check("slow", number=2)
    until((folder / "begun").exists)
    client.close()
    assert client.lines.get(timeout=30) == b""  # and nothing before it
    time.sleep(2)
    assert not (folder / "ended").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows can't ask a program to end")
def test_the_checks_end_with_the_server(folder: Path) -> None:
    said = json.dumps({"id": 1, "method": "tools/call", "params": {"name": "check", "_meta": META}})
    command = [sys.executable, "-m", "agent_cognition", "mcp"]
    pipe = subprocess.PIPE
    with subprocess.Popen(command, cwd=folder, stdin=pipe, stdout=pipe, stderr=pipe) as server:
        assert server.stdin
        server.stdin.write(said.encode() + b"\n")
        server.stdin.flush()
        until((folder / "begun").exists)
        server.terminate()
        assert server.wait(20) == 2
    time.sleep(2)
    assert not (folder / "ended").exists()


def test_checks_that_break(client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    client.shake()
    monkeypatch.setattr(sys, "executable", str(client.server.settings))  # no program
    client.check("good")
    found = client.hears()
    assert found["result"]["isError"]
    assert text(found).startswith("not checked: the checks did not run: ")
    monkeypatch.undo()
    monkeypatch.setattr(mcp, "__package__", "nothing_has_this_name")
    client.check("good")
    found = client.hears()
    assert found["result"]["isError"]
    assert text(found).endswith("not checked: the checks broke off with exit code 1")


def test_an_exit_code_that_means_nothing(client: Client, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (folder / "odd").mkdir()
    (folder / "odd/__main__.py").write_text("print('None: fine')\nraise SystemExit(3)", encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(folder))
    monkeypatch.setattr(mcp, "__package__", "odd")
    client.shake()
    client.check()
    found = client.hears()
    assert found["result"]["isError"]
    assert text(found) == "None: fine\nnot checked: the checks broke off with exit code 3"


def test_no_checks_go_on_after_a_mistake(client: Client, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_: Any) -> None:
        until((folder / "begun").exists)
        raise RuntimeError("nobody thought of this")

    monkeypatch.setattr(mcp, "WAIT", 0.1)
    monkeypatch.setattr(client.server, "_still", fail)
    client.shake()
    client.check("slow")
    assert text(client.hears()) == "not checked: the checks did not run: nobody thought of this"
    time.sleep(2)
    assert not (folder / "ended").exists()


def test_later_calls_are_answered_whatever_went_wrong(client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail() -> bool:
        raise RuntimeError("nobody thought of this")

    client.shake()
    with monkeypatch.context() as patch:
        patch.setattr(client.server, "_differs", fail)
        client.check()
        assert text(client.hears()) == "not checked: the checks did not run: nobody thought of this"
    client.check("good")
    assert "pass: " in text(client.hears())
