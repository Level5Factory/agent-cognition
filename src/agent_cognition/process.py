"""Runs a command to its end, and stops it with all that it started when its time is over."""

import contextlib
import os
import re
import shutil
import signal
import subprocess
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from agent_cognition import programs

SHOWN = 4000  # characters of what a command printed that are kept, from its end
# What tells that a variable holds a secret: its name, or its value, such as the address of a database.
SECRET = re.compile("KEY|TOKEN|SECRET|PASS|_PWD|_PAT$|CREDENTIAL|AUTH(?!ORS?(_|$))|COOKIE", re.IGNORECASE)
PASSWORD = re.compile(r"://[^/@\s]*:[^/@\s]+@")


@dataclass(frozen=True)
class End:
    """How a command ended.  Without an exit code, the reason tells why there is none."""

    code: int | None
    reason: str
    late: bool = False  # its time was over


def find(program: str, folder: Path) -> str | None:
    """Where a program is.  A path starts from the folder, and a name is looked for in the folders of PATH.

    Windows would also look for a name in the current folder, and first there, where an agent may have put anything.
    """
    folders = None
    if os.path.dirname(program):
        place, program = os.path.split(folder.resolve() / program)
        folders = [place]
    if folders or sys.platform == "win32":
        endings = os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(os.pathsep)
        return programs.find(program, ["", *endings] if os.path.splitext(program)[1] else endings, folders)
    found = shutil.which(program)
    return os.path.abspath(found) if found else None  # the command runs in another folder


def secret(variable: str) -> bool:
    """Whether a variable of this program looks like a secret.  Windows knows it by any mix of capitals."""
    return bool(SECRET.search(variable) or PASSWORD.search(os.environ.get(variable, "")))


def no_secrets(keep: Iterable[str] = ()) -> dict[str, str]:
    """The variables of this program without its secrets, for what an agent wrote or chose.  Some may be needed."""
    needed = {name.upper() for name in keep}
    return {name: held for name, held in os.environ.items() if name.upper() in needed or not secret(name)}


def run(
    command: Sequence[str],
    folder: Path,
    out: IO[bytes],
    timeout: float,
    said: IO[bytes] | None = None,
    errors: IO[bytes] | None = None,
    environment: Mapping[str, str] | None = None,
    alone: bool = False,
) -> End:
    """Run a command that reads what is said to it, or nothing.  Its errors go where it prints, or to their own file.

    What it leaves running goes on, unless it was to be alone.  Windows can't tell what a command left that has ended.
    """
    process = subprocess.Popen(
        command,
        cwd=folder,
        stdin=said or subprocess.PIPE,
        stdout=out,
        stderr=errors or subprocess.STDOUT,
        env=environment,
        start_new_session=True,
    )
    try:
        if process.stdin:  # nothing to read; Windows would take DEVNULL for a console with a person at it
            process.stdin.close()
        code = process.wait(timeout)
    except subprocess.TimeoutExpired:
        reason = "it was stopped after" if stop(process) else "it still runs after"
        return End(None, f"{reason} {timeout:g} seconds", late=True)
    except BaseException:  # a person or a signal interrupts this program
        stop(process)
        raise
    if alone and sys.platform != "win32":
        with contextlib.suppress(OSError):  # nothing was left
            os.killpg(process.pid, signal.SIGKILL)
    return End(code, f"exit code {code}") if code >= 0 else End(None, f"it was stopped by signal {-code}")


def stop(process: subprocess.Popen[bytes]) -> bool:
    """Whether the command could be stopped.  One that runs as another user can't be."""
    with contextlib.suppress(OSError):
        if sys.platform == "win32":
            taskkill = os.path.join(os.environ.get("SYSTEMROOT", r"C:\Windows"), "System32", "taskkill.exe")
            subprocess.run([taskkill, "/T", "/F", "/PID", str(process.pid)], capture_output=True)
        else:
            os.killpg(process.pid, signal.SIGKILL)
    with contextlib.suppress(OSError):
        process.kill()
    try:
        process.wait(5)
    except subprocess.TimeoutExpired:
        return False
    return True


def ending(file: IO[bytes]) -> tuple[str, bool]:
    """The end of what a command printed, and whether there was more."""
    size = file.seek(0, os.SEEK_END)
    start = file.seek(max(0, size - 4 * SHOWN))
    text = file.read().decode("utf-8", "replace").replace("\r\n", "\n").strip()
    return text[-SHOWN:], start > 0 or len(text) > SHOWN
