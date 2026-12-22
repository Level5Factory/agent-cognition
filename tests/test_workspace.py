import os
import sys
from pathlib import Path

import pytest

from agent_cognition import workspace
from agent_cognition.policy import covers
from agent_cognition.workspace import Impossible, Refused, Workspace


@pytest.fixture
def files(tmp_path: Path) -> Workspace:
    """A project beside a file that is none of its business."""
    (tmp_path / "outside.txt").write_text("private")
    for name, text in {
        "README.md": "# Shop\n",
        "src/cart.py": "def total(prices):\n    return sum(prices)\n",
        "src/user/name.py": "NAME = 'x'\n",
        ".github/workflows/ci.yml": "on: push\n",
        ".cache/x.txt": "sum\n",
        "node_modules/a/index.js": "sum\n",
        ".env": "PASSWORD=sum\n",
        ".git/config": "sum\n",
        "cognition.toml": "",
    }.items():
        path = tmp_path / "shop" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
    return Workspace(tmp_path / "shop")


@pytest.mark.parametrize(
    ("pattern", "name", "fits"),
    [
        ("**", "a.py", True),
        ("**", "a/b/c.py", True),
        ("*.py", "a.py", True),
        ("*.py", "a/b.py", False),
        ("**/*.py", "a.py", True),
        ("**/*.py", "a/b/c.py", True),
        ("src/**", "src/a/b.py", True),
        ("src/**", "srcs/a.py", False),
        ("src/*", "src/a/b.py", False),
        ("src/a?.py", "src/ab.py", True),
        ("SRC/*", "src/a", False),
        ("src/**/test_*.py", "src/a/b/test_c.py", True),
        ("src", "src/a.py", False),
        ("a/**/**/b", "a/b", True),
        ("a/**/b/**/b", "a/b", False),
        ("a/**/b/**/b", "a/b/b", True),
        ("app/[id].py", "app/[id].py", True),
        ("app/[id].py", "app/i.py", False),
        ("**/" * 40 + "b", "a/" * 40 + "a", False),  # at once, and not after trying every way to split it
    ],
)
def test_patterns(pattern: str, name: str, fits: bool) -> None:
    assert covers(pattern, name) is fits


def test_reading(files: Workspace) -> None:
    assert files.read("src/cart.py") == "def total(prices):\n    return sum(prices)\n"
    assert files.read("src/../README.md") == "# Shop\n"
    assert files.read("src/cart.py", 2) == "(lines 2 to 3 of 3)\n    return sum(prices)\n"
    assert files.names() == [".github/workflows/ci.yml", "README.md", "src/cart.py", "src/user/name.py"]
    assert files.names("src/*") == ["src/cart.py"]
    assert files.search("sum") == (["src/cart.py:2: return sum(prices)"], 1)
    assert files.search("sum", "*.md") == ([], 0)


def test_a_long_file_is_shown_in_parts(files: Workspace) -> None:
    lines = [f"line {number:05}" for number in range(1, 5001)]
    files.write("long.txt", "\n".join(lines))
    seen: list[str] = []
    while len(seen) < 5000:
        head, *shown = files.read("long.txt", len(seen) + 1).split("\n")
        assert head == f"(lines {len(seen) + 1} to {len(seen) + len(shown)} of 5000)"
        seen += shown
    assert seen == lines
    files.write("wide.txt", "x" * 50_000)
    assert files.read("wide.txt") == "(lines 1 to 1 of 1, and the last one is cut)\n" + "x" * workspace.SHOWN


def test_a_search_with_many_lines(files: Workspace) -> None:
    files.write("many.txt", "\n".join(["y" * 1000] * 250))
    found, count = files.search("y")
    assert (len(found), count, len(found[0])) == (workspace.FOUND, 250, len("many.txt:1: ") + workspace.WIDEST)


@pytest.mark.parametrize("line", [0, -1, 4])
def test_a_line_that_is_not_there(files: Workspace, line: int) -> None:
    with pytest.raises(Impossible, match="only the lines 1 to 3"):
        files.read("src/cart.py", line)


OUT_OF_REACH = [
    "../outside.txt",
    "src/../../outside.txt",
    "/etc/passwd",
    ".",
    "src/..",
    ".git/config",
    ".GIT/config",
    "sub/.git/hooks/pre-commit",
    ".git./config",
    ".git::$INDEX_ALLOCATION/config",
    ".agent-cognition/log.jsonl",
    "cognition.toml",
    "Cognition.TOML",
    "src/../cognition.toml",
    "sub/agent-policy.toml",
    ".env",
    ".env.local",
    "config/server.pem",
    "id_ed25519",
    "credentials.json",
]


@pytest.mark.parametrize("path", OUT_OF_REACH)
def test_what_is_out_of_reach(files: Workspace, path: str) -> None:
    with pytest.raises(Refused):
        files.read(path)
    with pytest.raises(Refused):
        files.write(path, "sum")
    with pytest.raises(Refused):
        files.replace(path, "sum", "x")
    with pytest.raises(Refused):
        files.delete(path)
    assert (files.folder / ".git/config").read_text() == "sum\n"
    assert (files.folder.parent / "outside.txt").read_text() == "private"


