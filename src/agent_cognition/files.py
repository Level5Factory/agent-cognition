"""Compares JSON files with the schema that they must match.  `checks` runs this in a process of its own."""

import json
import stat
from collections.abc import Iterator, Sequence
from fnmatch import fnmatch
from pathlib import Path, PurePath

from agent_cognition import schema


def main(arguments: Sequence[str]) -> None:
    """Print the answer, the reason and the details, as a JSON list."""
    print(json.dumps(compare(arguments[0], arguments[1:])))


def compare(rules_path: str, patterns: Sequence[str]) -> tuple[str, str, str]:
    """Look in the current folder, and answer pass, fail or not checked, with the reason and the details."""
    try:
        rules = schema.parse(Path(rules_path).read_bytes())
        schema.problems(None, rules)
    except (OSError, ValueError) as error:
        return "not checked", f"the schema {rules_path} can't be used: {error}", ""
    paths: set[Path] = set()
    unread: list[str] = []
    wrong: list[str] = []
    for pattern in patterns:
        found = set(_matching(Path(), PurePath(pattern).parts, unread))
        if not found:
            unread.append(f"no file matches {pattern!r}")
        paths |= found
    for path in sorted(paths):
        name = path.as_posix()
        try:
            wrong += [f"{name}: {problem}" for problem in schema.problems(schema.parse(path.read_bytes()), rules)]
        except (OSError, schema.SchemaError, schema.LimitError) as error:
            unread.append(f"{name} can't be compared: {error}")
        except ValueError as error:
            wrong.append(f"{name}: it is not JSON: {error}")
    if wrong:
        return "fail", f"{len(wrong)} problem(s) in {len(paths)} file(s)", "\n".join(wrong + unread)
    if unread:
        return "not checked", unread[0], "\n".join(unread[1:])
    return "pass", f"{len(paths)} file(s) match {rules_path}", ""


def _matching(folder: Path, parts: Sequence[str], unread: list[str], seen: set[Path] | None = None) -> Iterator[Path]:
    """The files that a pattern names.  Path.glob would say nothing of what it can't open, and skip linked folders."""
    if not parts:
        return
    first, rest = parts[0], parts[1:]
    if first == "**":
        seen = set() if seen is None else seen
        if (real := folder.resolve()) in seen:  # a link leads to a folder that was already looked into
            return
        seen.add(real)
        yield from _matching(folder, rest or ["*"], unread)
        for path in _listed(folder, unread):
            if _is_folder(path, unread):
                yield from _matching(path, parts, unread, seen)
        return
    if any(sign in first for sign in "*?["):
        found = [path for path in _listed(folder, unread) if fnmatch(path.name, first)]
    else:
        found = [folder / first]
    for path in found:
        is_folder = _is_folder(path, unread)
        if is_folder and rest:
            yield from _matching(path, rest, unread)
        elif is_folder is False and not rest:
            yield path


def _listed(folder: Path, unread: list[str]) -> list[Path]:
    try:
        return sorted(folder.iterdir())
    except OSError as error:
        unread.append(f"a folder can't be opened: {error}")
        return []


def _is_folder(path: Path, unread: list[str]) -> bool | None:
    """None if there is nothing, or nothing that this program may see."""
    try:
        mode = path.lstat().st_mode
        return stat.S_ISDIR(path.stat().st_mode) if stat.S_ISLNK(mode) else stat.S_ISDIR(mode)
    except (FileNotFoundError, NotADirectoryError):
        return False if path.is_symlink() else None  # a link that leads nowhere is a file that can't be read
    except OSError as error:
        unread.append(f"a file can't be seen: {error}")
        return None
