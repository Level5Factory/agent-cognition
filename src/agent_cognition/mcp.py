"""Offers `check` to every agent that speaks the Model Context Protocol, over the standard input and output.

It knows the revision 2026-07-28, in which each request stands alone, and older ones, which begin with `initialize`.
"""

import contextlib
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
OLDER = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
BATCHES = "2025-03-26"  # the only one in which a client may send several messages at once; each gets its own answer
META = "io.modelcontextprotocol/"
SELF = {"name": "agent-cognition", "version": __version__}
KEPT = {"ttlMs": 300_000, "cacheScope": "private"}  # how long a client may keep a list, and for whom
WAIT = 10.0  # seconds between two signs of life while the checks run
GRACE = 20.0  # seconds that `check` has to stop its command and to end, once nobody waits for it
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
    began: float = field(default_factory=time.monotonic, init=False)
    work: subprocess.Popen[bytes] | None = field(default=None, init=False)
    dropped: float | None = field(default=None, init=False)  # when nobody waited for it any more


class Server:
    """Answers one client.  The checks run one call after the other, because they share the project's folder."""

    def __init__(self, settings: Path, out: IO[bytes], log: Path | None = None) -> None:
        self.settings = settings
        self.out = out
        self.log = log
        self.held = _held(settings)  # what the checks go by, whatever becomes of the file
        self.changed = False
        self.tool = _tool(settings, self.held)
        self.agreed = ""  # the revision, if the client began with `initialize`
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
        try:
            message = schema.parse(line)
        except ValueError as error:
            self._say({"error": _Refused(UNREADABLE, f"this is not JSON: {error}").error})
            return
        many = self.agreed == BATCHES and isinstance(message, list) and message
        for one in many or [message]:
            self._take(one)

    def _take(self, message: Any) -> None:
        about: dict[str, Any] = {}
        try:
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
            self._result(number, self._welcome(given.get("protocolVersion")), False)
            return
        elif not self.agreed:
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
        self.agreed = next((one for one in OLDER if isinstance(wanted, str) and one <= wanted), OLDER[0])
        return {"protocolVersion": self.agreed, "capabilities": {"tools": {}}, "serverInfo": SELF, "instructions": USE}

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
                call.dropped = time.monotonic()
                if call.work:
                    _end(call.work)

    def _work(self) -> None:
        while call := self.waiting.get():
            try:
                result = self._prove(call)
            except Exception as error:  # such as a name with a sign that no command takes; later calls need this thread
                result = _text(f"not checked: the checks did not run: {error}", failed=True)
                if call.work and call.work.poll() is None:  # or it would run beside those of the next call
                    _end(call.work)
                    with contextlib.suppress(subprocess.TimeoutExpired):
                        call.work.wait(GRACE)
                    call.work.kill()
            with self.lock:
                if call.dropped is None:
                    del self.open[call.number]
                    self._result(call.number, result, call.alone)

    def _prove(self, call: _Call) -> dict[str, Any]:
        """Run `check` in a process of its own, which can be stopped with all that it started."""
        if self._differs():
            return _text(CHANGED.format(self.settings.name))
        if self.held is None:
            return _text(f"not checked: there was no {self.settings.name} that could be read when this server began")
        command = [sys.executable, "-P", "-X", "utf8", "-m", __package__, "check", "--stdin"]
        command += ["--settings", str(self.settings), *(["--log", str(self.log)] if self.log else [])]
        with tempfile.TemporaryFile() as told, tempfile.TemporaryFile() as file:
            told.write(self.held)
            told.seek(0)
            with self.lock:
                if call.dropped is not None:
                    return {}
                call.work = work = subprocess.Popen(
                    [*command, "--", *call.names], stdin=told, stdout=file, stderr=subprocess.STDOUT
                )
            while True:
                with contextlib.suppress(subprocess.TimeoutExpired):
                    code = work.wait(WAIT)
                    break
                self._still(call, work)
            file.seek(0)
            text = file.read().decode("utf-8", "replace").replace("\r\n", "\n").strip()
        if self._differs():
            return _text(CHANGED.format(self.settings.name))
        if code in ANSWERS and re.search(f"^{ANSWERS[code]}: ", text, re.MULTILINE):
            return _text(text)
        # Python ends with 1 too, such as when it finds no program
        return _text(f"{text}\nnot checked: the checks broke off with exit code {code}".strip(), failed=True)

    def _differs(self) -> bool:
        """Whether the settings have ever been seen to change.  Only a new start makes up for that."""
        self.changed = self.changed or _held(self.settings) != self.held
        return self.changed

    def _still(self, running: _Call, work: subprocess.Popen[bytes]) -> None:
        """Tell the client that no call is forgotten, also those that wait for this one.  Many wait longer then."""
        now = time.monotonic()
        with self.lock:
            if running.dropped is not None and now - running.dropped > GRACE:
                work.kill()
                with contextlib.suppress(OSError, ValueError):  # nobody reads it
                    print("the checks did not end when they were stopped; what they ran may still run", file=sys.stderr)
            for call in self.open.values():
                if call.token is not None:
                    message = "the checks still run" if call is running else "it waits for an earlier call"
                    about = {"progressToken": call.token, "progress": round(now - call.began, 1), "message": message}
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


def _tool(settings: Path, held: bytes | None) -> dict[str, Any]:
    """The tool as a client sees it, with the names of the checks if the settings can be read."""
    one: dict[str, Any] = {"type": "string"}
    with contextlib.suppress(SettingsError):  # the call says what is wrong with them
        if known := [check.name for check in checks.load(settings, held or b"")]:
            one["enum"] = known
    names = {"type": "array", "items": one, "description": "Only these checks; without it, all of them."}
    takes = {"type": "object", "properties": {"names": names}, "additionalProperties": False}
    return {"name": "check", "title": "Check the work", "description": SAYS, "inputSchema": takes}


def _held(settings: Path) -> bytes | None:
    try:
        return settings.read_bytes()
    except OSError:
        return None


def _text(text: str, failed: bool = False) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": failed}


def _end(work: subprocess.Popen[bytes]) -> None:
    """Stop `check` and the command that it runs.  Only on Windows can that be done from outside."""
    if sys.platform == "win32":
        process.stop(work)
    else:
        work.terminate()  # it stops its command first
