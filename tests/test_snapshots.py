import os
import shutil
import stat
import struct
import subprocess
import sys
from collections.abc import Sequence
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

import pytest

from agent_cognition import events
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


def program(place: Path) -> str:
    """What makes this file, as a setting of Git."""
    return f'"\\"{Path(sys.executable).as_posix()}\\" -c \\"open(r\'{place.as_posix()}\', \'a\')\\""'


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
    assert sorted(copies.changed(before, copies.take())) == sorted(copies.take_again(before)[1]) == names
    now, files = copies.restore(before)
    assert (all_of(folder), sorted(files)) == (first, names)
    assert not (folder / "new").exists()
    Snapshots(folder).restore(now)
    assert all_of(folder) == second


@pytest.mark.parametrize("ignored", [None, "", "log.jsonl\n!undo.git\n"])
def test_the_copies_stay_out_of_the_project_and_out_of_reach_of_others(folder: Path, ignored: str | None) -> None:
    subprocess.run(["git", "init", "-q"], cwd=folder, check=True)
    (folder / ".env").write_text("a secret")
    if ignored is not None:
        (folder / ".agent-cognition").mkdir()
        (folder / ".agent-cognition/.gitignore").write_text(ignored)
    Snapshots(folder).take()
    subprocess.run(["git", "-c", "core.safecrlf=false", "add", "-A"], cwd=folder, check=True, capture_output=True)
    known = subprocess.run(["git", "ls-files"], cwd=folder, capture_output=True, text=True, check=True).stdout.split()
    assert ".env" in known
    assert [name for name in known if name.startswith(".agent-cognition")] == (
        [] if ignored is None else [".agent-cognition/.gitignore"]
    )
    if sys.platform != "win32":
        assert (folder / ".agent-cognition/undo.git").stat().st_mode & 0o77 == 0


@pytest.mark.parametrize("then", ["new", None])
@pytest.mark.parametrize("first", ["old", None])
def test_a_file_that_stays_as_it_is(folder: Path, first: str | None, then: str | None) -> None:
    kept, copies = folder / "conf/kept", Snapshots(folder)
    kept.parent.mkdir()
    (folder / "a.txt").write_text("old")
    if first:
        kept.write_text(first)
        kept.chmod(0o600)
    before = copies.take()
    (folder / "a.txt").write_text("new")
    kept.unlink(missing_ok=True)
    if then:
        kept.write_text(then)
        kept.chmod(0o644)
    now, files = copies.restore(before, lambda name: name == "conf/kept")
    assert files == ["a.txt"] and (folder / "a.txt").read_text() == "old"
    assert (kept.read_text() if kept.exists() else None) == then
    assert not then or sys.platform == "win32" or stat.S_IMODE(kept.stat().st_mode) == 0o644
    copies.restore(now)
    assert (folder / "a.txt").read_text() == "new" and kept.exists() == bool(then)


@pytest.mark.parametrize("name", ["a.txt", "src"])
def test_an_undo_stops_at_what_no_copy_can_hold(folder: Path, name: str) -> None:
    if sys.platform == "win32":
        pytest.skip("Windows has no pipes among the files")
    copies = Snapshots(folder)
    before = copies.take()
    shutil.rmtree(folder / name) if (folder / name).is_dir() else (folder / name).unlink()
    os.mkfifo(folder / name)
    with pytest.raises(SnapshotError, match="Git could not keep"):
        copies.restore(before)
    assert (folder / name).is_fifo()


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


def test_a_file_that_was_there_when_the_same_files_were_there_twice(folder: Path) -> None:
    (folder / "out/other").write_bytes(b"no copy ever holds it")
    copies = Snapshots(folder)
    start = copies.take()
    before = copies.take(["out/log"])
    (folder / "out/log").unlink()
    after = copies.take(["out/log"])
    assert after.split("-")[0] == start.split("-")[0]
    assert copies.changed(start, after) == copies.changed(before, after) == ["out/log"]
    for _ in range(2):  # the second time it is gone without a copy that was asked for it
        now, files = copies.restore(start)
        assert (files, (folder / "out/log").read_bytes()) == (["out/log"], b"1")
        assert copies.restore(now)[1] == ["out/log"]
        assert not (folder / "out/log").exists()


