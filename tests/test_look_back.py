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
        self.reviews: dict[int, list[str | None]] = {}
        self.checks: dict[int, list[dict[str, str | None]]] = {}  # of each commit, and how they ended
        self.forced: set[int] = set()

    def pull(
        self,
        *reviews: str | None,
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
            }
        )
        self.reviews[number] = list(reviews)
        self.checks[number] = [{"tests": "success"}]
        return number

    def ask(self, path: str) -> Any:
        asked = {"per_page": "30", "page": "1", "sort": "created", "direction": "desc"}  # what holds if nothing is said
        asked |= parse_qsl(path.partition("?")[2])
        part = slice((int(asked["page"]) - 1) * int(asked["per_page"]), int(asked["page"]) * int(asked["per_page"]))
        kind, name, what = [*path.partition("?")[0].split("/"), "", ""][3:6]
        if what == "reviews":
            return [{"body": body} for body in self.reviews[int(name)]][part]
        if what == "events":
            return [{"event": "head_ref_force_pushed" if int(name) in self.forced else "merged"}][part]
        if kind == "pulls" and what == "commits":
            return [{"sha": f"{name}-{place}"} for place in range(len(self.checks[int(name)]))][part]
        if what == "check-runs":
            number, place = map(int, name.split("-"))
            runs = [{"name": check, "conclusion": end} for check, end in self.checks[number][place].items()]
            return {"total_count": len(runs), "check_runs": runs[part]}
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
        ([], {}, "it was merged without a review that this program knows"),
        (
            ["**Review: changes needed.** The rest of this review is not shown."],
            {},
            "1 of its reviews could not be read",
        ),
        (["**Review: declined.** A new word."], {}, "1 of its reviews could not be read"),
    ],
)
def test_what_else_stands_out(
    tool: Any, capsys: pytest.CaptureFixture[str], reviews: list[str], about: dict[str, Any], why: str
) -> None:
    hub = GitHub()
    hub.pull(*reviews, **about)
    code, text = said(tool, hub, capsys)
    assert (code, f"look at #1: {why}" in text) == (1, True)


def test_what_failed_at_the_first_push(tool: Any, capsys: pytest.CaptureFixture[str]) -> None:
    hub = GitHub()
    pushed: list[list[dict[str, str | None]]] = [
        [{}, {"call / review": "failure"}, {"tests": "failure", "types": "failure"}, {"tests": "success"}],
        [{"tests": "timed_out", "docs": "cancelled"}],
        [{"tests": "success", "docs": "skipped", "call / review": "failure", "merge": "failure"}, {"tests": "failure"}],
        [{"tests": "cancelled"}, {"tests": "failure"}],
        [{"tests": None}],
        [{}],
        [{f"test {number}": "success" for number in range(101)}],
        [{"tests": "failure"}],
    ]
    for commits in pushed:
        hub.checks[hub.pull(APPROVED)] = commits
    hub.forced.add(8)
    code, text = said(tool, hub, capsys)
    assert "\n  a check failed at the first push: 2 of 3 (#1, #2): tests (2), types (1); not known: 5\n" in text
    assert code == 0  # it is a count, and no reason to look at one of them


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
    assert "101 merged" in said(tool, hub, capsys)[1]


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
    hub.pull(*[APPROVED] * 100)
    assert tool.main(["a/b"], ask=hub.ask, now=NOW) == 2


def test_where_the_limits_are(tool: Any, capsys: pytest.CaptureFixture[str]) -> None:
    hub = GitHub()
    hub.pull(opened=6.9, merged=None)  # not yet a week, and no review so far
    hub.pull(APPROVED, opened=30, merged=6.9)
    hub.pull(APPROVED, APPROVED, opened=30, merged=6.9)
    hub.pull(changes("a.py").replace(" (correctness)", ""), changes("b.py", kind="corner cases"), APPROVED)
    hub.pull(*[APPROVED] * 5, opened=30, merged=7.1, updated=0)  # what is written later does not bring it back
    assert said(tool, hub, capsys) == (
        0,
        "a/b, last 7 days: 3 merged, 1 open; 6 reviews of what is merged, 2 in the middle, 3 at most\n"
        "  what stood in the way: other 1, corner cases 1\n"
        "  a check failed at the first push: 0 of 4\n  nothing stands out\n",
    )
    hub.pull(opened=7, merged=None)
    assert "look at #6: it has been open for 7 days\n" in said(tool, hub, capsys)[1]


@pytest.mark.parametrize("days", ["-7", "0", "999999999"])
def test_days_that_show_nothing_are_no_good_news(tool: Any, days: str) -> None:
    with pytest.raises(SystemExit) as end:
        tool.main(["a/b", "--days", days], ask=GitHub().ask, now=NOW)
    assert end.value.code == 2


@pytest.mark.parametrize("part", ["- `a:1` (x\n", "- `a\n", "- x\ny\n"])
def test_no_text_takes_long(tool: Any, part: str) -> None:
    start = time.perf_counter()
    tool.Pull(1, None).add("**Review: x\nTo fix before this can merge:\n\n" + part * (65536 // len(part)))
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
    assert "look at #2: it was merged without a review" in text


def test_a_console_that_knows_few_letters(tool: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    hub = GitHub()
    hub.pull(*[changes("@\u200btypes/newt.ts")] * 3)  # the action hides such a sign behind each @
    out = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", out)
    assert tool.main(["a/b"], ask=hub.ask, now=NOW) == 1
    out.flush()
    assert b"types/newt.ts had a problem in 3 reviews" in out.buffer.getvalue()
