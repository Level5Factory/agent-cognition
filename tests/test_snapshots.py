import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from agent_cognition.snapshots import SnapshotError, Snapshots


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    for name, held in {
        "a.txt": b"one\r\ntwo\n",
        "src/b.bin": b"\0\xff\r\n",
        "src/large.big": b"large",
        ".gitattributes": b"* text=auto eol=lf\n*.big filter=lfs\n",
        ".gitignore": b"out/\n",
        "out/log": b"1",
    }.items():
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_bytes(held)
    return tmp_path


def all_of(folder: Path) -> dict[str, bytes]:
    files = (path for path in folder.rglob("*") if path.is_file() and ".agent-cognition" not in path.parts)
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in files}


def test_every_change_is_taken_back(folder: Path) -> None:
    copies, first = Snapshots(folder), all_of(folder)
    before = copies.take()
    (folder / "a.txt").write_bytes(b"three")
    (folder / "src/b.bin").unlink()
    (folder / "src/large.big").write_bytes(b"larger")
    (folder / "new").mkdir()
    (folder / "new/ä b.txt").write_bytes(b"new")
    second = all_of(folder)
    names = ["a.txt", "new/ä b.txt", "src/b.bin", "src/large.big"]
    assert sorted(copies.changed(before, copies.take())) == names
    now, files = copies.restore(before)
    assert (all_of(folder), sorted(files)) == (first, names)
    assert not (folder / "new").exists()
    Snapshots(folder).restore(now)
    assert all_of(folder) == second


def test_the_copies_stay_out_of_the_project_and_out_of_reach_of_others(folder: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=folder, check=True)
    (folder / ".env").write_text("a secret")
    Snapshots(folder).take()
    shown = subprocess.run(
        ["git", "status", "--short", "-uall"], cwd=folder, capture_output=True, text=True, check=True
    )
    assert ".env" in shown.stdout and ".agent-cognition" not in shown.stdout
    if sys.platform != "win32":
        assert (folder / ".agent-cognition/undo.git").stat().st_mode & 0o77 == 0


def test_what_git_ignores_is_kept_only_if_it_is_named(folder: Path) -> None:
    copies = Snapshots(folder)
    before = copies.take()
    (folder / "out/log").write_bytes(b"2")
    assert copies.take() == before
    before = copies.take(["out/log", "out/[l]og"])
    (folder / "out/log").write_bytes(b"3")
    copies.restore(before)
    assert (folder / "out/log").read_bytes() == b"2"


def test_a_file_that_git_ignores_comes_back_as_it_was_first_known(folder: Path) -> None:
    copies = Snapshots(folder)
    start = copies.take()
    first = copies.take(["out/log", "out/new"])
    (folder / "out/log").write_bytes(b"2")
    (folder / "out/new").write_bytes(b"new")
    second = copies.take(["out/log", "out/new"])
    (folder / "out/log").write_bytes(b"3")
    last = copies.take()
    assert copies.changed(start, last) == copies.changed(first, last) == ["out/log", "out/new"]
    assert copies.changed(second, last) == ["out/log"]
    now, files = copies.restore(start)
    assert (now, files, all_of(folder)["out/log"]) == (last, ["out/log", "out/new"], b"1")
    assert not (folder / "out/new").exists()
    assert copies.restore(second)[1] == ["out/log", "out/new"]
    assert ((folder / "out/log").read_bytes(), (folder / "out/new").read_bytes()) == (b"2", b"new")


def test_what_was_ignored_until_now_stays(folder: Path) -> None:
    for name in ("sub/.gitignore", "sub/own.txt"):
        (folder / name).parent.mkdir(exist_ok=True)
        (folder / name).write_text("own.*\n")
    copies = Snapshots(folder)
    before, first = copies.take(), all_of(folder)
    (folder / ".gitignore").unlink()
    (folder / "sub/.gitignore").write_text("")
    (folder / "sub/own.md").write_text("made later, which nobody can know")
    (folder / "sub/new.txt").write_text("new")
    assert sorted(copies.changed(before, copies.take())) == [".gitignore", "sub/.gitignore", "sub/new.txt"]
    copies.restore(before)
    assert all_of(folder) == {**first, "sub/own.md": b"made later, which nobody can know"}
    (folder / "out/log").write_bytes(b"2")  # it is among the copies from now on
    copies.restore(copies.take())
    assert (folder / "out/log").read_bytes() == b"2"


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such rights")
def test_a_private_file_stays_private(folder: Path) -> None:
    def rights() -> list[int]:
        return [(folder / name).stat().st_mode for name in names]

    names = ["a.txt", "out/log", "src/b.bin"]
    for name in names[:2]:
        (folder / name).chmod(0o600)
    copies, first = Snapshots(folder), rights()
    before = copies.take(["out/log"])
    for name in names:
        (folder / name).write_bytes(b"changed")
    copies.restore(before)
    assert (folder / "a.txt").read_bytes() == b"one\r\ntwo\n"
    assert rights() == first


