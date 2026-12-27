"""Says what stood out in the pull requests of the last days, so that nobody has to read all of their reviews.

    python tools/look_back.py OWNER/NAME [OWNER/NAME...] [--days 7]

It looks at those that were merged in these days and those that are open, not at those closed without a merge.  It reads
the reviews that the shared review action writes, and which checks failed at the first push.  It needs this package
installed and GitHub's command `gh`, asks no model, and changes nothing.  It ends with 0 if nothing stands out, 1 if
something does or could not be read, and 2 if it could not count one of the repositories.  What to do then:
https://github.com/Level5Factory/common-agent-infrastructure-operations/blob/main/docs/improving.md#look-back
"""

import argparse
import re
import sys
from collections import Counter
from collections.abc import Callable, Sequence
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
AT_ONCE = 8  # pull requests that are looked at at the same time
FAILED = ("failure", "timed_out", "startup_failure")
KNOWN = (*FAILED, "success", "neutral", "skipped")  # any other end says nothing about the work
JUDGES = re.compile(r"(^|/ )(review|merge)$")  # the shared action's own checks, which come after the others
VERDICT = re.compile(r"\*\*Review: (approved|changes needed)\.\*\*")
PROBLEMS = re.compile(r"^To fix before this can merge:\n\n((?:- .*(?:\n(?!- |\n).*)*\n?)+)", re.MULTILINE)
PROBLEM = re.compile(r"^- `([^`\n]+?)(?::\d+)?`(?: \(([^)\n]+)\))?:", re.MULTILINE)
Ask = Callable[[str], Any]


@dataclass
class Pull:
    number: int
    days: float | None  # since it was opened, or None if it is merged
    reviews: int = 0
    failed: frozenset[str] | None = None  # checks that failed at the first push, or None if that is not known
    unread: int = 0  # reviews with a verdict not known here, or that ask for changes without a problem seen here
    places: Counter[str] = field(default_factory=Counter)  # in how many reviews a file had a problem
    kinds: Counter[str] = field(default_factory=Counter)

    def add(self, body: str) -> None:
        """Count a review that begins as those of the shared action do, whoever posted it.  Anything else is none."""
        if not body.startswith("**Review: "):
            return
        self.reviews += 1
        verdict, listed = VERDICT.match(body), PROBLEMS.search(body)
        found = PROBLEM.findall(listed[1]) if listed else []
        if not verdict or (verdict[1] == "changes needed" and not found):
            self.unread += 1
        self.places.update({place for place, _ in found})
        self.kinds.update(kind or "other" for _, kind in found)

    def stands_out(self) -> list[str]:
        said = [f"{place} had a problem in {times} reviews" for place, times in self.places.items() if times >= AGAIN]
        if self.reviews >= MANY:
            said.append(f"it took {self.reviews} reviews")
        if self.unread:
            said.append(f"{self.unread} of its reviews could not be read in full, so problems may be missing here")
        if self.days is not None and self.days >= OLD:
            said.append(f"it has been open for {self.days:.0f} days")
        if self.days is None and not self.reviews:
            said.append("it was merged without a review that this program knows")
        return said


def pulls(repository: str, since: datetime, now: datetime, ask: Ask) -> list[Pull]:
    """Those that were merged since then, and those that are open, with their reviews."""
    listed: dict[int, Any] = {}  # by number: one that changes meanwhile moves others to the next page
    for state in ("open", "closed"):
        for page in range(1, PAGE):
            path = f"repos/{repository}/pulls?state={state}&sort=updated&direction=desc&per_page={PAGE}&page={page}"
            new = ask(path)
            listed |= {pull["number"]: pull for pull in new}
            if len(new) < PAGE or (state == "closed" and _time(new[-1]["updated_at"]) < since):
                break
        else:
            raise MeasureError(f"{repository} has more pull requests than can be looked through")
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
    reviews = ask(f"repos/{repository}/pulls/{number}/reviews?per_page={PAGE}")
    if len(reviews) == PAGE:
        raise MeasureError(f"#{number} of {repository} has more reviews than can be counted")
    for review in reviews:
        one.add((review["body"] or "").replace("\r\n", "\n"))
    one.failed = first_push(repository, number, ask)
    return one


def first_push(repository: str, number: int, ask: Ask) -> frozenset[str] | None:
    """The checks that failed on the first commit that any ran on, or None if that is not known.

    One that failed and then passed on the same commit did not fail: the work was right.
    """
    events = ask(f"repos/{repository}/issues/{number}/events?per_page={PAGE}")
    if len(events) == PAGE or any(event["event"] == "head_ref_force_pushed" for event in events):
        return None  # after a forced push, GitHub no longer names the commits from before
    for commit in ask(f"repos/{repository}/pulls/{number}/commits?per_page={PAGE}"):
        said = ask(f"repos/{repository}/commits/{commit['sha']}/check-runs?per_page={PAGE}")
        ends = [(run["name"], run["conclusion"]) for run in said["check_runs"] if not JUDGES.search(run["name"])]
        failed = frozenset(name for name, end in ends if end in FAILED)
        if failed:
            return failed
        if ends:
            return failed if said["total_count"] <= PAGE and all(end in KNOWN for _, end in ends) else None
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
        known = [one for one in found if one.failed is not None]
        bad = [one for one in known if one.failed]
        line = f"  a check failed at the first push: {len(bad)} of {len(known)}"
        if bad:
            names = Counter(name for one in bad for name in sorted(one.failed or ()))
            line += f" ({', '.join(f'#{one.number}' for one in bad)}): "
            line += ", ".join(f"{name} ({times})" for name, times in names.most_common())
        lines.append(line + (f"; not known: {len(found) - len(known)}" if len(known) < len(found) else ""))
    out = [f"  look at #{one.number}: {'; '.join(why)}" for one in found if (why := one.stands_out())]
    return lines + (out or ["  nothing stands out"]), bool(out)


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
        except MeasureError as error:
            print(f"{repository} could not be counted: {error}", file=sys.stderr)
            ends = 2  # whatever the others show
            continue
        lines, out = report(repository, found, arguments.days)
        print("\n".join(lines))
        ends = max(ends, int(out))
    return ends


if __name__ == "__main__":
    sys.exit(main())
