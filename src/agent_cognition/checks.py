"""Runs the checks that a project has set up, and says whether its work is proven.

A check answers pass, fail or not checked.  Whatever keeps a check from giving an answer is "not checked", never a pass.
"""

import contextlib
import json
import math
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import tomllib
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import IO, Any, Literal

Answer = Literal["pass", "fail", "not checked"]
SETTINGS = "cognition.toml"
TIMEOUT = 600.0  # seconds, unless a check sets its own
SHOWN = 4000  # characters of a check's output that are kept, from its end
COMPARE = "import sys; sys.path.insert(0, sys.argv.pop(1)); from agent_cognition import files; files.main(sys.argv[1:])"


class SettingsError(ValueError):
    """The settings can't be used, so nothing was checked."""


@dataclass(frozen=True)
class Check:
    """Either a command, or JSON files with the schema that they must match."""

    name: str
    run: tuple[str, ...] = ()
    timeout: float = TIMEOUT
    not_checked: tuple[int, ...] = ()  # exit codes by which the command says that it checked nothing
    json: tuple[str, ...] = ()
    schema: str = ""


@dataclass(frozen=True)
class Result:
    name: str
    answer: Answer
    reason: str
    seconds: float = 0.0
    output: str = ""
    output_cut: bool = False
    exit_code: int | None = None


@dataclass(frozen=True)
class Report:
    answer: Answer
    reason: str
    checks: tuple[Result, ...] = ()
    left_out: tuple[str, ...] = ()

    def record(self) -> dict[str, Any]:
        """The report as schemas/check-report.json describes it."""
        checks = [{k: v for k, v in asdict(result).items() if v is not None} for result in self.checks]
        return {"v": 1, "answer": self.answer, "reason": self.reason, "checks": checks, "left_out": list(self.left_out)}


def load(path: Path) -> tuple[Check, ...]:
    """Read the checks from a settings file.  Every mistake in it is a SettingsError."""
    try:
        found = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SettingsError(f"there is no {path}") from None
    except (OSError, ValueError, RecursionError) as error:
        raise SettingsError(f"{path} can't be read: {error}") from None
    for key in found.keys() - {"checks"}:
        raise SettingsError(f"{path} has {key!r}, which is not known")
    tables = found.get("checks", {})
    if not isinstance(tables, dict):
        raise SettingsError(f"{path}: 'checks' must hold a table for each check")
    return tuple(_check(name, table, f"{path}: the check {name!r}") for name, table in tables.items())


def _check(name: str, table: Any, where: str) -> Check:
    if not isinstance(table, dict):
        raise SettingsError(f"{where} must be a table")
    if ("run" in table) == ("json" in table):
        raise SettingsError(f"{where} needs either 'run' or 'json'")
    known = {"run", "timeout", "not_checked"} if "run" in table else {"json", "timeout", "schema"}
    for key in table.keys() - known:
        raise SettingsError(f"{where} has {key!r}, which is not known beside {'run' if 'run' in table else 'json'!r}")
    timeout, codes = table.get("timeout", TIMEOUT), table.get("not_checked", [])
    if not isinstance(timeout, int | float) or isinstance(timeout, bool) or not 0 < timeout < math.inf:
        raise SettingsError(f"{where}: 'timeout' must be a number of seconds above 0")
    if "json" in table:
        patterns, path = _texts(table["json"], f"{where}: 'json'"), table.get("schema")
        if not isinstance(path, str) or not path or "\0" in path:
            raise SettingsError(f"{where} needs 'schema', the path of the schema that the files must match")
        return Check(name, json=patterns, schema=path, timeout=float(timeout))
    if not isinstance(codes, list) or not all(type(code) is int and code != 0 for code in codes):
        raise SettingsError(f"{where}: 'not_checked' must be a list of exit codes other than 0")
    return Check(name, run=_texts(table["run"], f"{where}: 'run'"), timeout=float(timeout), not_checked=tuple(codes))


