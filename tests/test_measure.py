import json
import os
import re
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import pytest

from agent_cognition import cli, measure, schema
from agent_cognition.history import Commit, History, HistoryError, is_fix

DAY = 86400
NOW = int(time.time())


def when(days_ago: float) -> str:
    return datetime.fromtimestamp(NOW - days_ago * DAY, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def labels(*names: str) -> dict[str, Any]:
    return {"labels": [{"name": name} for name in names]}


class Project:
    """An invented repository, with what GitHub would say about it."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.pulls: list[dict[str, Any]] = []
        self.lists: dict[str, list[Any]] = {}
        self.head = ""  # what GitHub has on the branch, if it is not the same
        self.git("init", "-q", "-b", "main")

    def git(self, *arguments: str, days_ago: float = 50) -> str:
        date = f"{NOW - int(days_ago * DAY)} +0000"
        people = {f"GIT_{who}_{what}": "a@example.com" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
        environment = {**os.environ, **people, "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date}
        command = ["git", "-c", "commit.gpgsign=false", *arguments]
        done = subprocess.run(command, cwd=self.folder, env=environment, capture_output=True, text=True, check=True)
        return done.stdout.strip()

    def commit(self, message: str, days_ago: float, **files: str) -> str:
        for name, text in files.items():
            (self.folder / f"{name}.txt").write_text(text, encoding="utf-8", newline="\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message, days_ago=days_ago)
        return self.git("rev-parse", "HEAD")

    def pull(self, number: int, title: str, days_ago: float, *subjects: str, body: str = "") -> None:
        """Say that the last commit is the merge of a pull request, which had commits with these subjects."""
        self.pulls.append(
            {
                "number": number,
                "title": title,
                "body": body,
                "merged_at": when(days_ago),
                "updated_at": when(days_ago),
                "merge_commit_sha": self.git("rev-parse", "HEAD"),
                "labels": [],
            }
        )
        self.lists[f"pulls/{number}/commits"] = [
            {"sha": f"{number}-{n}", "commit": {"message": f"{subject}\n\nWhy."}, "parents": [{}]}
            for n, subject in enumerate(subjects or [title])
        ]

    def ask(self, path: str) -> Any:
        assert path.startswith("repos/some/thing")
        rest, _, query = path.removeprefix("repos/some/thing").removeprefix("/").partition("?")
        if not rest:
            return {"default_branch": "main"}
        if rest.startswith("commits/") and rest.count("/") == 1:
            return {"sha": self.head or self.git("rev-parse", rest.removeprefix("commits/"))}
        found = self.lists.get(rest, [])
        asked = parse_qs(query)
        if rest == "pulls":
            assert asked["state"] == ["closed"]
            found = [pull for pull in self.pulls if [pull.get("base", "main")] == asked["base"]]
        if rest == "issues":  # GitHub lists only the open ones, unless it is told otherwise
            assert asked["state"] == ["all"]
            found = [one for one in found if asked["labels"][0] in {label["name"] for label in one["labels"]}]
        if rest.endswith("/check-runs"):  # GitHub lists only the last try of each, unless it is told otherwise
            found = found if asked.get("filter") == ["all"] else list({run["name"]: run for run in found}.values())
        size, page = (int(re.findall(rf"\b{name}=(\d+)", query)[0]) for name in ("per_page", "page"))
        part = found[(page - 1) * size : page * size]
        return {"check_runs": part} if rest.endswith("/check-runs") else part

    def measured(self, **more: Any) -> dict[int, measure.Task]:
        found = measure.measure("some/thing", **{"folder": self.folder, "ask": self.ask, **more})
        assert schema.problems(found.record(), schema.published("measure-report")) == []
        return {task.number: task for task in found.tasks}


@pytest.fixture
def project(tmp_path: Path) -> Project:
    """Five changes: a squashed, a merged and a rebased one, and then their fixes and a revert."""
    made = Project(tmp_path)
    made.commit("Start", 50, a="one\n", version="1.0.0\n")
    made.commit("Add a sum (#1)", 40, a="one\ntwo\nthree\n", version="1.1.0\n")
    made.pull(1, "Add a sum", 40, "One", "Two", "Three")
    made.git("checkout", "-q", "-b", "side")
    made.commit("Part one", 39, b="red\ngreen\n")
    made.commit("Part two", 39, c="blue\n")
    made.git("checkout", "-q", "main")
    made.git("merge", "-q", "--no-ff", "-m", "Merge pull request #2 from side", "side", days_ago=38)
    made.pull(2, "Colours", 38, "Part one", "Part two")
    made.commit("First half", 37, d="left\n")
    made.commit("Second half", 37, e="right\n")
    made.pull(3, "Halves", 37, "First half", "Second half")
    made.commit("Fix the sum (#4)", 36, a="one\n2\nthree\n", version="1.1.1\n")
    made.pull(4, "Fix the sum", 36)
    made.commit("The right green (#5)", 35, b="red\ndark green\n", version="1.1.2\n")
    made.pull(5, "The right green", 35, body="Closes #90")
    made.lists["issues"] = [{"number": 90, **labels("bug")}, {"number": 1, **labels("idea")}]
    made.git("revert", "--no-edit", made.git("rev-parse", "HEAD~2"), days_ago=34)
    made.pull(6, 'Revert "Halves"', 34)
    made.commit("Fix the first line (#7)", 1, a="1\n2\nthree\n")
    made.pull(7, "Fix the first line", 1)
    return made


def test_later_fixes_and_reverts(project: Project) -> None:
    tasks = project.measured()
    assert {number: task.later_fixes for number, task in tasks.items()} == {7: None, 6: 0, 5: 0, 4: 0, 3: 0, 2: 1, 1: 1}
    assert {number for number, task in tasks.items() if task.reverts} == {3}
    assert {number for number, task in tasks.items() if task.reverts is None} == {7}


def test_only_the_days_after_a_merge_count(project: Project) -> None:
    assert project.measured(days=3)[1].later_fixes == 0
    assert project.measured(days=39)[1].later_fixes == 1
    assert project.measured(days=45)[1].later_fixes is None


def test_the_last_ones_are_counted(project: Project) -> None:
    project.pulls.reverse()
    project.pulls.append({"number": 8, "merged_at": None})
    assert list(project.measured(count=3)) == [7, 6, 5]


def test_the_last_merged_are_found_behind_older_ones_that_changed_later(project: Project) -> None:
    old = {**project.pulls[0], "number": 0, "merged_at": when(49), "updated_at": when(0)}
    project.pulls = [old] * 250 + project.pulls[::-1]
    assert list(project.measured(count=3)) == [7, 6, 5]


def test_one_that_is_listed_twice_counts_once(project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(measure, "PAGE", 3)
    project.pulls.reverse()
    project.pulls.insert(3, project.pulls[2])  # another one changed after the first page was read
    assert list(project.measured(count=4)) == [7, 6, 5, 4]


def test_a_merge_goes_by_the_title_of_its_pull_request(tmp_path: Path) -> None:
    made = Project(tmp_path)
    made.commit("Start", 50, a="one\n")
    made.commit("Add two (#1)", 40, a="one\ntwo\n")
    made.pull(1, "Add two", 40)
    for number, title, text, body in (
        (2, "Fix the count", "one\n2\n", ""),
        (3, 'Revert "Fix the count"', "one\ntwo\n", "Reverts some/thing#2"),
    ):
        made.git("checkout", "-q", "-b", f"side-{number}")
        made.commit("Work", 38, a=text)
        made.git("checkout", "-q", "main")
        message = f"Merge pull request #{number} from some/side-{number}"
        made.git("merge", "-q", "--no-ff", "-m", message, f"side-{number}", days_ago=37)
        made.pull(number, title, 37, "Work", body=body)
    found = made.measured()
    assert {number: (task.later_fixes, task.reverts) for number, task in found.items()} == {
        1: (1, 0),
        2: (0, 1),
        3: (0, 0),
    }


def test_a_squashed_change_without_its_number_is_one_commit(project: Project) -> None:
    history = History(project.folder, "main")
    last = project.git("rev-parse", "main~4")  # Second half
    assert history.start(last, ["First half", "Second half"]) == f"{last}~2"
    assert history.start(last, ["One", "Two"]) == f"{last}~1"


def test_a_revert_counts_for_the_one_it_names(tmp_path: Path) -> None:
    made = Project(tmp_path)
    made.commit("Start", 50, a="one\n")
    for number in (1, 2, 3):
        made.commit(f"Update (#{number})", 41 - number, a=f"{number}\n" * number)
        made.pull(number, "Update", 41 - number)
    made.commit('Revert "Update (#2)"', 37, a="1\n")
    made.commit('Revert "Update"', 36, a="one\n")
    assert {number: task.reverts for number, task in made.measured().items()} == {3: 1, 2: 1, 1: 0}


def test_a_revert_of_an_older_change_with_the_same_title(tmp_path: Path) -> None:
    made = Project(tmp_path)
    made.commit("Start", 50, a="one\n")
    older = made.commit("Update", 45, b="two\n")
    made.commit("Update (#1)", 40, a="1\n")
    made.pull(1, "Update", 40)
    made.git("revert", "--no-edit", older, days_ago=37)
    assert made.measured()[1].reverts == 0
    made.commit(f'Revert "Update"\n\nThis reverts commit {"a" * 40}.', 36, a="one\n")  # of a branch that is gone
    assert made.measured()[1].reverts == 1


def test_a_revert_among_the_commits_of_a_merge(tmp_path: Path) -> None:
    made = Project(tmp_path)
    made.commit("Start", 50, a="one\n")
    first = made.commit("Add two (#1)", 40, a="one\ntwo\n")
    made.pull(1, "Add two", 40)
    made.git("checkout", "-q", "-b", "side")
    made.git("revert", "--no-edit", first, days_ago=38)
    made.git("checkout", "-q", "main")
    made.git("merge", "-q", "--no-ff", "-m", "Merge pull request #2 from side", "side", days_ago=37)
    made.pull(2, "Simplify", 37, 'Revert "Add two (#1)"')
    assert {number: task.reverts for number, task in made.measured().items()} == {2: 0, 1: 1}


@pytest.mark.parametrize(("where", "reverts"), [("", 1), ("Some/Thing", 1), ("other/thing", 0)])
def test_a_revert_in_another_repository(project: Project, where: str, reverts: int) -> None:
    project.commit(f"Go back\n\nReverts {where}#1", 30, a="one\n")
    assert project.measured()[1].reverts == reverts


def test_the_settings_of_git_change_nothing(project: Project) -> None:
    (project.folder / ".git/info/attributes").write_text("*.txt diff=odd\n")
    lines = "".join(f"{n}\n" for n in range(9))
    project.commit("Lines (#8)", 30, f=lines)
    project.commit("Middle (#9)", 29, f=lines.replace("4\n", "four\n"))
    project.pull(9, "Middle", 29)
    project.commit("Fix the ends", 28, f=lines.replace("4\n", "four\n").replace("3\n", "3!\n").replace("5\n", "5!\n"))
    for name, value in (
        ("diff.interHunkContext", "9"),
        ("diff.odd.textconv", "sed 1d"),
    ):
        project.git("config", name, value)
    assert project.measured()[9].later_fixes == 0


def test_a_later_change_counts_whatever_its_clock_said(project: Project) -> None:
    project.commit("Fix the sum again", 45, a="1\ntwo\nthree\n")
    assert project.measured()[4].later_fixes == 1


def test_only_versions_may_differ_in_numbers_alone(tmp_path: Path) -> None:
    made = Project(tmp_path)
    made.commit("Start", 50, a="one\n")
    made.commit("Wait (#1)", 40, a="one\nwait = 3\n", b="name\nversion = 3\nuses: 1.2.3\n")
    made.pull(1, "Wait", 40)
    made.commit("Fix the build", 39, b="name\nversion = 4\nuses: 1.2.4\n")
    assert made.measured()[1].later_fixes == 0
    made.commit("Fix the wait", 38, a="one\nwait = 30\n")
    assert made.measured()[1].later_fixes == 1


def test_a_submodule_and_a_folder_inside_do_not_stop_it(project: Project) -> None:
    (project.folder / "inside").mkdir()
    for sha in ("1" * 40, "2" * 40):
        project.git("update-index", "--add", "--cacheinfo", f"160000,{sha},part")
        project.git("commit", "-q", "-m", "Fix the part", days_ago=33)
    assert project.measured(folder=project.folder / "inside")[1].later_fixes == 1


def test_a_branch_that_lacks_a_merge_is_refused(project: Project) -> None:
    project.git("update-ref", "refs/remotes/origin/main", "HEAD~1")
    project.head = project.git("rev-parse", "HEAD~1")
    with pytest.raises(measure.MeasureError, match="origin/main lacks the merge of pull request 7"):
        project.measured()


def comment(body: str, days_ago: float = 41, kind: str = "User", **more: Any) -> dict[str, Any]:
    return {"body": body, "created_at": when(days_ago), "user": {"type": kind}, **more}


def review(
    number: int, commit: str | None, body: str = "", state: str = "COMMENTED", days_ago: float = 41
) -> dict[str, Any]:
    about = {"id": number, "commit_id": commit, "body": body, "state": state, "user": {"type": "User"}}
    return about if state == "PENDING" else {**about, "submitted_at": when(days_ago)}


def test_review_rounds(project: Project) -> None:
    project.lists["pulls/1/reviews"] = [
        review(1, "a" * 40, state="APPROVED"),
        review(2, "a" * 40, "Good."),
        review(3, "b" * 40),  # it opened a thread
        review(4, "c" * 40),  # GitHub's form of a reply
        review(5, "d" * 40, "Not sent.", state="PENDING"),
        review(6, "e" * 40, "Too late.", days_ago=39),
    ]
    project.lists["pulls/1/comments"] = [
        comment("Why this?", pull_request_review_id=3),
        comment("Done.", pull_request_review_id=4, in_reply_to_id=1),
    ]
    project.lists["issues/1/comments"] = [
        comment("Verdict: yes, head bbbbbbb"),
        comment("Verdict: no, head ABCDEF0"),
        comment("Verdict: no, head 1234567", days_ago=39),
    ]
    assert project.measured()[1].review_rounds == 2
    assert project.measured(review=re.compile(r"Verdict: \w+, head (\w+)"))[1].review_rounds == 3
    assert project.measured(review=re.compile("Verdict"))[1].review_rounds == 4
    assert project.measured()[2].review_rounds is None


def test_a_review_of_a_state_that_github_no_longer_knows(project: Project) -> None:
    project.lists["pulls/1/reviews"] = [review(1, "a" * 40, "Good."), review(2, None, "No."), review(3, None, "Yes.")]
    assert project.measured()[1].review_rounds == 3


def test_repeated_failures(project: Project) -> None:
    bad, good = {"name": "tests", "conclusion": "failure"}, {"name": "tests", "conclusion": "success"}
    project.lists["commits/1-0/check-runs"] = [bad, {"name": "lint", "conclusion": "failure"}]
    project.lists["commits/1-1/check-runs"] = [bad, good]
    project.lists["commits/1-2/check-runs"] = [good]
    for commit in ("3-0", "3-1"):
        states = [{"context": "tests", "state": state} for state in ("success", "error", "pending")]
        project.lists[f"commits/{commit}/statuses"] = states  # the newest first
    assert {n: task.repeated_failures for n, task in project.measured().items() if n < 4} == {1: 1, 2: None, 3: 1}


def test_a_check_can_be_left_out(project: Project) -> None:
    tests, look = {"name": "tests", "conclusion": "failure"}, {"name": "call / review", "conclusion": "failure"}
    for commit in ("1-0", "1-1", "1-2"):
        project.lists[f"commits/{commit}/check-runs"] = [look] if commit == "1-2" else [tests, look]
    for commit in ("3-0", "3-1"):
        project.lists[f"commits/{commit}/check-runs"] = [look]

    def failures(*left_out: str) -> list[int | None]:
        found = project.measured(left_out=left_out)
        return [found[1].repeated_failures, found[3].repeated_failures]

    assert failures() == [3, 1]
    assert failures("call / review") == [1, None]  # nobody knows of a check that is left out, so not 0
    with pytest.raises(
        measure.MeasureError, match="no check that counts here has the name 'review', only call / review, tests"
    ):
        failures("tests", "review")
    project.lists["issues/2/timeline"] = [{"event": "head_ref_force_pushed", "created_at": when(47)}]
    with pytest.raises(measure.MeasureError, match="review, tests; which checks ran on 1 of the pull requests is not"):
        failures("review")
    project.lists = {}
    assert failures("review") == [None, None]  # nobody can say that this name is wrong


def test_another_branch(project: Project) -> None:
    project.git("checkout", "-q", "-b", "next")
    project.commit("Yellow (#8)", 30, c="yellow\n")
    project.pull(8, "Yellow", 30)
    project.commit("Fix the yellow (#9)", 29, c="light yellow\n")
    project.pull(9, "Fix the yellow", 29)
    for pull in project.pulls:
        pull["base"] = "next" if pull["number"] > 7 else "main"
    project.git("checkout", "-q", "main")
    found = project.measured(branch="next")
    assert {number: task.later_fixes for number, task in found.items()} == {8: 1, 9: 0}
    assert len(project.measured()) == 7
    with pytest.raises(HistoryError, match="no branch later"):
        project.measured(branch="later")


def test_failures_are_unknown_after_a_forced_push(project: Project) -> None:
    for number, days_ago in ((1, 41), (3, 36.5)):
        project.lists[f"issues/{number}/timeline"] = [
            {"event": "committed", "sha": "a"},
            {"event": "head_ref_force_pushed", "created_at": when(days_ago)},
        ]
        project.lists[f"commits/{number}-0/check-runs"] = [{"name": "tests", "conclusion": "success"}]
    found = project.measured()
    assert (found[1].repeated_failures, found[3].repeated_failures) == (None, 0)  # the second came after the merge


def test_failures_are_unknown_if_github_does_not_list_all_commits(project: Project) -> None:
    project.pull(8, "Many", 0.5, *["More"] * 250)
    for commit in ("8-0", "8-1"):
        project.lists[f"commits/{commit}/check-runs"] = [{"name": "tests", "conclusion": "failure"}]
    assert project.measured()[8].repeated_failures is None


@pytest.mark.parametrize(
    ("body", "person"),
    [
        ("Done.\n\n---\n_Generated by [Claude Code](https://claude.ai/code)_", False),
        ("🤖 Generated with [Claude Code](https://claude.com/claude-code)\n\nhttps://claude.ai/code/x", False),
        ("Fixed.\n\n*Written by Claude (Opus 5.6) on behalf of Ada*", False),
        ("This comment was posted by an AI agent.\n\nFixed.", False),
        ("Generated by Codex CLI https://example.com", False),
        ("Written with GPT-5", False),
        ("_Generated by ChatGPT_", False),
        ("This looks generated by Claude, please simplify it", True),
        ("Generated by Claude, please simplify it", True),
        ("Was this reviewed by anyone on the AI team?", True),
        ("Reviewed by the AI team", True),
        ("> Done.\n>\n> _Generated by [Claude Code](https://claude.ai/code)_\n\nIt is not.", True),
        ("Your message ends with\n```\nGenerated with Claude Code\n```\nPlease drop that.", True),
        ("```\ncode\n```\nGenerated with Claude Code\n```\ncode\n```", False),
    ],
)
def test_who_wrote_a_comment(body: str, person: bool) -> None:
    assert measure._by_a_person(comment(body)) is person


def test_comments_by_people(project: Project) -> None:
    project.lists["issues/1/comments"] = [
        comment("No, use the other one."),
        comment("Thanks!", days_ago=39),
        comment("Coverage went up.", kind="Bot"),
        comment("Done.\n\n---\n_Generated by [Claude Code](https://claude.ai/code)_"),
    ]
    project.lists["pulls/1/comments"] = [
        comment("Why this?", pull_request_review_id=1),
        {**comment("Gone", pull_request_review_id=1), "user": None},
    ]
    project.lists["pulls/1/reviews"] = [review(1, "a"), review(2, "a", "Please split it.", state="CHANGES_REQUESTED")]
    assert project.measured()[1].comments_by_people == 3


def test_every_page_is_read(project: Project) -> None:
    project.lists["issues/1/comments"] = [comment("Again.")] * 250
    assert project.measured()[1].comments_by_people == 250


def test_more_than_can_be_read_is_said(project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(measure, "PAGE", 1)
    for number in range(100, 200):
        project.lists["issues"].append({"number": number, **labels("bug")})
    with pytest.raises(measure.MeasureError, match=r"issues.* than can be counted"):
        project.measured()
    project.pulls = [{"number": number, "merged_at": None} for number in range(100)]
    with pytest.raises(measure.MeasureError, match="more pull requests of some/thing"):
        project.measured()


def tasks(labelled: list[int | None], others: list[int | None]) -> list[measure.Task]:
    both = [(value, True) for value in labelled] + [(value, False) for value in others]
    return [measure.Task(n, "", "", with_it, value, 0, 0, 0, 0) for n, (value, with_it) in enumerate(both)]


@pytest.mark.parametrize(
    ("labelled", "others", "says"),
    [
        ([1] * 10, [4] * 10, "less with the label"),
        ([4] * 10, [1] * 10, "more with the label"),
        ([1, 2, 3, 4, 5], [2, 3, 4, 5, 1], "no difference that chance can't explain"),
        ([1, 5, 2, 6, 3], [2, 6, 3, 7, 4], "no difference that chance can't explain"),
        ([0] * 4, [9] * 20, "too few tasks to tell"),
        ([0] * 4 + [None] * 9, [9] * 20, "too few tasks to tell"),
    ],
)
def test_two_groups(labelled: list[int | None], others: list[int | None], says: str) -> None:
    assert measure._difference("review_rounds", tasks(labelled, others)).says.startswith(says)


def test_groups_come_from_the_label(project: Project) -> None:
    project.pulls[0]["labels"] = [{"name": "with check"}]
    assert [task.number for task in project.measured(label="with check").values() if task.labelled] == [1]


@pytest.mark.parametrize(
    ("subject", "text", "expected"),
    [
        ("fix: the sum", "", True),
        ("Hotfix for the build", "", True),
        ("The sum is right again (#90)", "", True),
        ("The sum is right again", "Resolves: #90", True),
        ("A prefix for names", "", False),
        ("New colours (#91)", "Seen while working on #90", False),
        ('Revert "Fix the sum"', "", False),
    ],
)
def test_what_is_called_a_fix(subject: str, text: str, expected: bool) -> None:
    assert is_fix(Commit("", 0, (subject,), text), {90}) is expected


def test_a_label_of_a_pull_request_makes_no_fix(project: Project) -> None:
    project.lists["issues"] = [{"number": 90, **labels("bug")}, {"number": 5, "pull_request": {}, **labels("bug")}]
    assert project.measured()[2].later_fixes == 1  # it closes a bug
    project.lists["issues"].pop(0)
    assert project.measured()[2].later_fixes == 0


@pytest.mark.skipif(sys.platform == "win32", reason="Windows allows no such name")
@pytest.mark.parametrize("name", ['a "b"', "a\\b", "a\tb", "ä\x01 b", "a\udcff"])
def test_a_file_with_an_odd_name(tmp_path: Path, name: str) -> None:
    made = Project(tmp_path)
    made.commit("Start", 50, **{name: "one\n"})
    made.commit("Add (#1)", 40, **{name: "one\ntwo\n"})
    made.pull(1, "Add", 40)
    made.commit("Fix it", 39, **{name: "one\n2\n"})
    assert made.measured()[1].later_fixes == 1


def test_a_clone_that_is_behind_is_refused(project: Project) -> None:
    project.head = "a" * 40
    with pytest.raises(measure.MeasureError, match="git fetch"):
        project.measured()


def test_a_history_that_is_cut_is_refused(project: Project, tmp_path: Path) -> None:
    project.git("clone", "-q", "--depth", "1", project.folder.as_uri(), str(tmp_path / "copy"))
    with pytest.raises(HistoryError, match="unshallow"):
        History(tmp_path / "copy", "main")


def test_the_command_line(
    project: Project, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(project.folder)
    monkeypatch.setattr(measure, "github", project.ask)
    assert cli.main(["measure", "some/thing", "--json"]) == cli.PASS
    printed = json.loads(capsys.readouterr().out)
    assert [task["number"] for task in printed["tasks"]] == [7, 6, 5, 4, 3, 2, 1]
    assert cli.main(["measure", "some/thing", "--compare", "x"]) == cli.PASS
    shown = capsys.readouterr().out
    assert re.search(r"#7 +unknown +unknown +0 +unknown +unknown\n", shown)
    assert "later fixes: unknown with x, 0.3333 without: too few tasks to tell" in shown


def test_the_options_of_the_command_line(
    project: Project, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(project.folder)
    monkeypatch.setattr(measure, "github", project.ask)
    project.lists["issues/2/comments"] = [comment("Verdict: yes")]

    def told(*options: str) -> dict[int, Any]:
        assert cli.main(["measure", "some/thing", "--json", *options]) == cli.PASS
        return {task["number"]: task for task in json.loads(capsys.readouterr().out)["tasks"]}

    assert list(told("--last", "2")) == [7, 6]
    assert (told("--days", "3")[1]["later_fixes"], told()[1]["later_fixes"]) == (0, 1)
    assert (told("--bug-label", "idea")[2]["later_fixes"], told()[2]["later_fixes"]) == (0, 1)
    for commit in ("1-0", "1-1"):
        project.lists[f"commits/{commit}/check-runs"] = [
            {"name": name, "conclusion": "failure"} for name in ("tests", "lint", "call / review")
        ]
    less = told("--leave-out", "lint", "--leave-out", "call / review")
    assert (told()[1]["repeated_failures"], less[1]["repeated_failures"]) == (3, 1)
    assert cli.main(["measure", "some/thing", "--branch", "later"]) == cli.NOT_CHECKED
    assert "there is no branch later here" in capsys.readouterr().err
    assert (told("--review-comment", "Verdict")[2]["review_rounds"], told()[2]["review_rounds"]) == (1, None)


def test_a_small_chance_is_not_called_none(project: Project, capsys: pytest.CaptureFixture[str]) -> None:
    for chance, said in ((0.0001, "less than 1%"), (0.2, "20%")):
        found = measure.Measured("", 14, "x", (), (measure.Difference("reverts", 1, 4, chance, "less"),))
        assert f"(by chance in {said} of cases)" in cli._counted(found)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows starts no script by the name gh")
def test_what_github_answers(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "bin").mkdir()
    program = tmp_path / "bin" / "gh"
    program.write_text('#!/bin/sh\necho \'{"a": "ä", "b": "\'$1 $2\'"}\'\n', encoding="utf-8")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path / "bin"), prepend=os.pathsep)
    assert measure.github("repos/some/thing") == {"a": "ä", "b": "api repos/some/thing"}
    program.write_text("#!/bin/sh\necho 'HTTP 404: Not Found' >&2\nexit 1\n")
    assert cli.main(["measure", "some/thing"]) == cli.NOT_CHECKED
    assert "GitHub did not answer repos/some/thing: HTTP 404: Not Found" in capsys.readouterr().err


def test_what_can_not_be_counted_is_said(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path))
    assert cli.main(["measure", "some/thing"]) == cli.NOT_CHECKED
    with pytest.raises(SystemExit) as stopped:
        cli.main(["measure", "some/thing", "--review-comment", "("])
    assert stopped.value.code == cli.NOT_CHECKED
