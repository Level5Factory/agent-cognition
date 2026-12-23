"""Counts what shows whether a part of the engine helps, from the pull requests that a project has merged.

What can't be known is None, never 0.
"""

import json
import re
import subprocess
import time
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from statistics import fmean
from typing import Any
from urllib.parse import quote

from agent_cognition import chance, programs
from agent_cognition.history import Commit, History, is_fix, taken_back

DAY = 86400
PAGE = 100
MOST = 250  # commits of a pull request that GitHub lists at most
AT_ONCE = 8  # questions to GitHub, or to Git, at a time
FEWEST = 5  # known tasks in each group, below which nothing is said
QUOTED = re.compile(r"^ {0,3}(```+|~~~+).*?^ {0,3}\1|^ {0,3}>.*?$|https?://[^\s)]+", re.MULTILINE | re.DOTALL)
SIGNED = re.compile(  # a line without its signs, such as "Generated with Claude Code"
    r"(this (comment|reply|review|message) (was|is) )?(automatically )?(generated|written|posted|reviewed|created) "
    r"(by|with|using) ((an|a|the|our|github|google|openai) )*(ai|bot|claude|chatgpt|gpt|codex|copilot|gemini|jules|"
    r"cursor|devin|aider|grok|deepseek|qwen)"
    r"( (code|cli|agent|assistant|bot|app|review|opus|sonnet|haiku|fable|pro|flash|mini|\d+o?))*( on behalf of .*)?"
)
MEASURES = ("review_rounds", "repeated_failures", "comments_by_people", "reverts", "later_fixes")
Ask = Callable[[str], Any]


class MeasureError(ValueError):
    """Nothing could be counted."""


@dataclass(frozen=True)
class Task:
    """One merged pull request.  In every count, less is better."""

    number: int
    title: str
    merged_at: str
    labelled: bool | None  # None when no label was asked about
    review_rounds: int | None
    repeated_failures: int | None
    comments_by_people: int
    reverts: int | None
    later_fixes: int | None


@dataclass(frozen=True)
class Difference:
    """The averages of one measure with and without the label."""

    measure: str
    labelled: float | None
    others: float | None
    chance: float | None  # how often chance alone makes a difference of this size
    says: str


@dataclass(frozen=True)
class Measured:
    repository: str
    days: int
    label: str | None
    tasks: tuple[Task, ...]
    differences: tuple[Difference, ...] = ()

    def record(self) -> dict[str, Any]:
        """The report as schemas/measure-report.json describes it."""
        return {"v": 1, **json.loads(json.dumps(asdict(self)))}


def github(path: str) -> Any:
    """Ask GitHub through its own command, which knows who is asking."""
    program = programs.find("gh")
    if not program:
        raise MeasureError("GitHub's command gh is needed, and it is not here: https://cli.github.com")
    done = subprocess.run([program, "api", path], capture_output=True, stdin=subprocess.DEVNULL)
    if done.returncode:
        raise MeasureError(f"GitHub did not answer {path}: {done.stderr.decode('utf-8', 'replace').strip()}")
    return json.loads(done.stdout)


