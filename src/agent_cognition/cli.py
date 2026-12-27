"""The command line."""

import argparse
import contextlib
import getpass
import json
import math
import os
import re
import signal
import sys
import traceback
from collections.abc import Sequence
from pathlib import Path

from agent_cognition import (
    __version__,
    actions,
    bench,
    checks,
    contract,
    hooks,
    loop,
    mcp,
    measure,
    models,
    policy,
    probe,
    schema,
    settings,
    usage,
)
from agent_cognition.actions import Action, Approval
from agent_cognition.events import Event, LogError, Writer, read
from agent_cognition.history import HistoryError
from agent_cognition.points import AGAIN, Part, Say
from agent_cognition.settings import SettingsError

PASS, FAIL, NOT_CHECKED = 0, 1, 2
CODES: dict[checks.Answer, int] = {"pass": PASS, "fail": FAIL, "not checked": NOT_CHECKED}
CHECK = f"""\
Run the checks that {settings.FILE} names, and say whether the work is proven.
Exit code {PASS} is pass, {FAIL} is fail, and {NOT_CHECKED} is not checked, which is never a pass."""
SETTINGS = f"the settings, {settings.FILE} unless given; the checks run in the folder that holds them"
HELD = "read the settings from the input, so that nobody can change them meanwhile; FILE only names their folder"

MEASURE = "Count review rounds, repeated failures, people's comments, reverts and later fixes. Less is better."
LEFT_OUT = "a check whose failures don't count, such as a review that is a check too; may be repeated"
BENCH = f"""Let agents try tasks with a known answer, and count what each one solves, costs and takes.
Every try is added to the log.  What the log knows already is not tried again.
Exit code {PASS} means that every try got an answer, and {NOT_CHECKED} that some did not, or that the cost ended it."""
AGENTS = "a file that names the agents to try, and the command that starts each"
COST = "begin no other try once all in the log cost this much, or if nobody knows what one of them cost"
EACH = "what one try can cost: with --cost, that much must be left, and a try that doesn't tell counts as this much"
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
LOG = Path(".agent-cognition", "log.jsonl")
USAGE = "Count tokens, what came from a server's cache, and cost, from the log.  No model is asked."
RUN = f"""\
Give a goal to a model, which works on it one action at a time until it is done or a limit ends the run.
{settings.FILE} names the models, the tools, the limits and what each role may do.
Exit code {PASS} means that the model says the goal is reached, {FAIL} that it is not, or that a limit ended the run,
and {NOT_CHECKED} that there was no run, that the model gave no answer, or that the work could not be checked.
If the settings name checks, a goal is reached only when none of them fails.  They run what the agent wrote, so its
role must allow what is permanent, or a person is asked."""
RUNS = f"the settings, {settings.FILE} unless given; {policy.FILE} is looked for beside them"
MCP = """\
Offer the checks as a tool to an agent that speaks the Model Context Protocol, over the standard input and output.
The agent's own program starts this command.  It ends when that program closes its side."""
HOOK = f"""\
Run the checks when a coding agent ends its turn, and send it back to work if one fails, {hooks.TIMES} times at most.
The agent starts this command by itself, once its settings say so.  docs/HOOKS.md shows them for each agent.
The answer is on the output, and exit code 1 means that there is none.  The agent goes on without it then."""
NEAREST = f"the settings; without it, the nearest {settings.FILE} of the project in which the agent was started"
CONTEXT = "where the run stands in your work, such as stage=build; kept in the log; may be repeated"
WIDEST = 200  # characters of an action that a person is shown


def _pattern(text: str) -> re.Pattern[str]:
    try:
        return re.compile(text)
    except re.error as error:
        raise argparse.ArgumentTypeError(f"{text!r} is no regular expression: {error}") from None


def _pair(text: str) -> tuple[str, str]:
    name, _, value = text.partition("=")
    if not (name and value):
        raise argparse.ArgumentTypeError("must be a name and a value, such as stage=build")
    return name, value


