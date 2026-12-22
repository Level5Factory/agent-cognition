import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from agent_cognition.events import Event, LogError, Writer, read, replay


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "logs" / "run.jsonl"


def test_what_is_added_is_read_back(path: Path) -> None:
    one, two = Writer(path, "one"), Writer(path, "two")
    added = [one.add("start", {"text": "ආයුබෝවන්\n\u2028"}), two.add("start", {}), one.add("step", {"n": 1.5, "x": None})]
    added.append(Writer(path, "one").add("half", {"text": "\ud800"}))
    log = read(path)
    assert (log.events, log.cut) == (added, [])
    assert [(event.run, event.seq) for event in log.events] == [("one", 1), ("two", 1), ("one", 2), ("one", 3)]


def test_who_watches_sees_what_is_in_the_log(path: Path) -> None:
    seen: list[Event] = []
    log = Writer(path, watch=[seen.append, lambda event: seen.append(read(path).events[-1])])
    added = [log.add("first", {"a": 1}), log.add("second", {})]
    assert seen == [added[0], added[0], added[1], added[1]]


def test_the_log_is_only_added_to(path: Path) -> None:
    writer = Writer(path)
    writer.add("start", {})
    before = path.read_bytes()
    writer.add("step", {})
    assert path.read_bytes().startswith(before)


def test_state_comes_from_the_events_alone(path: Path) -> None:
    start: dict[str, str] = {}

    def latest(state: dict[str, str], event: Event) -> dict[str, str]:
        return state | {event.data["name"]: event.data["answer"]}

    writer = Writer(path)
    for name, answer in [("tests", "fail"), ("types", "pass"), ("tests", "pass")]:
        writer.add("check", {"name": name, "answer": answer})
    assert replay(read(path).events, latest, start) == {"tests": "pass", "types": "pass"}


@pytest.mark.parametrize("left", [b'{"v":1,"run":"a","se', b"{", b"\xe0\xb6"])
def test_a_line_cut_short_is_reported_and_left_out(path: Path, left: bytes) -> None:
    writer = Writer(path, "a")
    first = writer.add("start", {})
    with open(path, "ab") as file:
        file.write(left)
    assert (read(path).events, read(path).cut) == ([first], [2])
    for later in (writer, Writer(path, "b"), Writer(path, "a")):
        later.add("step", {})
    log = read(path)
    assert [(event.run, event.seq) for event in log.events] == [("a", 1), ("a", 2), ("b", 1), ("a", 3)]
    assert log.cut == [2]


def test_a_whole_line_without_its_end_is_cut_too(path: Path) -> None:
    Writer(path, "a").add("start", {})
    path.write_bytes(path.read_bytes().rstrip(b"\n"))
    assert (read(path).events, read(path).cut) == ([], [1])
    assert Writer(path, "a").add("start", {}).seq == 1


@pytest.mark.parametrize(
    "damage",
    [
        lambda lines: [lines[0], lines[2]],
        lambda lines: [lines[1], lines[0], lines[2]],
        lambda lines: [lines[0], lines[1], lines[1], lines[2]],
        lambda lines: [lines[0], lines[1][:-9] + b"\n", lines[2]],
        lambda lines: [lines[0], b"\n", *lines[1:]],
        lambda lines: [lines[0], lines[1].replace(b'"v":1', b'"v":2'), lines[2]],
        lambda lines: [lines[0], lines[1].replace(b'"data":{}', b'"data":{},"data":{}'), lines[2]],
    ],
    ids=["missing", "swapped", "repeated", "cut inside", "empty line", "other version", "repeated name"],
)
def test_other_damage_is_an_error(path: Path, damage: Callable[[list[bytes]], list[bytes]]) -> None:
    writer = Writer(path)
    for _ in range(3):
        writer.add("step", {})
    path.write_bytes(b"".join(damage(path.read_bytes().splitlines(keepends=True))))
    with pytest.raises(LogError, match=r"line \d"):
        read(path)
    with pytest.raises(LogError):
        Writer(path).add("step", {})


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such rights")
def test_a_new_log_is_for_its_owner_alone(path: Path) -> None:
    Writer(path).add("start", {})
    assert path.stat().st_mode & 0o777 == 0o600
    path.chmod(0o640)  # on purpose
    Writer(path).add("start", {})
    assert path.stat().st_mode & 0o777 == 0o640


def test_a_shortened_log_is_an_error(path: Path) -> None:
    writer = Writer(path)
    writer.add("step", {})
    path.write_bytes(b"")
    with pytest.raises(LogError, match="shortened"):
        writer.add("step", {})


def test_a_writer_goes_on_when_its_log_is_repaired(path: Path) -> None:
    Writer(path, "a").add("step", {})
    sound, writer = path.read_bytes(), Writer(path, "a")
    path.write_bytes(sound + b"damage\n")
    with pytest.raises(LogError):
        writer.add("step", {})
    path.write_bytes(sound)
    assert writer.add("step", {}).seq == 2


@pytest.mark.parametrize(("kind", "value"), [("Not A Kind", 1), ("step", float("nan")), ("step", object())])
def test_what_is_no_event_never_gets_in(path: Path, kind: str, value: Any) -> None:
    writer = Writer(path)
    writer.add("step", {})
    before = path.read_bytes()
    with pytest.raises(LogError):
        writer.add(kind, {"x": value})
    assert path.read_bytes() == before


@pytest.mark.skipif(sys.platform == "win32", reason="Windows can't limit the size of a file")
def test_a_write_that_fails_half_way_does_no_lasting_harm(path: Path) -> None:
    Writer(path, "a").add("step", {})
    code = """
import resource, signal, sys
from agent_cognition.events import Writer
signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
writer = Writer(sys.argv[1], "a")
resource.setrlimit(resource.RLIMIT_FSIZE, (200, resource.RLIM_INFINITY))
try:
    writer.add("step", {"text": "x" * 1000})
except OSError:
    resource.setrlimit(resource.RLIMIT_FSIZE, (resource.RLIM_INFINITY, resource.RLIM_INFINITY))
    writer.add("step", {"text": "after"})
"""
    subprocess.run([sys.executable, "-c", code, str(path)], check=True)
    log = read(path)
    assert ([event.data for event in log.events], log.cut) == ([{}, {"text": "after"}], [2])


def test_processes_do_not_mix_their_lines(path: Path) -> None:
    code = """
import sys
from agent_cognition.events import Writer
for run in range(25):
    Writer(sys.argv[1], "shared").add("step", {"text": "x" * 20000})
"""
    running = [subprocess.Popen([sys.executable, "-c", code, str(path)]) for _ in range(4)]
    assert [process.wait(60) for process in running] == [0, 0, 0, 0]
    assert [event.seq for event in read(path).events] == list(range(1, 101))
