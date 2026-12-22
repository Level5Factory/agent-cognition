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

from agent_cognition import __version__, bench, checks, contract, measure, models, policy, probe, schema, settings
from agent_cognition.events import LogError, Writer, read
from agent_cognition.history import HistoryError
from agent_cognition.settings import SettingsError

PASS, FAIL, NOT_CHECKED = 0, 1, 2
CODES: dict[checks.Answer, int] = {"pass": PASS, "fail": FAIL, "not checked": NOT_CHECKED}
CHECK = f"""\
Run the checks that {settings.FILE} names, and say whether the work is proven.
Exit code {PASS} is pass, {FAIL} is fail, and {NOT_CHECKED} is not checked, which is never a pass."""
SETTINGS = f"the settings, {settings.FILE} unless given; the checks run in the folder that holds them"

MEASURE = "Count review rounds, repeated failures, people's comments, reverts and later fixes. Less is better."
BENCH = f"""Let agents try tasks with a known answer, and count what each one solves, costs and takes.
Every try is added to the log.  What the log knows already is not tried again.
Exit code {PASS} means that every try got an answer, and {NOT_CHECKED} that some did not."""
AGENTS = "a file that names the agents to try, and the command that starts each"
UNFIT = "try no agent; see that each check refuses the untouched project and takes the solution"
ANSWER = f"""\
Read a model's plain-text answer, repair its format, and see that it fits a JSON Schema.
Exit code {PASS} prints the object that the model gave, and {FAIL} what to say to the model so that it answers again."""
PROBE = f"""\
Measure how much can be asked of a model at once, with up to nine short questions.
Exit code {PASS} prints the model's tier, {FAIL} means that even the easiest questions are too hard for it, and
{NOT_CHECKED} that it could not be asked.  A model of a vendor that {policy.FILE} does not list is not asked."""
MODELS = f"the settings that name the model, {settings.FILE} unless given; {policy.FILE} is looked for beside them"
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
    check.add_argument("--settings", type=Path, default=Path(settings.FILE), metavar="FILE", help=SETTINGS)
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
    reader = commands.add_parser("answer", help="read a model's answer", description=ANSWER, formatter_class=raw)
    reader.add_argument("schema", type=Path, metavar="SCHEMA", help="the JSON Schema that the answer must fit")
    reader.add_argument(
        "said", type=Path, nargs="?", metavar="FILE", help="holds the answer; without it, the input does"
    )
    how = reader.add_mutually_exclusive_group()
    how.add_argument("--ask", action="store_true", help="read nothing, and print the part of a prompt that asks for it")
    how.add_argument("--json", action="store_true", help="print the object, the repairs and the problems as JSON")
    reader.set_defaults(command=_answer)
    trial = commands.add_parser("bench", help="try agents at tasks with a known answer", description=BENCH)
    trial.add_argument("tasks", type=Path, metavar="FOLDER", help="holds the tasks, one file for each")
    what = trial.add_mutually_exclusive_group(required=True)
    what.add_argument("--agents", type=Path, metavar="FILE", help=AGENTS)
    what.add_argument("--prove", action="store_true", help=UNFIT)
    trial.add_argument("--agent", action="append", default=[], metavar="NAME", help="only this one; may be repeated")
    trial.add_argument("--only", action="append", default=[], metavar="TASK", help="only this one; may be repeated")
    trial.add_argument("--times", type=_above_zero, default=1, metavar="N", help="tries of each task; 1")
    trial.add_argument("--log", type=Path, default=Path("bench.jsonl"), metavar="FILE", help="the log; bench.jsonl")
    trial.add_argument("--json", action="store_true", help="print the counts as JSON")
    trial.set_defaults(command=_bench)
    prober = commands.add_parser("probe", help="measure a model's tier", description=PROBE, formatter_class=raw)
    prober.add_argument("name", metavar="NAME", help="the model, as the settings call it")
    prober.add_argument("--settings", type=Path, default=Path(settings.FILE), metavar="FILE", help=MODELS)
    prober.add_argument("--json", action="store_true", help="print the questions and how each was answered as JSON")
    prober.add_argument("--log", type=Path, metavar="FILE", help="also add all that is said to this event log")
    prober.set_defaults(command=_probe)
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
    file: Path = arguments.settings
    try:
        report = checks.run(checks.load(file), file.parent, arguments.names)
    except SettingsError as error:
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


def _answer(arguments: argparse.Namespace) -> int:
    try:
        wanted = contract.Contract(arguments.schema.stem, schema.parse(arguments.schema.read_bytes()))
        if arguments.ask:
            _print(wanted.asks())
            return PASS
        said = arguments.said.read_bytes() if arguments.said else sys.stdin.buffer.read()
        found = contract.read(said.decode("utf-8"), wanted)
    except (OSError, ValueError) as error:
        print(f"nothing was read: {error}", file=sys.stderr)
        return NOT_CHECKED
    if arguments.json:
        _print(json.dumps(found.record(wanted.name), indent=2))
    else:
        for one in found.repairs:
            print(f"repaired: {one.what}, line {one.line}", file=sys.stderr)
        _print(wanted.asks_again(found) if found.value is None else json.dumps(found.value, indent=2))
    return FAIL if found.value is None else PASS


