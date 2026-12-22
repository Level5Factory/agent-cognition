"""Copies of a project's files from before an agent changes them, so that a change can be taken back.

Git keeps them in a repository of their own, in .agent-cognition.  The project's own history is not touched.
"""

import json
import os
import re
import stat
import subprocess
import tempfile
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from functools import cache
from pathlib import Path, PurePosixPath

from agent_cognition import programs
from agent_cognition.events import LogError, locked
from agent_cognition.workspace import SKIPPED, home

OWN = ".agent-cognition"
PLACE = Path(OWN, "undo.git")
NEW = "does not have a commit checked out"  # what Git says of a repository inside that is still empty
NOBODY = {f"GIT_{who}_{what}": "nobody" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
# Each copy is a commit on the one before.  Its name is that of its tree, which is the same for the same files, and its
# own.  Its message says which of the files asked for were `missing`, and what Git `passed` over.
LAST = "refs/heads/copies"
ID = re.compile("[0-9a-f]{40}(?:[0-9a-f]{24})?")
REPOSITORY = "160000"  # the mode of a repository inside
FROM_INPUT = ("--pathspec-from-file=-", "--pathspec-file-nul")
STATES = ("--porcelain", "-z", "--ignored=matching", "--untracked-files=all", "--no-renames", "--ignore-submodules=all")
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
        with self._alone():
            return self._take(names)

    def changed(self, old: str, new: str) -> list[str]:
        """The files that changed from one copy to a later one."""
        return list(self._since(self._commit(old), self._commit(new))[0])

    def restore(self, copy: str) -> tuple[str, list[str]]:
        """Bring back the files of a copy.  The answer names a copy of what was there until now, and what changed."""
        with self._alone():
            old = self._commit(copy)
            others = self._since(old, LAST)[1]
            # What has to go may be in no copy yet, because Git ignores it by now.
            back = dict.fromkeys(self._about(old)["missing"], False)
            back |= {name: kind != REPOSITORY for name, kind in self._tree(old).items()}
            back |= {name: held is not None for name, held in others.items()}
            way = set(self._in_the_way(back)).difference(self._tree(""))
            now = self._take(way.union(name for name, is_file in back.items() if is_file and not self._mode(name)))
            self._see_kept(way)
            files, others = self._since(old, self._commit(now))
            held = {name: known for name, known in others.items() if known}
            rights = {name: mode for name, there in files.items() if there and stat.S_ISREG(mode := self._mode(name))}
            try:
                self._git("read-tree", "--reset", "-u", self._with(old, held) if held else old)
                for name in rights.keys() & self._tree(""):  # Git writes a file anew, with the rights of a new one
                    if stat.S_ISREG(mode := self._mode(name)):
                        (self.folder / name).chmod(stat.S_IMODE(mode & ~0o666 | rights[name] & 0o666))
            except (SnapshotError, OSError) as error:
                raise SnapshotError(f"{error} (what was there until now is in the copy {now})") from None
            return now, list(files)

    @contextmanager
    def _alone(self) -> Iterator[None]:
        """One process at a time, or it could lose a copy that another has just named."""
        home(self.folder)
        self.store.mkdir(mode=0o700, exist_ok=True)  # there are secrets among the files
        try:
            with open(self.store / "in-use", "a+b", buffering=0) as file, locked(file, "the copies"):
                yield
        except LogError as error:
            raise SnapshotError(str(error)) from None

    def _take(self, names: Iterable[str]) -> str:
        info = self.store / "info"
        if not (info / "attributes").exists():
            self._git("init", "-q")
            self._git("symbolic-ref", "HEAD", LAST)
            info.mkdir(exist_ok=True)
            skipped = "".join(f"{name}/\n" for name in sorted({".venv", *SKIPPED}))
            (info / "exclude").write_text(f"/{OWN}/\n{skipped}", encoding="utf-8", newline="\n")
            (info / "attributes").write_text(PLAIN, encoding="utf-8", newline="\n")
        self._git("add", "-A", "--ignore-errors", passing=NEW)
        modes = {name: self._mode(name) for name in names}
        if there := sorted(name for name, mode in modes.items() if stat.S_ISREG(mode) or stat.S_ISLNK(mode)):
            self._git("--literal-pathspecs", "add", "-f", *FROM_INPUT, given="\0".join(there))
            self._see_kept(there)
        missing, tree = sorted(name for name, mode in modes.items() if not mode), self._git("write-tree").strip()
        # What Git passes over, each file or a whole folder: nobody can tell later what was in it, or that it was not.
        states = self._git("status", *STATES).split("\0")
        passed = [state[3:] for state in states if state[:2] in ("!!", "??")]
        last = self._git("for-each-ref", "--format=%(objectname) %(tree)", LAST).split()
        if last and last[1] == tree:
            known = self._about(last[0])
            still = not any(map(self._mode, known["missing"]))
            if still and known["passed"] == passed and set(missing) <= set(known["missing"]):
                return f"{tree}-{last[0]}"
        about, parent = json.dumps({"missing": missing, "passed": passed}), ("-p", last[0]) if last else ()
        commit = self._git("commit-tree", tree, *parent, given=about).strip()
        self._git("update-ref", LAST, commit, last[0] if last else "")
        return f"{tree}-{commit}"

    def _see_kept(self, names: Iterable[str]) -> None:
        """Git says nothing of a file in an empty repository inside, and does not keep it either."""
        kept = set(self._git("ls-files", "-z").split("\0"))
        lost = set(names) - kept
        if lost and self._git("config", "--default=false", "core.ignorecase").strip() == "true":
            kept = {name.casefold() for name in kept}  # it goes on under the letters that it had first
            lost = {name for name in lost if name.casefold() not in kept}
        if lost:
            raise SnapshotError(f"Git could not keep {', '.join(sorted(lost))}")

    def _commit(self, copy: str) -> str:
        tree, _, commit = copy.partition("-")
        if ID.fullmatch(tree) and ID.fullmatch(commit):
            found = self._git("cat-file", "--batch-check", given=f"{commit}^{{tree}}\n")
            if found.startswith(f"{tree} tree "):
                return commit
        raise SnapshotError(f"there is no copy {copy}")

    def _about(self, commit: str) -> dict[str, list[str]]:
        """What a copy says beside its files: those that were asked for and `missing`, and what Git `passed` over."""
        found: dict[str, list[str]] = json.loads(self._git("show", "-s", "--format=%B", commit))
        return found

    def _tree(self, commit: str) -> dict[str, str]:
        """The files in a copy, or those that Git knows now, each with its mode."""
        lines = self._git("ls-tree", "-r", "-z", commit) if commit else self._git("ls-files", "-s", "-z")
        parts = (line.split("\t", 1) for line in lines.split("\0") if line)
        return {name: about.split()[0] for about, name in parts}

    def _in_the_way(self, names: Mapping[str, bool]) -> Iterator[str]:
        """The files with these names or where a folder has to be, and those in a folder where a file comes back."""
        mode_of = cache(self._mode)
        for name, is_file in names.items():
            path = PurePosixPath(name)
            for part in map(str, (*reversed(path.parents[:-1]), path)):
                if not stat.S_ISDIR(mode := mode_of(part)):
                    if mode:
                        yield part
                    break
            else:
                for place, folders, files in os.walk(self.folder / name) if is_file else ():
                    links = [one for one in folders if os.path.islink(os.path.join(place, one))]
                    yield from (Path(place, one).relative_to(self.folder).as_posix() for one in (*files, *links))

    def _mode(self, name: str) -> int:
        """What stands at a name, or 0 if nothing does.  What is behind a link has another name."""
        place = self.folder / name
        linked = any(os.path.islink(self.folder / up) for up in PurePosixPath(name).parents)
        return place.lstat().st_mode if not linked and os.path.lexists(place) else 0

    def _since(self, old: str, new: str) -> tuple[dict[str, str | None], dict[str, str | None]]:
        """The files that changed from one copy to a later one, as the later one has them.

        And how others were at the time of the old copy, which does not hold them: as they are known first if it passed
        over them.  Each is a mode and a blob, or None if it was not there.
        """
        differ = dict(_listed(self._git("diff-tree", "-r", *RAW, old, new)))
        about, tree = self._about(old), self._tree(old)
        passed = {*about["passed"], *(f"{name}/" for name, kind in tree.items() if kind == REPOSITORY)}
        others: dict[str, str | None] = {}
        for name, held in _listed(self._git("log", "--reverse", "--format=%B", *RAW, f"{old}..{new}")):
            if name not in tree and name not in others:
                places = (name, *(f"{up}/" for up in PurePosixPath(name).parents))
                others[name] = None if name in about["missing"] or passed.isdisjoint(places) else held
        changed = [name for name in differ if name not in others]
        changed += [name for name, held in others.items() if held != differ.get(name)]
        return {name: differ.get(name) for name in sorted(changed)}, others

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


def _listed(told: str) -> Iterator[tuple[str, str | None]]:
    """The files that Git lists as changed between copies, each with its new mode and blob if it is still there."""
    parts = iter(told.split("\0"))
    for part in map(str.strip, parts):
        if part.startswith("{"):  # what a copy says beside its files
            yield from ((name, None) for name in json.loads(part)["missing"])
        elif part:
            before, mode, _, blob, _ = part.split()
            name, nothing = next(parts), ("000000", REPOSITORY)
            if mode not in nothing:
                yield name, f"{mode} {blob}"
            elif before[1:] not in nothing:
                yield name, None
