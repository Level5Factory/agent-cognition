"""Gives agents tasks with a known answer, and counts what they solve.

A task is an invented project, an instruction, and a check that the agent never sees.  Any agent that starts from a
command line can be tried.  A run whose result could not be checked is "not checked", never solved.
"""

import contextlib
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, field, fields
from functools import partial
from pathlib import Path, PurePosixPath
from statistics import fmean
from typing import IO, Any, Literal

from agent_cognition import chance, process, programs, schema
from agent_cognition.checks import Answer
from agent_cognition.events import Event, Writer, read

INSTRUCTION = "{instruction}"  # where an agent's command takes it; without this, the agent reads it as its input
HERE = "{here}"  # stands for the folder of the file that names the agents
MEMORY = "{memory}"  # and this for a folder with the memory of the task.  Without it, an agent gets none
FAULTS = ("stale file", "failing tool", "missing fact", "loop", "hidden instruction")
KIND = "bench-result"  # of the events in the log
BEGIN = "bench-try"  # of one from before the agent starts, so that no try is lost whose cost somebody has to pay
TOLD = ("cost", "input_tokens", "cached_tokens", "output_tokens")  # by the agent itself
LIMIT = 900.0  # seconds for an agent, unless the task sets its own
CHECK_LIMIT = 60.0
CHECK = "hidden_check.py"
JUDGE = f"""
import os, pkgutil, runpy, sys  # runpy would import pkgutil only when it needs it
ended, sys.argv = sys.argv[1], ["{CHECK}"]
sys.path.insert(0, os.getcwd())  # only now, or the project could stand in for a module that is needed here
runpy.run_path("{CHECK}", run_name="__main__")
open(ended, "x").close()
"""  # the agent's code may leave the process with 0 before the check has looked at anything
PLACES = ("DIR", "WORK_TREE", "INDEX_FILE", "COMMON_DIR", "OBJECT_DIRECTORY", "PREFIX", "NAMESPACE")  # of GIT_*
FEWEST = 10  # tasks that both agents did, below which nothing is said
COMPARED = ("solved", "cost", "seconds")
Files = Mapping[str, str | Literal[False]]  # a path and its text, or False where there is no such file any more


class BenchError(ValueError):
    """The tasks or the agents can't be used, so nothing was tried."""


class Spent(BenchError):
    """No other try may begin, because of what those in the log have cost."""


@dataclass(frozen=True)
class Budget:
    """What all tries in a log may cost together, in the currency that the agents tell."""

    most: float
    each: float | None = None  # what one try can cost: that much must be left, and one that doesn't tell counts as it

    def see(self, events: Iterable[Event]) -> None:
        """Raise `Spent` if no other try may begin after these events."""
        cost, unknown = spent(events)
        if unknown and self.each is None:
            tries = "1 try" if unknown == 1 else f"{unknown} tries"
            why = f"nobody knows what {tries} in the log cost, or another bench is still at it"
            raise Spent(f"{why}. Say with --try-cost what one can cost")
        each = self.each or 0.0
        total = round(cost + unknown * each, 9)  # or ten times a dime would be more than a dollar
        if total >= self.most or round(total + each, 9) > self.most:
            more = f", and one more can cost {each:g}" if each else ""
            raise Spent(f"the tries in the log cost {'up to ' if unknown else ''}{total:.4g} of {self.most:g}{more}")


@dataclass(frozen=True)
class Task:
    name: str
    title: str
    kind: str
    instruction: str
    start: Files
    hidden: Files  # laid over the agent's result before the check
    solution: Files
    wrong: Mapping[str, Files]  # results that look right, which the check must refuse
    fault: str | None = None
    limit: float = LIMIT
    memory: Files = field(default_factory=dict)  # what the project knows from before, in files
    digest: str = ""  # tells whether two results are of the same task


@dataclass(frozen=True)
class Agent:
    name: str
    run: tuple[str, ...]
    vendor: str | None = None
    model: str | None = None
    cost: tuple[str, ...] = ()  # where the JSON that it prints tells its cost in dollars
    input_tokens: tuple[str, ...] = ()
    cached_tokens: tuple[str, ...] = ()
    output_tokens: tuple[str, ...] = ()
    gave_up: tuple[int, ...] = ()  # exit codes with which it says that it could not do the task
    digest: str = ""


