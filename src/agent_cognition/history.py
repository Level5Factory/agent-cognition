"""Finds, in a Git history, which later changes took back or repaired an earlier one."""

import re
import subprocess
from collections.abc import Container, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

from agent_cognition import programs

FIX = re.compile(r"\b(fix(e[sd])?|bug(fix)?|hotfix|regression|repairs?|repaired)\b", re.IGNORECASE)
CLOSES = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?):? +#(\d+)\b", re.IGNORECASE)
REVERTS = re.compile(r"^Reverts ([\w.-]+/[\w.-]+)?#(\d+)\b", re.MULTILINE)
REVERT = re.compile(r'Revert "(.*?)(?: \(#(\d+)\))?"(?: \(#\d+\))?')
VERSION = re.compile(r"\d+(?:\.\d+){2,}")
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+\d+(?:,\d+)? @@")


class HistoryError(ValueError):
    """The history can't be read, so nothing was counted."""


@dataclass(frozen=True)
class Commit:
    sha: str
    time: float  # seconds since 1970
    names: tuple[str, ...]  # its subject, and the title of the pull request that brought it
    text: str  # its message, and those of the commits that it brought if it is a merge


class History:
    def __init__(self, folder: Path, branch: str) -> None:
        self.folder = folder
        self.folder = Path(self.git("rev-parse", "--show-toplevel").removesuffix("\n"))  # Git names files from there
        if self.git("rev-parse", "--is-shallow-repository").strip() != "false":
            raise HistoryError("this clone lacks older commits; `git fetch --unshallow` brings them")
        self.branch = next((ref for ref in (f"origin/{branch}", branch) if self.has(ref)), "")
        if not self.branch:
            raise HistoryError(f"there is no branch {branch} here")

    def git(self, *arguments: str) -> str:
        program = programs.find("git")
        if not program:
            raise HistoryError("git is needed, and it is not here")
        command = [program, "-c", "core.quotepath=off", "-c", "log.showSignature=false", *arguments]
        done = subprocess.run(command, cwd=self.folder, capture_output=True, stdin=subprocess.DEVNULL)
        if done.returncode:
            raise HistoryError(f"git {arguments[0]}: {done.stderr.decode('utf-8', 'replace').strip()}")
        return done.stdout.decode("utf-8", "surrogateescape")  # so that Git knows each path again

    def has(self, commit: str) -> bool:
        return self._says_yes("rev-parse", "--verify", "--quiet", f"{commit}^{{commit}}")

    def holds(self, commit: str) -> bool:
        """Whether a commit is on the branch."""
        return self._says_yes("merge-base", "--is-ancestor", commit, self.branch)

    def _says_yes(self, *arguments: str) -> bool:
        try:
            self.git(*arguments)
        except HistoryError:
            return False
        return True

    def after(self, commit: str) -> frozenset[str]:
        """What came onto the branch after a commit.  A merge counts as one change."""
        return frozenset(self.git("rev-list", "--first-parent", f"{commit}..{self.branch}").split())

    def commits(self, *which: str) -> list[Commit]:
        """Commits of the branch itself, the newest first."""
        parts = self.git("log", "--first-parent", "--format=%H%x00%ct%x00%P%x00%B%x00", *which).split("\0")
        found = []
        for sha, when, parents, text in zip(*(parts[n:-1:4] for n in range(4)), strict=True):
            name, brought = sha.strip(), ""
            if " " in parents:
                brought = self.git("log", "--format=%n%B", f"{name}^1..{name}")
            found.append(Commit(name, int(when), (text.partition("\n")[0],), text + brought))
        return found

    def between(self, start: str, end: str) -> frozenset[str]:
        """All commits of the end that the start does not have."""
        return frozenset(self.git("rev-list", f"{start}..{end}").split())

    def start(self, merged: str, subjects: Sequence[str]) -> str:
        """Where the branch was before a pull request came onto it, whether merged, squashed or rebased.

        After a rebase, the last commits of the branch have the subjects of those in the pull request.
        """
        if self.has(f"{merged}^2"):
            return f"{merged}^1"
        count = 0
        for commit, subject in zip(self.commits(f"-n{len(subjects)}", merged), reversed(subjects), strict=False):
            if commit.names != (subject,):
                break
            count += 1
        return f"{merged}~{max(count, 1)}"

    def repaired(self, fix: Commit, start: str) -> frozenset[str]:
        """The commits that wrote the lines which a fix replaces or removes.

        Older lines than the start are said to come from the start itself, so that Git need not search all the years.
        """
        found: set[str] = set()
        before = f"{fix.sha}^1"
        plain = ["--unified=0", "--no-color", "--no-ext-diff", "--no-textconv", "--ignore-submodules=all"]
        plain += ["--src-prefix=a/", "--dst-prefix=b/", "--inter-hunk-context=0"]
        places: dict[str, list[str]] = {}
        for path, first, count in _replaced(self.git("diff", *plain, "-M", before, fix.sha)):
            places.setdefault(path, []).append(f"-L{first},+{count}")
        for path, ranges in places.items():
            lines = self.git("blame", "--porcelain", "--no-textconv", "-w", *ranges, f"{start}..{before}", "--", path)
            found |= set(re.findall(r"^([0-9a-f]{40,64}) \d+ \d+", lines, re.MULTILINE))
        return frozenset(found)