def _probe(arguments: argparse.Namespace) -> int:
    file: Path = arguments.settings
    try:
        known = models.load(file)
        if arguments.name not in known:
            raise SettingsError(f"{file} has no model {arguments.name!r}, only {', '.join(known) or 'none at all'}")
        log = Writer(arguments.log) if arguments.log else None
        call = models.connect(known[arguments.name], policy.load(file.with_name(policy.FILE)), log)
        found = probe.probe(call, log)
    except (SettingsError, models.CallError, LogError, OSError) as error:
        print(f"the model was not measured: {error}", file=sys.stderr)
        return NOT_CHECKED
    if arguments.json:
        _print(json.dumps(found.record(), indent=2))
    else:
        lines = [
            f"{'right' if one.right else 'wrong'}  {one.tier:<8}  {one.question}: {one.reason}" for one in found.tried
        ]
        advice = f'put tier = "{found.tier}" under [models.{arguments.name}] in {file}'
        last = advice if found.tier else "even the easiest questions are too hard for this model"
        _print("\n".join([*lines, last]))
    return PASS if found.tier else FAIL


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


def _often(chance: float | None) -> str:
    """How often chance alone does the same, for a person.  It is never called impossible."""
    if chance is None:
        return ""
    return f" (by chance in {'less than 1%' if chance < 0.01 else format(chance, '.0%')} of cases)"


def _counted(found: measure.Measured) -> str:
    def cell(value: float | None) -> str:
        return "unknown" if value is None else f"{value:.4g}"

    heads = ["pull request", *(name.replace("_", " ") for name in measure.MEASURES)]
    rows = [[f"#{task.number}", *(cell(getattr(task, name)) for name in measure.MEASURES)] for task in found.tasks]
    lines = ["  ".join(text.rjust(len(head)) for text, head in zip(row, heads, strict=True)) for row in [heads, *rows]]
    for one in found.differences:
        averages = f"{cell(one.labelled)} with {found.label}, {cell(one.others)} without"
        lines.append(f"{one.measure.replace('_', ' ')}: {averages}: {one.says}{_often(one.chance)}")
    return "\n".join(lines)


def _bench(arguments: argparse.Namespace) -> int:
    try:
        tasks = bench.tasks(arguments.tasks, arguments.only)
        if arguments.prove:
            return _proven(tasks)
        agents = bench.agents(arguments.agents, arguments.agent)
        known = read(arguments.log).events if arguments.log.exists() else []
        log = Writer(arguments.log)
        for one in bench.trials(tasks, agents, arguments.times, bench.recorded(known, tasks, agents, arguments.times)):
            log.add(bench.KIND, one.record())
            print(_tried(one), file=sys.stderr, flush=True)
        results = bench.recorded(read(arguments.log).events, tasks, agents, arguments.times)
    except (bench.BenchError, LogError, OSError) as error:
        print(f"the bench stopped: {error}", file=sys.stderr)
        return NOT_CHECKED
    found = bench.report(results)
    _print(json.dumps(found.record(), indent=2) if arguments.json else _scored(found))
    return NOT_CHECKED if any(score.not_checked for score in found.scores) else PASS


def _proven(tasks: Sequence[bench.Task]) -> int:
    wrong = [text for task in tasks for text in bench.unfit(task)]
    _print("\n".join([*wrong, f"{len(tasks)} tasks, {len(wrong)} faults in them"]))
    return FAIL if wrong else PASS


def _tried(one: bench.Result) -> str:
    cost = "" if one.cost is None else f", ${one.cost:.2f}"
    answer = {"pass": "solved", "fail": "not solved"}.get(one.answer, one.answer)
    return f"{answer:<11}  {one.agent}  {one.task}  {one.reason} ({one.seconds:.0f} s{cost})"


def _scored(found: bench.Report) -> str:
    def cell(value: float | None, form: str) -> str:
        return "unknown" if value is None else format(value, form)

    rows = [["agent", "solved", "with a fault", "not checked", "cost", "tokens in", "tokens out", "seconds"]]
    for one in found.scores:
        solved = (f"{one.solved} of {one.tries}", f"{one.faults_solved} of {one.faults_tried}", str(one.not_checked))
        tokens = (cell(one.input_tokens, ",.0f"), cell(one.output_tokens, ",.0f"))
        rows.append([one.agent, *solved, cell(one.cost, ".3f"), *tokens, cell(one.seconds, ".0f")])
    widths = [max(len(row[n]) for row in rows) for n in range(len(rows[0]))]
    lines = ["  ".join(text.rjust(width) for text, width in zip(row, widths, strict=True)) for row in rows]
    for two in found.differences:
        averages = f"{two.first} {cell(two.first_average, '.3g')}, {two.second} {cell(two.second_average, '.3g')}"
        lines.append(f"{two.measure}: {averages}: {two.says}{_often(two.chance)}")
    return "\n".join(lines)
