"""The files of a project, as far as an agent may see and change them.

Every path is looked at after its links are followed, so that none leads out of the folder.  If a path names a place
outside, or a link leads to another machine, nobody even looks there: on Windows, that alone would call the machine.
What decides over the agent itself, and what may hold a secret, is out of its reach.
"""

import contextlib
import os
import re
import stat
import sys
from collections.abc import Callable, Iterable, Iterator, Sequence
from pathlib import Path, PurePosixPath

from agent_cognition import policy, settings

LARGEST = 1_000_000  # bytes of a file that an agent can read or search
SHOWN = 20_000  # characters of a file that are shown at once
FOUND = 100  # lines that a search shows
WIDEST = 300  # characters of each of them
LONGEST = 4096  # characters of a path
NAME = 255  # and of one name in it, as in all common file systems
DEEPEST = 100  # folders in each other; far more of them, and some of Python's own functions break
LINKS = 40  # that are followed one after the other
JUNCTION = 0xA0000003  # how Windows marks a folder that leads to another one
OWN = {".git", ".agent-cognition", settings.FILE, policy.FILE}  # say what an agent may do, or what it did
SECRET = re.compile(
    r"\.env(\.(?!example$|sample$|template$|dist$).*)?|\.envrc|(?!(example|sample|template)\.).+\.env"
    r"|.*\.(pem|key|p8|p12|pfx|keystore|jks|ppk|kdbx?|ovpn)|\.?id_(rsa|dsa|ecdsa|ed25519)(_sk)?"
    r"|(secrets?|credentials)\.(json|toml|ya?ml|ini|properties|txt|xml|conf|cfg)|credentials|kubeconfig"
    r"|.*(client_secret|service[-_]account).*\.json"
    r"|.*\.(tfstate|tfvars)(\.(?!example$|sample$|template$|dist$).*)?"  # what Terraform knows, and its own copies
    r"|\.(ssh|aws|azure|gnupg|kube)"  # folders with keys
    r"|[._]netrc|\.(npmrc|pypirc|pgpass|htpasswd|git-credentials|dockercfg|vault-token|s3cfg|boto|my\.cnf)",
    re.IGNORECASE,
)
# What editors and people add to the name of a file for a copy beside it.
COPY = re.compile(
    r"^\.?#+|(#+|~+|\.(bak|backup|old|orig|save|tmp|sw[a-p]|\d+)|[ ._-]+copy|[ ._-]*\(\d+\))$", re.IGNORECASE
)
SKIPPED = {"node_modules", "__pycache__", "venv"}  # folders that hold what others wrote
RULES = "belongs to the rules or the history of this project, which an agent can't touch"


def home(folder: Path) -> Path:
    """The engine's own folder in a project, which Git passes over."""
    place = folder / ".agent-cognition"
    place.mkdir(parents=True, exist_ok=True)
    if not os.path.lexists(place / ".gitignore"):
        (place / ".gitignore").write_text("*\n", encoding="utf-8")
    return place


class Refused(ValueError):
    """An agent may not do this here."""


class Impossible(ValueError):
    """It is allowed, but it can't be done.  The text says why, for the agent that asked."""