def _texts(value: Any, where: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not value or not all(isinstance(text, str) and text for text in value):
        raise SettingsError(f'{where} must be a list of texts, such as ["python", "-m", "pytest"]')
    if any("\0" in text for text in value):
        raise SettingsError(f"{where} holds a character that no command can take")
    return tuple(value)


def run(checks: Sequence[Check], folder: Path, names: Sequence[str] = ()) -> Report:
    """Run the checks in the folder, all of them or those named, one after the other."""
    if unknown := set(names) - {check.name for check in checks}:
        raise SettingsError(f"no check is called {', '.join(sorted(unknown))}")
    chosen = [check for check in checks if not names or check.name in names]
    results = tuple(_command(check, folder) if check.run else _files(check, folder) for check in chosen)
    failed = [result.name for result in results if result.answer == "fail"]
    unproven = [result.name for result in results if result.answer == "not checked"]
    left_out = tuple(check.name for check in checks if check not in chosen)
    if failed:
        return Report("fail", f"{', '.join(failed)} failed", results, left_out)
    if unproven:
        return Report("not checked", f"{', '.join(unproven)} could not be checked", results, left_out)
    if not results:
        return Report("not checked", "no check is set up")
    return Report("pass", f"{len(results)} of {len(checks)} checks passed", results, left_out)


def _command(check: Check, folder: Path) -> Result:
    began = time.monotonic()
    program = check.run[0]
    if os.path.dirname(program):
        program = str(folder.resolve() / program)
    found = shutil.which(program)
    if not found:
        return Result(check.name, "not checked", f"the command {check.run[0]!r} was not found")
    found = os.path.abspath(found)  # the command runs in another folder
    with tempfile.TemporaryFile() as file:
        try:
            end = _finish([found, *check.run[1:]], folder, file, check.timeout)
        except OSError as error:
            return Result(check.name, "not checked", f"the command did not start: {error}")
        output, cut = _end(file)
    seconds = round(time.monotonic() - began, 3)
    if isinstance(end, str):
        return Result(check.name, "not checked", end, seconds, output, cut)
    if end in check.not_checked:
        reason = f"exit code {end}, which means that nothing was checked"
        return Result(check.name, "not checked", reason, seconds, output, cut, end)
    return Result(check.name, "fail" if end else "pass", f"exit code {end}", seconds, output, cut, end)


def _finish(command: list[str], folder: Path, file: IO[bytes], timeout: float) -> int | str:
    """The exit code, or why there is none.  When time runs out, all that the command started is stopped with it."""
    process = subprocess.Popen(
        command, cwd=folder, stdin=subprocess.PIPE, stdout=file, stderr=subprocess.STDOUT, start_new_session=True
    )
    try:
        if process.stdin:  # nothing to read; Windows would take DEVNULL for a console with a person at it
            process.stdin.close()
        code = process.wait(timeout)
    except subprocess.TimeoutExpired:
        stopped = _stop(process)
        return f"it was stopped after {timeout:g} seconds" if stopped else f"it still runs after {timeout:g} seconds"
    except BaseException:  # a person or a signal interrupts this program
        _stop(process)
        raise
    return code if code >= 0 else f"it was stopped by signal {-code}"


def _stop(process: subprocess.Popen[bytes]) -> bool:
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


def _end(file: IO[bytes]) -> tuple[str, bool]:
    """The end of what a command printed, and whether there was more."""
    size = file.seek(0, os.SEEK_END)
    start = file.seek(max(0, size - 4 * SHOWN))
    text = file.read().decode("utf-8", "replace").replace("\r\n", "\n").strip()
    return text[-SHOWN:], start > 0 or len(text) > SHOWN


def _files(check: Check, folder: Path) -> Result:
    """Compared in a process of its own, because a pattern or a file can keep Python busy for hours."""
    began = time.monotonic()
    root = str(Path(__file__).parent.parent)
    command = [sys.executable, "-I", "-W", "ignore", "-c", COMPARE, root, check.schema, *check.json]
    with tempfile.TemporaryFile() as file:
        try:
            end = _finish(command, folder, file, check.timeout)
        except OSError as error:
            return Result(check.name, "not checked", f"the comparison did not start: {error}")
        file.seek(0)
        printed = file.read()
        output, cut = _end(file)
    seconds = round(time.monotonic() - began, 3)
    if isinstance(end, str):
        return Result(check.name, "not checked", end, seconds)
    try:
        answer, reason, details = json.loads(printed)
    except ValueError:
        return Result(check.name, "not checked", "the comparison broke off", seconds, output, cut)
    return Result(check.name, answer, reason, seconds, details[:SHOWN], len(details) > SHOWN)
