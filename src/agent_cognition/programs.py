"""Finds the programs of the system that the engine itself starts."""

import os
import sys
from collections.abc import Sequence


def find(name: str, endings: Sequence[str] = (".exe",), folders: Sequence[str] | None = None) -> str | None:
    """The whole path of a program in one of these folders, or of those that PATH names.

    A bare name is not enough: Windows would first look in the current folder, which is the project that is being looked
    at, and so run whatever has this name there.  For the same reason, a folder in PATH counts only with its whole path.
    """
    names = [name + ending for ending in endings] if sys.platform == "win32" else [name]
    for folder in [one.strip('"') for one in os.get_exec_path()] if folders is None else folders:
        for one in names:
            place = os.path.join(folder, one)
            if os.path.isabs(place) and os.path.isfile(place) and os.access(place, os.X_OK):
                return place
    return None