class Workspace:
    """One folder, and the patterns of the files in it that the agent's model may see, if not all.

    Files that decide over the agent or tell what it did, but have a name of their own, are given as `rules`.
    """

    def __init__(self, folder: Path, paths: Sequence[str] | None = None, rules: Iterable[Path] = ()) -> None:
        self.folder = folder.resolve()
        self._seen = [] if paths is None else [paths]  # a file must fit a pattern of each list
        self._changed: list[Sequence[str]] = []
        self._linked = tuple(self._targets(rules))

    def only(self, paths: Sequence[str] | None = None, change: Sequence[str] | None = None) -> "Workspace":
        """The same folder for an agent that sees less of it, and changes less of what it sees."""
        less = Workspace(self.folder)
        less._linked = self._linked
        less._seen = [*self._seen, *([] if paths is None else [paths])]
        less._changed = [*self._changed, *(one for one in (paths, change) if one is not None)]
        return less

    def shown(self) -> list[list[str]]:
        """The lists of patterns that say what the agent may see, always written the same way.  None of them is all."""
        return [list(one) for one in sorted({tuple(sorted(set(one))) for one in self._seen})]

    def sees_all(self) -> bool:
        """Whether the agent may see each file that no rule closes to all agents."""
        return not self._seen

    def place(self, path: str, change: bool = False) -> tuple[Path, str]:
        """Where a path leads, and its name in the folder.  Its links are followed."""
        if not path or len(path) > LONGEST or any(sign in path for sign in "\0\n\r") or not encodes(path):
            raise Impossible("the path is empty, too long, or holds a sign that no path has")
        given = self._given(path)
        if any(len(part) > NAME for part in given.parts):
            raise Impossible("a name in the path is too long")
        if self._depth(given.parent) > DEEPEST:
            raise Impossible(f"the path has more than {DEEPEST} folders")
        inside = given.relative_to(self.folder).as_posix() if given.is_relative_to(self.folder) else given.name
        if why := self._kept(inside):
            raise Refused(f"{path} {why}")
        place = self._end(given)
        if not place or place == self.folder:
            raise Refused(f"{path} is not a file inside the project's folder")
        name = place.relative_to(self.folder).as_posix()
        if why := self._hidden(name) or (self.fixed(name) if change else ""):
            raise Refused(why)
        return place, name

    def fixed(self, name: str) -> str:
        """Why an agent may not change a file, even through a command, or nothing."""
        why = self._kept(name)
        if why == RULES:
            return f"{name} {RULES}"
        if why or not _fits(name, self._changed):
            seen = not why and _fits(name, self._seen)
            return f"{name if seen else 'a file that it is not shown'} may not be changed by this agent"
        return ""

    def decides(self, name: str) -> bool:
        """Whether a file belongs to what decides over the agent or tells what it did."""
        return self._kept(name) == RULES

    def read(self, path: str, first: int = 1) -> str:
        """The lines of a file from the first one on, as many as can be shown at once."""
        text = self._text(path).replace("\r\n", "\n")
        lines = text.split("\n")
        if not 1 <= first <= len(lines):
            raise Impossible(f"{path} has only the lines 1 to {len(lines)}")
        rest = "\n".join(lines[first - 1 :])
        if first == 1 and len(rest) <= SHOWN:
            return rest
        shown = rest[:SHOWN]
        if len(rest) > SHOWN and "\n" in shown:
            shown = shown[: shown.rindex("\n")]
        last = first + shown.count("\n")
        cut = ", and the last one is cut" if len(rest) > len(shown) and rest[len(shown)] != "\n" else ""
        return f"(lines {first} to {last} of {len(lines)}{cut})\n{shown}"

    def names(self, pattern: str = "**") -> list[str]:
        """The files that a pattern names, without those that an agent may not see.

        A folder that can't be opened is among them, with a slash at its end.
        """
        return sorted(name for name in self._all(pattern) if encodes(name))

    def search(self, text: str, pattern: str = "**") -> tuple[list[str], int, list[str]]:
        """The first lines that hold a text, each with its file and number.  Then how many there are, and which files
        could not be searched."""
        if not text or "\n" in text:
            raise Impossible("the text to look for must be a part of one line")
        found, count, unread = [], 0, []
        for name in sorted(self._all(pattern)):
            try:
                lines = self._text(name).replace("\r\n", "\n").split("\n")  # counted as in read
            except (Refused, Impossible, OSError):  # it is too large, holds no text or is closed to this account
                unread.append(shown(name))
                continue
            for number, line in enumerate(lines, 1):
                if text in line:
                    count += 1
                    if count <= FOUND:
                        found.append(f"{name}:{number}: {_around(text, line)}")
        return found, count, unread

    def write(self, path: str, text: str) -> str:
        """Write a whole file, new or not, and say which of the two it was."""
        place, name = self.place(path)
        old = self._bytes(place, name) if place.exists() else None
        if old and b"\r\n" in old and old.count(b"\n") == old.count(b"\r\n"):
            text = text.replace("\r\n", "\n").replace("\n", "\r\n")
        self.put(path, _encoded(text))
        return f"{name} is {'new' if old is None else 'replaced'}"

    def replace(self, path: str, old: str, new: str) -> str:
        """Replace a text that stands in a file exactly once, and nothing else in it."""
        place, name = self.place(path, change=True)
        text = self._text(path)
        lines = "\r?\n".join(map(re.escape, old.replace("\r\n", "\n").split("\n")))  # an agent is shown plain line ends
        found = list(re.finditer(f"(?!(?<=\r)\n)(?=({lines}))", text)) if old else []  # also those that overlap
        if len(found) > 1:
            raise Impossible(f"the old text is in {name} {len(found)} times, so take more of the lines around it")
        if not found:
            raise Impossible(f"the old text is not in {name}, so read the file and copy the lines as they are")
        start, end = found[0].span(1)
        near = re.compile("\r?\n").search(text, start) or re.search("\r?\n", text)
        new = new.replace("\r\n", "\n").replace("\n", near[0] if near else "\n")
        _put(place, _encoded(text[:start] + new + text[end:]), _encoded(text))
        return f"{name} is changed"

    def put(self, path: str, held: bytes) -> None:
        """Write a whole file as it is."""
        place, _ = self.place(path, change=True)
        old = place.read_bytes() if place.is_file() else None
        place.parent.mkdir(parents=True, exist_ok=True)
        _put(place, held, old)

    def delete(self, path: str) -> str:
        place, name = self.place(path, change=True)
        if is_link(self._given(path)):
            raise Impossible(f"{path} is a link to {name}, and a link can't be deleted")
        _there(place, name)
        place.unlink()
        return f"{name} is deleted"

    def _given(self, path: str) -> Path:
        """A path before its links are followed.  Here 'a/..' is the folder that holds a, whatever a is."""
        return Path(os.path.normpath(self.folder / path))

    def _depth(self, folder: Path) -> int:
        return len(folder.parts) - len(self.folder.parts)

    def _end(self, place: Path) -> Path | None:
        """Where the links of a path lead in the end, or None if that is outside of the folder."""
        if not place.is_relative_to(self.folder):
            return None
        here, rest, links = self.folder, [*reversed(place.relative_to(self.folder).parts)], 0
        while rest:
            part = rest.pop()
            here = here.parent if part == ".." else here / part
            if part == ".." or not is_link(here):
                continue
            links += 1
            if links > LINKS:
                raise Impossible(f"the links of {place.name} go round in a circle")
            goal = _goal(here)
            if goal.drive[2:] and goal.drive.lower() != self.folder.drive.lower():  # another machine, on Windows
                return None
            here = here.parent / goal.anchor
            rest += reversed(goal.parts[1:] if goal.anchor else goal.parts)
        end = here.resolve()  # on Windows, with the letters as the disk has them
        for one in (end, *end.parents):  # the folder can have a second name, through a link above it
            with contextlib.suppress(OSError):
                if one == self.folder or os.path.samefile(one, self.folder):
                    return self.folder / end.relative_to(one)
        return None

    def _hidden(self, name: str) -> str:
        """Why an agent may not see a file, or nothing."""
        if why := self._kept(name):
            return f"{name} {why}"
        if not _fits(name, self._seen):
            return f"{name} may not be shown to this agent"
        return ""

    def _kept(self, name: str) -> str:
        """Why no agent may see a file, or nothing."""
        plain = _plain(name)
        whys = {_reserved(name), *(why for place, why in self._linked if plain[: len(place)] == place)}
        return RULES if RULES in whys else max(whys)

    def _targets(self, rules: Iterable[Path]) -> Iterator[tuple[tuple[str, ...], str]]:
        """Where the rules, and the secrets at the top of the project, really are, because each can be a link."""
        given = ((rule.resolve(), RULES) for rule in rules)  # by a person, so it may lead anywhere
        top = self.folder.iterdir() if self.folder.is_dir() else ()
        for one, why in [*given, *((one, _reserved(one.name)) for one in top)]:
            if why:
                with contextlib.suppress(OSError, Impossible):  # it leads to itself
                    if (place := self._end(one)) and place != self.folder:
                        yield _plain(place.relative_to(self.folder).as_posix()), why

    def _all(self, pattern: str) -> Iterator[str]:
        """What a pattern names, and the closed folders that it leads into, with a slash at their end."""
        closed: list[OSError] = []
        for folder, folders, files in walk(self.folder, closed.append):
            folders[:] = sorted(one for one in folders if not left_out(one)) if self._depth(folder) < DEEPEST else ()
            for file in files:
                name = (folder / file).relative_to(self.folder).as_posix()
                if policy.covers(pattern, name) and not self._hidden(name) and self._leads_to_file(folder / file, name):
                    yield name
        for error in closed:
            if Path(error.filename) == self.folder:
                raise error
            name = Path(error.filename).relative_to(self.folder).as_posix()
            seen = all(any(policy.enters(one, name) for one in paths) for paths in self._seen)
            if seen and policy.enters(pattern, name) and not self._kept(name):
                yield f"{name}/"

    def _leads_to_file(self, place: Path, name: str) -> bool:
        """Whether it is no link to a folder.  Where nobody may look, only its own name can tell."""
        try:
            return not is_link(place) or not self.place(name)[0].is_dir()
        except (Refused, Impossible, OSError):  # such as a folder that is closed to this account
            return not left_out(place.name)

    def _bytes(self, place: Path, name: str) -> bytes:
        _there(place, name)
        if place.stat().st_size > LARGEST:
            raise Impossible(f"{name} is larger than {LARGEST} bytes")
        return place.read_bytes()

    def _text(self, path: str) -> str:
        place, name = self.place(path)
        try:
            text = self._bytes(place, name).decode("utf-8")
        except UnicodeDecodeError:
            raise Impossible(f"{name} holds no text in UTF-8") from None
        if "\0" in text:
            raise Impossible(f"{name} holds no text")
        return text


