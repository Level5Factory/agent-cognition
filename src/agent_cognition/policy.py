"""Reads agent-policy.toml, in which a project lists the vendors that may receive its data.

agent-memory reads the same file.  A vendor that is not in it gets nothing.  A mistake in it stops every hosted model.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from fnmatch import fnmatchcase
from pathlib import Path

from agent_cognition.settings import SettingsError, read

FILE = "agent-policy.toml"
NAME = re.compile(r"[a-z0-9][a-z0-9._-]*")


@dataclass(frozen=True)
class Vendor:
    checked: date  # the day on which a person checked the terms of the account
    paths: tuple[str, ...] | None = None  # patterns for the files that its models may read; without them, any file


Vendors = Mapping[str, Vendor]


def load(path: Path) -> Vendors:
    """The vendors that a project allows.  Without the file, or without a day on which it was checked, none is."""
    if not path.exists():
        return {}
    found = read(path)
    tables = found.get("vendors", {})
    if found.keys() - {"vendors"} or not isinstance(tables, dict):
        raise SettingsError(f"{path} must hold nothing but a table for each vendor, such as [vendors.some-name]")
    allowed = {}
    for name, table in tables.items():
        where = f"{path}: the vendor {name!r}"
        if not NAME.fullmatch(name):
            raise SettingsError(f"{where} must be written in small letters")
        if not isinstance(table, dict) or table.keys() - {"checked", "paths"}:
            raise SettingsError(f"{where} must be a table that holds 'checked' and, if need be, 'paths'")
        checked, paths = table.get("checked"), table.get("paths")
        if paths is not None and not (isinstance(paths, list) and all(isinstance(one, str) and one for one in paths)):
            raise SettingsError(f"{where}: 'paths' must be a list of texts")
        if checked is None:
            continue
        if type(checked) is not date:  # a time is a date too
            raise SettingsError(f"{where}: 'checked' must be a day without quotes, such as 2026-12-22")
        if checked > date.today() + timedelta(days=1):  # it is tomorrow already in other places
            raise SettingsError(f"{where}: 'checked' is a day that is still to come")
        allowed[name] = Vendor(checked, None if paths is None else tuple(paths))
    return allowed


def covers(pattern: str, name: str) -> bool:
    """Whether a pattern names a file: * is any part of one name, ? one sign of it, and ** any number of folders."""
    return _whole(pattern, name)[-1]


def enters(pattern: str, folder: str) -> bool:
    """Whether a pattern can name a file somewhere in a folder."""
    whole = _whole(pattern, folder)
    return any(whole if pattern.split("/")[-1] == "**" else whole[:-1])


def _whole(pattern: str, name: str) -> list[bool]:
    """After each part of a pattern, whether it can have used up the whole name by then."""
    parts, found = name.split("/"), []
    reached = {0}  # how many parts of the name the pattern can have used up so far
    for wanted in pattern.split("/"):
        if wanted == "**":
            reached = set(range(min(reached), len(parts) + 1))
        else:
            plain = wanted.replace("[", "[[]")  # some projects have it in the names of files
            reached = {at + 1 for at in reached if at < len(parts) and fnmatchcase(parts[at], plain)}
        found.append(len(parts) in reached)
        if not reached:
            return [*found, False]  # and so are all that follow
    return found