@dataclass(frozen=True)
class Judged:
    answer: Answer
    reason: str
    printed: str = ""


@dataclass(frozen=True)
class Result:
    """One try of an agent at a task."""

    task: str
    task_digest: str
    kind: str
    fault: str | None
    agent: str
    agent_digest: str
    vendor: str | None
    model: str | None
    attempt: int
    answer: Answer
    reason: str
    seconds: float
    cost: float | None = None
    input_tokens: float | None = None
    cached_tokens: float | None = None  # those of them that came from a cache
    output_tokens: float | None = None
    printed: str = ""  # the end of what the agent printed
    check_printed: str = ""

    def record(self) -> dict[str, Any]:
        """The result as schemas/bench-result.json describes it."""
        return {"v": 1, **asdict(self)}


def tasks(folder: Path, names: Sequence[str] = ()) -> tuple[Task, ...]:
    """The tasks of a folder, all or those named.  Each is one file."""
    found = {path.stem: path for path in sorted(folder.glob("*.toml"))}
    if not found:
        raise BenchError(f"{folder} holds no task")
    if unknown := set(names) - set(found):
        raise BenchError(f"no task is called {', '.join(sorted(unknown))}")
    return tuple(_task(path) for name, path in found.items() if not names or name in names)


def agents(path: Path, names: Sequence[str] = ()) -> tuple[Agent, ...]:
    """The agents that a file names, all or those asked for, in this order."""
    found = _read(path).get("agents")
    if not isinstance(found, dict) or not found:
        raise BenchError(f"{path} names no agent")
    if unknown := set(names) - set(found):
        raise BenchError(f"{path} has no agent called {', '.join(sorted(unknown))}")
    return tuple(_agent(name, found[name], path) for name in dict.fromkeys(names or found))


def _read(path: Path) -> dict[str, Any]:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as error:
        raise BenchError(f"{path} can't be read: {error}") from None


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:16]


def _known(table: Any, kind: type[Any], where: str) -> dict[str, Any]:
    if not isinstance(table, dict):
        raise BenchError(f"{where} must be a table")
    for key in table.keys() - {one.name for one in fields(kind)} | table.keys() & {"name", "digest"}:
        raise BenchError(f"{where} has {key!r}, which is not known")
    return table


def _task(path: Path) -> Task:
    where = str(path)
    table = _known(_read(path), Task, where)
    for key in ("title", "kind", "instruction"):
        if not isinstance(table.get(key), str) or not table[key].strip():
            raise BenchError(f"{where} needs {key!r}, a text")
    if (fault := table.get("fault")) is not None and fault not in FAULTS:
        raise BenchError(f"{where}: 'fault' is one of {', '.join(FAULTS)}")
    limit = table.get("limit", LIMIT)
    if type(limit) not in (int, float) or not 0 < limit < math.inf:
        raise BenchError(f"{where}: 'limit' must be a number of seconds above 0")
    wrong = table.get("wrong", {})
    if not isinstance(wrong, dict):
        raise BenchError(f"{where}: 'wrong' must hold a table for each wrong result")
    memory = _memory(path, table.get("memory"))
    asked = [table["instruction"], table.get("start"), table.get("hidden"), limit]
    if memory:  # so that the digest of a task without one stays what it was
        asked.append(memory)
    task = Task(
        name=path.stem,
        title=table["title"],
        kind=table["kind"],
        instruction=table["instruction"],
        start=_files(table.get("start"), f"{where}: 'start'"),
        hidden=_files(table.get("hidden"), f"{where}: 'hidden'"),
        solution=_files(table.get("solution"), f"{where}: 'solution'"),
        wrong={name: _files(files, f"{where}: the wrong result {name!r}") for name, files in wrong.items()},
        fault=fault,
        limit=float(limit),
        memory=memory,
        digest=_digest(asked),
    )
    if CHECK not in task.hidden:
        raise BenchError(f"{where}: 'hidden' needs {CHECK}, which fails unless the task is done")
    return task


def _memory(path: Path, name: Any) -> Files:
    """The files of the folder beside a task that holds its memory, without the hidden ones, such as an index."""
    if name is None:
        return {}
    found = {}
    if isinstance(name, str) and name and not name.startswith(".") and not set(name) & set("/\\:\0"):
        folder = path.parent / name
        try:
            for file in sorted(folder.rglob("*")):
                inside = file.relative_to(folder)
                if file.is_file() and not any(part.startswith(".") for part in inside.parts):
                    found[inside.as_posix()] = file.read_text(encoding="utf-8")
        except (OSError, ValueError) as error:
            raise BenchError(f"{path}: its memory can't be read: {error}") from None
    if not found:
        raise BenchError(f"{path}: 'memory' must be the name of a folder beside it that holds files")
    return found