def walk(top: Path, closed: Callable[[OSError], object]) -> Iterator[tuple[Path, list[str], list[str]]]:
    """Each folder, with the folders in it, and all else that it holds.  A link counts as a file.

    Unlike os.walk, this does not look where a link leads, because on Windows that can call another machine.  Nor does
    it call itself, as that does in Python 3.11, where a thousand folders in each other would be too many.
    """
    rest = [top]
    while rest:
        folder = rest.pop()
        try:
            with os.scandir(folder) as found:
                held = {one.name: is_folder(one) for one in found}
        except OSError as error:
            closed(error)
            continue
        folders = [name for name, inside in held.items() if inside]
        yield folder, folders, [name for name, inside in held.items() if not inside]
        rest += [folder / name for name in reversed(folders)]


def is_folder(one: os.DirEntry[str]) -> bool:
    """Whether it is a folder itself, and no link to one."""
    with contextlib.suppress(OSError):
        return one.is_dir(follow_symlinks=False) and not is_link(Path(one))
    return False


def left_out(folder: str) -> bool:
    """Whether an agent is not shown a folder, because others fill it."""
    return folder in SKIPPED or (folder[0] == "." and folder != ".github")


def _there(place: Path, name: str) -> None:
    if place.is_dir():
        raise Impossible(f"{name} is a folder")
    if not place.is_file():
        raise Impossible(f"there is no file {name}")


