"""Runs the checks that a project has set up, and says whether its work is proven.

A check answers pass, fail or not checked.  Whatever keeps a check from giving an answer is "not checked", never a pass.
"""

import json
import math
import sys
import tempfile
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

from agent_cognition import process
from agent_cognition.settings import SettingsError, tables

Answer = Literal["pass", "fail", "not checked"]
KIND = "check"  # of an event that holds a report
BEGIN = "checking"  # of one from before that, in a run
TIMEOUT = 600.0  # seconds, unless a check sets its own
COMPARE = "import sys; sys.path.insert(0, sys.argv.pop(1)); from agent_cognition import files; files.main(sys.argv[1:])"


@dataclass(frozen=True)
class Check:
    """Either a command, or JSON files with the schema that they must match."""

    name: str
    run: tuple[str, ...] = ()
    timeout: float = TIMEOUT
    not_checked: tuple[int, ...] = ()  # exit codes by which the command says that it checked nothing
    keep: tuple[str, ...] = ()  # variables that the command needs although they look like a secret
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

    def shown(self) -> str:
        """The report as a person or a model reads it, with the output of what did not pass."""
        width = max((len(result.name) for result in self.checks), default=0)
        lines = []
        for result in self.checks:
            lines.append(f"{result.answer:<11}  {result.name:<{width}}  {result.reason} ({result.seconds:.1f} s)")
            if result.answer != "pass":
                lines += [f"    {line}" for line in result.output.splitlines()]
        left_out = f" Left out: {', '.join(self.left_out)}." if self.left_out else ""
        return "\n".join([*lines, f"{self.answer}: {self.reason}.{left_out}"])

    def unproven(self) -> str:
        """What could not be checked, and why, in one line."""
        return "; ".join(f"{one.name}: {one.reason}" for one in self.checks if one.answer == "not checked")


def load(path: Path, held: bytes | None = None) -> tuple[Check, ...]:
    """Read the checks from a settings file, or from what it held before.  Every mistake in it is a SettingsError."""
    found = tables(path, "checks", held)
    return tuple(_check(name, table, f"{path}: the check {name!r}") for name, table in found.items())


def _check(name: str, table: dict[str, Any], where: str) -> Check:
    if ("run" in table) == ("json" in table):
        raise SettingsError(f"{where} needs either 'run' or 'json'")
    known = {"run", "timeout", "not_checked", "keep"} if "run" in table else {"json", "timeout", "schema"}
    for key in table.keys() - known:
        raise SettingsError(f"{where} has {key!r}, which is not known beside {'run' if 'run' in table else 'json'!r}")
    timeout, codes = table.get("timeout", TIMEOUT), table.get("not_checked", [])
    if not isinstance(timeout, int | float) or isinstance(timeout, bool) or not 0 < timeout < math.inf:
        raise SettingsError(f"{where}: 'timeout' must be a number of seconds above 0")
    if "json" in table:
        patterns, path = _texts(table["json"], f"{where}: 'json'", "data/*.json"), table.get("schema")
        if not isinstance(path, str) or not path or "\0" in path:
            raise SettingsError(f"{where} needs 'schema', the path of the schema that the files must match")
        return Check(name, json=patterns, schema=path, timeout=float(timeout))
    if not isinstance(codes, list) or not all(type(code) is int and code != 0 for code in codes):
        raise SettingsError(f"{where}: 'not_checked' must be a list of exit codes other than 0")
    command = _texts(table["run"], f"{where}: 'run'", "python", "-m", "pytest")
    keep = _texts(table["keep"], f"{where}: 'keep'", "DATABASE_URL") if "keep" in table else ()
    return Check(name, command, float(timeout), tuple(codes), keep)


def _texts(value: Any, where: str, *such: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not value or not all(isinstance(text, str) and text for text in value):
        raise SettingsError(f"{where} must be a list of texts, such as {json.dumps(such)}")
    if any("\0" in text for text in value):
        raise SettingsError(f"{where} holds a character that no command can take")
    return tuple(value)


def run(checks: Sequence[Check], folder: Path, names: Sequence[str] = (), barred: str = "") -> Report:
    """Run the checks in the folder, all of them or those named, one after the other.

    `barred` says why no command may run, if so.
    """
    if unknown := set(names) - {check.name for check in checks}:
        raise SettingsError(f"no check is called {', '.join(sorted(unknown))}")
    chosen = [check for check in checks if not names or check.name in names]
    results = tuple(
        _files(check, folder)
        if not check.run
        else Result(check.name, "not checked", barred)
        if barred
        else _command(check, folder)
        for check in chosen
    )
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
    found = process.find(check.run[0], folder)
    if not found:
        return Result(check.name, "not checked", f"the command {check.run[0]!r} was not found")
    with tempfile.TemporaryFile() as file:
        try:
            # It runs what an agent wrote, and what it prints goes to a model.
            secretless = process.no_secrets(check.keep)
            end = process.run([found, *check.run[1:]], folder, file, check.timeout, environment=secretless)
        except OSError as error:
            return Result(check.name, "not checked", f"the command did not start: {error}")
        output, cut = process.ending(file)
    seconds = round(time.monotonic() - began, 3)
    if end.code is None:
        return Result(check.name, "not checked", end.reason, seconds, output, cut)
    if end.code in check.not_checked:
        reason = f"{end.reason}, which means that nothing was checked"
        return Result(check.name, "not checked", reason, seconds, output, cut, end.code)
    return Result(check.name, "fail" if end.code else "pass", end.reason, seconds, output, cut, end.code)


def _files(check: Check, folder: Path) -> Result:
    """Compared in a process of its own, because a pattern or a file can keep Python busy for hours."""
    began = time.monotonic()
    root = str(Path(__file__).parent.parent)
    command = [sys.executable, "-I", "-W", "ignore", "-c", COMPARE, root, check.schema, *check.json]
    with tempfile.TemporaryFile() as file:
        try:
            end = process.run(command, folder, file, check.timeout, environment=process.no_secrets())
        except OSError as error:
            return Result(check.name, "not checked", f"the comparison did not start: {error}")
        file.seek(0)
        printed = file.read()
        output, cut = process.ending(file)
    seconds = round(time.monotonic() - began, 3)
    if end.code is None:
        return Result(check.name, "not checked", end.reason, seconds)
    try:
        answer, reason, details = json.loads(printed)
    except ValueError:
        return Result(check.name, "not checked", "the comparison broke off", seconds, output, cut)
    return Result(check.name, answer, reason, seconds, details[: process.SHOWN], len(details) > process.SHOWN)
