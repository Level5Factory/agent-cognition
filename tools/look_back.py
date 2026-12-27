"""Says what stood out in the pull requests of the last days, so that nobody has to read all of their reviews.

    python tools/look_back.py OWNER/NAME [OWNER/NAME...] [--days 7]

It looks at those that were merged in these days and those that are open, not at those closed without a merge.  It reads
the reviews that the shared review action writes, if a bot or a member of the project posted them, and which checks
failed at the first push.  It needs this package installed and GitHub's command `gh`, asks no model, and changes
nothing.  It ends with 0 if nothing stands out, 1 if something does or could not be read, and 2 if it could not count
one of the repositories.  What to do then:
https://github.com/Level5Factory/common-agent-infrastructure-operations/blob/main/docs/improving.md#look-back
"""

import argparse
import re
import sys
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from statistics import median
from typing import Any

from agent_cognition.measure import MeasureError, github

MANY = 4  # reviews of one pull request: from here on it is worth a look
AGAIN = 3  # reviews that find a problem in the same file: from here on, mending what was named is not enough
OLD = 7  # days that a pull request may be open
PAGE = 100
SHOWN = 100  # letters of a name, about
AT_ONCE = 8  # pull requests that are looked at at the same time
FAILED = ("failure", "error", "timed_out", "startup_failure")
IDLE = ("neutral", "skipped")  # the check looked at nothing
JUDGES = re.compile(r"(^|/ )(review|merge)$")  # the shared action's own checks, which come after the others
WRITERS = ("OWNER", "MEMBER", "COLLABORATOR")  # anybody else can post a review too, but it is not counted
AREAS = ("correctness", "corner cases", "tests", "security", "secrecy", "rules", "performance", "quality")
APPROVED, REFUSED = "**Review: approved.**", "**Review: changes needed.**"
CUT = re.compile(r"^(?:\*\*Review: [^*\n]*\*\* )?The rest of this review is not shown", re.MULTILINE)
PROBLEMS = "\nTo fix before this can merge:\n"
AFTER = re.compile(r"^(?:Worth a look, but not in the way|Not checked, because [^\n]*):$", re.MULTILINE)
ITEM = re.compile(r"^- ", re.MULTILINE)
PROBLEM = re.compile(r"^- `([^`\n]+?)(?::\d+)?`(?: \(([^)\n]+)\))?:", re.MULTILINE)
Ask = Callable[[str], Any]


@dataclass
class Pull:
    number: int
    days: float | None  # since it was opened, or None if it is merged
    approved: bool = False  # by the last review, of the last commit
    reviews: int = 0  # before the merge
    failed: frozenset[str] | None = None  # checks that failed at the first push, or None if that is not known
    unread: int = 0  # reviews with a verdict that is not known here, or with a problem that could not be read
    places: Counter[str] = field(default_factory=Counter)  # in how many reviews a file had a problem
    kinds: Counter[str] = field(default_factory=Counter)

    def add(self, body: str, last_commit: bool) -> None:
        """Count a review that begins as those of the shared action do.  Anything else is none."""
        if not body.startswith("**Review: "):
            return
        self.reviews += 1
        known, listed = body.startswith((APPROVED, REFUSED)), AFTER.split(body.partition(PROBLEMS)[2], maxsplit=1)[0]
        found = PROBLEM.findall(listed)
        nothing = body.startswith(REFUSED) and not found
        if not known or nothing or len(found) < len(ITEM.findall(listed)) or CUT.search(body):
            self.unread += 1
        self.approved = body.startswith(APPROVED) and last_commit
        self.places.update({place for place, _ in found})
        self.kinds.update(kind if kind in AREAS else "other" for _, kind in found)

    def stands_out(self) -> list[str]:
        often = [(place, times) for place, times in self.places.items() if times >= AGAIN]
        said = [f"{plain(place)} had a problem in {times} reviews" for place, times in often]
        if self.reviews >= MANY:
            said.append(f"it took {self.reviews} reviews")
        if self.unread:
            said.append(f"{self.unread} of its reviews could not be read in full, so problems may be missing here")
        if self.days is not None and self.days >= OLD:
            said.append(f"it has been open for {self.days:.0f} days")
        if self.days is None and not self.approved:
            said.append("its last commit was merged without an approval that this program knows")
        return said


def plain(name: str) -> str:
    """A name as it can be shown, because whoever opens a pull request chooses it."""
    name = "".join(filter(str.isprintable, name))
    return name if len(name) <= SHOWN else f"{name[: SHOWN // 2]}...{name[-SHOWN // 2 :]}"


def every(ask: Ask, path: str, name: str = "") -> Iterator[Any]:
    """What GitHub lists there, page after page, as far as somebody asks for more."""
    for page in range(1, PAGE):
        answer = ask(f"{path}{'&' if '?' in path else '?'}per_page={PAGE}&page={page}")
        new = answer[name] if name else answer
        yield from new
        if len(new) < PAGE:
            return
    raise MeasureError(f"GitHub lists more under {path} than can be looked through")