def is_fix(commit: Commit, bugs: Container[int]) -> bool:
    """Whether a change is called a fix, or names a known bug in its subject or as an issue that it closes."""
    if any(name.startswith('Revert "') for name in commit.names):
        return False
    named = [*re.findall(r"#(\d+)\b", " ".join(commit.names)), *CLOSES.findall(commit.text)]
    return any(FIX.search(name) for name in commit.names) or any(int(number) in bugs for number in named)


def taken_back(commit: Commit, repository: str) -> tuple[set[str], set[int], set[str]]:
    """The commits, the pull requests and the titles that a change says it reverts, as Git and GitHub write it."""
    shas = set(re.findall(r"This reverts commit ([0-9a-f]{40,64})\b", commit.text))
    named = REVERTS.findall(commit.text)
    numbers = {int(number) for where, number in named if where.lower() in ("", repository.lower())}
    titles = set()
    for match in filter(None, map(REVERT.fullmatch, commit.names)):
        if match[2]:
            numbers.add(int(match[2]))
        else:
            titles.add(match[1])
    return shas, numbers, titles


def _replaced(diff: str) -> Iterator[tuple[str, int, int]]:
    """The places of the lines that a diff replaces, except where only a version differs."""
    path, place, old, new = "", (0, 0), [""], [""]

    def hunk() -> Iterator[tuple[str, int, int]]:
        if path and place[1] and _without_versions(old) != _without_versions(new):
            yield path, *place

    for line in diff.split("\n"):
        if line.startswith("diff --git "):
            yield from hunk()
            path, place = "", (0, 0)
        elif match := HUNK.match(line):
            yield from hunk()
            place, old, new = (int(match[1]), int(match[2] or 1)), [], []
        elif place == (0, 0):  # still in the head of the file's part
            path = _name(line[4:]) if line.startswith(("--- a/", '--- "a/')) else path
        elif line.startswith("-"):
            old.append(line[1:])
        elif line.startswith("+"):
            new.append(line[1:])
    yield from hunk()


def _name(text: str) -> str:
    """The path in the head of a diff.  Git puts one with special signs in quotes, and writes those as in C."""
    if not text.startswith('"'):
        return text[2:].rstrip("\t")
    signs = {"a": "\a", "b": "\b", "t": "\t", "n": "\n", "v": "\v", "f": "\f", "r": "\r"}

    def plain(match: re.Match[str]) -> str:
        return chr(int(match[1], 8)) if len(match[1]) == 3 else signs.get(match[1], match[1])

    return re.sub(r"\\([0-7]{3}|.)", plain, text.rstrip("\t")[3:-1])


def _without_versions(lines: list[str]) -> list[str]:
    return [(re.compile(r"\d+") if "version" in line.lower() else VERSION).sub("0", line) for line in lines]