@pytest.mark.parametrize("name", ["out/new", "in/new"])
def test_a_new_file_goes_even_if_no_copy_was_made_after_it(folder: Path, name: str) -> None:
    (folder / ".gitignore").write_text("out/\nin/\n")
    copies = Snapshots(folder)
    start = copies.take()
    before = copies.take([name])
    (folder / name).parent.mkdir(exist_ok=True)
    for copy in (before, start):
        (folder / name).write_bytes(b"new")
        now, files = copies.restore(copy)
        assert (files, (folder / name).exists()) == ([name], False)
        copies.restore(now)
        assert (folder / name).read_bytes() == b"new"
        copies.restore(before)
        (folder / name).parent.mkdir(exist_ok=True)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows seldom lets anybody make a link")
def test_a_link_to_a_folder_where_a_file_was_not(folder: Path) -> None:
    copies = Snapshots(folder)
    before, first = copies.take(["new/b.bin"]), all_of(folder)
    (folder / "new").symlink_to("src")
    assert copies.restore(before)[1] == ["new"]
    assert not (folder / "new").is_symlink() and all_of(folder) == first


def test_an_undo_loses_nothing_that_git_ignores_by_now(folder: Path) -> None:
    def forget(name: str) -> None:
        """As with a file that was removed, was ignored from then on, and came back."""
        (folder / name).unlink()
        with (folder / ".gitignore").open("a") as file:
            file.write(f"{name}\n")
        copies.take()

    (folder / "deep/in").mkdir(parents=True)
    (folder / "deep/in/x").write_bytes(b"x")
    copies = Snapshots(folder)
    start, first = copies.take(["out/log"]), all_of(folder)
    for name in ("a.txt", "src/b.bin", "deep/in/x", "out/log"):
        forget(name)
    (folder / "a.txt").write_bytes(b"has the same name")
    (folder / "src/b.bin/more").mkdir(parents=True)
    (folder / "src/b.bin/more/x").write_bytes(b"below a folder with the same name")
    (folder / "deep/in").rmdir()
    (folder / "deep/in").write_bytes(b"where a folder was")
    (folder / "out/log").write_bytes(b"put there again")
    with (folder / ".gitignore").open("a") as file:
        file.write("deep/in\n")
    second = all_of(folder)
    now, files = copies.restore(start)
    assert all_of(folder) == first
    assert files == [".gitignore", "a.txt", "deep/in", "deep/in/x", "out/log", "src/b.bin", "src/b.bin/more/x"]
    copies.restore(now)
    assert all_of(folder) == second


@pytest.mark.parametrize("name", ["src", "src/b.bin"])
def test_an_undo_that_would_lose_a_repository_inside_changes_nothing(folder: Path, name: str) -> None:
    copies = Snapshots(folder)
    before = copies.take()
    for file in ("src/b.bin", "src/large.big"):
        (folder / file).unlink()
    copies.take()
    subprocess.run(["git", "init", "-q", str(folder / name)], check=True)
    (folder / name / ("b.bin" if name == "src" else "own")).write_bytes(b"work")
    there = all_of(folder)
    with pytest.raises(SnapshotError, match=name):
        copies.restore(before)
    assert all_of(folder) == there


def test_a_repository_inside_that_no_copy_can_hold(folder: Path) -> None:
    for name in ("full", "sub"):
        subprocess.run(["git", "init", "-q", str(folder / name)], check=True)
    commit = ("-c", "user.name=a", "-c", "user.email=a@example.com", "-c", "commit.gpgsign=false", "commit", "-q")
    subprocess.run(["git", *commit, "--allow-empty", "-m", "Start"], cwd=folder / "full", check=True)
    copies = Snapshots(folder)
    before = copies.take()
    (folder / "a.txt").write_bytes(b"x")
    for name in ("full/new", "sub/deep/new"):  # neither is there yet
        with pytest.raises(SnapshotError, match=f"{name} is in {name[:4].strip('/')}, a repository inside"):
            copies.take([name])
    assert copies.restore(before)[1] == ["a.txt"]
    subprocess.run(["git", "init", "-q", str(folder / "src")], check=True)  # its files are known already
    before = copies.take(["src/new"])
    (folder / "src/new").write_bytes(b"new")
    assert copies.restore(before)[1] == ["src/new"]


