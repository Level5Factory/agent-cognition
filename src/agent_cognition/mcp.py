"""Offers `check` to every agent that speaks the Model Context Protocol, over the standard input and output.

It knows the revision 2026-07-28, in which each request stands alone, and older ones, which begin with `initialize`.
"""

import contextlib
import hashlib
import json
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

from agent_cognition import __version__, checks, process, schema
from agent_cognition.settings import SettingsError

ALONE = "2026-07-28"
OLDER = ("2025-11-25", "2025-06-18", "2024-11-05")
META = "io.modelcontextprotocol/"
SELF = {"name": "agent-cognition", "version": __version__}
KEPT = {"ttlMs": 300_000, "cacheScope": "private"}  # how long a client may keep a list, and for whom
WAIT = 10.0  # seconds between two signs of life while the checks run
UNREADABLE, NO_REQUEST, NO_METHOD, WRONG, NO_REVISION = -32700, -32600, -32601, -32602, -32022
ANSWERS = {0: "pass", 1: "fail", 2: "not checked"}  # by the exit code of `check`; only the report begins a line so
USE = "Before you say that work is done, call `check` and mend what fails. What was not checked has not passed."
SAYS = """Runs the project's own tests, compilers and schemas, and answers pass, fail or not checked, with the output \
of what did not pass. Call it before you say that work is done."""
CHANGED = """not checked: {} has changed since this server began. What proves the work is for a person to decide, so \
ask them to look at the change and to start the server again."""


class _Refused(Exception):
    """A request that gets an error instead of a result."""

    def __init__(self, code: int, message: str, **data: Any) -> None:
        super().__init__(message)
        self.error = {"code": code, "message": message, **({"data": data} if data else {})}


@dataclass(eq=False)
class _Call:
    """A call of the tool that has no answer yet."""

    number: str | int
    names: list[str]
    token: str | int | None  # given by a client that wants signs of life
    alone: bool  # it came in the newest revision
    work: subprocess.Popen[bytes] | None = field(default=None, init=False)
    dropped: bool = field(default=False, init=False)