@pytest.mark.parametrize("path", [".env.example", "src/keys.py", ".gitignore", "monkey.txt"])
def test_what_only_looks_like_it(files: Workspace, path: str) -> None:
    files.write(path, "x")
    assert files.read(path) == "x"


def test_a_model_sees_only_what_its_vendor_may(files: Workspace) -> None:
    some = Workspace(files.folder, ["src/user/**", "*.md"])
    assert some.names() == ["README.md", "src/user/name.py"]
    assert some.search("sum") == ([], 0)
    assert some.read("README.md") == "# Shop\n"
    for path in ("src/cart.py", "src/user/../cart.py"):
        with pytest.raises(Refused, match=r"src/cart\.py may not be shown to this model"):
            some.read(path)
    with pytest.raises(Refused):
        some.write("src/cart.py", "")
    assert Workspace(files.folder, []).names() == []


def test_links(files: Workspace) -> None:
    try:
        (files.folder / "out").symlink_to(files.folder.parent / "outside.txt")
        (files.folder / "up").symlink_to(files.folder.parent, target_is_directory=True)
        (files.folder / "rules").symlink_to(files.folder / "cognition.toml")
        (files.folder / "gone").symlink_to(files.folder.parent / "new.txt")
        (files.folder / "loop").symlink_to(files.folder / "loop")
        (files.folder / "in").symlink_to(files.folder / "README.md")
    except OSError:
        pytest.skip("this system makes no links")
    for path in ("out", "up/outside.txt", "rules", "gone"):
        with pytest.raises(Refused):
            files.read(path)
        with pytest.raises(Refused):
            files.write(path, "x")
    with pytest.raises((Impossible, Refused)):
        files.read("loop")
    assert files.read("in") == "# Shop\n"
    assert files.search("private") == ([], 0)
    assert not (files.folder.parent / "new.txt").exists()


def test_writing(files: Workspace) -> None:
    assert files.write("a/b/c.txt", "wörld\n") == "a/b/c.txt is new"
    assert (files.folder / "a/b/c.txt").read_bytes() == "wörld\n".encode()
    assert files.write("a/b/c.txt", "") == "a/b/c.txt is replaced"
    assert files.replace("src/cart.py", "sum(prices)", "0") == "src/cart.py is changed"
    assert files.read("src/cart.py") == "def total(prices):\n    return 0\n"
    assert files.delete("src/cart.py") == "src/cart.py is deleted"
    assert files.names("src/*") == []


def test_line_ends_stay_as_they_are(files: Workspace) -> None:
    place = files.folder / "dos.txt"
    place.write_bytes(b"one\r\ntwo\r\nthree\r\n")
    assert files.read("dos.txt") == "one\ntwo\nthree\n"
    files.replace("dos.txt", "one\ntwo", "1\n2")
    assert place.read_bytes() == b"1\r\n2\r\nthree\r\n"
    files.write("dos.txt", "a\nb\n")
    assert place.read_bytes() == b"a\r\nb\r\n"
    place.write_bytes(b"one\r\ntwo\nthree\r\n")
    files.replace("dos.txt", "two", "2")
    assert place.read_bytes() == b"one\r\n2\nthree\r\n"


@pytest.mark.parametrize(
    ("old", "why"),
    [("return 1", "is not in src/cart.py"), ("", "is not in"), ("prices", "is in src/cart.py 2 times, so take more")],
)
def test_a_text_that_can_not_be_replaced(files: Workspace, old: str, why: str) -> None:
    before = files.read("src/cart.py")
    with pytest.raises(Impossible, match=why):
        files.replace("src/cart.py", old, "x")
    assert files.read("src/cart.py") == before


def test_what_can_not_be_done(files: Workspace, monkeypatch: pytest.MonkeyPatch) -> None:
    (files.folder / "data.bin").write_bytes(b"\xff\xfe")
    (files.folder / "zero.bin").write_bytes(b"a\0b")
    for path in ("src", "no.txt", "data.bin", "zero.bin", "", "a\nb", "a\0b"):
        with pytest.raises(Impossible):
            files.read(path)
    for path in ("src", ""):
        with pytest.raises(Impossible):
            files.write(path, "x")
    with pytest.raises(Impossible, match="no file can hold"):
        files.write("README.md", "\ud800")
    assert files.read("README.md") == "# Shop\n"
    for text in ("", "a\nb"):
        with pytest.raises(Impossible):
            files.search(text)
    monkeypatch.setattr(workspace, "LARGEST", 5)
    with pytest.raises(Impossible, match="larger than 5 bytes"):
        files.read("README.md")
    assert files.search("Shop") == ([], 0)


@pytest.mark.skipif(sys.platform == "win32", reason="there are no such files")
def test_a_pipe_is_not_waited_for(files: Workspace) -> None:
    if sys.platform != "win32":
        os.mkfifo(files.folder / "pipe")
    with pytest.raises(Impossible):
        files.read("pipe")
    assert files.search("x")[1] == 1