def pulls(repository: str, since: datetime, now: datetime, ask: Ask) -> list[Pull]:
    """Those that were merged since then, and those that are open, with their reviews."""
    listed: dict[int, Any] = {}  # by number: one that changes meanwhile moves others to the next page
    for state in ("open", "closed"):
        for pull in every(ask, f"repos/{repository}/pulls?state={state}&sort=updated&direction=desc"):
            if state == "closed" and _time(pull["updated_at"]) < since:
                break  # and so were all that follow
            listed[pull["number"]] = pull
    looked = [
        pull
        for _, pull in sorted(listed.items())
        if pull["state"] == "open" or (pull["merged_at"] and _time(pull["merged_at"]) >= since)
    ]
    with ThreadPoolExecutor(AT_ONCE) as pool:
        return list(pool.map(lambda pull: look(repository, pull, now, ask), looked))


def look(repository: str, pull: Any, now: datetime, ask: Ask) -> Pull:
    """What GitHub knows of one of them."""
    number = pull["number"]
    one = Pull(number, None if pull["merged_at"] else (now - _time(pull["created_at"])) / timedelta(days=1))
    for review in every(ask, f"repos/{repository}/pulls/{number}/reviews"):  # the oldest first
        known = review["author_association"] in WRITERS or (review["user"] or {}).get("type") == "Bot"
        when = review.get("submitted_at")  # one's own draft has none
        if known and when and not (pull["merged_at"] and _time(when) > _time(pull["merged_at"])):
            one.add((review["body"] or "").replace("\r\n", "\n"), review["commit_id"] == pull["head"]["sha"])
    one.failed = first_push(repository, number, ask)
    return one


def first_push(repository: str, number: int, ask: Ask) -> frozenset[str] | None:
    """The checks that failed on the first commit that any looked at, or None if that is not known.

    A job that passed when GitHub ran it again did not fail: the work was right.  But if a workflow started twice on
    that commit, each start counts.
    """
    events = every(ask, f"repos/{repository}/issues/{number}/events")
    if any(event["event"] == "head_ref_force_pushed" for event in events):
        return None  # GitHub no longer names the commits from before
    for commit in every(ask, f"repos/{repository}/pulls/{number}/commits"):
        here = f"repos/{repository}/commits/{commit['sha']}"
        runs = every(ask, f"{here}/check-runs?filter=latest", "check_runs")
        ends = [(run["name"], run["conclusion"]) for run in runs]
        ends += [(one["context"], one["state"]) for one in every(ask, f"{here}/status", "statuses")]  # the older way
        ends = [(name, end) for name, end in ends if end not in IDLE and not JUDGES.search(name)]
        if failed := frozenset(name for name, end in ends if end in FAILED):
            return failed
        if ends:
            return frozenset() if all(end == "success" for _, end in ends) else None  # one was stopped, or still runs
    return None


def report(repository: str, found: Sequence[Pull], days: int) -> tuple[list[str], bool]:
    """A line of counts and a line for each pull request that stands out, and whether there is one."""
    merged = [one for one in found if one.days is None]
    rounds = [one.reviews for one in merged if one.reviews]
    counts = f"{repository}, last {days} days: {len(merged)} merged, {len(found) - len(merged)} open"
    if rounds:
        counts += f"; {sum(rounds)} reviews of what is merged, {median(rounds):g} in the middle, {max(rounds)} at most"
    lines = [counts]
    if kinds := sum((one.kinds for one in found), Counter[str]()):
        lines.append("  what stood in the way: " + ", ".join(f"{kind} {times}" for kind, times in kinds.most_common()))
    if found:
        dark, bad = [one for one in found if one.failed is None], [one for one in found if one.failed]
        line = f"  a check failed at the first push: {len(bad)} of {len(found) - len(dark)}"
        if bad:
            names = Counter(name for one in bad for name in sorted(one.failed or ()))
            line += f" ({_numbers(bad)}): " + ", ".join(
                f"{plain(name)} ({times})" for name, times in names.most_common()
            )
        lines.append(line + (f"; not known: {_numbers(dark)}" if dark else ""))
    out = [f"  look at #{one.number}: {'; '.join(why)}" for one in found if (why := one.stands_out())]
    return lines + (out or ["  nothing stands out"]), bool(out)


def _numbers(some: Sequence[Pull]) -> str:
    return ", ".join(f"#{one.number}" for one in some)


def _time(said: str) -> datetime:
    return datetime.fromisoformat(said)


def main(given: Sequence[str] | None = None, ask: Ask = github, now: datetime | None = None) -> int:
    parser = argparse.ArgumentParser(description="Say what stood out in the pull requests of the last days.")
    parser.add_argument("repositories", nargs="+", metavar="OWNER/NAME")
    parser.add_argument("--days", type=int, default=7, help="how far to look back (7)")
    arguments = parser.parse_args(given)
    if not 0 < arguments.days <= 3650:
        parser.error("--days takes a number from 1 to 3650")
    now = now or datetime.now(UTC)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")  # not every console can show every letter
    ends = 0
    for repository in arguments.repositories:
        try:
            found = pulls(repository, now - timedelta(days=arguments.days), now, ask)
        except ValueError as error:  # a MeasureError is one, and so is an answer that is no JSON
            print(f"{repository} could not be counted: {error}", file=sys.stderr)
            ends = 2  # whatever the others show
            continue
        lines, out = report(repository, found, arguments.days)
        print("\n".join(lines))
        ends = max(ends, int(out))
    return ends


if __name__ == "__main__":
    sys.exit(main())