def _above_zero(text: str) -> int:
    number = int(text)
    if number < 1:
        raise ValueError
    return number


def _money(text: str) -> float:
    number = float(text)
    if not 0 < number < math.inf:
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
    check.add_argument("--stdin", action="store_true", help=HELD)
    check.add_argument("--json", action="store_true", help="print the report as JSON")
    check.add_argument("--log", type=Path, metavar="FILE", help="also add the report to this event log")
    check.set_defaults(command=_check)
    count = commands.add_parser("measure", help="count what shows whether a part helps", description=MEASURE)
    count.add_argument("repository", metavar="OWNER/NAME", help="on GitHub; the current folder is a clone of it")
    count.add_argument("--last", type=_above_zero, default=20, metavar="N", help="how many merged pull requests; 20")
    count.add_argument("--days", type=_above_zero, default=14, metavar="N", help="how long later fixes count; 14")
    count.add_argument("--compare", metavar="LABEL", help="compare the pull requests with this label with the others")
    count.add_argument("--branch", default="", metavar="NAME", help="into which they were merged; the default one")
    count.add_argument("--leave-out", action="append", default=[], metavar="CHECK", help=LEFT_OUT)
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
    trial.add_argument("--cost", type=_money, metavar="MOST", help=COST)
    trial.add_argument("--try-cost", type=_money, metavar="MOST", help=EACH)
    trial.add_argument("--json", action="store_true", help="print the counts as JSON")
    trial.set_defaults(command=_bench)
    prober = commands.add_parser("probe", help="measure a model's tier", description=PROBE, formatter_class=raw)
    prober.add_argument("name", metavar="NAME", help="the model, as the settings call it")
    prober.add_argument("--settings", type=Path, default=Path(settings.FILE), metavar="FILE", help=MODELS)
    prober.add_argument("--json", action="store_true", help="print the questions and how each was answered as JSON")
    prober.add_argument("--log", type=Path, metavar="FILE", help="also add all that is said to this event log")
    prober.set_defaults(command=_probe)
    worker = commands.add_parser("run", help="give a goal to a model", description=RUN, formatter_class=raw)
    worker.add_argument("goal", nargs="?", metavar="GOAL", help="what to do; without it, the input says so")
    worker.add_argument("--model", required=True, metavar="NAME", help="the model, as the settings call it")
    worker.add_argument("--role", default="", metavar="NAME", help="what it may do; without a role it may only look")
    worker.add_argument("--settings", type=Path, default=Path(settings.FILE), metavar="FILE", help=RUNS)
    worker.add_argument("--folder", type=Path, metavar="DIR", help="the project; the folder of the settings")
    worker.add_argument("--context", action="append", default=[], type=_pair, metavar="NAME=VALUE", help=CONTEXT)
    worker.add_argument("--log", type=Path, metavar="FILE", help="the event log; .agent-cognition/log.jsonl")
    worker.add_argument("--run", metavar="ID", help="its name in the log; one that was broken off goes on")
    worker.add_argument("--json", action="store_true", help="print the result as JSON")
    worker.add_argument("--unproven", action="store_true", help="take the model's word instead of running the checks")
    worker.set_defaults(command=_run)
    server = commands.add_parser("mcp", help="offer the checks to an agent that speaks MCP", description=MCP)
    server.add_argument("--settings", type=Path, default=Path(settings.FILE), metavar="FILE", help=SETTINGS)
    server.add_argument("--log", type=Path, metavar="FILE", help="also add each report to this event log")
    server.set_defaults(command=_mcp)
    used = commands.add_parser("usage", help="count what the calls of models took", description=USAGE)
    used.add_argument("log", type=Path, nargs="?", default=LOG, metavar="LOG", help=f"the event log; {LOG.as_posix()}")
    used.add_argument("--by", choices=usage.BY, default="run", help="what each line stands for; run")
    used.add_argument("--last", type=_above_zero, default=20, metavar="N", help="how many lines at most; 20")
    used.add_argument("--json", action="store_true", help="print the counts as JSON")
    used.set_defaults(command=_usage)
    turn = commands.add_parser("hook", help="prove the work of a coding agent at each turn", description=HOOK)
    turn.add_argument("--settings", type=Path, metavar="FILE", help=NEAREST)
    turn.add_argument("--times", type=_above_zero, default=hooks.TIMES, metavar="N", help="how often it is sent back")
    turn.set_defaults(command=_hook)
    try:
        arguments = parser.parse_args(argv)
    except SystemExit as end:  # an agent takes 2 for a sign that it has to go on
        first = (sys.argv[1:] if argv is None else argv)[:1]
        raise SystemExit(FAIL if end.code and first == ["hook"] else end.code) from None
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
        held = sys.stdin.buffer.read() if arguments.stdin else None
        report = checks.run(checks.load(file, held), file.parent, arguments.names)
    except SettingsError as error:
        report = checks.Report("not checked", str(error))
    if arguments.log:
        try:
            Writer(arguments.log).add(checks.KIND, report.record())
        except (LogError, OSError) as error:
            print(f"the report is not in the log: {error}", file=sys.stderr)
    _print(json.dumps(report.record(), indent=2) if arguments.json else report.shown())
    return CODES[report.answer]


