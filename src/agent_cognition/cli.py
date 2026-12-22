"""The command line."""

import argparse
import contextlib
import json
import os
import re
import signal
import sys
import traceback
from collections.abc import Sequence
from pathlib import Path

from agent_cognition import __version__, checks, measure
from agent_cognition.events import LogError, Writer
from agent_cognition.history import HistoryError

PASS, FAIL, NOT_CHECKED = 0, 1, 2
CODES: dict[checks.Answer, int] = {"pass": PASS, "fail": FAIL, "not checked": NOT_CHECKED}
CHECK = f"""\
Run the checks that {checks.SETTINGS} names, and say whether the work is proven.
Exit code {PASS} is pass, {FAIL} is fail, and {NOT_CHECKED} is not checked, which is never a pass."""
SETTINGS = f"the settings, {checks.SETTINGS} unless given; the checks run in the folder that holds them"

MEASURE = "Count review rounds, repeated failures, people's comments, reverts and later fixes. Less is better."
REVIEW = "a comment that fits this regular expression is a review; its first group, if any, is the reviewed commit"


def _pattern(text: str) -> re.Pattern[str]:
    try:
        return re.compile(text)
    except re.error as error:
        raise argparse.ArgumentTypeError(f"{text!r} is no regular expression: {error}") from None


def _above_zero(text: str) -> int:
    number = int(text)
    if number < 1:
        raise ValueError
    return number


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
    count = commands.add_parser("measure", help="count what shows whether a part helps", description=MEASURE)
    count.add_argument("repository", metavar="OWNER/NAME", help="on GitHub; the current folder is a clone of it")
    count.add_argument("--last", type=_above_zero, default=20, metavar="N", help="how many merged pull requests; 20")
    count.add_argument("--days", type=_above_zero, default=14, metavar="N", help="how long later fixes count; 14")
    count.add_argument("--compare", metavar="LABEL", help="compare the pull requests with this label with the others")
    count.add_argument("--bug-label", default="bug", metavar="LABEL", help="the label of issues that are bugs; bug")
    count.add_argument("--review-comment", type=_pattern, metavar="PATTERN", help=REVIEW)
    count.add_argument("--json", action="store_true", help="print the report as JSON")
    count.set_defaults(command=_measure)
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
    _print(json.dumps(report.record(), indent=2) if arguments.json else _shown(report))
    return CODES[report.answer]


def _print(text: str) -> None:
    try:
        print(text, flush=True)
    except OSError:  # nobody reads it, or a disk is full; the exit code still tells the answer
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())  # or Python fails again when it ends


def _shown(report: checks.Report) -> str:
    width = max((len(result.name) for result in report.checks), default=0)
    lines = []
    for result in report.checks:
        lines.append(f"{result.answer:<11}  {result.name:<{width}}  {result.reason} ({result.seconds:.1f} s)")
        if result.answer != "pass":
            lines += [f"    {line}" for line in result.output.splitlines()]
    left_out = f" Left out: {', '.join(report.left_out)}." if report.left_out else ""
    return "\n".join([*lines, f"{report.answer}: {report.reason}.{left_out}"])


def _measure(arguments: argparse.Namespace) -> int:
    try:
        found = measure.measure(
            arguments.repository,
            Path(),
            count=arguments.last,
            days=arguments.days,
            label=arguments.compare,
            bug_label=arguments.bug_label,
            review=arguments.review_comment,
        )
    except (measure.MeasureError, HistoryError) as error:
        print(f"nothing was counted: {error}", file=sys.stderr)
        return NOT_CHECKED
    _print(json.dumps(found.record(), indent=2) if arguments.json else _counted(found))
    return PASS


def _counted(found: measure.Measured) -> str:
    def cell(value: float | None) -> str:
        return "unknown" if value is None else f"{value:.4g}"

    heads = ["pull request", *(name.replace("_", " ") for name in measure.MEASURES)]
    rows = [[f"#{task.number}", *(cell(getattr(task, name)) for name in measure.MEASURES)] for task in found.tasks]
    lines = ["  ".join(text.rjust(len(head)) for text, head in zip(row, heads, strict=True)) for row in [heads, *rows]]
    for one in found.differences:
        averages = f"{cell(one.labelled)} with {found.label}, {cell(one.others)} without"
        often = "" if one.chance is None else "less than 1%" if one.chance < 0.01 else f"{one.chance:.0%}"
        chance = often and f" (by chance in {often} of cases)"
        lines.append(f"{one.measure.replace('_', ' ')}: {averages}: {one.says}{chance}")
    return "\n".join(lines)
