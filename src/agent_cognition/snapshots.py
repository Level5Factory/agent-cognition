"""Copies of a project's files from before an agent changes them, so that a change can be taken back.

Git keeps them in a repository of their own, in .agent-cognition.  The project's own history is not touched.
"""

import json
import os
import stat
import subprocess
import tempfile
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path

from agent_cognition import programs
from agent_cognition.workspace import SKIPPED, home

OWN = ".agent-cognition"
PLACE = Path(OWN, "undo.git")
NEW = "does not have a commit checked out"  # what Git says of a repository inside that is still empty
NONE = "did not match any file(s) known to git"
NOBODY = {f"GIT_{who}_{what}": "nobody" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
# Each copy is a commit on the one before.  Its message lists names of files that were not there.  To the outside it has
# the name of its tree, so that copies of the same files have the same name.
LAST = "refs/heads/copies"
RAW = ("--raw", "-z", "--no-abbrev", "--no-renames")
PLAIN = "* -text -eol -ident -filter -working-tree-encoding\n"  # each file as it is, whatever .gitattributes says


class SnapshotError(ValueError):
    """There is no copy, so nothing should be changed."""


class Snapshots:
    """Copies of all that Git would keep: neither what .gitignore names, nor what is in a repository inside."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder.resolve()
        self.store = self.folder / PLACE

    def take(self, names: Iterable[str] = ()) -> str:
        """Copy the files as they are now, and those with these names in any case.  The answer names the copy."""
        info = self.store / "info"
        if not (info / "attributes").exists():
            self._git("init", "-q")
            info.mkdir(exist_ok=True)
            skipped = "".join(f"{name}/\n" for name in sorted({".venv", *SKIPPED}))
            (info / "exclude").write_text(f"/{OWN}/\n{skipped}", encoding="utf-8", newline="\n")
            (info / "attributes").write_text(PLAIN, encoding="utf-8", newline="\n")
        self._git("add", "-A", "--ignore-errors", passing=NEW)
        names = sorted(names)
        if there := [name for name in names if os.path.lexists(self.folder / name)]:
            self._git("--literal-pathspecs", "add", "-f", "--", *there)
            kept = self._git("--literal-pathspecs", "ls-files", "-z", "--", *there).split("\0")
            if lost := set(there).difference(kept):  # Git says nothing of a file in an empty repository inside
                raise SnapshotError(f"Git could not keep {', '.join(sorted(lost))}")
        missing, tree = [name for name in names if name not in there], self._git("write-tree").strip()
        last = self._git("for-each-ref", "--format=%(objectname) %(tree) %(contents)", LAST).split(maxsplit=2)
        if last and last[1] == tree and set(missing) <= set(json.loads(last[2])):
            return tree
        parent = ("-p", last[0]) if last else ()
        commit = self._git("commit-tree", tree, *parent, given=json.dumps(missing)).strip()
        self._git("update-ref", LAST, commit)
        return tree

    def changed(self, old: str, new: str) -> list[str]:
        """The files that changed from one copy to a later one."""
        return list(self._since(old, new)[0])

    def restore(self, copy: str) -> tuple[str, list[str]]:
        """Bring back the files of a copy.  The answer names a copy of what was there until now, and what changed."""
        now = self.take()
        files, first = self._since(copy, now)
        held = {name: known for name, known in first.items() if known}
        rights = {name: mode for name, there in files.items() if there and stat.S_ISREG(mode := self._mode(name))}
        try:
            self._git("read-tree", "--reset", "-u", self._with(copy, held) if held else copy)
            left = set(self._git("ls-files", "-z").split("\0")) if rights else set()
            for name in left.intersection(rights):  # Git writes a file anew, with the rights that a new one gets
                if stat.S_ISREG(mode := self._mode(name)):
                    (self.folder / name).chmod(stat.S_IMODE(mode & ~0o666 | rights[name] & 0o666))
        except (SnapshotError, OSError) as error:
            raise SnapshotError(f"{error} (what was there until now is in the copy {now})") from None
        return now, list(files)

    def _mode(self, name: str) -> int:
        place = self.folder / name
        return place.lstat().st_mode if os.path.lexists(place) else 0

    def _since(self, old: str, new: str) -> tuple[dict[str, str | None], dict[str, str | None]]:
        """The files that changed from one copy to a later one, as the later one has them.

        And what is known first of those that the old copy passed over, because .gitignore named them.  Each is a mode
        and a blob, or None if it was not there.
        """
        last = {
            tree: commit
            for commit, tree in map(str.split, self._git("log", "--reverse", "--format=%H %T", LAST).splitlines())
        }
        if missing := {old, new}.difference(last):
            raise SnapshotError(f"there is no copy {', '.join(sorted(missing))}")
        old, new = last[old], last[new]
        differ = {name: (how, held) for name, how, held in _listed(self._git("diff-tree", "-r", *RAW, old, new))}
        passed = self._passed(old, {name for name, (how, _) in differ.items() if how == "A"})
        known: dict[str, str | None] = {}
        later = self._git("log", "--reverse", "--format=%B", *RAW, f"{old}..{new}") if passed else ""
        for name, _, held in _listed(later):
            known.setdefault(name, held)
        first = {name: known.get(name, differ[name][1]) for name in passed}
        changed = {name: held for name, (_, held) in differ.items() if name not in passed or first[name] != held}
        return changed, first

    def _passed(self, copy: str, names: set[str]) -> set[str]:
        """Those of some files that a copy passed over, so that it does not say whether they were there."""
        if names:
            names = names.difference(json.loads(self._git("show", "-s", "--format=%B", copy)))
        if not names:
            return names
        with tempfile.TemporaryDirectory() as place:  # with the .gitignore files of that time
            there = {"GIT_WORK_TREE": place, "GIT_INDEX_FILE": str(Path(place, "index"))}
            self._git("checkout", copy, "--", ":(glob)**/.gitignore", passing=NONE, where=there)
            asked = "\0".join([f"{OWN}/x", *names])  # Git fails if it ignores none, and the first it always does
            ignored = self._git("check-ignore", "--no-index", "-z", "--stdin", given=asked, where=there)
        return names.intersection(ignored.split("\0"))

    def _with(self, copy: str, files: Mapping[str, str]) -> str:
        """The files of a copy, and some more."""
        with tempfile.TemporaryDirectory() as place:
            there = {"GIT_INDEX_FILE": str(Path(place, "index"))}
            self._git("read-tree", copy, where=there)
            lines = "".join(f"{held}\t{name}\0" for name, held in files.items())
            self._git("update-index", "-z", "--index-info", given=lines, where=there)
            return self._git("write-tree", where=there).strip()

    def _git(self, *arguments: str, passing: str = "", given: str = "", where: Mapping[str, str] | None = None) -> str:
        """What Git answers.  It may complain only of what the text to let pass says."""
        own = {name: held for name, held in os.environ.items() if not name.upper().startswith("GIT_")}
        own |= {"GIT_DIR": str(self.store), "GIT_WORK_TREE": str(self.folder), "GIT_CONFIG_NOSYSTEM": "1"}
        own |= {"GIT_CONFIG_GLOBAL": os.devnull, "LC_ALL": "C", **NOBODY, **(where or {})}
        settings = ["core.autocrlf=false", "core.longpaths=true", "gc.auto=0", "advice.addEmbeddedRepo=false"]
        settings.append(f"core.excludesFile={os.devnull}")  # only the project says what is passed over
        settings.append(f"core.hooksPath={os.devnull}")
        program = programs.find("git")
        if not program:
            raise SnapshotError("git, which keeps the copies, is not here")
        command = [program, *(part for one in settings for part in ("-c", one)), *arguments]
        home(self.folder)
        self.store.mkdir(mode=0o700, exist_ok=True)  # there are secrets among the files
        done = subprocess.run(command, cwd=self.folder, env=own, capture_output=True, input=os.fsencode(given))
        said = done.stderr.decode("utf-8", "replace").strip()
        errors = [line.removeprefix("error: ") for line in said.splitlines() if not line.startswith("warning: ")]
        known = [line for line in errors if passing and line.endswith(passing)]
        # A newer Git says the same once more in other words.
        known += [f"unable to index file {line.removesuffix(passing).strip()}" for line in known]
        if done.returncode and not (known and set(errors) <= set(known)):
            for folder in (self.folder, self.folder.as_posix()):  # an agent is shown this
                said = said.replace(str(folder), ".")
            raise SnapshotError(f"Git could not keep or bring back the files: {said}")
        return os.fsdecode(done.stdout)


def _listed(said: str) -> Iterator[tuple[str, str, str | None]]:
    """What Git lists of copies: each name with how its file changed, and its mode and blob if it is there."""
    parts = iter(said.split("\0"))
    for part in map(str.strip, parts):
        if part.startswith("["):  # the message of a copy, with the names that were not there
            yield from ((name, "", None) for name in json.loads(part))
        elif part:
            _, mode, _, blob, how = part.split()
            yield next(parts), how, None if how == "D" else f"{mode} {blob}"
