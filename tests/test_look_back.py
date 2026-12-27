import importlib.util
import io
import json
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl

import pytest

from agent_cognition.measure import MeasureError

PLACE = Path(__file__).parent.parent / "tools" / "look_back.py"
NOW = datetime(2026, 5, 20, 12, tzinfo=UTC)


@pytest.fixture(scope="module")
def tool() -> Any:
    spec = importlib.util.spec_from_file_location("look_back", PLACE)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["look_back"] = module  # its dataclasses look for it there
    spec.loader.exec_module(module)
    return module


def changes(*places: str, kind: str = "correctness") -> str:
    """A review in the words of the shared action."""
    problems = "\n".join(
        f"- `{place}:7` ({kind}): It fails.\n  - `inner.py:1` (tests): no problem of its own" for place in places
    )
    minor = "Worth a look, but not in the way:\n\n- `minor.py:3` (quality): A name could be better."
    return f"**Review: changes needed.** It adds newts.\n\nTo fix before this can merge:\n\n{problems}\n\n{minor}"


APPROVED = (
    "**Review: approved.** It adds newts.\n\nWorth a look, but not in the way:\n\n- `minor.py:3` (quality): A name."
)


class GitHub:
    """Invented pull requests, listed as GitHub does it."""

    def __init__(self) -> None:
        self.pulls: list[dict[str, Any]] = []
        self.reviews: dict[int, list[Any]] = {}  # their texts, or more about them
        self.checks: dict[int, list[dict[str, Any]]] = {}  # of each commit, and how they ended, each time if in a list
        self.states: dict[str, str] = {}  # what other services say of each commit
        self.events: dict[int, list[str]] = {}
        self.writer: dict[str, Any] = {"author_association": "MEMBER", "user": {"type": "User"}}

    def pull(
        self,
        *reviews: Any,
        opened: float = 1,
        merged: float | None = 0.5,
        closed: bool = False,
        updated: float | None = None,
    ) -> int:
        def when(days: float) -> str:
            return (NOW - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")

        number = len(self.pulls) + 1
        self.pulls.append(
            {
                "number": number,
                "state": "open" if merged is None and not closed else "closed",
                "created_at": when(opened),
                "updated_at": when(updated if updated is not None else merged or 0),
                "merged_at": None if merged is None else when(merged),
                "head": {"sha": "last"},
            }
        )
        self.reviews[number] = list(reviews)
        self.checks[number] = [{"tests": "success"}]
        return number

    def ask(self, path: str) -> Any:
        asked = {
            "per_page": "30",
            "page": "1",
            "sort": "created",
            "direction": "desc",
            "filter": "latest",
        }  # by default
        asked |= parse_qsl(path.partition("?")[2])
        part = slice((int(asked["page"]) - 1) * int(asked["per_page"]), int(asked["page"]) * int(asked["per_page"]))
        kind, name, what = [*path.partition("?")[0].split("/"), "", ""][3:6]
        if what == "reviews":
            usual = {"commit_id": "last", "submitted_at": self.pulls[int(name) - 1]["created_at"], **self.writer}
            told = [one if isinstance(one, dict) else {"body": one} for one in self.reviews[int(name)]]
            return [{**usual, **one} for one in told][part]
        if what == "events":
            return [{"event": event} for event in self.events.get(int(name), [])][part]
        if kind == "pulls" and what == "commits":
            return [{"sha": f"{name}-{place}"} for place in range(len(self.checks[int(name)]))][part]
        if what == "check-runs":
            number, place = map(int, name.split("-"))
            runs = []
            for check, ends in self.checks[number][place].items():
                every = ends if isinstance(ends, list) else [ends]
                runs += [
                    {"name": check, "conclusion": end} for end in every[-1 if asked["filter"] == "latest" else 0 :]
                ]
            return {"total_count": len(runs), "check_runs": runs[part]}
        if what == "status":
            older = [{"context": context, "state": state} for context, state in self.states.items()]
            return {"state": "pending", "total_count": len(older), "statuses": older[part]}
        assert path.startswith("repos/a/b/pulls?")
        listed = [one for one in self.pulls if one["state"] == asked["state"]]
        listed.sort(key=lambda one: one[f"{asked['sort']}_at"], reverse=asked["direction"] == "desc")
        return json.loads(json.dumps(listed[part]))


def said(tool: Any, hub: GitHub, capsys: pytest.CaptureFixture[str], *more: str) -> tuple[int, str]:
    code = tool.main(["a/b", *more], ask=hub.ask, now=NOW)
    return code, capsys.readouterr().out


def test_nothing_stands_out(tool: Any, capsys: pytest.CaptureFixture[str]) -> None:
    hub = GitHub()
    hub.pull(changes("a.py"), "What a person says is no review of the action.", None, APPROVED)
    hub.pull(changes("a.py"), changes("b.py"), merged=None)
    assert said(tool, hub, capsys) == (
        0,
        "a/b, last 7 days: 1 merged, 1 open; 2 reviews of what is merged, 2 in the middle, 2 at most\n"
        "  what stood in the way: correctness 3\n  a check failed at the first push: 0 of 2\n  nothing stands out\n",
    )


def test_a_file_that_comes_back(tool: Any, capsys: pytest.CaptureFixture[str]) -> None:
    hub = GitHub()
    twice = changes("a.py", "a.py", kind="security").replace("\n", "\r\n")
    hub.pull(twice, changes("a.py", "b.py"), merged=None)
    assert said(tool, hub, capsys)[0] == 0  # two problems in one review are one time
    hub.reviews[1].append(changes("a.py"))
    code, text = said(tool, hub, capsys)
    assert (code, "look at #1: a.py had a problem in 3 reviews\n" in text) == (1, True)
    assert "correctness 3, security 2" in text


@pytest.mark.parametrize(
    ("reviews", "about", "why"),
    [
        ([changes("a.py"), changes("b.py"), changes("c.py"), APPROVED], {}, "it took 4 reviews"),
        ([], {"opened": 8, "merged": None}, "it has been open for 8 days"),
        ([], {}, "its last commit was merged without an approval that this program knows"),
        ([APPROVED, changes("a.py")], {}, "its last commit was merged without an approval"),
        ([{"body": APPROVED, "commit_id": "first"}], {}, "its last commit was merged without an approval"),
        ([{"body": APPROVED, "submitted_at": "2026-05-20T00:00:01Z"}], {}, "its last commit was merged without an"),
        ([{"body": APPROVED, "submitted_at": None}], {}, "its last commit was merged without an approval"),
        (
            ["**Review: changes needed.** The rest of this review is not shown.", APPROVED],
            {},
            "1 of its reviews could not be read",
        ),
        (["**Review: declined.** A new word.", APPROVED], {}, "1 of its reviews could not be read"),
        (["**Review: approved.** The rest of this review is not shown."], {}, "1 of its reviews could not be read"),
    ],
)
def test_what_else_stands_out(
    tool: Any, capsys: pytest.CaptureFixture[str], reviews: list[str], about: dict[str, Any], why: str
) -> None:
    hub = GitHub()
    hub.pull(*reviews, **about)
    code, text = said(tool, hub, capsys)
    assert (code, f"look at #1: {why}" in text) == (1, True)


@pytest.mark.parametrize(
    ("commits", "said_of_it"),
    [
        ([{"tests": "success"}, {"tests": "failure"}], "0 of 1"),
        ([{"tests": "failure", "types": "timed_out"}, {"tests": "success"}], "1 of 1 (#1): tests (1), types (1)"),
        ([{"tests": "success", "types": "startup_failure"}], "1 of 1 (#1): types (1)"),
        ([{"tests": ["failure", "success"]}], "0 of 1"),  # it passed when it was run again
        ([{"tests": ["success", "failure"]}], "1 of 1 (#1): tests (1)"),
        ([{"tests": "failure", "docs": "cancelled"}], "1 of 1 (#1): tests (1)"),
        ([{"tests": "success", "docs": "skipped"}, {"tests": "failure"}], "0 of 1"),
        # nothing looked at the first commits, so the next one counts
        ([{}, {"tests": "failure"}], "1 of 1 (#1): tests (1)"),
        ([{"tests": "skipped", "docs": "neutral"}, {"tests": "failure"}], "1 of 1 (#1): tests (1)"),
        ([{"call / review": "failure", "merge": "failure"}, {"tests": "success"}], "0 of 1"),
        # a check that was stopped, or still runs, may have failed
        ([{"tests": "success", "docs": "cancelled"}, {"docs": "failure"}], "0 of 0; not known: #1"),
        ([{"tests": None}], "0 of 0; not known: #1"),
        ([{"tests": "skipped"}], "0 of 0; not known: #1"),
        ([{}], "0 of 0; not known: #1"),
        ([{}] * 100 + [{"tests": "failure"}], "1 of 1 (#1): tests (1)"),
        ([{f"test {number}": "success" for number in range(100)} | {"last": "failure"}], "1 of 1 (#1): last (1)"),
        ([{"a\x1b[31mb\n" + "c" * 200: "failure"}], f"1 of 1 (#1): a[31mb{'c' * 44}...{'c' * 50} (1)"),
    ],
)
def test_what_failed_at_the_first_push(
    tool: Any, capsys: pytest.CaptureFixture[str], commits: list[dict[str, Any]], said_of_it: str
) -> None:
    hub = GitHub()
    hub.checks[hub.pull(APPROVED)] = commits
    code, text = said(tool, hub, capsys)
    assert f"\n  a check failed at the first push: {said_of_it}\n" in text
    assert code == 0  # it is a count, and no reason to look at one of them


def test_what_other_services_say(tool: Any, capsys: pytest.CaptureFixture[str]) -> None:
    hub = GitHub()
    hub.pull(APPROVED)
    for state, said_of_it in (
        ("success", "0 of 1"),
        ("error", "1 of 1 (#1): ci (1)"),
        ("pending", "0 of 0; not known: #1"),
    ):
        hub.states = {"ci": state}
        assert f"at the first push: {said_of_it}\n" in said(tool, hub, capsys)[1]


def test_long_names_are_not_mixed_up(tool: Any, capsys: pytest.CaptureFixture[str]) -> None:
    hub = GitHub()
    long = "a" * 90
    hub.pull(*[changes(f"{long}/{number}/{long}.py") for number in range(3)], merged=None)
    assert "had a problem" not in said(tool, hub, capsys)[1]
    hub.pull(*[changes(f"{long}/b/newt.py")] * 3, merged=None)
    assert f"look at #2: {long}/b/newt.py had a problem in 3 reviews\n" in said(tool, hub, capsys)[1]


def test_a_forced_push_hides_the_first_one(tool: Any, capsys: pytest.CaptureFixture[str]) -> None:
    hub = GitHub()
    for events in ([], ["labeled"] * 100 + ["head_ref_force_pushed"], [], ["head_ref_force_pushed"]):
        hub.events[hub.pull(APPROVED)] = events
    assert "at the first push: 0 of 2; not known: #2, #4\n" in said(tool, hub, capsys)[1]


@pytest.mark.parametrize(
    "review",
    [
        "- `a.py:1` (tests): One.\n- Two, without a file.",
        "- `a.py:1` (tests): One.\n\n- `b.py`, 2: Two.",
        "- `a.py:1` (tests): One.\n\nThe rest of this review is not shown.",
        "Worth a look, but not in the way:\n\n- `a.py:1` (tests): One.",
    ],
)
def test_a_review_that_is_read_in_part(tool: Any, capsys: pytest.CaptureFixture[str], review: str) -> None:
    hub = GitHub()
    hub.pull(f"**Review: changes needed.** It adds newts.\n\nTo fix before this can merge:\n\n{review}", APPROVED)
    code, text = said(tool, hub, capsys)
    assert (code, "look at #1: 1 of its reviews could not be read in full" in text) == (1, True)


def test_a_problem_may_have_more_than_one_part(tool: Any, capsys: pytest.CaptureFixture[str]) -> None:
    hub = GitHub()
    problems = (
        '- `a.py:1` (tests): It says "The rest of this review is not shown", twice.\n\n  More.\n- `b.py:2` (rules): No.'
    )
    rest = "Not checked, because the reviewer could not see enough for it:\n\n- Windows\n\n<!-- review: changes 1 -->"
    refused = f"**Review: changes needed.** It adds newts.\n\nTo fix before this can merge:\n\n{problems}\n\n{rest}"
    hub.pull(refused, APPROVED)
    code, text = said(tool, hub, capsys)
    assert (code, "stood in the way: tests 1, rules 1\n" in text) == (0, True)


def test_who_may_say_something(tool: Any, capsys: pytest.CaptureFixture[str]) -> None:
    hub = GitHub()
    hub.pull(APPROVED)
    hub.writer = {"author_association": "NONE", "user": {"type": "User"}}  # anybody
    assert "look at #1: its last commit was merged without an approval" in said(tool, hub, capsys)[1]
    hub.writer = {"author_association": "NONE", "user": None}  # whose account is gone
    assert said(tool, hub, capsys)[0] == 1
    hub.writer = {"author_association": "NONE", "user": {"type": "Bot"}}
    assert said(tool, hub, capsys)[0] == 0
    for member in ("OWNER", "MEMBER", "COLLABORATOR"):
        hub.writer = {"author_association": member, "user": None}
        assert said(tool, hub, capsys)[0] == 0


def test_only_the_last_days_count(tool: Any, capsys: pytest.CaptureFixture[str]) -> None:
    hub = GitHub()
    hub.pull(*[changes("a.py")] * 5, opened=9, merged=8)
    hub.pull(*[changes("a.py")] * 5, merged=None, closed=True)  # given up
    code, text = said(tool, hub, capsys)
    assert (code, text.splitlines()[0]) == (0, "a/b, last 7 days: 0 merged, 0 open")
    assert said(tool, hub, capsys, "--days", "9")[0] == 1


def test_every_page_is_read(tool: Any, capsys: pytest.CaptureFixture[str]) -> None:
    hub = GitHub()
    for _ in range(101):
        hub.pull(APPROVED)
    hub.pull(*[APPROVED] * 101)
    text = said(tool, hub, capsys)[1]
    assert ("102 merged" in text, "look at #102: it took 101 reviews\n" in text) == (True, True)


def test_what_can_not_be_counted_is_no_good_news(tool: Any, capsys: pytest.CaptureFixture[str]) -> None:
    def broken(path: str) -> Any:
        raise MeasureError("GitHub did not answer")

    assert tool.main(["a/b"], ask=broken, now=NOW) == 2
    shown = capsys.readouterr()
    assert (shown.out, "could not be counted" in shown.err) == ("", True)
    hub = GitHub()
    hub.pull(APPROVED)
    assert tool.main(["c/d", "a/b"], ask=lambda path: (broken if "c/d" in path else hub.ask)(path), now=NOW) == 2
    assert "a/b, last 7 days: 1 merged" in capsys.readouterr().out  # the other one is still counted
    assert tool.main(["a/b"], ask=lambda path: json.loads("<html>"), now=NOW) == 2
    endless = [{"number": 1, "updated_at": "2026-05-20T11:00:00Z"}] * 100
    assert tool.main(["a/b"], ask=lambda path: endless, now=NOW) == 2
    assert "more" in capsys.readouterr().err


def test_where_the_limits_are(tool: Any, capsys: pytest.CaptureFixture[str]) -> None:
    hub = GitHub()
    hub.pull(changes("b.py", kind="corner cases"), opened=6.9, merged=None)  # not yet a week
    hub.pull(APPROVED, opened=30, merged=6.9)
    hub.pull(APPROVED, APPROVED, opened=30, merged=6.9)
    odd = changes("a.py", kind="looks odd"), changes("a.py").replace(" (correctness)", "")
    hub.pull(*odd, APPROVED)
    hub.pull(*[APPROVED] * 5, opened=30, merged=7.1, updated=0)  # what is written later does not bring it back
    assert said(tool, hub, capsys) == (
        0,
        "a/b, last 7 days: 3 merged, 1 open; 6 reviews of what is merged, 2 in the middle, 3 at most\n"
        "  what stood in the way: other 2, corner cases 1\n"
        "  a check failed at the first push: 0 of 4\n  nothing stands out\n",
    )
    hub.pull(opened=7, merged=None)
    assert "look at #6: it has been open for 7 days\n" in said(tool, hub, capsys)[1]


@pytest.mark.parametrize("days", ["-7", "0", "999999999"])
def test_days_that_show_nothing_are_no_good_news(tool: Any, days: str) -> None:
    with pytest.raises(SystemExit) as end:
        tool.main(["a/b", "--days", days], ask=GitHub().ask, now=NOW)
    assert end.value.code == 2


@pytest.mark.parametrize("part", ["- `a:1` (x\n", "- `a\n", "- x\ny\n", "\nNot checked, because :", ":", "**Review: "])
def test_no_text_takes_long(tool: Any, part: str) -> None:
    start = time.perf_counter()
    body = "**Review: x\nTo fix before this can merge:\n\n" + part * (65536 // len(part))
    tool.Pull(1, None).add(body, last_commit=True)
    assert time.perf_counter() - start < 0.5


def test_no_page_is_left_out_because_of_its_order(tool: Any, capsys: pytest.CaptureFixture[str]) -> None:
    hub = GitHub()
    hub.pull(APPROVED, opened=30, merged=2)  # opened first, merged last
    for _ in range(100):
        hub.pull(APPROVED, opened=20, merged=10)
    assert "1 merged, 0 open" in said(tool, hub, capsys)[1]
    for _ in range(101):
        hub.pull(APPROVED, opened=30, merged=1)
        hub.pull(opened=30, merged=None, updated=8)
    assert "102 merged, 101 open" in said(tool, hub, capsys)[1]


def test_one_that_is_listed_twice_counts_once(tool: Any, capsys: pytest.CaptureFixture[str]) -> None:
    hub = GitHub()
    for _ in range(100):
        hub.pull(APPROVED)

    def moved(path: str) -> Any:  # another one was changed meanwhile, so the last one is on the second page too
        return (
            hub.ask(path.replace("page=2", "page=1"))[-1:] if "closed" in path and "&page=2" in path else hub.ask(path)
        )

    assert tool.main(["a/b"], ask=moved, now=NOW) == 0
    assert "100 merged" in capsys.readouterr().out


def test_every_reason_is_said(tool: Any, capsys: pytest.CaptureFixture[str]) -> None:
    hub = GitHub()
    hub.pull(*[changes("a.py")] * 3, *["**Review: declined.** A new word."] * 2, opened=9, merged=None)
    hub.pull()  # merged without a review, so it doesn't count in the middle
    hub.pull(APPROVED, "**Review: changes needed.** The rest is not shown.", APPROVED)
    code, text = said(tool, hub, capsys)
    assert (code, "; 3 reviews of what is merged, 3 in the middle, 3 at most\n" in text) == (1, True)
    assert (
        "look at #1: a.py had a problem in 3 reviews; it took 5 reviews; 2 of its reviews could not be read in full, "
        "so problems may be missing here; it has been open for 9 days\n"
    ) in text
    assert "look at #2: its last commit was merged without an approval" in text


def test_a_console_that_knows_few_letters(tool: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    hub = GitHub()
    hub.pull(*[changes("@\u200btypes/\u043dewt.ts")] * 3)  # the action hides such a sign behind each @
    out = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", out)
    assert tool.main(["a/b"], ask=hub.ask, now=NOW) == 1
    out.flush()
    assert rb"look at #1: @types/\u043dewt.ts had a problem in 3 reviews" in out.buffer.getvalue()