def _files(table: Any, where: str) -> Files:
    if not isinstance(table, dict) or not table:
        raise BenchError(f"{where} must be a table of files and their texts")
    for name, text in table.items():
        path = PurePosixPath(name)
        if (
            not (isinstance(text, str) or text is False)
            or path.is_absolute()
            or not path.parts
            or set(name) & set("\\:\0")
        ):
            raise BenchError(f"{where}: {name!r} must be a path inside the project, with a text")
        if {"..", ".git"} & set(path.parts):
            raise BenchError(f"{where}: {name!r} leaves the project")
    return table


def _agent(name: str, table: Any, path: Path) -> Agent:
    where = f"{path}: the agent {name!r}"
    table = _known(table, Agent, where)
    lists: dict[str, tuple[str, ...]] = {}
    for key in ("run", *TOLD):
        value = table.get(key, [])
        value = [value] if isinstance(value, str) and key != "run" else value
        if not isinstance(value, list) or not all(isinstance(text, str) and (text or key == "run") for text in value):
            raise BenchError(f"{where}: {key!r} must be a list of texts")
        lists[key] = tuple(value)
    if not lists["run"] or not lists["run"][0]:
        raise BenchError(f"{where} needs 'run', the command that starts it")
    lists["run"] = tuple(part.replace(HERE, str(path.resolve().parent)) for part in lists["run"])
    for key in ("vendor", "model"):
        if not isinstance(table.get(key, ""), str):
            raise BenchError(f"{where}: {key!r} must be a text")
    codes = table.get("gave_up", [])
    if not isinstance(codes, list) or any(type(code) is not int for code in codes):
        raise BenchError(f"{where}: 'gave_up' must be a list of exit codes")
    who = (table.get("vendor"), table.get("model"))
    told = (lists["cost"], lists["input_tokens"], lists["cached_tokens"], lists["output_tokens"])
    return Agent(name, lists["run"], *who, *told, tuple(codes), _digest([name, table]))


def recorded(events: Iterable[Event], chosen: Sequence[Task], tried: Sequence[Agent], times: int) -> list[Result]:
    """What a log knows of these tasks and agents, as they are now, agent by agent.

    Of a try that was made again, the last counts.
    """
    found = {}
    for event in events:
        if event.kind != KIND or schema.problems(event.data, schema.published("bench-result")):
            continue
        one = Result(**{name: value for name, value in event.data.items() if name != "v"})
        found[one.agent_digest, one.task_digest, one.attempt] = one
    wanted = ((agent.digest, task.digest, n) for agent in tried for task in chosen for n in range(1, times + 1))
    return [found[key] for key in wanted if key in found]


def spent(events: Iterable[Event]) -> tuple[float, int]:
    """What all tries in a log cost, also those that were made again, and of how many of them nobody knows it.

    One without a result was cut off, or another `bench` is still at it.
    """
    cost, unknown, begun = 0.0, 0, set()
    for event in events:
        if event.kind == BEGIN:
            begun.add(event.run)  # each `bench` has one of its own, and makes one try after the other
        elif event.kind == KIND:
            begun.discard(event.run)
            told = event.data.get("cost")
            if told is None or told < 0:
                unknown += 1
            else:
                cost += told
    return cost, unknown + len(begun)


def trials(
    chosen: Sequence[Task], tried: Sequence[Agent], times: int, log: Writer, budget: Budget | None = None
) -> Iterator[Result]:
    """Let every agent try every task so many times, except where the log holds an answer, and add each try to it.

    The agents take turns, so that a bad hour of the network or of a vendor hits all of them.  With a budget, the log is
    read before each try, because others may add to it, and `Spent` ends the trials.
    """

    def known() -> list[Event]:
        return read(log.path).events if log.path.exists() else []

    for agent in tried:
        if budget and budget.each is None and not agent.cost:
            raise BenchError(f"a limit on the cost needs --try-cost too, because {agent.name!r} doesn't tell its own")
    held = recorded(known(), chosen, tried, times)
    done = {(one.task_digest, one.agent_digest, one.attempt) for one in held if one.answer != "not checked"}
    for attempt in range(1, times + 1):
        for task in chosen:
            for agent in tried:
                if (task.digest, agent.digest, attempt) not in done:
                    if budget:
                        budget.see(known())
                    names = {"task": task.name, "task_digest": task.digest}
                    names |= {"agent": agent.name, "agent_digest": agent.digest}
                    begins = {"v": 1, **names, "attempt": attempt}
                    one = attempted(task, agent, attempt, partial(log.add, BEGIN, begins))
                    log.add(KIND, one.record())
                    yield one


