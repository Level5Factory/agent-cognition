"""Runs a script that an agent wrote in a container without a network, where it can do no harm.

It works on a copy of the files that the agent may see.  What it changes there comes into the project only if it ends
well, and only by the same rules as any other change of the agent.
"""

import contextlib
import hashlib
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterable, Iterator, Mapping, Set
from pathlib import Path, PurePosixPath
from typing import Any

from agent_cognition import process
from agent_cognition.actions import TEXT, Arguments, Tool, named, some, why
from agent_cognition.workspace import Impossible, Refused, Workspace, is_folder, is_link, left_out, shown, walk

TIMEOUT = 60.0  # seconds, unless the settings say otherwise
MEMORY = "1g"
LARGEST = 200_000_000  # bytes of all files together
MOST = 100_000  # files and folders that a script may leave, beside the files that it had
UNABLE = 125  # the exit code if the container could not be started, unless the script ended with it
KILLED = 137  # and if the script was killed, mostly because of its memory
REMOVAL = 30.0  # seconds to remove a container that was stopped
NOBODY = 65534  # the usual number of a user without rights
SHAPE = {
    "type": "object",
    "required": ["image", "run", "description"],
    "additionalProperties": False,
    "properties": {
        "image": {"type": "string", "pattern": "^[^-]"},
        "run": {"type": "array", "minItems": 1, "items": {"type": "string", "minLength": 1}},
        "description": {"type": "string", "minLength": 1},
        "changes": {"enum": ["nothing", "undoable"]},
        "timeout": {"type": "number", "exclusiveMinimum": 0},
        "memory": {"type": "string", "pattern": "^[1-9][0-9]*[mg]$"},
        "program": {"type": "string", "minLength": 1},
    },
}


def load(path: Path) -> list[Tool]:
    """The kinds of script that a settings file lets agents write."""
    return [_tool(name, table) for name, table in named(path, "scripts", SHAPE).items()]


def _tool(name: str, table: Mapping[str, Any]) -> Tool:
    changes = table.get("changes", "nothing")
    may = "what it changes there is kept if it ends well" if changes == "undoable" else "it can't change them"
    about = f"It has no network. It starts in a folder with the project's files, and {may}. You see what it prints."
    return Tool(
        name,
        f"{table['description']} {about}",
        _script(table, changes == "undoable"),
        changes,
        {"script": TEXT},
        ["script"],
        _seen,
        obeys=True,
    )


def _seen(files: Workspace, given: Arguments) -> list[str]:
    """The files that a script gets.  A link among them has the name of what it leads to, where a change would go."""
    return sorted({real for _, _, real in _given(files, files.names())})


def _given(files: Workspace, names: Iterable[str]) -> Iterator[tuple[str, Path, str]]:
    """Each file that a script gets, where it is, and its name once its links are followed."""
    size = 0
    for name in names:
        place, real = files.folder / name, name
        if is_link(place):
            try:
                place, real = files.place(name)
            except (Refused, Impossible):  # it leads out of the project
                continue
        try:
            about = place.stat()
            if not stat.S_ISREG(about.st_mode):
                continue
            size += about.st_size
        except PermissionError:  # whoever opens it says that it is closed
            pass
        except OSError:  # a link that leads nowhere
            continue
        if size > LARGEST:
            raise Impossible(f"the files have more than {LARGEST} bytes, which is too much to copy for a script")
        yield name, place, real


def _script(table: Mapping[str, Any], keep: bool) -> Callable[[Workspace, Arguments], str]:
    def act(files: Workspace, given: Arguments) -> str:
        program = process.find(table.get("program", "docker"), files.folder)
        if not program:
            raise Impossible(f"scripts need {table.get('program', 'docker')!r}, which is not here")
        with _folder() as copy:
            had, closed = _copy(files, copy)
            note = f"\n(the script did not have these, because they are closed: {some(closed)})" if closed else ""
            try:
                text = _run(program, table, copy, keep, given["script"]) + note
            except _StillRunning as error:
                raise _StillRunning(f"{error}{note}") from None
            except Impossible as error:
                raise Impossible(f"{error}{note}") from None
            if not keep:
                return text
            try:
                changed, dropped = _changes(files, copy, had)
            except Refused as error:
                raise Refused(f"nothing was changed: {error}\n{text}") from None
            except (Impossible, OSError) as error:
                raise Impossible(f"nothing was changed: {why(error)}\n{text}") from None
            try:
                _keep(files, changed)
            except (Refused, Impossible, OSError) as error:
                raise Impossible(f"only a part of what it changed was kept: {why(error)}\n{text}") from None
        return text + (f"\n(what it wrote to these folders was not kept: {some(dropped)})" if dropped else "")

    return act