class Server:
    """Answers one client.  The checks run one call after the other, because they share the project's folder."""

    def __init__(self, settings: Path, out: IO[bytes], log: Path | None = None) -> None:
        self.settings = settings
        self.out = out
        self.log = log
        self.known = _digest(settings)
        self.tool = _tool(settings)
        self.shaken = False  # the client began with `initialize`
        self.open: dict[str | int, _Call] = {}
        self.waiting: queue.SimpleQueue[_Call | None] = queue.SimpleQueue()
        self.lock = threading.RLock()  # held to write, and to change what is open

    def serve(self, said: IO[bytes]) -> None:
        """Answer until the client closes its side.  Checks that still run are stopped then."""
        worker = threading.Thread(target=self._work)
        worker.start()
        try:
            for line in said:
                if line.strip():
                    self._hear(line)
        finally:
            with self.lock:
                for number in list(self.open):
                    self._drop(number)
            self.waiting.put(None)
            worker.join()

    def _hear(self, line: bytes) -> None:
        about: dict[str, Any] = {}
        try:
            try:
                message = schema.parse(line)
            except ValueError as error:
                raise _Refused(UNREADABLE, f"this is not JSON: {error}") from None
            if not isinstance(message, dict) or not isinstance(message.get("method"), str):
                raise _Refused(NO_REQUEST, "a message must be an object with a method")
            method, given = message["method"], message.get("params", {})
            if "id" not in message:
                if method == "notifications/cancelled" and isinstance(given, dict):
                    self._drop(given.get("requestId"))
                return
            if type(message["id"]) not in (str, int):
                raise _Refused(NO_REQUEST, "an id must be a text or a whole number")
            about = {"id": message["id"]}
            if not isinstance(given, dict):
                raise _Refused(WRONG, "'params' must be an object")
            self._answer(message["id"], method, given)
        except _Refused as refused:
            self._say({**about, "error": refused.error})

    def _answer(self, number: str | int, method: str, given: Mapping[str, Any]) -> None:
        meta = given.get("_meta")
        meta = meta if isinstance(meta, dict) else {}
        alone = f"{META}protocolVersion" in meta
        if alone:
            _agree(meta)
        elif method == "initialize":
            self.shaken = True
            self._result(number, self._welcome(given.get("protocolVersion")), False)
            return
        elif not self.shaken:
            raise _Refused(WRONG, f"_meta must hold '{META}protocolVersion', unless the client begins with initialize")
        if method == "server/discover" and alone:
            offer = {"supportedVersions": [ALONE, *OLDER], "capabilities": {"tools": {}}, "instructions": USE}
            self._result(number, {**offer, **KEPT}, True)
        elif method == "ping" and not alone:
            self._result(number, {}, False)
        elif method == "tools/list":
            self._result(number, {"tools": [self.tool], **(KEPT if alone else {})}, alone)
        elif method == "tools/call":
            self._call(number, given, meta.get("progressToken"), alone)
        else:
            raise _Refused(NO_METHOD, f"there is no method {method!r}")

    def _welcome(self, wanted: Any) -> dict[str, Any]:
        """What `initialize` gets: the newest revision that is no newer than the client's, or the newest of all."""
        agreed = next((one for one in OLDER if isinstance(wanted, str) and one <= wanted), OLDER[0])
        return {"protocolVersion": agreed, "capabilities": {"tools": {}}, "serverInfo": SELF, "instructions": USE}

    def _call(self, number: str | int, given: Mapping[str, Any], token: Any, alone: bool) -> None:
        if given.get("name") != self.tool["name"]:
            raise _Refused(WRONG, f"Unknown tool: {given.get('name')}")
        arguments = {} if given.get("arguments") is None else given["arguments"]
        if wrong := schema.problems(arguments, self.tool["inputSchema"]):
            self._result(number, _text("\n".join(wrong), failed=True), alone)
            return
        call = _Call(number, arguments.get("names", []), token if type(token) in (str, int) else None, alone)
        with self.lock:
            if number in self.open:
                raise _Refused(NO_REQUEST, f"the request {number!r} has no answer yet, so its id can't be used again")
            self.open[number] = call
        self.waiting.put(call)

    def _drop(self, number: Any) -> None:
        """Forget a call that nobody waits for any more, and stop its checks."""
        with self.lock:
            call = self.open.pop(number, None) if type(number) in (str, int) else None
            if call:
                call.dropped = True
                if call.work:
                    _end(call.work)

    def _work(self) -> None:
        while call := self.waiting.get():
            try:
                result = self._prove(call)
            except (OSError, ValueError) as error:  # a name can hold a sign that no command takes
                result = _text(f"not checked: the checks did not start: {error}", failed=True)
            with self.lock:
                if not call.dropped:
                    del self.open[call.number]
                    self._result(call.number, result, call.alone)

    def _prove(self, call: _Call) -> dict[str, Any]:
        """Run `check` in a process of its own, which can be stopped with all that it started."""
        if _digest(self.settings) != self.known:
            return _text(CHANGED.format(self.settings.name))
        command = [sys.executable, "-P", "-X", "utf8", "-m", __package__, "check", "--settings", str(self.settings)]
        command += ["--log", str(self.log)] if self.log else []
        with tempfile.TemporaryFile() as file:
            with self.lock:
                if call.dropped:
                    return {}
                call.work = work = subprocess.Popen(
                    [*command, "--", *call.names], stdin=subprocess.DEVNULL, stdout=file, stderr=subprocess.STDOUT
                )
            began = time.monotonic()
            while True:
                with contextlib.suppress(subprocess.TimeoutExpired):
                    code = work.wait(WAIT)
                    break
                self._still(call, time.monotonic() - began)
            file.seek(0)
            text = file.read().decode("utf-8", "replace").replace("\r\n", "\n").strip()
        if _digest(self.settings) != self.known:  # nobody can tell which of the two was read
            return _text(CHANGED.format(self.settings.name))
        if re.search(f"^{ANSWERS.get(code)}: ", text, re.MULTILINE):  # Python ends with 1 too if it finds no program
            return _text(text)
        return _text(f"{text}\nnot checked: the checks broke off with exit code {code}".strip(), failed=True)

    def _still(self, call: _Call, seconds: float) -> None:
        """Tell the client that the checks still run.  Many wait longer then."""
        with self.lock:
            if call.dropped and call.work:
                call.work.kill()  # it was asked to end long ago
            elif call.token is not None:
                about = {"progressToken": call.token, "progress": round(seconds, 1), "message": "the checks still run"}
                self._say({"method": "notifications/progress", "params": about})

    def _result(self, number: str | int, result: Mapping[str, Any], alone: bool) -> None:
        about = {"resultType": "complete", "_meta": {f"{META}serverInfo": SELF}} if alone else {}
        self._say({"id": number, "result": {**about, **result}})

    def _say(self, message: Mapping[str, Any]) -> None:
        line = json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n"
        with self.lock, contextlib.suppress(OSError):  # the client is gone, so its side closes too
            self.out.write(line)
            self.out.flush()


def _agree(meta: Mapping[str, Any]) -> None:
    wanted = meta[f"{META}protocolVersion"]
    if wanted != ALONE:
        raise _Refused(NO_REVISION, "Unsupported protocol version", supported=[ALONE, *OLDER], requested=wanted)
    if not isinstance(meta.get(f"{META}clientCapabilities"), dict):
        raise _Refused(WRONG, f"_meta must hold '{META}clientCapabilities', an object")


def _tool(settings: Path) -> dict[str, Any]:
    """The tool as a client sees it, with the names of the checks if the settings can be read."""
    one: dict[str, Any] = {"type": "string"}
    with contextlib.suppress(SettingsError):  # the call says what is wrong with them
        if known := [check.name for check in checks.load(settings)]:
            one["enum"] = known
    names = {"type": "array", "items": one, "description": "Only these checks; without it, all of them."}
    takes = {"type": "object", "properties": {"names": names}, "additionalProperties": False}
    return {"name": "check", "title": "Check the work", "description": SAYS, "inputSchema": takes}


def _digest(settings: Path) -> str:
    try:
        return hashlib.sha256(settings.read_bytes()).hexdigest()
    except OSError:
        return ""


def _text(text: str, failed: bool = False) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": failed}


def _end(work: subprocess.Popen[bytes]) -> None:
    """Stop `check` and the command that it runs.  Only on Windows can that be done from outside."""
    if sys.platform == "win32":
        process.stop(work)
    else:
        work.terminate()  # it stops its command first
