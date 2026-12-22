"""Runs a script that an agent wrote in a container without a network, where it can do no harm.

It works on a copy of the files that the agent may see.  What it changes there comes into the project only if it ends
well, and only by the same rules as any other change of the agent.
"""

import contextlib
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

from agent_cognition import process
from agent_cognition.actions import TEXT, Arguments, Tool, named, some
from agent_cognition.workspace import Impossible, Refused, Workspace, left_out

TIMEOUT = 60.0  # seconds, unless the settings say otherwise
MEMORY = "1g"
LARGEST = 200_000_000  # bytes of all files together
UNABLE = 125  # the exit code if the container could not be started at all
KILLED = 137  # and if the script was killed, mostly because of its memory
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
    )


def _seen(files: Workspace, given: Arguments) -> list[str]:
    """The files that a script gets, if they are not too much to copy."""
    names, size = [], 0
    for name in files.names():
        if name.endswith("/"):  # a closed folder
            continue
        names.append(name)
        with contextlib.suppress(OSError):  # a link that leads nowhere
            size += (files.folder / name).stat().st_size
        if size > LARGEST:
            raise Impossible(f"the files have more than {LARGEST} bytes, which is too much to copy for a script")
    return names


def _script(table: Mapping[str, Any], keep: bool) -> Callable[[Workspace, Arguments], str]:
    def act(files: Workspace, given: Arguments) -> str:
        program = process.find(table.get("program", "docker"), files.folder)
        if not program:
            raise Impossible(f"scripts need {table.get('program', 'docker')!r}, which is not here")
        with tempfile.TemporaryDirectory(prefix="agent-cognition-", ignore_cleanup_errors=True) as made:
            copy = Path(made).resolve() / "project"
            copy.mkdir()
            _seen(files, given)
            names, closed = _copy(files, copy)
            note = f"\n(the script did not have these, because they are closed: {some(closed)})" if closed else ""
            try:
                text = _run(program, table, copy, keep, given["script"]) + note
            except Impossible as error:
                raise Impossible(f"{error}{note}") from None
            if not keep:
                return text
            try:
                changed, dropped = _changes(files, copy, set(names))
            except Refused as error:
                raise Refused(f"nothing was changed: {error}") from None
            try:
                _keep(files, changed)
            except (Refused, Impossible, OSError) as error:
                why = (error.strerror if isinstance(error, OSError) else None) or error
                raise Impossible(f"only a part of what it changed was kept: {why}") from None
        return text + (f"\n(what it wrote to these folders was not kept: {some(dropped)})" if dropped else "")

    return act


def _copy(files: Workspace, copy: Path) -> tuple[list[str], list[str]]:
    """Copy the files that the agent may see, and say which they are, and which could not be opened."""
    names, closed = [], []
    for name in files.names():
        try:
            place, _ = files.place(name)
        except (Refused, Impossible):  # a link that leads out of the project
            continue
        if not place.is_file():
            closed += [name] if name.endswith("/") else []
            continue
        (copy / name).parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copyfile(place, copy / name)
        except PermissionError:
            closed.append(name)
            continue
        shutil.copymode(place, copy / name)
        names.append(name)
    return names, closed


def _run(program: str, table: Mapping[str, Any], copy: Path, keep: bool, script: str) -> str:
    name = f"agent-cognition-{uuid.uuid4().hex}"
    memory = table.get("memory", MEMORY)
    command = [program, "run", "--rm", "--interactive", "--init", "--pull=never", f"--name={name}"]
    command += ["--network=none", "--read-only", "--tmpfs=/tmp", "--cap-drop=ALL", "--security-opt=no-new-privileges"]
    command += ["--pids-limit=256", f"--memory={memory}", f"--memory-swap={memory}", "--env=HOME=/tmp"]
    for proxy in ("HTTP_PROXY", "HTTPS_PROXY", "FTP_PROXY", "ALL_PROXY"):  # Docker adds them, some with a password
        command += [f"--env={proxy}=", f"--env={proxy.lower()}="]
    if sys.platform != "win32":  # what it writes belongs to whoever runs this
        command += [f"--user={os.getuid()}:{os.getgid()}"]
        command += ["--userns=keep-id"] if "podman" in Path(program).name else []
    command += [
        f"--volume={copy}:/project:{'z' if keep else 'ro,z'}",
        "--workdir=/project",
        table["image"],
        *table["run"],
    ]
    with tempfile.TemporaryFile() as said, tempfile.TemporaryFile() as out:
        said.write(script.encode("utf-8", "replace"))
        said.seek(0)
        ended = False
        try:
            end = process.run(command, copy, out, table.get("timeout", TIMEOUT), said)
            ended = end.code is not None
        finally:
            if not ended:  # only the program that watches the container was stopped
                subprocess.run([program, "rm", "--force", name], capture_output=True, stdin=subprocess.DEVNULL)
        text, cut = process.ending(out)
    shown = "\n".join([end.reason, *(["(only the end is shown)"] if cut else []), text]).rstrip()
    if end.code == UNABLE:
        raise Impossible(f"the container did not start: {text.replace(str(copy), '/project')}")
    if end.code == KILLED:
        shown += f"\n(it was killed, as happens if a script needs more memory than {memory})"
    if end.code != 0:
        raise Impossible(shown)
    return shown


def _changes(files: Workspace, copy: Path, names: set[str]) -> tuple[dict[str, bytes | None], list[str]]:
    """What each file that a script changed holds now, or nothing if it is gone.  One that is not allowed stops all.

    And which folders are not looked into, because an agent is never shown them.
    """
    changed: dict[str, bytes | None] = {}
    size, dropped = 0, []
    for folder, folders, held in os.walk(copy, onerror=_raise):
        for one in (*folders, *held):
            place = Path(folder, one)
            name = place.relative_to(copy).as_posix()
            if place.is_symlink() or not (place.is_file() or place.is_dir()):
                raise Refused(f"the script made {name}, which is neither a file nor a folder")
            old, _ = files.place(name)
            if place.is_dir():
                dropped += [name] if left_out(one) else []
                continue
            size += place.stat().st_size
            if size > LARGEST:
                raise Refused(f"the script left more than {LARGEST} bytes")
            if old.is_dir() and any(each.relative_to(files.folder).as_posix() not in names for each in _files(old)):
                raise Refused(f"{name} is a folder with files that the script did not have")
            new = place.read_bytes()
            if name not in names or old.read_bytes() != new:
                changed[name] = new
        folders[:] = [one for one in folders if not left_out(one)]
    gone = sorted(name for name in names if not (copy / name).is_file())
    for name in gone:
        if (files.folder / name).is_symlink():
            raise Refused(f"{name} is a link, and a link can't be deleted")
    # what is gone comes first, because a file can have made way for a folder
    return dict.fromkeys(gone) | dict(sorted(changed.items())), sorted(dropped)


def _keep(files: Workspace, changed: Mapping[str, bytes | None]) -> None:
    for name, held in changed.items():
        if held is None:
            files.delete(name)
            continue
        if (files.folder / name).is_dir():  # all that was in it is gone
            for folder, _, _ in os.walk(files.folder / name, topdown=False):
                os.rmdir(folder)
        files.put(name, held)


def _files(folder: Path) -> Iterator[Path]:
    return (place for place in folder.rglob("*") if place.is_symlink() or not place.is_dir())


def _raise(error: OSError) -> None:
    raise error  # or what is in a closed folder would count as gone
