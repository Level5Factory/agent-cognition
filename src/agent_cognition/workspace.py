"""The files of a project, as far as an agent may see and change them.

Every path is looked at after its links are followed, so that none leads out of the folder.  What decides over the agent
itself, and what may hold a secret, is out of its reach.
"""

import os
import re
from collections.abc import Iterator, Sequence
from pathlib import Path, PurePosixPath

from agent_cognition import policy, settings

LARGEST = 1_000_000  # bytes of a file that an agent can read or search
SHOWN = 20_000  # characters of a file that are shown at once
FOUND = 100  # lines that a search shows
WIDEST = 300  # characters of each of them
OWN = {".git", ".agent-cognition", settings.FILE, policy.FILE}  # say what an agent may do, or what it did
SECRET = re.compile(
    r"\.env(\.(?!example$|sample$|template$).*)?|.*\.(pem|key|p12|pfx|keystore)|id_(rsa|dsa|ecdsa|ed25519)"
    r"|\.netrc|\.npmrc|\.pypirc|\.htpasswd|\.git-credentials|credentials(\.json)?",
    re.IGNORECASE,
)
SKIPPED = {"node_modules", "__pycache__", "venv"}  # folders that hold what others wrote


class Refused(ValueError):
    """An agent may not do this here."""


class Impossible(ValueError):
    """It is allowed, but it can't be done.  The text says why, for the agent that asked."""


class Workspace:
    """One folder, and the patterns of the files in it that the agent's model may see, if not all."""

    def __init__(self, folder: Path, paths: Sequence[str] | None = None) -> None:
        self.folder = folder.resolve()
        self.paths = paths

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
        """The files that a pattern names, without those that an agent may not see."""
        return sorted(name for name in self._all() if policy.covers(pattern, name))

    def search(self, text: str, pattern: str = "**") -> tuple[list[str], int]:
        """The first lines that hold a text, each with its file and number, and how many there are."""
        if not text or "\n" in text:
            raise Impossible("the text to look for must be a part of one line")
        found, count = [], 0
        for name in self.names(pattern):
            try:
                lines = self._text(name).splitlines()
            except (Refused, Impossible):  # it holds no text, for example
                continue
            for number, line in enumerate(lines, 1):
                if text in line:
                    count += 1
                    if count <= FOUND:
                        found.append(f"{name}:{number}: {line.strip()[:WIDEST]}")
        return found, count

    def write(self, path: str, text: str) -> str:
        """Write a whole file, new or not, and say which of the two it was."""
        place, name = self._place(path)
        old = self._bytes(place, name) if place.exists() else None
        if old and b"\r\n" in old and old.count(b"\n") == old.count(b"\r\n"):
            text = text.replace("\r\n", "\n").replace("\n", "\r\n")
        new = _encoded(text)
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_bytes(new)
        return f"{name} is {'new' if old is None else 'replaced'}"

    def replace(self, path: str, old: str, new: str) -> str:
        """Replace a text that stands in a file exactly once, and nothing else in it."""
        place, name = self._place(path)
        text = self._text(path)
        if old not in text:  # an agent is shown plain line ends
            old, new = (one.replace("\r\n", "\n").replace("\n", "\r\n") for one in (old, new))
        count = text.count(old) if old else 0
        if count != 1:
            if count:
                raise Impossible(f"the old text is in {name} {count} times, so take more of the lines around it")
            raise Impossible(f"the old text is not in {name}, so read the file and copy the lines as they are")
        place.write_bytes(_encoded(text.replace(old, new)))
        return f"{name} is changed"

    def delete(self, path: str) -> str:
        place, name = self._place(path)
        self._bytes(place, name)
        place.unlink()
        return f"{name} is deleted"

    def _place(self, path: str) -> tuple[Path, str]:
        """Where a path leads, and its name in the folder.  Links are followed first."""
        if not path or any(sign in path for sign in "\0\n\r"):
            raise Impossible("the path is empty, or holds a sign that no path has")
        try:
            place = (self.folder / path).resolve()
        except (OSError, RuntimeError) as error:  # a link that leads to itself
            raise Impossible(f"{path} can't be followed: {error}") from None
        if place == self.folder or not place.is_relative_to(self.folder):
            raise Refused(f"{path} is not a file inside the project's folder")
        name = place.relative_to(self.folder).as_posix()
        if why := self._hidden(name):
            raise Refused(why)
        return place, name

    def _hidden(self, name: str) -> str:
        """Why an agent may not see a file, or nothing."""
        parts = PurePosixPath(name).parts
        plain = [part.casefold().split(":")[0].rstrip(". ") for part in parts]  # as Windows understands them
        if not OWN.isdisjoint(plain):
            return f"{name} belongs to the rules or the history of this project, which an agent can't touch"
        if any(SECRET.fullmatch(part) for part in plain):
            return f"{name} may hold a secret"
        if self.paths is not None and not any(policy.covers(pattern, name) for pattern in self.paths):
            return f"{name} may not be shown to this model"
        return ""

    def _all(self) -> Iterator[str]:
        for folder, folders, files in os.walk(self.folder):
            folders[:] = sorted(one for one in folders if one not in SKIPPED and (one[0] != "." or one == ".github"))
            for file in files:
                name = Path(folder, file).relative_to(self.folder).as_posix()
                if not self._hidden(name):
                    yield name

    def _bytes(self, place: Path, name: str) -> bytes:
        if place.is_dir():
            raise Impossible(f"{name} is a folder")
        if not place.is_file():
            raise Impossible(f"there is no file {name}")
        if place.stat().st_size > LARGEST:
            raise Impossible(f"{name} is larger than {LARGEST} bytes")
        return place.read_bytes()

    def _text(self, path: str) -> str:
        place, name = self._place(path)
        try:
            text = self._bytes(place, name).decode("utf-8")
        except UnicodeDecodeError:
            raise Impossible(f"{name} holds no text in UTF-8") from None
        if "\0" in text:
            raise Impossible(f"{name} holds no text")
        return text


def _encoded(text: str) -> bytes:
    try:
        return text.encode("utf-8")
    except UnicodeEncodeError:
        raise Impossible("the text holds a sign that no file can hold") from None