def test_an_undo_that_fails_names_a_copy_of_what_was_there(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    copies = Snapshots(folder)
    before, git = copies.take(), copies._git
    (folder / "a.txt").write_bytes(b"x")

    def full(*arguments: str, **rest: Any) -> str:
        if arguments[0] == "read-tree":
            raise SnapshotError("the disk is full")
        return git(*arguments, **rest)

    monkeypatch.setattr(copies, "_git", full)
    with pytest.raises(SnapshotError, match="the disk is full") as failed:
        copies.restore(before)
    monkeypatch.undo()
    assert copies.take() in str(failed.value)


def test_a_name_is_no_pattern(folder: Path) -> None:
    (folder / "out/[a]").write_bytes(b"1")
    (folder / "out/a").write_bytes(b"1")
    copies = Snapshots(folder)

    def changed(name: str) -> list[str]:
        before = copies.take([name])
        for one in (name, "out/a"):
            (folder / one).write_bytes(b"2")
        return copies.changed(before, copies.take([name]))

    assert changed("out/[a]") == ["out/[a]"]
    if sys.platform != "win32":
        (folder / ".gitignore").write_text("out/\n:!b\n")
        (folder / ":!b").write_bytes(b"1")
        assert changed(":!b") == [":!b"]


def test_folders_that_others_fill_are_left_out(folder: Path) -> None:
    copies = Snapshots(folder)
    before = copies.take()
    for name in ("node_modules", ".venv", "src/__pycache__"):
        (folder / name).mkdir()
        (folder / name / "x").write_bytes(b"x")
    assert copies.take() == before


def test_the_history_of_the_project_is_not_touched(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def git(*arguments: str) -> str:
        who = ("-c", "user.name=a", "-c", "user.email=a@example.com", "-c", "commit.gpgsign=false")
        done = subprocess.run(["git", *who, *arguments], cwd=folder, capture_output=True, text=True, check=True)
        return done.stdout

    git("init", "-q")
    git("commit", "-q", "--allow-empty", "-m", "Start")
    git("add", "a.txt")
    status = git("status", "--short", "--", "a.txt", "src")
    monkeypatch.setenv("GIT_DIR", str(folder / ".git"))  # as in a hook
    monkeypatch.setenv("GIT_INDEX_FILE", str(folder / ".git" / "index"))
    copies = Snapshots(folder)
    before = copies.take()
    (folder / "a.txt").write_bytes(b"x")
    copies.restore(before)
    monkeypatch.undo()
    assert git("status", "--short", "--", "a.txt", "src") == status
    assert git("log", "--all", "--format=%s") == "Start\n"


def test_a_repository_inside_does_not_stop_it(folder: Path) -> None:
    for name in ("full", "sub"):
        subprocess.run(["git", "init", "-q", str(folder / name)], check=True)
    commit = ("-c", "user.name=a", "-c", "user.email=a@example.com", "-c", "commit.gpgsign=false", "commit", "-q")
    subprocess.run(["git", *commit, "--allow-empty", "-m", "Start"], cwd=folder / "full", check=True)
    (folder / "sub/x").write_bytes(b"x")
    copies = Snapshots(folder)
    before = copies.take()
    (folder / "a.txt").write_bytes(b"x")
    assert copies.restore(before)[1] == ["a.txt"]
    assert (folder / "a.txt").read_bytes() == b"one\r\ntwo\n"
    with pytest.raises(SnapshotError, match="sub"):
        copies.take(["sub/x"])


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="every file can be read here")
def test_a_file_that_can_not_be_read(folder: Path) -> None:
    subprocess.run(["git", "init", "-q", str(folder / "sub")], check=True)
    (folder / "a.txt").chmod(0)
    with pytest.raises(SnapshotError, match=r"a\.txt"):
        Snapshots(folder).take()


def test_copies_that_can_not_be_made(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    copies = Snapshots(folder)
    copies.take()
    (copies.store / "index.lock").write_bytes(b"")
    with pytest.raises(SnapshotError, match=r"index\.lock"):
        copies.take()
    monkeypatch.setenv("PATH", os.devnull)
    with pytest.raises(SnapshotError, match="is not here"):
        copies.take()


def test_a_copy_that_is_not_there(folder: Path) -> None:
    copies = Snapshots(folder)
    copies.take()
    with pytest.raises(SnapshotError):
        copies.restore("0" * 40)
    with pytest.raises(SnapshotError, match="there is no copy --help"):
        copies.restore("--help")
    assert (folder / "a.txt").read_bytes() == b"one\r\ntwo\n"