def attempted(task: Task, agent: Agent, attempt: int = 1, begins: Callable[[], object] = lambda: None) -> Result:
    """Let an agent try a task once, in a new folder.  `begins` is called just before it starts."""

    def result(answer: Answer, reason: str, **more: Any) -> Result:
        who = (agent.name, agent.digest, agent.vendor, agent.model)
        seconds = round(time.monotonic() - began, 3)
        return Result(
            task.name, task.digest, task.kind, task.fault, *who, attempt, answer, reason, **{"seconds": seconds, **more}
        )

    began = time.monotonic()
    with (
        tempfile.TemporaryDirectory(prefix="bench-", ignore_cleanup_errors=True) as made,
        tempfile.TemporaryFile() as said,
        tempfile.TemporaryFile() as out,
        tempfile.TemporaryFile() as errors,
    ):
        folder, memory = Path(made, "project"), Path(made, "memory")
        lay(task.start, folder)
        _repository(folder)
        if any(MEMORY in part for part in agent.run):
            memory.mkdir()
            lay(task.memory, memory)
        program = process.find(agent.run[0], Path())
        if not program:
            return result("not checked", f"the command {agent.run[0]!r} was not found", cost=0.0)
        if not any(INSTRUCTION in part for part in agent.run):
            said.write(task.instruction.encode())
            said.seek(0)
        elif program.lower().endswith((".cmd", ".bat")):
            why = f"{program} is a batch file, which would take only the first line of a task"
            raise BenchError(
                f"the agent {agent.name!r}: {why}; leave out {INSTRUCTION}, and it reads the task as its input"
            )
        parts = [part.replace(MEMORY, str(memory)).replace(INSTRUCTION, task.instruction) for part in agent.run[1:]]
        command = [program, *parts]
        before = _work(task, folder)
        begins()
        began = time.monotonic()
        try:
            end = process.run(command, folder, out, task.limit, said, errors, _environment(), alone=True)
        except OSError as error:
            return result("not checked", f"the agent did not start: {error}", cost=0.0)
        more = {"seconds": round(time.monotonic() - began, 3), "printed": _printed(out, errors), **_usage(agent, out)}
        if end.late:
            return result("fail", f"the agent was too slow: {end.reason}", **more)
        if (
            end.code not in (0, *agent.gave_up) and _work(task, folder) == before
        ):  # it broke off, which says nothing about how good it is
            return result("not checked", f"the agent changed nothing and broke off: {end.reason}", **more)
        checked = judged(task, folder)
        return result(checked.answer, checked.reason, **more, check_printed=checked.printed)


def lay(files: Files, folder: Path) -> None:
    """Write or remove files in a folder, whatever stands in their way, and never through a link that leads out."""
    for name, text in files.items():
        path = folder
        for part in PurePosixPath(name).parts[:-1]:
            path = path / part
            if path.is_symlink() or (path.exists() and not path.is_dir()):
                path.unlink()
        path = path / PurePosixPath(name).name
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)
        if text is not False:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")


def judged(task: Task, folder: Path) -> Judged:
    """Run the hidden check on a copy, so that nothing which the agent left running can change it.

    The check is known to pass for the solution, so where it hangs or breaks off, the result is wrong.
    """
    with (
        tempfile.TemporaryDirectory(prefix="bench-", ignore_cleanup_errors=True) as made,
        tempfile.TemporaryFile() as out,
    ):
        copy, ended = Path(made, "project"), Path(made, "ended")
        command = [sys.executable, "-B", "-P", "-c", JUDGE, str(ended)]
        try:
            os.chmod(folder, 0o700)  # the agent may have closed it, or one inside it
            shutil.copytree(folder, copy, symlinks=True, ignore=_left_out)
            for place, _, _ in os.walk(copy):
                os.chmod(place, 0o700)
            lay(task.hidden, copy)
            end = process.run(
                command, copy, out, CHECK_LIMIT, environment=_environment(process.no_secrets(), "PYTHON"), alone=True
            )
        except OSError as error:
            return Judged("not checked", f"the check could not run: {error}")
        printed = process.ending(out)[0]
        if end.code == 0 and not ended.exists():
            return Judged("fail", "the check was left before its end", printed)
        return Judged("fail" if end.code != 0 else "pass", f"the check: {end.reason}", printed)