def test_a_folder_is_no_file(folder: Path) -> None:
    copies = Snapshots(folder)
    before = copies.take()
    assert copies.take(["out", "src"]) == before
    (folder / "out/log").write_bytes(b"2")
    assert copies.take() == before


def test_letters_that_are_the_same_to_the_system(folder: Path) -> None:
    copies = Snapshots(folder)
    copies.take(["out/log"])
    copies._git("config", "core.ignorecase", "true")
    copies._see_kept(["OUT/log"])
    with pytest.raises(SnapshotError, match="OUT/new"):
        copies._see_kept(["OUT/log", "OUT/new"])


def test_agents_at_the_same_time_lose_no_copy(folder: Path) -> None:
    script = (
        "import sys; from pathlib import Path; from agent_cognition.snapshots import Snapshots\n"
        "copies, name = Snapshots(Path(sys.argv[1])), sys.argv[2]\n"
        "for number in range(5):\n"
        "    (copies.folder / name).write_text(str(number)); print(copies.take())"
    )
    running = [
        subprocess.Popen([sys.executable, "-c", script, str(folder), name], stdout=subprocess.PIPE, text=True)
        for name in ("one", "two", "three")
    ]
    taken = {copy for process in running for copy in process.communicate()[0].split()}
    assert [process.returncode for process in running] == [0, 0, 0]
    commits = Snapshots(folder)._git("log", "--format=%T-%H", "copies").split()
    assert taken == set(commits)