def is_link(place: Path) -> bool:
    """Whether it leads elsewhere.  On Windows a junction does too, which Python 3.11 takes for a plain folder."""
    try:
        found = os.lstat(place)
    except OSError:
        return False
    return stat.S_ISLNK(found.st_mode) or getattr(found, "st_reparse_tag", 0) == JUNCTION


def _goal(link: Path) -> Path:
    goal = os.readlink(link)
    if sys.platform == "win32":  # it tells the long form, such as \\?\C:\... and \\?\UNC\machine\...
        goal = re.sub(r"^\\\\\?\\(?:(?=\w:)|(UNC\\))", lambda long: r"\\" if long[1] else "", goal)
    return Path(goal)


def _put(place: Path, new: bytes, old: bytes | None) -> None:
    """Write a file in its place, so that its owner and rights stay.  If the disk is full, the old text comes back."""
    try:
        place.write_bytes(new)
    except OSError:
        with contextlib.suppress(OSError):
            place.unlink() if old is None else place.write_bytes(old)
        raise


def _around(text: str, line: str) -> str:
    """The part of a line around a text."""
    line = line.strip()
    if len(line) <= WIDEST:
        return line
    start = max(0, min(line.find(text) - WIDEST // 3, len(line) - WIDEST))
    end = start + WIDEST
    return f"{'...' if start else ''}{line[start:end]}{'...' if end < len(line) else ''}"


def _plain(name: str) -> tuple[str, ...]:
    """The parts of a name as Windows understands them, for which a colon ends the name of a file."""
    return tuple(part.casefold().split(":")[0].rstrip(". ") for part in PurePosixPath(name).parts)


def _reserved(name: str) -> str:
    whole = {part.casefold().rstrip(". ") for part in PurePosixPath(name).parts}  # elsewhere it is a sign like others
    parts = {*whole, *_plain(name)}
    if not OWN.isdisjoint(parts):
        return RULES
    return "may hold a secret" if any(map(_secret, parts)) else ""


def _secret(part: str) -> bool:
    while not SECRET.fullmatch(part):
        part, before = COPY.sub("", part), part
        if part == before:
            return False
    return True


def encodes(text: str) -> bool:
    """Whether a text has only signs that a file or a command can take, and not a half of one."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def shown(name: str) -> str:
    """A name as it can be printed or sent, also if it holds a half sign, as Linux allows."""
    return name.encode("utf-8", "replace").decode()


def _fits(name: str, lists: Iterable[Sequence[str]]) -> bool:
    return all(any(policy.covers(pattern, name) for pattern in patterns) for patterns in lists)


def _encoded(text: str) -> bytes:
    try:
        return text.encode("utf-8")
    except UnicodeEncodeError:
        raise Impossible("the text holds a sign that no file can hold") from None