def _left_out(folder: str, names: list[str]) -> list[str]:
    """What is not copied for the check: Git's own files, and what can't be read, such as a pipe."""

    def readable(path: str) -> bool:
        return os.path.islink(path) or (os.access(path, os.R_OK) and (os.path.isdir(path) or os.path.isfile(path)))

    return [name for name in names if name == ".git" or not readable(os.path.join(folder, name))]


def _environment(held: Mapping[str, str] = os.environ, *without: str) -> dict[str, str]:
    """The variables of this program, less those that lead Git to another repository, or that begin with a word."""
    places = {f"GIT_{place}" for place in PLACES}
    return {name: text for name, text in held.items() if name not in places and not name.startswith(without)}


def unfit(task: Task) -> list[str]:
    """What is wrong with a task: its check must refuse the start and each wrong result, and take the solution."""
    found = []
    for name, files, wanted in [
        ("the start", {}, "fail"),
        ("the solution", task.solution, "pass"),
        *((f"the wrong result {name!r}", files, "fail") for name, files in task.wrong.items()),
    ]:
        with tempfile.TemporaryDirectory(prefix="bench-", ignore_cleanup_errors=True) as made:
            lay(task.start, Path(made))
            lay(files, Path(made))
            said = judged(task, Path(made))
        if said.answer != wanted:
            found.append(
                f"{task.name}: {name} gives {said.answer}, not {wanted}: {said.reason}\n{said.printed}".strip()
            )
    return found


def _repository(folder: Path) -> None:
    """Agents expect a Git repository with a clean start."""
    who = ["-c", "user.name=bench", "-c", "user.email=bench@example.com", "-c", "commit.gpgsign=false"]
    program = programs.find("git")
    if not program:
        raise BenchError("git is needed to lay out a task, and it is not here")
    for arguments in (["init", "-q"], ["add", "-A", "-f"], [*who, "commit", "-q", "--no-verify", "-m", "Start"]):
        try:
            command = [program, *arguments]
            subprocess.run(
                command, cwd=folder, env=_environment(), capture_output=True, check=True, stdin=subprocess.DEVNULL
            )
        except subprocess.CalledProcessError as error:
            raise BenchError(f"git is needed to lay out a task, and it did not work: {error}") from None


def _work(task: Task, folder: Path) -> dict[str, bytes]:
    """The files of a project and what they hold, without the hidden ones that agents write for themselves."""
    found = {}
    for path in folder.rglob("*"):
        name = path.relative_to(folder).as_posix()
        if name in task.start or not name.startswith("."):
            with contextlib.suppress(OSError):  # the agent may have closed it, or the folder that holds it
                if path.is_file():
                    found[name] = hashlib.sha256(path.read_bytes()).digest()
    return found


def _printed(out: IO[bytes], errors: IO[bytes]) -> str:
    return "\n".join(text for text, _ in (process.ending(out), process.ending(errors)) if text)


def _usage(agent: Agent, out: IO[bytes]) -> dict[str, float | None]:
    out.seek(0)
    said = _objects(out.read().decode("utf-8", "replace"))
    return {name: _told(said, getattr(agent, name)) for name in TOLD}


def _objects(text: str) -> list[Any]:
    """The JSON that an agent printed: all of it, or line by line."""
    found = []
    for part in (text, *text.split("\n")):  # splitlines() would also split inside a text
        try:
            found.append(json.loads(part))
        except (ValueError, RecursionError):
            continue
        if part is text:
            break
    return found


def _told(said: Sequence[Any], paths: Sequence[str]) -> float | None:
    """The sum of what is at the paths, each where it was last printed.  None if one of them is missing."""
    total = 0.0
    for path in paths:
        values = [value for one in said if (value := _at(one, path.split("."))) is not None]
        if not values:
            return None
        total += values[-1]
    return total if paths else None