def test_an_agent_that_waits_too_long(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    copies = Snapshots(folder)
    before = copies.take()
    monkeypatch.setattr(events, "PATIENCE", 0.05)
    with open(copies.store / "in-use", "a+b", buffering=0) as file, events.locked(file, "it"):
        with pytest.raises(SnapshotError, match="another process has held the copies"):
            copies.take()
        with pytest.raises(SnapshotError, match="another process has held the copies"):
            copies.restore(before)
    assert copies.take() == before


def test_what_was_ignored_until_now_stays(folder: Path) -> None:
    for name in ("sub/.gitignore", "sub/own.txt"):
        (folder / name).parent.mkdir(exist_ok=True)
        (folder / name).write_text("own.*\n")
    copies = Snapshots(folder)
    before, first = copies.take(), all_of(folder)
    (folder / ".gitignore").unlink()
    (folder / "sub/.gitignore").write_text("")
    (folder / "sub/own.md").write_text("new")
    (folder / "out/later").write_text("nobody can know that it is new")
    names = [".gitignore", "sub/.gitignore", "sub/own.md"]
    assert copies.changed(before, copies.take()) == copies.restore(before)[1] == names
    assert all_of(folder) == {**first, "out/later": b"nobody can know that it is new"}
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


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such rights")
@pytest.mark.parametrize("fails", [False, True])
def test_the_rights_of_what_comes_back(folder: Path, monkeypatch: pytest.MonkeyPatch, fails: bool) -> None:
    def rights() -> dict[str, int]:
        return {path.relative_to(folder).as_posix(): path.stat().st_mode & 0o777 for path in all_paths()}

    def all_paths() -> list[Path]:
        return [path for path in folder.rglob("*") if ".agent-cognition" not in path.parts]

    for name in ("own/run", "own/env", "deep/in/run"):
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(b"1")
    for name, mode in {"own/run": 0o750, "own/env": 0o600, "own": 0o710, "deep/in/run": 0o755}.items():
        (folder / name).chmod(mode)
    copies, first = Snapshots(folder), rights()
    before, git = copies.take(), copies._git
    (folder / "own/run").write_bytes(b"2")
    (folder / "own/env").write_bytes(b"2")
    (folder / "deep/in/run").unlink()
    (folder / "deep/in").rmdir()
    during = {}

    def half(*arguments: str, **rest: Any) -> str:
        said = git(*arguments, **rest)
        if arguments[0] == "read-tree":
            during.update(rights())
            if fails:
                raise SnapshotError("the disk is full")
        return said

    monkeypatch.setattr(copies, "_git", half)
    if fails:
        with pytest.raises(SnapshotError, match="the disk is full"):
            copies.restore(before)
    else:
        copies.restore(before)
    assert [during[name] & 0o77 for name in ("own/run", "own/env", "deep/in/run", "deep/in")] == [0, 0, 0, 0]
    assert rights() == first


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such rights")
def test_a_private_file_that_was_gone_is_private_again(folder: Path) -> None:
    def rights() -> dict[str, int]:
        return {name: (folder / name).stat().st_mode & 0o777 for name in names}

    names = {"key": 0o600, "team": 0o640, "own": 0o700, "own/x": 0o644, "own/ä b/y": 0o755, "out/log": 0o600}
    for name, mode in names.items():
        place = folder / name
        if name != "own":
            place.parent.mkdir(exist_ok=True)
            place.write_bytes(b"1")
            place.chmod(mode)
    (folder / "own").chmod(0o700)
    copies, start = Snapshots(folder), Snapshots(folder).take()  # which passes over out/log
    first = rights()
    before = copies.take(["out/log"])
    assert (first, before.split("-")[1] != start.split("-")[1]) == (names, True)
    (folder / "a.txt").chmod(0o600)
    (folder / "src").chmod(0o700)
    last = copies.take()
    for copy in (before, start, last):
        for name in ("key", "team", "out/log", "a.txt"):
            (folder / name).unlink()
        for name in ("own", "src"):
            shutil.rmtree(folder / name)
        copies.restore(copy)
        assert rights() == first
        closed = [(folder / name).stat().st_mode & 0o77 == 0 for name in ("a.txt", "src")]
        assert closed == [copy == last] * 2
    (folder / "new").write_bytes(b"x")
    (folder / "new").chmod(0o600)
    now, _ = copies.restore(before)
    assert not (folder / "new").exists()
    copies.restore(now)
    assert (folder / "new").stat().st_mode & 0o777 == 0o600


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such rights")
def test_a_private_file_that_was_made_anew_is_private_again(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def make(held: bytes, private: bool) -> None:
        for name in ("key", "same", "own/x", "own/in/x", "run"):
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_bytes(b"1" if name == "same" else held)
        for name, mode in {"key": 0o600, "same": 0o600, "own": 0o700, "own/in": 0o711, "run": 0o711}.items():
            (folder / name).chmod(mode if private else 0o777 if (folder / name).is_dir() else 0o666)

    def rights() -> list[int]:
        return [(folder / name).stat().st_mode & 0o777 for name in ("key", "same", "own", "own/in", "own/x", "run")]

    make(b"1", private=True)
    first, copies = rights(), Snapshots(folder)
    before = copies.take()
    for name in ("key", "same", "run"):
        (folder / name).unlink()
    shutil.rmtree(folder / "own")
    make(b"2", private=False)
    copies.take_again(before)
    (folder / "own/x").chmod(0o400)
    order: list[str] = []
    opened = copies._opened

    def noted(name: str) -> AbstractContextManager[int | Path]:
        order.append(Path(name).name)
        return opened(name)

    monkeypatch.setattr(copies, "_opened", noted)
    now, files = copies.restore(before)
    assert order.index("own") < order.index("in") < order.index("x")
    assert files == ["key", "own/in/x", "own/x", "run"]
    assert rights() == [*first[:4], 0o400, 0o700]  # only what was allowed then and is now
    copies.restore(now)
    assert rights()[:2] == [0o600, 0o600]


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such rights")
@pytest.mark.parametrize("again", [False, True])
@pytest.mark.parametrize("masks", [(0o077, 0o022), (0o027, 0o022), (0o022, 0o077)])
def test_who_may_read_a_file_does_not_depend_on_who_undoes_it(folder: Path, masks: Sequence[int], again: bool) -> None:
    def make(held: bytes) -> None:
        (folder / "own").mkdir()
        for name in ("own/x", "x"):
            (folder / name).write_bytes(held)

    old = os.umask(masks[0])
    try:
        make(b"1")
        (folder / "open").write_bytes(b"1")
        (folder / "open").chmod(0o644)  # on purpose
        before = Snapshots(folder).take()
        os.umask(masks[1])
        shutil.rmtree(folder / "own")
        (folder / "x").unlink()
        (folder / "open").write_bytes(b"2")
        if again:
            make(b"2")
        assert len(Snapshots(folder).restore(before)[1]) == 3
    finally:
        os.umask(old)
    closed = masks[0] | masks[1]
    rights = [(folder / name).stat().st_mode & 0o777 for name in ("own", "own/x", "x", "open")]
    assert rights == [0o777 & ~closed, 0o666 & ~closed, 0o666 & ~closed, 0o644]


@pytest.mark.parametrize("there", [False, True])
@pytest.mark.parametrize("allowed", [False, True])
def test_a_file_for_one_group_is_not_given_to_another(
    folder: Path, monkeypatch: pytest.MonkeyPatch, there: bool, allowed: bool
) -> None:
    if sys.platform == "win32":  # not as a mark, so that mypy knows it too
        pytest.skip("Windows has no such groups")

    def rights() -> list[tuple[int, int]]:
        return [((folder / name).stat().st_gid, (folder / name).stat().st_mode & 0o777) for name in names]

    def refuse(*_: object) -> None:
        raise PermissionError(1, "Operation not permitted")

    own = (folder / "a.txt").stat().st_gid
    others = [group for group in os.getgroups() if group != own] or ([own + 1] if os.geteuid() == 0 else [])
    if not others:
        pytest.skip("whoever runs this is in one group only")
    names = {"team": 0o750, "team/x": 0o640, "team/open": 0o644, "team/not": 0o604, "a.txt": 0o664}
    (folder / "team").mkdir()
    for name in ("team/x", "team/open", "team/not"):
        (folder / name).write_bytes(b"1")
    for name, mode in names.items():
        os.chown(folder / name, -1, others[0])
        (folder / name).chmod(mode)
    copies, first = Snapshots(folder), rights()
    before = copies.take()
    if there:
        for name in names:
            if (folder / name).is_file():
                (folder / name).write_bytes(b"2")
    else:
        shutil.rmtree(folder / "team")
        (folder / "a.txt").unlink()
    if not allowed:
        monkeypatch.setattr(os, "chown", refuse)
    copies.restore(before)
    if allowed and there:
        assert rights() == first
        assert (folder / "team/x").read_bytes() == b"1"
    elif allowed:  # what everybody could read comes back like a new file
        assert rights() == [*first[:2], (own, 0o644), first[3], (own, 0o644)]
    else:
        folders = (others[0], 0o750) if there else (own, 0o700)
        assert rights() == [folders, (own, 0o600), (own, 0o644), (own, 0o600), (own, 0o644)]


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such owners")
@pytest.mark.parametrize(
    ("there", "closed", "owner", "rights"),
    [
        ((0o640, 2, 7), (0o640, 1, 7), 1, 0o600),  # it was closed, and then somebody else put one there
        ((0o644, 2, 7), (0o600, 1, 7), 1, 0o600),
        ((0o644, 2, 7), None, 2, 0o644),
        (None, (0o640, 1, 7), 1, 0o640),
        (None, (0o4750, 1, 7), 1, 0o640),  # it is no program that runs with the rights of its owner
        ((0o6755, 1, 7), None, 1, 0o644),
    ],
)
def test_who_gets_a_file(
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
    there: tuple[int, ...] | None,
    closed: tuple[int, ...] | None,
    owner: int,
    rights: int,
) -> None:
    def known(one: tuple[int, ...] | None) -> list[int]:
        return [stat.S_IFREG | one[0], *one[1:], 0] if one else []

    given: list[tuple[int, int]] = []
    monkeypatch.setattr(os, "chown", lambda _, *who: given.append(who))
    for user, first in ((0, owner), (5, -1)):  # only an administrator can give a file to somebody else
        monkeypatch.setattr(os, "geteuid", lambda user=user: user)
        (folder / "a.txt").chmod(0o600)
        now = [stat.S_IFREG | 0o600, user, 5, 0]
        Snapshots(folder)._give("a.txt", now, known(there), known(closed), changed=True)
        assert given.pop() == (first, 7)
        assert (folder / "a.txt").stat().st_mode & 0o7777 == rights


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such owners")
@pytest.mark.parametrize(("changed", "owner"), [(True, 0), (False, 2)])
def test_a_folder_that_had_two_owners(folder: Path, monkeypatch: pytest.MonkeyPatch, changed: bool, owner: int) -> None:
    given: list[tuple[int, int]] = []
    monkeypatch.setattr(os, "chown", lambda _, *who: given.append(who))
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    now, closed = ([stat.S_IFDIR | 0o750, who, 7, 0] for who in (2, 1))
    (folder / "src").chmod(0o750)
    Snapshots(folder)._give("src", now, now, closed, changed)
    assert given == ([(owner, 7)] if changed else [])  # neither sees what came back, or what is new since
    assert (folder / "src").stat().st_mode & 0o7777 == 0o700


@pytest.mark.parametrize("name", ["link", "way/key"])
def test_a_link_that_somebody_put_there_in_the_meantime(folder: Path, name: str) -> None:
    if sys.platform == "win32":  # not as a mark, so that mypy knows it too
        pytest.skip("Windows has no such rights")
    other = folder.with_name(f"{folder.name}-other")
    other.mkdir()
    (other / "key").write_bytes(b"1")
    (other / "key").chmod(0o600)
    (folder / "link").symlink_to(other / "key")
    (folder / "way").symlink_to(other)
    now, there = ([stat.S_IFREG | mode, os.geteuid(), os.getegid(), 0] for mode in (0o600, 0o644))
    with pytest.raises(OSError):
        Snapshots(folder)._give(name, now, there, [], changed=True)
    assert (other / "key").stat().st_mode & 0o777 == 0o600


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such rights")
@pytest.mark.parametrize(
    ("refused", "rights"),
    [("own", [0o600, 0o600, 0o600, 0o644]), ("own/a", [0o600, 0o640, 0o644, 0o644])],
)
def test_rights_that_can_not_be_set(
    folder: Path, monkeypatch: pytest.MonkeyPatch, refused: str, rights: list[int]
) -> None:
    def closed(name: str) -> AbstractContextManager[int | Path]:
        if name == refused:
            raise PermissionError(1, "Operation not permitted")
        return opened(name)

    names = ("own/a", "own/b", "own/c", "x")
    (folder / "own").mkdir(mode=0o700)
    for name in names:
        (folder / name).write_bytes(b"1")
        (folder / name).chmod(0o640 if name == "own/b" else 0o644)
    copies = Snapshots(folder)
    before, opened = copies.take(), copies._opened
    (folder / "own").chmod(0o755)
    for name in names:
        (folder / name).write_bytes(b"2")
    monkeypatch.setattr(copies, "_opened", closed)
    with pytest.raises(SnapshotError, match=f"the rights of these could not be set: {refused} ") as failed:
        copies.restore(before)
    monkeypatch.undo()
    assert [(folder / name).stat().st_mode & 0o777 for name in names] == rights  # closed, where the folder is open
    assert {(folder / name).read_bytes() for name in names} == {b"1"}
    copies.restore(str(failed.value).split()[-1].strip(")"))
    assert {(folder / name).read_bytes() for name in names} == {b"2"}


def test_a_file_with_an_access_list_is_not_given_to_its_group(folder: Path) -> None:
    if sys.platform != "linux":  # not as a mark, so that mypy knows it too
        pytest.skip("only Linux has these access lists")

    def allow(name: str) -> None:
        """Let one more person read it, but not the group."""
        parts = ((0x01, 6, -1), (0x02, 4, 12345), (0x04, 0, -1), (0x10, 4, -1), (0x20, 0, -1))
        held = struct.pack("<I", 2) + b"".join(struct.pack("<HHi", *part) for part in parts)
        try:
            os.setxattr(folder / name, "system.posix_acl_access", held)
        except OSError:
            pytest.skip("this disk has no access lists")
        assert (folder / name).stat().st_mode & 0o777 == 0o640

    for name in ("changed", "gone", "same"):
        (folder / name).write_bytes(b"1")
        allow(name)
    copies = Snapshots(folder)
    before = copies.take()
    (folder / "changed").write_bytes(b"2")
    (folder / "gone").unlink()
    copies.restore(before)
    assert [(folder / name).stat().st_mode & 0o777 for name in ("changed", "gone", "same")] == [0o600, 0o600, 0o640]
    assert "system.posix_acl_access" in os.listxattr(folder / "same")


def test_a_file_with_the_name_of_what_git_is_asked_for(folder: Path) -> None:
    copies = Snapshots(folder)
    before = copies.take()
    (folder / "refs/heads").mkdir(parents=True)
    (folder / "refs/heads/copies").write_bytes(b"x")
    commit = before.split("-")[1]
    (folder / commit).write_bytes(b"x")
    assert copies.restore(before)[1] == sorted([commit, "refs/heads/copies"])


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows has junctions")
def test_a_junction_is_a_plain_folder(folder: Path, tmp_path_factory: pytest.TempPathFactory) -> None:
    other = tmp_path_factory.mktemp("other")
    (other / "x").write_bytes(b"1")
    subprocess.run(["cmd", "/c", "mklink", "/J", str(folder / "j"), str(other)], check=True, capture_output=True)
    copies = Snapshots(folder)
    before = copies.take()
    (other / "x").write_bytes(b"2")
    assert copies.restore(before)[1] == ["j/x"]
    assert (other / "x").read_bytes() == b"1"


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
    assert copies.changed(before, copies.take()) == []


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
    ran = folder.parent / f"{folder.name}-ran"
    with (folder / "full/.git/config").open("a") as file:
        file.write(f"[core]\nfsmonitor = {program(ran)}\n")
    copies = Snapshots(folder)
    before = copies.take()
    (folder / "a.txt").write_bytes(b"x")
    copies.take()
    copies._git("add", "full")
    copies.take()
    assert not ran.exists()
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


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="every folder can be opened here")
@pytest.mark.parametrize("rights", [0, 0o444, 0o111])
def test_a_folder_that_can_not_be_opened(folder: Path, rights: int) -> None:
    copies = Snapshots(folder)
    before = copies.take()
    (folder / "src").chmod(rights)
    try:
        with pytest.raises(SnapshotError, match="src"):
            copies.take()
        with pytest.raises(SnapshotError, match="src"):
            copies.restore(before)
    finally:
        (folder / "src").chmod(0o755)
    assert copies.take() == before
    copies.store.rename(copies.store.with_name("gone"))
    (folder / ".gitignore").write_text("src/\n")
    (folder / "src").chmod(rights)
    try:
        copies.take()  # no copy has ever held it, and nobody asks for it
    finally:
        (folder / "src").chmod(0o755)


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="every file can be deleted here")
def test_a_new_file_that_can_not_be_deleted(folder: Path) -> None:
    copies = Snapshots(folder)
    before = copies.take()
    (folder / "src/new").write_bytes(b"new")
    (folder / "src").chmod(0o555)
    try:
        with pytest.raises(SnapshotError, match="src/new"):
            copies.restore(before)
    finally:
        (folder / "src").chmod(0o755)
    assert copies.restore(before)[1] == ["src/new"]