class _StillRunning(Impossible):
    """The container could not be removed, so nobody should touch what it works on."""


@contextlib.contextmanager
def _folder() -> Iterator[Path]:
    """An empty folder for a copy of the project, inside one that nobody else can open, for as long as it is needed."""
    made = Path(tempfile.mkdtemp(prefix="agent-cognition-")).resolve()
    copy, running = made / "project", False
    copy.mkdir()
    try:
        yield copy
    except _StillRunning:
        running = True
        raise
    finally:
        if not running:
            _delete(copy)


def _delete(copy: Path) -> None:
    """Delete the folder that a script worked in, and the one above it, as far as that can be done.

    A script can put anything there.  So no link is followed, and each folder is first moved to the top: else its path
    could be too long, or there could be too many in each other for shutil.rmtree in Python 3.11.
    """
    rest, moved = [copy], 0
    with contextlib.suppress(OSError):
        copy.chmod(0o700)
    while rest:
        folder = rest.pop()
        with contextlib.suppress(OSError):
            with os.scandir(folder) as found:
                held = list(found)
            for one in held:
                with contextlib.suppress(OSError):
                    if is_folder(one):
                        os.chmod(one, 0o700)  # a closed one can't be moved
                        moved += 1
                        goal = copy.parent / f"{moved}"
                        os.rename(one, goal)
                        rest.append(goal)
                        continue
                    if sys.platform == "win32" and not is_link(Path(one)):
                        os.chmod(one, stat.S_IWRITE)  # there a file that can't be written can't be deleted either
                    os.unlink(one)
            os.rmdir(folder)
    with contextlib.suppress(OSError):
        copy.parent.rmdir()


def _copy(files: Workspace, copy: Path) -> tuple[dict[str, bytes], list[str]]:
    """Copy the files that the agent may see.  Say what each held, as a hash, and which could not be opened."""
    names = files.names()
    had, closed = {}, [name for name in names if name.endswith("/")]
    for name, place, _ in _given(files, names):
        (copy / name).parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copyfile(place, copy / name)
        except PermissionError:
            closed.append(name)
            continue
        shutil.copymode(place, copy / name)
        had[name] = _hash(copy / name)
    return had, sorted(closed)


def _hash(place: Path) -> bytes:
    with open(place, "rb") as file:
        return hashlib.file_digest(file, "sha256").digest()


def _run(program: str, table: Mapping[str, Any], copy: Path, keep: bool, script: str) -> str:
    name = copy.parent.name
    memory = table.get("memory", MEMORY)
    command = [program, "run", "--rm", "--interactive", "--init", "--pull=never", f"--name={name}"]
    command += ["--network=none", "--read-only", "--tmpfs=/tmp", "--cap-drop=ALL", "--security-opt=no-new-privileges"]
    command += ["--pids-limit=256", f"--memory={memory}", f"--memory-swap={memory}", "--env=HOME=/tmp"]
    # Docker and Podman add these.  Some hold a password, or name machines that are nobody's business
    for proxy in ("HTTP_PROXY", "HTTPS_PROXY", "FTP_PROXY", "ALL_PROXY", "NO_PROXY"):
        command += [f"--env={proxy}=", f"--env={proxy.lower()}="]
    command += _user(program, copy)
    command += [
        f"--volume={copy}:/project:{'z' if keep else 'ro,z'}",
        "--workdir=/project",
        table["image"],
        *table["run"],
    ]
    with tempfile.TemporaryFile() as said, tempfile.TemporaryFile() as out:
        said.write(script.encode("utf-8", "replace"))
        said.seek(0)
        ended, left = False, ""
        try:
            end = process.run(command, copy, out, table.get("timeout", TIMEOUT), said)
            ended = end.code is not None
        finally:
            if not ended and not _removed(program, name):  # only the program that watches the container was stopped
                left = f"\n(its container {name} could not be removed, so it may still run, and its files stay)"
        text, cut = process.ending(out)
    told = "\n".join([end.reason, *(["(only the end is shown)"] if cut else []), text]).rstrip()
    if end.code == UNABLE:
        told = f"{told.replace(str(copy), '/project')}\n(the container itself probably did not start)"
    if end.code == KILLED:
        told += f"\n(it was killed, as happens if a script needs more memory than {memory})"
    if left:
        raise _StillRunning(told + left)
    if end.code != 0:
        raise Impossible(told)
    return told


