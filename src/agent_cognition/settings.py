"""Reads cognition.toml, in which a project names the parts that it uses, and how."""

import tomllib
from pathlib import Path
from typing import Any

FILE = "cognition.toml"
PARTS = ("checks", "models", "scripts", "tools")


class SettingsError(ValueError):
    """The settings can't be used, so nothing was done with them."""


def read(path: Path) -> dict[str, Any]:
    """What a TOML file holds."""
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SettingsError(f"there is no {path}") from None
    except (OSError, ValueError, RecursionError) as error:
        raise SettingsError(f"{path} can't be read: {error}") from None


def tables(path: Path, part: str) -> dict[str, dict[str, Any]]:
    """The tables of one part, by name, such as those under "checks"."""
    found = read(path)
    for key in sorted(found.keys() - set(PARTS)):
        raise SettingsError(f"{path} has {key!r}, which is not known")
    named = found.get(part, {})
    if not isinstance(named, dict) or not all(isinstance(table, dict) for table in named.values()):
        raise SettingsError(f"{path}: {part!r} must hold a table for each name")
    return named