def test_a_store_that_came_with_the_project(folder: Path) -> None:
    copies = Snapshots(folder)
    before = copies.take()
    moved = folder.rename(folder.with_name("moved"))
    (moved / "a.txt").write_bytes(b"x")
    assert Snapshots(moved).restore(before)[1] == ["a.txt"]  # it is still the same one
    shutil.copytree(moved, folder)
    there = {path: path.is_file() and path.read_bytes() for path in folder.rglob("*")}
    copies = Snapshots(folder)
    for use in (copies.take, lambda: copies.restore(before), lambda: copies.changed(before, before)):
        with pytest.raises(SnapshotError, match=r"undo\.git was not made here"):
            use()
    assert {path: path.is_file() and path.read_bytes() for path in folder.rglob("*")} == there
    copies.store.rename(copies.store.with_name("gone"))  # on Windows, Python deletes no file that is only for reading
    assert copies.take().split("-")[0] == before.split("-")[0]


@pytest.mark.parametrize("held", ["config", "index", "refs/replace/x", "objects/x", "made/x"])
def test_any_part_of_a_store_that_came_with_the_project(folder: Path, held: str) -> None:
    place = folder / ".agent-cognition/undo.git" / held
    place.parent.mkdir(parents=True)
    place.write_bytes(b"x")
    for _ in range(2):
        with pytest.raises(SnapshotError, match="was not made here"):
            Snapshots(folder).take()
    assert place.read_bytes() == b"x"


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such owners")
@pytest.mark.parametrize("used", [False, True])
def test_a_store_of_somebody_else(folder: Path, monkeypatch: pytest.MonkeyPatch, used: bool) -> None:
    copies = Snapshots(folder)
    copies.store.mkdir(parents=True)
    before = copies.take() if used else ""
    held = sorted(copies.store.rglob("*"))
    (folder / "key").write_bytes(b"secret")
    monkeypatch.setattr(os, "geteuid", lambda: copies.store.stat().st_uid + 1)
    for act in (copies.take, lambda: copies.take_again(before), lambda: copies.restore(before)):
        with pytest.raises(SnapshotError, match=r"undo\.git belongs to somebody else"):
            act()
    assert sorted(copies.store.rglob("*")) == held