def _at(value: Any, path: Sequence[str]) -> float | None:
    """The number at a path of names, where * stands for each name and adds them up."""
    if not path:
        return float(value) if type(value) in (int, float) and math.isfinite(value) else None
    if not isinstance(value, dict):
        return None
    inner = list(value.values()) if path[0] == "*" else [value.get(path[0])]
    found = [number for one in inner if (number := _at(one, path[1:])) is not None]
    return sum(found) if found else None


@dataclass(frozen=True)
class Score:
    """What one agent did, in the tries that were checked.

    Averages are for one try, and None if none told it.  What each solved task took holds the tries that solved nothing
    too, and is None if one of them didn't tell, or nothing was solved.
    """

    agent: str
    vendor: str | None
    model: str | None
    tries: int
    solved: int
    not_checked: int
    faults_tried: int  # tasks with a planted fault
    faults_solved: int
    cost: float | None
    input_tokens: float | None
    cached_tokens: float | None
    output_tokens: float | None
    seconds: float | None
    cost_per_solved: float | None
    tokens_per_solved: float | None  # read and written


@dataclass(frozen=True)
class Difference:
    """The averages for each task that two agents both did."""

    measure: str
    first: str
    second: str
    first_average: float | None
    second_average: float | None
    chance: float | None  # how often chance alone makes a difference of this size
    says: str


@dataclass(frozen=True)
class Report:
    scores: tuple[Score, ...]
    differences: tuple[Difference, ...]

    def record(self) -> dict[str, Any]:
        """The report as schemas/bench-report.json describes it."""
        return {"v": 1, **json.loads(json.dumps(asdict(self)))}


def report(results: Sequence[Result]) -> Report:
    """Count for each agent, and compare every other one with the first."""
    by_agent: dict[str, list[Result]] = {}
    for one in results:
        by_agent.setdefault(one.agent, []).append(one)
    (first, *others) = by_agent or [""]
    differences = [_difference(name, by_agent[first], by_agent[other]) for other in others for name in COMPARED]
    return Report(tuple(_score(mine) for mine in by_agent.values()), tuple(differences))


def _score(mine: Sequence[Result]) -> Score:
    checked = [one for one in mine if one.answer != "not checked"]
    solved = sum(one.answer == "pass" for one in mine)

    def average(name: str) -> float | None:
        known = [value for one in checked if (value := getattr(one, name)) is not None]
        return fmean(known) if known else None

    def per_solved(*names: str) -> float | None:
        values = [getattr(one, name) for one in checked for name in names]
        return None if None in values or not solved else sum(values) / solved

    faults = [one for one in mine if one.fault]
    return Score(
        agent=mine[0].agent,
        vendor=mine[0].vendor,
        model=mine[0].model,
        tries=len(mine),
        solved=solved,
        not_checked=len(mine) - len(checked),
        faults_tried=len(faults),
        faults_solved=sum(one.answer == "pass" for one in faults),
        **{name: average(name) for name in TOLD},
        seconds=average("seconds"),
        cost_per_solved=per_solved("cost"),
        tokens_per_solved=per_solved("input_tokens", "output_tokens"),
    )


def _difference(measure: str, first: Sequence[Result], second: Sequence[Result]) -> Difference:
    names = (first[0].agent, second[0].agent)
    one, two = _by_task(measure, first), _by_task(measure, second)
    both = sorted(one.keys() & two.keys())
    if len(both) < FEWEST:
        says = f"too few tasks to tell: both have {len(both)}, and {FEWEST} are needed"
        return Difference(measure, *names, None, None, None, says)
    averages = (fmean(one[task] for task in both), fmean(two[task] for task in both))
    often = chance.of_pairs([two[task] - one[task] for task in both])
    more = f"{names[1]} has {'more' if averages[1] > averages[0] else 'less'}"
    return Difference(measure, *names, *averages, often, chance.NOTHING if often >= chance.REAL else more)


def _by_task(measure: str, results: Sequence[Result]) -> dict[str, float]:
    """The average of each task, over the tries that tell it."""
    found: dict[str, list[float]] = {}
    for one in results:
        value = float(one.answer == "pass") if measure == "solved" else getattr(one, measure)
        if value is not None and one.answer != "not checked":
            found.setdefault(one.task_digest, []).append(value)
    return {task: fmean(values) for task, values in found.items()}