def measure(
    repository: str,
    folder: Path,
    count: int = 20,
    days: int = 14,
    label: str | None = None,
    bug_label: str = "bug",
    review: re.Pattern[str] | None = None,
    ask: Ask | None = None,
    branch: str = "",
    left_out: Collection[str] = (),
) -> Measured:
    """Count for the last merged pull requests of a branch, which is the default one unless another is named.

    A comment that fits the pattern `review` is a review too; its first group, if there is one, is the reviewed commit.
    The failures of checks that are `left_out` by name don't count, such as a review that is a check too.
    """
    ask = ask or github
    branch = branch or ask(f"repos/{repository}")["default_branch"]
    history = History(folder, branch)
    if not history.holds(ask(f"repos/{repository}/commits/{quote(branch)}")["sha"]):
        raise MeasureError(f"{history.branch} is behind GitHub in this clone; `git fetch` brings the rest")
    pulls = _merged(ask, repository, branch, count)
    if not pulls:
        raise MeasureError(f"{repository} has no merged pull request on {branch}")
    if missing := [pull["number"] for pull in pulls if not history.holds(pull["merge_commit_sha"])]:
        raise MeasureError(f"{history.branch} lacks the merge of pull request {missing[0]}; `git fetch` may bring it")
    with ThreadPoolExecutor(AT_ONCE) as pool:
        asked = list(pool.map(lambda pull: _asked(ask, repository, pull, review, left_out), pulls))
        issues = _all(ask, f"repos/{repository}/issues?state=all&labels={quote(bug_label)}")
        bugs = {issue["number"] for issue in issues if "pull_request" not in issue}  # GitHub lists both
    checks = {name for known in asked for name in known.checks or ()}
    if checks and (unknown := sorted(set(left_out) - checks)):  # or a slip of the pen would change the count
        dark = sum(1 for known in asked if known.checks is None)
        but = f"; which checks ran on {dark} of the pull requests is not known" if dark else ""
        names = ", ".join(sorted(checks))
        raise MeasureError(f"no check that counts here has the name {unknown[0]!r}, only {names}{but}")
    starts = [history.start(pull["merge_commit_sha"], known.subjects) for pull, known in zip(pulls, asked, strict=True)]
    held = [history.between(start, pull["merge_commit_sha"]) for start, pull in zip(starts, pulls, strict=True)]
    after = [history.after(pull["merge_commit_sha"]) for pull in pulls]
    source = {sha: pull for pull, shas in zip(pulls, held, strict=True) for sha in shas}
    oldest = after.index(max(after, key=len))
    first = pulls[oldest]["merge_commit_sha"]
    later = [_titled(commit, source.get(commit.sha)) for commit in history.commits(f"{first}..{history.branch}")]
    fixing = [commit for commit in later if is_fix(commit, bugs)]
    with ThreadPoolExecutor(AT_ONCE) as pool:
        lines = pool.map(lambda commit: history.repaired(commit, starts[oldest]), fixing)
        repaired = {commit.sha: found for commit, found in zip(fixing, lines, strict=True)}
    undone = {commit.sha: _undone(commit, repository, source, pulls, after, history) for commit in later}

    tasks = []
    for pull, known, shas, following in zip(pulls, asked, held, after, strict=True):
        end = _seconds(pull["merged_at"]) + days * DAY
        over = time.time() >= end  # until then, more can follow
        within = [commit.sha for commit in later if commit.sha in following and commit.time <= end]
        fixes = [sha for sha in within if repaired.get(sha, frozenset()) & shas]
        reverts = [sha for sha in within if pull["number"] in undone[sha]]
        tasks.append(
            Task(
                number=pull["number"],
                title=pull["title"],
                merged_at=pull["merged_at"],
                labelled=None if label is None else label in {one["name"] for one in pull["labels"]},
                review_rounds=known.rounds,
                repeated_failures=known.failures,
                comments_by_people=known.comments,
                reverts=_changes(reverts, source) if over else None,
                later_fixes=_changes(fixes, source) if over else None,
            )
        )
    differences = tuple(_difference(name, tasks) for name in MEASURES) if label else ()
    return Measured(repository, days, label, tuple(tasks), differences)


def _titled(commit: Commit, pull: Any) -> Commit:
    """A commit with what the pull request that brought it says: a merge has no words of its own."""
    if pull is None:
        return commit
    own = [name for name in commit.names if not name.startswith("Merge pull request #")]
    names = (f"{pull['title']} (#{pull['number']})", *own)
    return Commit(commit.sha, _seconds(pull["merged_at"]), names, f"{commit.text}\n{pull['body'] or ''}")


def _undone(
    commit: Commit,
    repository: str,
    source: Mapping[str, Any],
    pulls: Sequence[Any],
    after: Sequence[frozenset[str]],
    history: History,
) -> set[int]:
    """The pull requests that a commit takes back.  A title counts only if nothing more exact is named."""
    shas, numbers, titles = taken_back(commit, repository)
    if exact := {source[sha]["number"] for sha in shas if sha in source} or numbers:
        return exact
    if any(history.holds(sha) for sha in shas):  # a change that is not counted, whose title may be a common one
        return set()
    for pull, following in zip(pulls, after, strict=True):  # the newest first
        if pull["title"] in titles and commit.sha in following:
            return {pull["number"]}
    return set()


def _changes(shas: Sequence[str], source: Mapping[str, Any]) -> int:
    """How many changes these commits are: those of one pull request are one."""
    return len({source[sha]["number"] if sha in source else sha for sha in shas})


def _all(ask: Ask, path: str, name: str = "") -> list[Any]:
    """Every page of a list."""
    found: list[Any] = []
    for page in range(1, 100):
        answer = ask(f"{path}{'&' if '?' in path else '?'}per_page={PAGE}&page={page}")
        new = answer[name] if name else answer
        found += new
        if len(new) < PAGE:
            return found
    raise MeasureError(f"GitHub lists more under {path} than can be counted")


def _merged(ask: Ask, repository: str, branch: str, count: int) -> list[Any]:
    """The last merged ones, the newest first.  GitHub sorts by the last change, which is never before the merge."""
    every: dict[int, Any] = {}  # by number, because one that changes meanwhile moves others to the next page
    for page in range(1, 100):
        path = f"repos/{repository}/pulls?state=closed&base={quote(branch)}&sort=updated&direction=desc"
        new = ask(f"{path}&per_page={PAGE}&page={page}")
        every |= {pull["number"]: pull for pull in new if pull["merged_at"]}
        found = sorted(every.values(), key=lambda pull: str(pull["merged_at"]), reverse=True)
        if len(new) < PAGE or (len(found) >= count and new[-1]["updated_at"] < found[count - 1]["merged_at"]):
            return found[:count]
    raise MeasureError(f"GitHub lists more pull requests of {repository} than can be looked through")