def test_what_the_engine_takes_from_its_store(folder: Path) -> None:
    ran = folder.parent / f"{folder.name}-ran"
    config = f'[core]\nfsmonitor = {program(ran)}\n[filter "x"]\nclean = {program(ran)}\nrequired\n'
    copies, first = Snapshots(folder), all_of(folder)
    before, store = copies.take(), copies.store
    subprocess.run(["git", "init", "-q", "--bare", str(store / "other")], check=True)
    for place in (store, store / "other"):  # the second is where the first says that its settings are
        (place / "config").write_text(config)
        (place / "info/attributes").write_text("* filter=x\n")
    (store / "commondir").write_text("other")
    assert (store / "refs/heads/copies").is_file() and len(before) == 81  # Git 3 would keep both in another way
    (folder / "a.txt").write_bytes(b"x")
    if sys.platform != "win32":  # what a Git that trusts it would do
        own = {**os.environ, "GIT_DIR": str(store), "GIT_WORK_TREE": str(folder), "GIT_INDEX_FILE": f"{ran}-index"}
        subprocess.run(["git", "add", "a.txt"], cwd=folder, env=own, check=True)
        ran.unlink()
    old, new = (copies._git("rev-parse", f"{copy.split('-')[1]}:a.txt").strip() for copy in (before, copies.take()))
    copies._git("replace", old, new)
    assert copies.restore(before)[1] == ["a.txt"]
    assert all_of(folder) == first
    assert not ran.exists() and not (store / "commondir").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows seldom lets anybody make a link")
