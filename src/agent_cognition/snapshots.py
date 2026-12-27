"""Copies of a project's files from before an agent changes them, so that a change can be taken back.

Git keeps them in a repository of their own, in .agent-cognition.  The project's own history is not touched.
"""

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager, suppress
from functools import cache
from pathlib import Path, PurePosixPath
from typing import Any

from agent_cognition import programs
from agent_cognition.events import LogError, locked
from agent_cognition.workspace import SKIPPED, home, is_link, walk

OWN = ".agent-cognition"
PLACE = Path(OWN, "undo.git")
NEW = "does not have a commit checked out"  # what Git says of a repository inside that is still empty
LOST = ("could not open directory", "unable to unlink")  # it only warns that it left something out, or in place
LOCK, MADE = "in-use", "made"
KEPT = {".gitignore", "index", "index.lock", LOCK, MADE, "objects", "refs"}  # all that the engine takes from its store
NOBODY = {f"GIT_{who}_{what}": "nobody" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
# Each copy is a commit on the one before.  Its name is that of its tree, which is the same for the same files, and its
# own.  Its message says which of the files asked for were `missing`, what Git `passed` over, and the rights of what was
# `closed` to some.
LAST = "refs/heads/copies"
PARTS = {"missing": list, "passed": list, "closed": dict}
ID = re.compile("[0-9a-f]{40}(?:[0-9a-f]{24})?")
REPOSITORY = "160000 "  # how the line of a repository inside begins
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
        os.umask(umask := os.umask(0o077))
        self.usual = 0o777 & ~umask

    def take(self, names: Iterable[str] = ()) -> str:
        """Copy the files as they are now, and those with these names in any case.  The answer names the copy."""
        with self._alone():
            return self._take(names)

    def take_again(self, old: str, names: Iterable[str] = (), new: Iterable[str] = ()) -> tuple[str, list[str]]:
        """Copy the files once more.  The answer names the new copy, and the files that changed since the old one.

        Those that were not there at that time are given as `new` too, if one knows that.
        """
        with self._alone():
            now = self._take(names, new)
            return now, list(self._since(self._commit(old), now.partition("-")[2])[0])

    def changed(self, old: str, new: str, made: bool = True) -> list[str]:
        """The files that changed from one copy to a later one, with or without those that were not there before."""
        with self._alone():
            files, others = self._since(self._commit(old), self._commit(new))
        return [name for name in files if made or others.get(name, True)]

    def restore(self, copy: str, stays: Callable[[str], bool] = lambda _: False) -> tuple[str, list[str]]:
        """Bring back the files of a copy.  The answer names a copy of what was there until now, and what changed.

        A file for whose name `stays` says yes is left as it is now, or missing if it is.
        """
        with self._alone():
            old = self._commit(copy)
            others = self._since(old, LAST)[1]
            # What has to go may be in no copy yet, because Git ignores it by now.
            back = dict.fromkeys(self._about(old)["missing"], False)
            back |= dict.fromkeys(tree := self._tree(old), True)
            back |= {name: held is not None for name, held in others.items()}
            way = set(self._in_the_way(back)).difference(self._tree())
            now = self._take(way, (name for name, is_file in back.items() if is_file and not self._mode(name)))
            self._see_kept(way)
            files, others = self._since(old, self._commit(now))
            held: dict[str, str | None] = {name: known for name, known in others.items() if known}
            held |= {name: files.pop(name) for name in list(files) if stays(name)}
            closed = {name: mode for name, mode in self._closed_since(old, tree).items() if not stays(name)}
            try:
                self._write(self._with(old, held) if held else old, files, closed)
            except (SnapshotError, OSError) as error:
                raise SnapshotError(f"{error} (what was there until now is in the copy {now})") from None
            return now, list(files)

    @contextmanager
    def _alone(self) -> Iterator[None]:
        """One process at a time, or it could lose a copy that another has just named."""
        self._no_links(self.store.parent, self.store, self.store / LOCK)
        home(self.folder)
        self.store.mkdir(mode=0o700, exist_ok=True)
        if sys.platform != "win32" and self.store.lstat().st_uid != os.geteuid():
            raise SnapshotError(
                f"{PLACE.as_posix()} belongs to somebody else, who could read the copies. Delete it first"
            )
        self.store.chmod(0o700)  # there are secrets among the files
        try:
            with open(self.store / LOCK, "a+b", buffering=0) as file, locked(file, "the copies"):
                self._set_up()
                yield
        except LogError as error:
            raise SnapshotError(str(error)) from None

    def _set_up(self) -> None:
        """Write the settings anew each time, because Git runs the commands that they name."""
        for folder in ("", "objects", "refs", "refs/heads"):
            place = self.store / folder
            self._no_links(*(place.iterdir() if place.is_dir() else ()))
        self._see_made()
        (self.store / ".gitignore").write_text("*\n", encoding="utf-8")  # whatever the one above it says
        for place in (*self.store.iterdir(), self.store / "objects/info"):
            if place.is_dir() and place.name not in KEPT:
                shutil.rmtree(place)
            elif place.name not in KEPT:
                place.unlink(missing_ok=True)
        self._git("init", "-q", "--template=", f"--initial-branch={LAST.removeprefix('refs/heads/')}")
        info = self.store / "info"
        info.mkdir()
        skipped = "".join(f"{name}/\n" for name in sorted({".venv", *SKIPPED}))
        (info / "exclude").write_text(f"/{OWN}/\n{skipped}", encoding="utf-8", newline="\n")
        (info / "attributes").write_text(PLAIN, encoding="utf-8", newline="\n")

    def _see_made(self) -> None:
        """Take no store that came with the project: its copies could hold anything.

        The system notes when a file last got its rights, and nobody can set that: a clone has another time.  Windows
        gives the time when it was made, which a program can set, so there the number of the file counts too.
        """
        made, lock = self.store / MADE, (self.store / LOCK).stat()
        when = f"{lock.st_ctime_ns} {lock.st_ino if sys.platform == 'win32' else 0}"
        if {place.name for place in self.store.iterdir()} <= {LOCK, MADE} and not made.is_dir():
            made.write_text(when, encoding="utf-8")
        elif not made.is_file() or made.read_bytes() != when.encode():
            raise SnapshotError(f"{PLACE.as_posix()} was not made here, so it can't be trusted. Delete it first")

    def _no_links(self, *places: Path) -> None:
        for place in filter(is_link, places):
            name = place.relative_to(self.folder).as_posix()
            raise SnapshotError(f"{name} leads elsewhere, so the engine keeps no copies there")

    def _take(self, names: Iterable[str], gone: Iterable[str] = ()) -> str:
        """Copy the files.  Those that are `gone` are known to be missing."""
        self._forget_repositories()  # which are there if the engine was stopped in the next step
        self._git("add", "-A", "--ignore-errors", passing=NEW)
        files = self._forget_repositories()
        modes = {name: self._mode(name) for name in names}
        self._see_outside(modes)
        there = {name for name, mode in modes.items() if stat.S_ISREG(mode) or stat.S_ISLNK(mode)}
        if there := there.difference(files):  # Git has not looked at these
            self._git("--literal-pathspecs", "add", "-f", *FROM_INPUT, given="\0".join(sorted(there)))
            self._see_kept(there)
        missing = sorted({*gone, *(name for name, mode in modes.items() if not mode)})
        about = {"missing": missing, "closed": self._closed([*files, *there])}
        tree = self._git("write-tree").strip()
        # What Git passes over, each file or a whole folder: nobody can tell later what was in it, or that it was not.
        states = self._git("status", *STATES).split("\0")
        about["passed"] = [state[3:] for state in states if state[:2] in ("!!", "??")]
        last = self._git("for-each-ref", "--format=%(objectname) %(tree)", LAST).split()
        if last and last[1] == tree:
            known = self._about(last[0])
            still = not any(map(self._mode, known["missing"]))
            if still and set(missing) <= set(known["missing"]) and known == {**about, "missing": known["missing"]}:
                return f"{tree}-{last[0]}"
        parent = ("-p", last[0]) if last else ()
        commit = self._git("commit-tree", tree, *parent, given=json.dumps(about)).strip()
        self._git("update-ref", LAST, commit, last[0] if last else "")
        return f"{tree}-{commit}"

    def _forget_repositories(self) -> list[str]:
        """Git looks at the changes in a repository inside that it knows, and runs the commands of its settings.

        The answer names the files that Git knows.
        """
        lines = self._git("ls-files", "-s", "-z").split("\0")[:-1]
        if inside := [line for line in lines if line.startswith(REPOSITORY)]:
            self._git("update-index", "-z", "--index-info", given="".join(f"0{line[6:]}\0" for line in inside))
        return [line.partition("\t")[2] for line in lines if not line.startswith(REPOSITORY)]

    def _closed(self, names: Iterable[str]) -> dict[str, list[int]]:
        """The rights of those files, and of their folders, that not everybody can read, whatever is usual here."""
        found = {}
        for name in sorted(_places(names)):
            with suppress(FileNotFoundError):
                mode = os.lstat(self.folder / name).st_mode
                if not stat.S_ISLNK(mode) and (0o555 if stat.S_ISDIR(mode) else 0o444) & ~mode:
                    found[name] = self._rights(name)
        return found

    def _see_outside(self, names: Iterable[str]) -> None:
        """Git keeps no file of a repository inside, unless it kept some before the folder became one."""
        ups = {str(up): name for name in names for up in PurePosixPath(name).parents[:-1]}
        inside = {up: name for up, name in ups.items() if os.path.lexists(self.folder / up / ".git")}
        known = self._tree() if inside else set()
        for up, name in inside.items():
            if not any(one.startswith(f"{up}/") for one in known):
                raise SnapshotError(f"{name} is in {up}, a repository inside the project, and of those no copy is kept")

    def _see_kept(self, names: Iterable[str]) -> None:
        """Git says nothing of a file in an empty repository inside, and does not keep it either."""
        kept = self._tree()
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

    def _about(self, commit: str) -> dict[str, Any]:
        """What a copy says beside its files: see LAST."""
        try:
            found = json.loads(self._git("show", "-s", "--format=%B", commit, "--"))
            return {part: kind(found[part]) for part, kind in PARTS.items()}
        except (ValueError, TypeError, KeyError):
            raise SnapshotError(f"the engine did not make the copy {commit}") from None

    def _tree(self, commit: str = "") -> set[str]:
        """The files in a copy, or those that Git knows now."""
        listed = self._git("ls-tree", "-r", "-z", "--name-only", commit) if commit else self._git("ls-files", "-z")
        return set(filter(None, listed.split("\0")))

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
                for place, _, files in walk(self.folder / name, _fail) if is_file else ():
                    yield from ((place / one).relative_to(self.folder).as_posix() for one in files)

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
        differ = dict(_listed(self._git("diff-tree", "-r", *RAW, old, new, "--")))
        about, tree = self._about(old), self._tree(old)
        passed = set(about["passed"])
        others: dict[str, str | None] = {}
        for name, held in _listed(self._git("log", "--reverse", "--format=%B", *RAW, f"{old}..{new}", "--")):
            if name not in tree and name not in others:
                places = (name, *(f"{up}/" for up in PurePosixPath(name).parents))
                others[name] = None if name in about["missing"] or passed.isdisjoint(places) else held
        changed = [name for name in differ if name not in others]
        changed += [name for name, held in others.items() if held != differ.get(name)]
        return {name: differ.get(name) for name in sorted(changed)}, others

    def _closed_since(self, old: str, tree: Iterable[str]) -> dict[str, list[int]]:
        """What was closed in a copy of these files, and in later ones if the old one lacks it."""
        closed: dict[str, list[int]] = {}
        for line in reversed(self._git("log", "--format=%B", f"{old}..{LAST}", "--").splitlines()):
            closed = (json.loads(line)["closed"] if line else {}) | closed  # what was known first counts
        mine: dict[str, list[int]] = self._about(old)["closed"]
        held = _places(tree)
        return {name: mode for name, mode in closed.items() if name not in held} | mine

    def _write(self, copy: str, names: Iterable[str], closed: Mapping[str, list[int]]) -> None:
        """Bring back a copy, which changes the files with these names.

        Git makes them anew.  So each gets the rights of the one that is there, or those of a new one, and what was
        closed is so again.
        """
        changed = _places(names)
        failed: list[str] = []
        there = {place: self._rights(place) for place in changed | set(closed)}
        try:
            self._git("read-tree", "--reset", "-u", copy, umask=0o077)  # so that nobody reads one before it is closed
        finally:
            for place in sorted(there):  # a folder is closed before anything in it is opened
                if place in changed and any(place.startswith(f"{folder}/") for folder in failed):
                    continue  # who can open the folder may be somebody who may not read this, so it stays closed
                try:
                    self._give(place, self._rights(place), there[place], closed.get(place, []), place in changed)
                except OSError:
                    failed.append(place)
        if failed:
            raise SnapshotError(f"the files are back, but the rights of these could not be set: {', '.join(failed)}")

    def _rights(self, name: str) -> list[int]:
        """The mode of a file or folder, its owner, its group, and 1 if a list says who else can read it."""
        if not (stat.S_ISREG(mode := self._mode(name)) or stat.S_ISDIR(mode)):
            return []
        found = os.lstat(self.folder / name)
        return [mode, found.st_uid, found.st_gid, int(_has_list(self.folder / name))]

    def _give(self, name: str, now: list[int], there: list[int], closed: list[int], changed: bool) -> None:
        """Let nobody read a file or folder who could not when it was closed, or just before the undo.

        Only a file with its old text goes back to the owner that it had then, whoever owned it since.
        """
        known = [one for one in (closed, there) if one and now and stat.S_IFMT(one[0]) == stat.S_IFMT(now[0])]
        if not now or (known and all(one == now for one in known)):
            return
        rights = known[0][0] if known else self.usual | now[0] & 0o7000
        for one in known[1:]:
            rights &= one[0]
        owner, group = known[0][1:3] if known else now[1:3]  # those in the copy, if it was closed
        sure = all(one[1:3] == [owner, group] for one in known) and not any(one[3] for one in (now, *known))
        if known and known[-1][1] != owner and not (changed and stat.S_ISREG(now[0])):
            owner = _own() if changed else now[1]  # a folder can hold what one owner could see, and the other not
        if stat.S_ISREG(now[0]):  # never one that runs with the rights of its owner, who can be another by now
            rights &= 0o777
            if (rights ^ now[0]) & 0o100:  # Git knows whether it is a program
                rights = rights & 0o666 | ((rights & 0o444) >> 2 if now[0] & 0o100 else 0)
        with self._opened(name) as place:
            if sys.platform != "win32" and [owner, group] != now[1:3]:
                try:
                    os.chown(place, owner if _own() == 0 else -1, group)
                except OSError:
                    sure = False
            os.chmod(place, stat.S_IMODE(rights) if sure else _shut(rights))

    @contextmanager
    def _opened(self, name: str) -> Iterator[int | Path]:
        """A file or folder whose rights are to change, and never what a link leads to that has just been put there."""
        if sys.platform == "win32":
            yield self.folder / name
            return
        place = os.open(self.folder, os.O_RDONLY)
        try:
            for part in PurePosixPath(name).parts:
                above, place = place, os.open(part, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=place)
                os.close(above)
            yield place
        finally:
            os.close(place)

    def _with(self, copy: str, files: Mapping[str, str | None]) -> str:
        """The files of a copy, and some more, or without those that are None."""
        with tempfile.TemporaryDirectory() as place:
            there = {"GIT_INDEX_FILE": str(Path(place, "index"))}
            self._git("read-tree", copy, where=there)
            lines = "".join(f"{held or f'0 {copy}'}\t{name}\0" for name, held in files.items())
            self._git("update-index", "-z", "--index-info", given=lines, where=there)
            return self._git("write-tree", where=there).strip()

    def _git(
        self,
        *arguments: str,
        passing: str = "",
        given: str = "",
        where: Mapping[str, str] | None = None,
        umask: int = -1,
    ) -> str:
        """What Git answers.  It may complain only of what the text to let pass says."""
        own = {name: held for name, held in os.environ.items() if not name.upper().startswith("GIT_")}
        own |= {"GIT_DIR": str(self.store), "GIT_WORK_TREE": str(self.folder), "GIT_CONFIG_NOSYSTEM": "1"}
        own |= {"GIT_CONFIG_GLOBAL": os.devnull, "HOME": str(self.store), "XDG_CONFIG_HOME": str(self.store)}
        own |= {"GIT_DEFAULT_REF_FORMAT": "files", "GIT_DEFAULT_HASH": "sha1"}  # whatever a newer Git prefers
        own |= {"GIT_NO_REPLACE_OBJECTS": "1", "LC_ALL": "C", **NOBODY, **(where or {})}
        settings = ["core.autocrlf=false", "core.longpaths=true", "gc.auto=0", "advice.addEmbeddedRepo=false"]
        settings.append(f"core.excludesFile={os.devnull}")  # only the project says what is passed over
        settings.append(f"core.hooksPath={os.devnull}")
        program = programs.find("git")
        if not program:
            raise SnapshotError("git, which keeps the copies, is not here")
        command = [program, *(part for one in settings for part in ("-c", one)), *arguments]
        done = subprocess.run(
            command, cwd=self.folder, env=own, capture_output=True, input=os.fsencode(given), umask=umask
        )
        said = done.stderr.decode("utf-8", "replace").strip()
        mild = [line for line in said.splitlines() if line.startswith(("warning: ", "hint: "))]
        errors = {line.removeprefix("error: ") for line in said.splitlines() if line not in mild}
        known = [line for line in errors if passing and line.endswith(passing)]
        # A newer Git says the same once more in other words.
        known += [f"unable to index file {line.removesuffix(passing).strip()}" for line in known]
        lost = [line for line in mild if any(one in line for one in LOST)]
        if lost or errors.difference(known) or (done.returncode and not known):
            for folder in (self.folder, self.folder.as_posix()):  # an agent is shown this, if it may see all files
                said = said.replace(str(folder), ".")
            raise SnapshotError(f"Git could not keep or bring back the files: {said}")
        return os.fsdecode(done.stdout)


def _own() -> int:
    """The number of whoever runs this.  On Windows everybody has the same one."""
    if sys.platform == "win32":
        return 0
    return os.geteuid()


def content(copy: str) -> str:
    """The part of a copy's name that is the same for the same files."""
    return copy.partition("-")[0]


def _fail(error: OSError) -> None:
    raise SnapshotError(f"the folder {Path(error.filename).name} can't be opened, so what is in it can't be kept")


def _shut(rights: int) -> int:
    """The rights if it is not sure who the group is: it and all others can do only what both could."""
    both = rights >> 3 & rights & 0o007
    return rights & 0o700 | both << 3 | both


def _has_list(place: Path) -> bool:
    """Whether Linux has an access list for a file.  Then the rights of the group are the most that the list gives."""
    if sys.platform != "linux":
        return False
    try:
        return "system.posix_acl_access" in os.listxattr(place, follow_symlinks=False)
    except OSError:  # not every disk has them
        return False


def _places(names: Iterable[str]) -> set[str]:
    """The files with these names, and their folders."""
    places: set[str] = set()
    for name in names:
        while name and name not in places:
            places.add(name)
            name = name.rpartition("/")[0]
    return places


def _listed(told: str) -> Iterator[tuple[str, str | None]]:
    """The files that Git lists as changed between copies, each with its new mode and blob if it is still there."""
    parts = iter(told.split("\0"))
    for part in map(str.strip, parts):
        if part.startswith("{"):  # what a copy says beside its files
            yield from ((name, None) for name in json.loads(part)["missing"])
        elif part:
            _, mode, _, blob, how = part.split()
            yield next(parts), None if how == "D" else f"{mode} {blob}"
