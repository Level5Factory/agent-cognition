"""Finds the programs of the system that the engine itself starts."""

import os
import sys


def find(name: str) -> str | None:
    """The whole path of a program in one of the folders that PATH names.

    A bare name is not enough: Windows would first look in the current folder, which is the project that is being looked
    at, and so run whatever has this name there.  For the same reason, a folder in PATH counts only with its whole path.
    """
    ending = ".exe" if sys.platform == "win32" else ""
    for folder in os.get_exec_path():
        place = os.path.join(folder.strip('"'), name + ending)
        if os.path.isabs(place) and os.path.isfile(place) and os.access(place, os.X_OK):
            return place
    return None