@pytest.mark.parametrize("name", ["", "undo.git", "undo.git/in-use"])
def test_a_store_that_leads_elsewhere(folder: Path, name: str) -> None:
    link, other = folder / ".agent-cognition" / name, folder / "src"
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(other)
    first = all_of(folder)
    with pytest.raises(SnapshotError, match=f"{link.name} leads elsewhere"):
        Snapshots(folder).take()
    assert all_of(folder) == first


def test_a_copy_that_the_engine_did_not_make(folder: Path) -> None:
    copies = Snapshots(folder)
    tree, commit = copies.take().split("-")
    for about in ("", "[]", "{}"):
        other = copies._git("commit-tree", tree, "-p", commit, given=about).strip()
        with pytest.raises(SnapshotError, match="the engine did not make"):
            copies.restore(f"{tree}-{other}")


@pytest.mark.skipif(sys.platform == "win32", reason="Windows seldom lets anybody make a link")
@pytest.mark.parametrize("name", ["made", "index", "config", "refs/heads/copies"])
def test_a_part_of_the_store_that_leads_elsewhere(folder: Path, name: str) -> None:
    copies = Snapshots(folder)
    copies.take()
    (copies.store / name).unlink()
    (copies.store / name).symlink_to(folder / "a.txt")
    first = all_of(folder)
    with pytest.raises(SnapshotError, match=f"{name} leads elsewhere"):
        copies.take()
    assert all_of(folder) == first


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
    zeros = "0" * 40
    for name in (zeros, f"{zeros}-{zeros}", zeros + copies.take()[40:], "--help"):
        with pytest.raises(SnapshotError, match=f"there is no copy {name}"):
            copies.restore(name)
    assert (folder / "a.txt").read_bytes() == b"one\r\ntwo\n"