def _print(text: str) -> None:
    try:
        print(text, flush=True)
    except OSError:  # nobody reads it, or a disk is full; the exit code still tells the answer
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())  # or Python fails again when it ends


def _mcp(arguments: argparse.Namespace) -> int:
    mcp.Server(arguments.settings, sys.stdout.buffer, arguments.log).serve(sys.stdin.buffer)
    return PASS


def _hook(arguments: argparse.Namespace) -> int:
    try:
        found, told = hooks.answer(sys.stdin.buffer.read(), Path.cwd(), arguments.settings, arguments.times)
    except (Exception, KeyboardInterrupt) as error:  # with 2, the agent would have to go on and could not know why
        print(f"nothing was checked: {str(error) or 'stopped'}", file=sys.stderr)
        return FAIL
    if told:
        print(told, file=sys.stderr)
    _print(json.dumps(found))
    return PASS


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


def _run(arguments: argparse.Namespace) -> int:
    asked: dict[str, list[str]] = {}
    for name, value in arguments.context:
        asked.setdefault(name, []).append(value)
    shown = _Shown()
    try:
        goal = arguments.goal or sys.stdin.buffer.read().decode("utf-8")
        if not goal.strip():
            raise SettingsError("there is no goal")
        found = loop.start(
            goal,
            arguments.settings,
            arguments.model,
            arguments.role,
            arguments.folder,
            arguments.log,
            arguments.run,
            _approve if sys.stdin.isatty() else None,
            asked,
            [shown],
            not arguments.unproven,
        )
    except (ValueError, OSError) as error:
        lost = f"the run was cut off, and goes on with --run {shown.run}: {error}"
        print(lost if shown.live else f"there was no run: {error}", file=sys.stderr)
        return NOT_CHECKED
    proof = {"pass": " (the checks passed)", "not checked": " (it could not be checked)"}.get(found.proof or "", "")
    said = _plain(f"{found.ending}{proof}: {found.text}")
    _print(json.dumps(found.record(), indent=2) if arguments.json else said)
    if found.changed_tests is None:
        print("nobody can tell whether tests were changed", file=sys.stderr)
    elif found.changed_tests:
        print(_plain(f"look at the tests that it changed: {', '.join(found.changed_tests)}"), file=sys.stderr)
    if found.proof == "not checked":
        return NOT_CHECKED
    endings: dict[loop.Ending, int] = {"reached": PASS, "not reached": FAIL, "stopped": FAIL, "broken off": NOT_CHECKED}
    return endings[found.ending]


