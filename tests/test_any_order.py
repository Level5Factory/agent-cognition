"""An undo after changes in any order, chosen by chance.  Each number always gives the same order, so a failure can be
looked at again.  To try more of them: ORDERS=500 python -m pytest tests/test_any_order.py"""

import os
import random
import shutil
import stat
import sys
from pathlib import Path

import pytest

from agent_cognition.snapshots import SnapshotError, Snapshots

ORDERS = range(int(os.environ.get("ORDERS", "8")))
NAMES = ["a", "b", "d", "d/a", "d/b", "d/e/a", "out", "out/a", "out/d", "out/d/a", "x.log", "d/x.log"]
IGNORED = ["", "out/\n", "*.log\n", "out/\n*.log\n", "d/\n", "a\n", "d/e\nb\n", "*\n"]
FOLDERS = ["d", "d/e", "f"]


def files(folder: Path) -> dict[str, bytes]:
    found = (path for path in folder.rglob("*") if path.is_file() and ".agent-cognition" not in path.parts)
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in found}


def put(folder: Path, name: str, text: str) -> None:
    """Write a file, unless a folder has its name, or a file that of its folder."""
    path = folder / name
    if not path.is_dir() and not any((folder / up).is_file() for up in Path(name).parents):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


@pytest.mark.parametrize("others", [False, True], ids=["alone", "with others"])
@pytest.mark.parametrize("number", ORDERS)
def test_files_go_back(tmp_path: Path, number: int, others: bool) -> None:
    """If only the agent changes files, all is as it was.  If others do too, an undo can still be undone."""
    chance = random.Random(number)
    copies = Snapshots(tmp_path)
    known: list[tuple[str, dict[str, bytes]]] = []  # copies, and what was in the files then
    for name in chance.sample(NAMES, 6):
        put(tmp_path, name, f"first {name}")
    put(tmp_path, ".gitignore", chance.choice(IGNORED))
    for step in range(10):
        what = chance.random()
        name = chance.choice([*NAMES, ".gitignore", ".gitignore"])
        if what < 0.65 or not known:  # a tool says which file it changes, and there is a copy before that and after it
            known.append((copies.take([name]), files(tmp_path)))
            if name == ".gitignore":
                put(tmp_path, name, chance.choice(IGNORED))
            elif chance.random() > 0.35:
                put(tmp_path, name, f"step {step}")
            elif (tmp_path / name).is_file():  # no tool removes a whole folder
                (tmp_path / name).unlink()
            if chance.random() < 0.8:  # else the run was cut off right after the change
                copies.take([name])
        elif what < 0.8 and others:
            if chance.random() < 0.6:
                put(tmp_path, name, f"another one, step {step}")
            elif (tmp_path / name).is_file():
                (tmp_path / name).unlink()
        else:
            copy, then = chance.choice(known)
            now = files(tmp_path)
            try:
                back, _ = copies.restore(copy)
            except SnapshotError:  # a file would be lost that is in no copy
                assert others and files(tmp_path) == now
                return
            assert others or files(tmp_path) == then
            if chance.random() < 0.5:
                copies.restore(back)
                assert files(tmp_path) == now


def readers(folder: Path) -> dict[str, tuple[bytes, set[str]]]:
    """What is in each file, and who else than its owner can read it: its group, all others, or both."""
    found = {}
    for name, text in files(folder).items():
        ways = [(folder / up).stat().st_mode for up in list(Path(name).parents)[:-1]]
        mode = (folder / name).stat().st_mode
        bits = {"group": (stat.S_IRGRP, stat.S_IXGRP), "all others": (stat.S_IROTH, stat.S_IXOTH)}
        found[name] = text, {who for who, (read, enter) in bits.items() if mode & read and all(w & enter for w in ways)}
    return found


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such rights")
@pytest.mark.parametrize("number", ORDERS)
def test_no_undo_opens_a_file(tmp_path: Path, number: int) -> None:
    """Nobody can read a text who could not read it in the copy, nor one who can't read the file that it replaces."""
    chance, names = random.Random(number), ["a", "d/a", "d/b", "d/e/a", "f/a"]
    known: list[tuple[str, dict[str, tuple[bytes, set[str]]]]] = []
    usual = os.umask(0o022)
    try:
        for step in range(30):
            os.umask(chance.choice([0o022, 0o022, 0o077, 0o027, 0o002]))
            for _ in range(chance.randint(1, 3)):
                path, what = tmp_path / chance.choice(names), chance.random()
                if what < 0.2 and path.is_file():
                    path.unlink()
                elif what < 0.4 and path.is_file():
                    path.chmod(chance.choice([0o600, 0o644, 0o640, 0o700, 0o755]))
                elif what < 0.6 and (folder := tmp_path / chance.choice(FOLDERS)).is_dir():
                    folder.chmod(chance.choice([0o700, 0o755, 0o711, 0o750]))
                elif what < 0.65:
                    shutil.rmtree(tmp_path / "d", ignore_errors=True)
                else:
                    put(tmp_path, path.relative_to(tmp_path).as_posix(), f"step {step}")
            now = readers(tmp_path)
            if chance.random() < 0.6 or not known:
                known.append((Snapshots(tmp_path).take(chance.sample(names, chance.randint(0, 2))), now))
                continue
            copy, then = chance.choice(known)
            back, changed = Snapshots(tmp_path).restore(copy)
            known.append((back, now))
            for name, (text, who) in readers(tmp_path).items():
                if name in now:
                    assert who <= now[name][1], name
                if name in changed and name in then and then[name][0] == text:
                    assert who <= then[name][1], name
    finally:
        os.umask(usual)
