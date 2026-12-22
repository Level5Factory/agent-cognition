"""The event log: a file of JSON lines that is only ever added to.

Each line is one event, as schemas/event.json describes it.  Several runs, and several processes, may share a log.
"""

import json
import os
import secrets
import sys
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from functools import reduce
from io import FileIO
from pathlib import Path
from typing import Any, TypeVar

from agent_cognition import schema

CUT = b"#cut"  # ends a line that a crash cut short; no event can end like this
PATIENCE = 30.0  # seconds to wait for another process that is writing
S = TypeVar("S")


class LogError(ValueError):
    """The log is damaged or busy, or what should be added is no event."""


@dataclass(frozen=True)
class Event:
    v: int
    run: str
    seq: int
    at: str
    kind: str
    data: dict[str, Any]


@dataclass
class Log:
    events: list[Event] = field(default_factory=list)
    cut: list[int] = field(default_factory=list)  # the numbers of the lines that a crash cut short


def read(path: str | os.PathLike[str]) -> Log:
    """Read a whole log.  A line that a crash cut short is left out and reported; any other damage is a LogError."""
    log = Log()
    lines, tail = _split(Path(path).read_bytes())
    _take(lines, 1, {}, log)
    if tail:
        log.cut.append(len(lines) + 1)
    return log


def replay(events: Iterable[Event], step: Callable[[S, Event], S], start: S) -> S:
    """Compute a state from the events alone, one after the other."""
    return reduce(step, events, start)


class Writer:
    """Adds the events of one run to a log, and shows each one to those who watch."""

    def __init__(
        self, path: str | os.PathLike[str], run: str | None = None, watch: Iterable[Callable[[Event], object]] = ()
    ) -> None:
        self.path = Path(path)
        self.run = run or secrets.token_hex(8)
        self.watch = tuple(watch)
        self._end = 0  # how much of the log was read, always whole lines
        self._lines = 0
        self._numbers: dict[str, int] = {}

    def add(self, kind: str, data: dict[str, Any]) -> Event:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Without a buffer, so that nothing is written after the lock.
        with open(self.path, "a+b", buffering=0, opener=_own) as file, locked(file, "the log"):
            if file.seek(0, os.SEEK_END) < self._end:
                raise LogError(f"{self.path} was shortened, and a log is only ever added to")
            file.seek(self._end)
            new = file.read()
            lines, tail = _split(new)
            numbers = dict(self._numbers)
            _take(lines, self._lines + 1, numbers, Log())
            at = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
            line = _written(Event(1, self.run, numbers.get(self.run, 0) + 1, at, kind, data))
            event = _event(line)  # what a reader will find, checked before it is in the log
            added = (CUT + b"\n" if tail else b"") + line + b"\n"
            rest = memoryview(added)
            while rest:
                rest = rest[file.write(rest) :]
            self._end += len(new) + len(added)
            self._lines += len(lines) + added.count(b"\n")
            self._numbers = numbers | {self.run: event.seq}
        for look in self.watch:
            look(event)
        return event


def _own(path: str, flags: int) -> int:
    """A new log is for whoever makes it: it holds what an agent read, also from files that others can't open."""
    return os.open(path, flags, 0o600)


def _split(data: bytes) -> tuple[list[bytes], bytes]:
    """The whole lines, and what follows the last of them."""
    *lines, tail = data.split(b"\n")
    return lines, tail


def _take(lines: list[bytes], first: int, numbers: dict[str, int], log: Log) -> None:
    """Add the lines to the log, and keep the last number of each run."""
    for place, line in enumerate(lines, first):
        if line.endswith(CUT):
            log.cut.append(place)
            continue
        try:
            event = _event(line)
        except LogError as error:
            raise LogError(f"line {place}: {error}") from None
        expected = numbers.get(event.run, 0) + 1
        if event.seq != expected:
            raise LogError(f"line {place}: run {event.run} goes on with {event.seq}, not {expected}")
        numbers[event.run] = expected
        log.events.append(event)


def _written(event: Event) -> bytes:
    try:
        text = json.dumps(asdict(event), ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    except (TypeError, ValueError, RecursionError) as error:
        raise LogError(f"the data can't be written as JSON: {error}") from None
    return text.encode("utf-8", "backslashreplace")


def _event(line: bytes) -> Event:
    try:
        found = schema.parse(line)
    except ValueError as error:
        raise LogError(f"it is not JSON: {error}") from None
    if wrong := schema.problems(found, schema.published("event")):
        raise LogError(f"it is no event: {'; '.join(wrong)}")
    return Event(**found)


@contextmanager
def locked(file: FileIO, name: str) -> Iterator[None]:
    """Let one process at a time write.  A process that ends, however it ends, lets go of the lock."""
    until = time.monotonic() + PATIENCE
    while not _lock(file):
        if time.monotonic() > until:
            raise LogError(f"another process has held {name} for {PATIENCE:.0f} seconds")
        time.sleep(0.01)
    try:
        yield
    finally:
        _unlock(file)


if sys.platform == "win32":
    import msvcrt

    PLACE = 0x7FFFFFFF  # Windows locks bytes, and nobody can read those: this one is far behind the text

    def _lock(file: FileIO) -> bool:
        file.seek(PLACE)
        try:
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True

    def _unlock(file: FileIO) -> None:
        file.seek(PLACE)
        msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _lock(file: FileIO) -> bool:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True

    def _unlock(file: FileIO) -> None:
        fcntl.flock(file, fcntl.LOCK_UN)