class _Shown(Part):
    """Shows a person what an agent does while it does it, but not what was done before a run goes on."""

    run = ""
    live = False
    _before = 0  # actions
    _again = ""  # what to say of an attempt that begins as soon as the run goes on

    def before_model(self) -> Say:
        if not self.live and self._before:
            print(f"it goes on after {self._before} action{'' if self._before == 1 else 's'}", file=sys.stderr)
        if not self.live and self._again:
            print(self._again, file=sys.stderr)
        self.live = True
        return Say()

    def see(self, event: Event) -> None:
        if event.kind == loop.RUN:
            if not self.run:
                print(f"run {event.run}", file=sys.stderr)
            self.run = event.run
            self._again = ""  # that one began before
        elif event.kind == AGAIN:
            number, most, why = event.data["attempt"], event.data["most"], event.data["why"]
            self._again = f"attempt {number} of {most} begins, because the one before has failed: {why}"
            if self.live:
                print(self._again, file=sys.stderr)
        elif not self.live:
            self._before += event.kind == actions.ACTION
        elif event.kind == actions.ACTION:
            print(f"{event.data['tool']} {_line(json.dumps(event.data['arguments']))}", file=sys.stderr)
        elif event.kind == actions.OUTCOME:
            print(f"    {event.data['answer']}: {_line(event.data['text'])}", file=sys.stderr)
            if "detail" in event.data:
                print(f"    {_line(event.data['detail'])}", file=sys.stderr)
        elif event.kind == checks.KIND and event.data["answer"] == "not checked":
            why = [f"{one['name']}: {one['reason']}" for one in event.data["checks"] if one["answer"] == "not checked"]
            print(f"    not checked: {_line('; '.join(why))}", file=sys.stderr)


def _line(text: str) -> str:
    text = " ".join(text.split())
    return _plain(text if len(text) <= WIDEST else f"{text[:WIDEST]}...")


def _plain(text: str) -> str:
    """A text that can't do anything to the screen, such as hide what a person is asked."""
    return "".join(one if one.isprintable() or one in "\n\t" else ascii(one)[1:-1] for one in text)


def _approve(action: Action) -> Approval:
    print(f"May it do this? {action.tool} {json.dumps(dict(action.arguments), indent=2)}", file=sys.stderr)
    print("Type yes, or say why not: ", end="", file=sys.stderr, flush=True)
    try:
        said = input().strip()
    except EOFError:
        said = "nobody answered"
    try:
        who = getpass.getuser()
    except (OSError, KeyError, ImportError):  # the account has no name, as in some containers
        who = "the person at the screen"
    return Approval(said == "yes", who, "" if said == "yes" else said)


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
            branch=arguments.branch,
            left_out=arguments.leave_out,
        )
    except (measure.MeasureError, HistoryError) as error:
        print(f"nothing was counted: {error}", file=sys.stderr)
        return NOT_CHECKED
    _print(json.dumps(found.record(), indent=2) if arguments.json else _counted(found))
    return PASS


def _usage(arguments: argparse.Namespace) -> int:
    try:
        log = read(arguments.log)
    except (LogError, OSError) as error:
        print(f"nothing was counted: {error}", file=sys.stderr)
        return NOT_CHECKED
    if log.cut:
        print(f"not counted, because a crash cut them short: {len(log.cut)} lines of the log", file=sys.stderr)
    found = usage.uses(log.events, arguments.by)[-arguments.last :]
    if not found:
        print(f"nothing was counted: {arguments.log} holds no call of a model", file=sys.stderr)
        return NOT_CHECKED
    _print(json.dumps(usage.report(arguments.by, found), indent=2) if arguments.json else _used(arguments.by, found))
    return PASS