def _user(program: str, copy: Path) -> list[str]:
    """Who a script is: whoever runs this, so that what it writes can be deleted here, but never root."""
    if sys.platform == "win32":  # there anybody may write to a folder that a container gets
        return [f"--user={NOBODY}:{NOBODY}"]
    if os.getuid() != 0:
        podman = "podman" in Path(program).name
        return [f"--user={os.getuid()}:{os.getgid()}", *(["--userns=keep-id"] if podman else [])]
    for folder, _, held in walk(copy, _raise):
        for place in (folder, *(folder / one for one in held)):
            os.chown(place, NOBODY, NOBODY)
    return [f"--user={NOBODY}:{NOBODY}"]


def _removed(program: str, name: str) -> bool:
    """Whether a container is gone, by itself or because it was removed here."""
    try:
        command = [program, "rm", "--force", name]
        done = subprocess.run(command, capture_output=True, stdin=subprocess.DEVNULL, timeout=REMOVAL)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0 or b"no such container" in done.stderr.lower()


def _changes(files: Workspace, copy: Path, had: Mapping[str, bytes]) -> tuple[dict[str, bytes | None], list[str]]:
    """What each file that a script changed holds now, or nothing if it is gone.  One that is not allowed stops all.

    And which folders are not looked into, because an agent is never shown them.
    """
    left: dict[str, Path] = {}
    size, more, dropped = 0, 0, []
    for folder, folders, held in walk(copy, _raise):
        for one in (*folders, *held):
            place = folder / one
            name = place.relative_to(copy).as_posix()
            more += name not in had
            if more > MOST:
                raise Refused(f"the script left more than {MOST} new files and folders")
            if is_link(place) or not (place.is_file() or place.is_dir()):
                raise Refused(f"the script made {shown(name)}, which is neither a file nor a folder")
            if place.is_dir():
                dropped += [shown(name)] if left_out(one) else []
                continue
            left[name] = place
            size += place.stat().st_size
            if size > LARGEST:
                raise Refused(f"the script left more than {LARGEST} bytes")
        folders[:] = [one for one in folders if not left_out(one)]
    gone = had.keys() - left.keys()
    changed: dict[str, bytes | None] = {}
    names = [*sorted(gone), *sorted(left)]  # what is gone comes first: a file can have made way for a folder
    for name in names:
        if name in left and had.get(name) == _hash(left[name]):
            continue
        new = left[name].read_bytes() if name in left else None
        place, real = files.place(name, change=True)
        if new is None and is_link(files.folder / name):
            raise Refused(f"{name} is a link, and a link can't be deleted")
        if name not in had and real != name:  # it could be a place that no copy holds
            raise Refused(f"{name} leads elsewhere in the project, through a link that the script did not have")
        _see_unchanged(files.folder, name, place, had, gone)
        if changed.get(real, new) != new:
            raise Refused(f"{name} and another name lead to one file, and the script changed them in two ways")
        changed[real] = new
    _see_letters(files.folder, left.keys() - had.keys())
    return changed, sorted(dropped)


def _see_letters(folder: Path, names: Iterable[str]) -> None:
    """Refuse a new file in a folder that is there under other letters, as a Mac allows: no copy might hold it.

    Nor could one hold a file in a folder that nobody can list.
    """
    for up in {up for name in names for up in PurePosixPath(name).parents[:-1]}:
        if not (folder / up).is_dir():
            continue
        os.listdir(folder / up)
        if up.name not in os.listdir(folder / up.parent):
            raise Refused(f"{up} is a folder that is there already, but its name has other letters")


def _see_unchanged(folder: Path, name: str, place: Path, had: Mapping[str, bytes], gone: Set[str]) -> None:
    """Refuse a change of what the script did not see, because somebody else would lose it."""
    if name in had:
        if not place.is_file() or _hash(place) != had[name]:
            raise Refused(f"somebody else changed {name} while the script ran")
        return
    if place.is_dir():
        for one, _, held in walk(place, _raise):
            if any((one / each).relative_to(folder).as_posix() not in gone for each in held):
                raise Refused(f"{name} is a folder with files that the script did not have")
    elif os.path.lexists(place):
        raise Refused(f"{name} is there already, but the script did not have it")
    for up in place.relative_to(folder).parents[:-1]:
        if (folder / up).is_file() and up.as_posix() not in gone:
            raise Refused(f"{up.as_posix()} is a file that the script did not have")
        if os.path.lexists(folder / up / ".git"):
            raise Refused(f"{up.as_posix()} is a repository inside the project, and of those no copy is kept")


def _keep(files: Workspace, changed: Mapping[str, bytes | None]) -> None:
    for name, held in changed.items():
        if held is None:
            files.delete(name)
            continue
        if (files.folder / name).is_dir():  # all that was in it is gone
            for folder, _, _ in reversed([*walk(files.folder / name, _raise)]):
                folder.rmdir()
        files.put(name, held)


def _raise(error: OSError) -> None:
    raise error  # or what is in a closed folder would count as gone
