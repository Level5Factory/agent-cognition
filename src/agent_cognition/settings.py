"""Reads cognition.toml, in which a project names the parts that it uses, and how."""

import tomllib
from pathlib import Path
from typing import Any

FILE = "cognition.toml"
PARTS = ("attempts", "checks", "limits", "models", "roles", "scripts", "tools")


class SettingsError(ValueError):
    """The settings can't be used, so nothing was done with them."""


def read(path: Path, held: bytes | None = None) -> dict[str, Any]:
    """What a TOML file holds, or held when it was read before."""
    try:
        return tomllib.loads((path.read_bytes() if held is None else held).decode("utf-8"))
    except FileNotFoundError:
        raise SettingsError(f"there is no {path}") from None
    except (OSError, ValueError, RecursionError) as error:
        raise SettingsError(f"{path} can't be read: {error}") from None


def table(path: Path, part: str, held: bytes | None = None) -> dict[str, Any]:
    """The table of one part, such as "limits".  It is empty if the project says nothing about it."""
    found = read(path, held)
    for key in sorted(found.keys() - set(PARTS)):
        raise SettingsError(f"{path} has {key!r}, which is not known")
    one = found.get(part, {})
    if not isinstance(one, dict):
        raise SettingsError(f"{path}: {part!r} must be a table")
    return one


def tables(path: Path, part: str, held: bytes | None = None) -> dict[str, dict[str, Any]]:
    """The tables of one part, by name, such as those under "checks"."""
    named = table(path, part, held)
    if not all(isinstance(one, dict) for one in named.values()):
        raise SettingsError(f"{path}: {part!r} must hold a table for each name")
    return named
