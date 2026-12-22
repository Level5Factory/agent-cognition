"""The command line."""

import argparse
import contextlib
import json
import os
import signal
import sys
import traceback
from collections.abc import Sequence
from pathlib import Path

from agent_cognition import __version__, checks
from agent_cognition.events import LogError, Writer

PASS, FAIL, NOT_CHECKED = 0, 1, 2
CODES: dict[checks.Answer, int] = {"pass": PASS, "fail": FAIL, "not checked": NOT_CHECKED}
CHECK = f"""\
Run the checks that {checks.SETTINGS} names, and say whether the work is proven.
Exit code {PASS} is pass, {FAIL} is fail, and {NOT_CHECKED} is not checked, which is never a pass."""
SETTINGS = f"the settings, {checks.SETTINGS} unless given; the checks run in the folder that holds them"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agent-cognition", description="Helps an AI agent to do better work.")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(title="commands", required=True)
    raw = argparse.RawTextHelpFormatter
    check = commands.add_parser("check", help="prove the work, without a model", description=CHECK, formatter_class=raw)
    check.add_argument("names", nargs="*", metavar="NAME", help="a check to run; all of them unless one is named")
    check.add_argument("--settings", type=Path, default=Path(checks.SETTINGS), metavar="FILE", help=SETTINGS)
    check.add_argument("--json", action="store_true", help="print the report as JSON")
    check.add_argument("--log", type=Path, metavar="FILE", help="also add the report to this event log")
    check.set_defaults(command=_check)
    arguments = parser.parse_args(argv)
    for name in ("SIGTERM", "SIGHUP"):  # when one stops this program, the check that runs is stopped too
        number = getattr(signal, name, None)
        if number and signal.getsignal(number) != signal.SIG_IGN:
            with contextlib.suppress(ValueError):  # it is refused outside the main thread
                signal.signal(number, signal.default_int_handler)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")  # not every console can show every letter
    try:
        code: int = arguments.command(arguments)
        return code
    except KeyboardInterrupt:
        print("stopped", file=sys.stderr)
    except Exception:  # Python itself would end with 1, which stands for a check that failed
        traceback.print_exc()
    return NOT_CHECKED


def _check(arguments: argparse.Namespace) -> int:
    settings: Path = arguments.settings
    try:
        report = checks.run(checks.load(settings), settings.parent, arguments.names)
    except checks.SettingsError as error:
        report = checks.Report("not checked", str(error))
    if arguments.log:
        try:
            Writer(arguments.log).add("check", report.record())
        except (LogError, OSError) as error:
            print(f"the report is not in the log: {error}", file=sys.stderr)
    try:
        if arguments.json:
            print(json.dumps(report.record(), indent=2))
        else:
            _show(report)
        sys.stdout.flush()
    except OSError:  # nobody reads it, or a disk is full; the exit code still tells the answer
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())  # or Python fails again when it ends
    return CODES[report.answer]


def _show(report: checks.Report) -> None:
    width = max((len(result.name) for result in report.checks), default=0)
    for result in report.checks:
        print(f"{result.answer:<11}  {result.name:<{width}}  {result.reason} ({result.seconds:.1f} s)")
        if result.answer != "pass" and result.output:
            print("".join(f"    {line}\n" for line in result.output.splitlines()), end="")
    left_out = f" Left out: {', '.join(report.left_out)}." if report.left_out else ""
    print(f"{report.answer}: {report.reason}.{left_out}")