@dataclass(frozen=True)
class _Known:
    """What only GitHub knows of a pull request."""

    subjects: tuple[str, ...]  # of its commits, without merges
    rounds: int | None
    failures: int | None
    checks: frozenset[str] | None  # their names, also of those that are left out
    comments: int


def _asked(ask: Ask, repository: str, pull: Any, review: re.Pattern[str] | None, left_out: Collection[str]) -> _Known:
    here = f"repos/{repository}/pulls/{pull['number']}"
    commits = _all(ask, f"{here}/commits")
    inline = _all(ask, f"{here}/comments")
    sent = [one for one in _all(ask, f"{here}/reviews") if one.get("submitted_at")]  # a draft of one's own has no time
    reviews = [{**one, "created_at": one["submitted_at"]} for one in sent]
    talk = _all(ask, f"repos/{repository}/issues/{pull['number']}/comments")
    line = _all(ask, f"repos/{repository}/issues/{pull['number']}/timeline")
    end = _seconds(pull["merged_at"])
    # GitHub no longer names the commits that were there before a forced push, nor which of their checks failed
    replaced = any(one["event"] == "head_ref_force_pushed" and _seconds(one["created_at"]) <= end for one in line)
    inline, reviews, talk = (
        [one for one in some if _seconds(one["created_at"]) <= end] for some in (inline, reviews, talk)
    )
    known = None if replaced or len(commits) >= MOST else _failures(ask, repository, commits)
    counted = {name: times for name, times in (known or {}).items() if name not in left_out}
    return _Known(
        subjects=tuple(one["commit"]["message"].partition("\n")[0] for one in commits if len(one["parents"]) < 2),
        rounds=_rounds(reviews, inline, talk, review) or None,  # without a review, how it was judged is not known
        failures=sum(max(0, times - 1) for times in counted.values()) if counted else None,
        checks=None if known is None else frozenset(known),
        comments=sum(1 for one in [*talk, *inline, *reviews] if _by_a_person(one)),
    )


def _rounds(reviews: Sequence[Any], inline: Sequence[Any], talk: Sequence[Any], review: re.Pattern[str] | None) -> int:
    """How many states of the change were reviewed.  GitHub also makes a review of a reply, which is none."""
    opened = {one["pull_request_review_id"] for one in inline if not one.get("in_reply_to_id")}
    real = [one for one in reviews if one["state"] != "COMMENTED" or one["body"] or one["id"] in opened]
    states = {one["commit_id"] for one in real if one["commit_id"]}
    unnamed = sum(1 for one in real if not one["commit_id"])
    for match in filter(None, (review.search(one["body"] or "") for one in talk) if review else ()):
        named = match[1] if match.re.groups else None
        if named:
            states.add(named.lower())
        else:
            unnamed += 1
    whole = [one for one in states if not any(other != one and other.startswith(one) for other in states)]
    return len(whole) + unnamed


def _seconds(when: str) -> float:
    return datetime.fromisoformat(when).timestamp()


def _failures(ask: Ask, repository: str, commits: Sequence[Any]) -> dict[str, int]:
    """On how many commits each check failed, even if it passed there when it was run again."""
    failed: Counter[str] = Counter()
    for commit in commits:
        runs = _all(ask, f"repos/{repository}/commits/{commit['sha']}/check-runs?filter=all", "check_runs")
        statuses = _all(ask, f"repos/{repository}/commits/{commit['sha']}/statuses")  # the older way
        said = [(run["name"], run["conclusion"]) for run in runs]
        said += [(status["context"], status["state"]) for status in statuses]
        failed.update({name: 0 for name, _ in said})
        failed.update({name for name, how in said if how in ("failure", "timed_out", "error")})
    return dict(failed)


def _by_a_person(comment: Any) -> bool:
    """Whether a comment with words neither comes from a bot nor carries the signature of an AI in a line of its own."""
    words = comment["body"] or ""
    lines = (" ".join(re.findall(r"[^\W_]+", line.lower())) for line in QUOTED.sub("", words).splitlines())
    signed = any(SIGNED.fullmatch(line) for line in lines)
    return bool(words) and (comment["user"] or {}).get("type") == "User" and not signed


def _difference(name: str, tasks: Sequence[Task]) -> Difference:
    known = [(task.labelled, getattr(task, name)) for task in tasks if getattr(task, name) is not None]
    with_it = [value for labelled, value in known if labelled]
    without = [value for labelled, value in known if not labelled]
    averages = (fmean(with_it) if with_it else None, fmean(without) if without else None)
    if min(len(with_it), len(without)) < FEWEST:
        says = f"too few tasks to tell: {len(with_it)} with the label, {len(without)} without, and each needs {FEWEST}"
        return Difference(name, *averages, None, says)
    seen = fmean(with_it) - fmean(without)
    often = chance.of_groups(with_it, without)
    if often >= chance.REAL:
        return Difference(name, *averages, often, chance.NOTHING)
    return Difference(name, *averages, often, "less with the label" if seen < 0 else "more with the label")