def _used(by: usage.By, found: Sequence[usage.Use]) -> str:
    heads = ["calls", "unusable", "tokens in", "sent before", "from a cache", "tokens out", "cost", "seconds"]
    rows = [[by, *heads]]
    for one in found:
        tokens = [_sum(one, "input_tokens", ",d"), *(_cell(share, ".0%") for share in one.shares)]
        tokens += [_sum(one, "output_tokens", ",d"), _sum(one, "cost", ".4f")]
        seconds = sum(call.seconds for call in one.calls)
        rows.append([one.name, f"{len(one.calls)}", f"{one.unusable}", *tokens, f"{seconds:.0f}"])
    missed = ", ".join(one.name for one in found if one.missed)
    advice = "the server could have kept much more of what it read; docs/MODELS.md says what each one needs"
    return "\n".join([*_table(rows), *([f"{missed}: {advice}"] if missed else [])])


def _sum(use: usage.Use, count: str, form: str) -> str:
    """A sum, with a + if some of the calls did not tell their part."""
    told = use.told(count)
    return _cell(sum(told) if told else None, form) + "+" * (0 < len(told) < len(use.calls))


def _cell(value: float | None, form: str) -> str:
    return "unknown" if value is None else format(value, form)


def _table(rows: Sequence[Sequence[str]]) -> list[str]:
    widths = [max(len(row[n]) for row in rows) for n in range(len(rows[0]))]
    return ["  ".join(text.rjust(width) for text, width in zip(row, widths, strict=True)) for row in rows]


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
        if arguments.try_cost and not arguments.cost:
            raise bench.BenchError("--try-cost says nothing without --cost, the limit for all tries")
        budget = bench.Budget(arguments.cost, arguments.try_cost) if arguments.cost else None
        ended = ""
        try:
            for one in bench.trials(tasks, agents, arguments.times, Writer(arguments.log), budget):
                print(_tried(one), file=sys.stderr, flush=True)
        except bench.Spent as error:  # what was tried until then is told all the same
            ended = str(error)
            print(f"the bench stopped: {ended}", file=sys.stderr)
        held = read(arguments.log).events if arguments.log.exists() else []
        results = bench.recorded(held, tasks, agents, arguments.times)
    except (bench.BenchError, LogError, OSError) as error:
        print(f"the bench stopped: {error}", file=sys.stderr)
        return NOT_CHECKED
    found = bench.report(results)
    _print(json.dumps(found.record(), indent=2) if arguments.json else _scored(found))
    return NOT_CHECKED if ended or any(score.not_checked for score in found.scores) else PASS


def _proven(tasks: Sequence[bench.Task]) -> int:
    wrong = [text for task in tasks for text in bench.unfit(task)]
    _print("\n".join([*wrong, f"{len(tasks)} tasks, {len(wrong)} faults in them"]))
    return FAIL if wrong else PASS


def _tried(one: bench.Result) -> str:
    cost = "" if one.cost is None else f", ${one.cost:.2f}"
    answer = {"pass": "solved", "fail": "not solved"}.get(one.answer, one.answer)
    return f"{answer:<11}  {one.agent}  {one.task}  {one.reason} ({one.seconds:.0f} s{cost})"


def _scored(found: bench.Report) -> str:
    rows = [["agent", "solved", "with a fault", "not checked", "cost", "tokens in", "cached", "tokens out", "seconds"]]
    rows[0] += ["cost per solved", "tokens per solved"]
    for one in found.scores:
        solved = (f"{one.solved} of {one.tries}", f"{one.faults_solved} of {one.faults_tried}", str(one.not_checked))
        tokens = [_cell(count, ",.0f") for count in (one.input_tokens, one.cached_tokens, one.output_tokens)]
        per_solved = (_cell(one.cost_per_solved, ".3f"), _cell(one.tokens_per_solved, ",.0f"))
        rows.append([one.agent, *solved, _cell(one.cost, ".3f"), *tokens, _cell(one.seconds, ".0f"), *per_solved])
    lines = _table(rows)
    for two in found.differences:
        averages = f"{two.first} {_cell(two.first_average, '.3g')}, {two.second} {_cell(two.second_average, '.3g')}"
        lines.append(f"{two.measure}: {averages}: {two.says}{_often(two.chance)}")
    return "\n".join(lines)
