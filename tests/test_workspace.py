import contextlib
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from agent_cognition import workspace
from agent_cognition.policy import covers, enters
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


@pytest.mark.parametrize(
    ("pattern", "folder", "can"),
    [
        ("**", "a/b", True),
        ("*", "a", False),
        ("*.py", "a", False),
        ("**/*.py", "a/b", True),
        ("a/**", "a", True),
        ("a/**", "a/b", True),
        ("a/**/x/*.py", "a/b/c", True),
        ("a/*.py", "a", True),
        ("a/*.py", "a/b", False),
        ("a/*/c", "a/b", True),
        ("a/b", "a/b", False),
        ("b/**", "a", False),
        ("a/b/c", "a", True),
        ("**/" * 5000 + "b", "a/" * 40 + "a", True),
    ],
)
def test_folders_that_a_pattern_can_lead_into(pattern: str, folder: str, can: bool) -> None:
    assert enters(pattern, folder) is can


def test_reading(files: Workspace) -> None:
    assert files.read("src/cart.py") == "def total(prices):\n    return sum(prices)\n"
    assert files.read("src/../README.md") == "# Shop\n"
    assert files.read("src/cart.py", 2) == "(lines 2 to 3 of 3)\n    return sum(prices)\n"
    assert files.names() == [".github/workflows/ci.yml", "README.md", "src/cart.py", "src/user/name.py"]
    assert files.names("src/*") == ["src/cart.py"]
    assert files.search("sum") == (["src/cart.py:2: return sum(prices)"], 1, [])
    assert files.search("sum", "*.md") == ([], 0, [])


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
    found, count, _ = files.search("y")
    assert (len(found), count, found[0]) == (workspace.FOUND, 250, f"many.txt:1: {'y' * workspace.WIDEST}...")
    files.write("wide.txt", f"{'a' * 1000}here{'b' * 1000}")
    (line,), _, _ = files.search("here")
    assert line == f"wide.txt:1: ...{'a' * 100}here{'b' * 196}..."


def test_a_file_that_nobody_can_read(files: Workspace, monkeypatch: pytest.MonkeyPatch) -> None:
    read = Path.read_bytes

    def closed(path: Path) -> bytes:
        if path.name == "README.md":
            raise PermissionError(13, "Permission denied", str(path))
        return read(path)

    monkeypatch.setattr(Path, "read_bytes", closed)
    assert files.search("sum") == (["src/cart.py:2: return sum(prices)"], 1, ["README.md"])


def test_a_folder_that_nobody_can_open(files: Workspace, monkeypatch: pytest.MonkeyPatch) -> None:
    look = os.scandir

    def closed(path: str) -> object:
        if Path(path).name in ("user", "docs"):
            raise PermissionError(13, "Permission denied", path)
        return look(path)

    (files.folder / "docs").mkdir()
    monkeypatch.setattr(os, "scandir", closed)
    assert files.names() == [".github/workflows/ci.yml", "README.md", "docs/", "src/cart.py", "src/user/"]
    for pattern in ("src/**", "src/**/*.py"):
        assert files.search("sum", pattern) == (["src/cart.py:2: return sum(prices)"], 1, ["src/user/"])
    assert files.search("name", "src/user/*.py") == ([], 0, ["src/user/"])
    assert files.names("*.md") == ["README.md"] and files.names("src/*.py") == ["src/cart.py"]
    for path in ("src/**", "src/**/*.py"):
        assert Workspace(files.folder, [path]).names() == ["src/cart.py", "src/user/"]
    assert Workspace(files.folder, ["src/*.py"]).names() == ["src/cart.py"]
    assert files.only(["src/**"]).names() == ["src/cart.py", "src/user/"]
    assert files.only(["src/**"]).only(["src/*.py"]).names() == ["src/cart.py"]


def test_a_project_that_nobody_can_open(files: Workspace, monkeypatch: pytest.MonkeyPatch) -> None:
    def closed(path: str) -> object:
        raise PermissionError(13, "Permission denied", path)

    monkeypatch.setattr(os, "scandir", closed)
    with pytest.raises(PermissionError):
        files.names()


def test_what_is_outside_is_not_even_looked_at(files: Workspace, monkeypatch: pytest.MonkeyPatch) -> None:
    outside = ["//evil.example/share/x", "//./pipe/x", "../outside.txt"]
    if sys.platform == "win32":  # there, also through a link
        far = ["\\\\evil.example\\share\\x", "\\\\.\\pipe\\x", "\\\\?\\UNC\\evil.example\\share\\x"]
        with contextlib.suppress(OSError):  # not everyone may make links
            for number, path in enumerate(far):
                (files.folder / f"{number}.txt").symlink_to(path)
                outside.append(f"{number}.txt")
        outside += far
    looked: list[str] = []

    def watched(now: Callable[..., Any]) -> Callable[..., Any]:
        def look(path: object, *more: Any, **rest: Any) -> Any:
            looked.append(str(path))
            return now(path, *more, **rest)

        return look

    for place, name in ((os.path, "samefile"), (os, "readlink"), (os, "stat"), (os, "lstat"), (Path, "resolve")):
        monkeypatch.setattr(place, name, watched(getattr(place, name)))
    for path in outside:
        with pytest.raises(Refused, match="is not a file inside"):
            files.read(path)
    assert files.search("private", "*.txt")[0] == []
    monkeypatch.undo()
    assert looked and [path for path in looked if not path.startswith(str(files.folder))] == []


def test_a_project_with_two_names(tmp_path: Path) -> None:
    shop = tmp_path / "real/shop"
    (shop / "config/deep").mkdir(parents=True)
    for name in ("config/rules.toml", "config/held.txt", "config/plain.txt", "policy.toml", "config/policy.toml"):
        (shop / name).write_text("sum")
    try:
        (tmp_path / "home").symlink_to(tmp_path / "real", target_is_directory=True)
        (shop / "cognition.toml").symlink_to(tmp_path / "home/shop/config/rules.toml")
        (shop / ".env").symlink_to(Path("../../home/shop/config/held.txt"))
        (shop / "deep").symlink_to(Path("config/deep"), target_is_directory=True)
        (shop / "agent-policy.toml").symlink_to(Path("deep/../policy.toml"))  # the one in config, not the one beside it
    except OSError:
        pytest.skip("this system makes no links")
    for folder in (shop, tmp_path / "home/shop"):
        files = Workspace(folder)
        for path in ("config/rules.toml", "config/held.txt", "config/policy.toml"):
            with pytest.raises(Refused):
                files.read(path)
        assert files.names() == ["config/plain.txt", "policy.toml"]


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows has junctions")
def test_a_junction_leads_nowhere(files: Workspace) -> None:
    for name, goal in {"up": files.folder.parent, "same": files.folder / "src"}.items():
        subprocess.run(["cmd", "/c", "mklink", "/J", str(files.folder / name), str(goal)], check=True)
    assert [name for name in files.names() if name.startswith(("up", "same"))] == ["up"]  # as any link to outside
    with pytest.raises(Refused):
        files.read("up/outside.txt")
    assert files.read("same/cart.py") == files.read("src/cart.py")


def test_a_full_disk_costs_no_text(files: Workspace, monkeypatch: pytest.MonkeyPatch) -> None:
    write = Path.write_bytes

    def full(path: Path, data: bytes) -> int:
        write(path, data[:5])
        if len(data) > 10:
            raise OSError(28, "No space left on device", str(path))
        return write(path, data)

    monkeypatch.setattr(Path, "write_bytes", full)
    for path in ("README.md", "new.txt"):
        with pytest.raises(OSError, match="No space left"):
            files.write(path, "x" * 99)
    with pytest.raises(OSError, match="No space left"):
        files.replace("README.md", "Shop", "x" * 99)
    assert files.read("README.md") == "# Shop\n"
    assert files.names("*") == ["README.md"]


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
    ".envrc",
    "config/prod.env",
    "secrets.yaml",
    "certs/localhost:8443.key",  # a colon is a sign like others, except on Windows
    ".env:old",
    ".ssh/config",
    "infra/prod.tfvars",
    "infra/terraform.tfstate.backup",
    "infra/prod.auto.tfvars.json",
    ".env~",
    "#.env#",
    ".env~~",
    "##.env##",
    ".id_rsa.swp",
    "id_rsa.bak.1",
    "server.pem copy",
    "credentials.json - Copy (2)",
    "client_secret_1.json",
    "my-service-account.json",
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


@pytest.mark.parametrize(
    "path",
    [
        ".env.example",
        "example.env",
        "src/keys.py",
        "secrets.py",
        ".gitignore",
        "monkey.txt",
        "ssh/a.tf",
        "a.tfvars.example",
        "copy",
        "a.py~",
    ],
)
def test_what_only_looks_like_it(files: Workspace, path: str) -> None:
    files.write(path, "x")
    assert files.read(path) == "x"


def test_a_model_sees_only_what_its_vendor_may(files: Workspace) -> None:
    some = Workspace(files.folder, ["src/user/**", "*.md"])
    assert some.names() == ["README.md", "src/user/name.py"]
    assert some.search("sum") == ([], 0, [])
    assert some.read("README.md") == "# Shop\n"
    for path in ("src/cart.py", "src/user/../cart.py"):
        with pytest.raises(Refused, match=r"src/cart\.py may not be shown to this agent"):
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
    with pytest.raises(Impossible, match=r"in is a link to README\.md"):
        files.delete("in")
    assert files.read("in") == "# Shop\n"
    assert files.search("private") == ([], 0, ["gone", "loop", "out", "rules", "up"])
    assert not (files.folder.parent / "new.txt").exists()


def test_how_deep_a_file_can_be(files: Workspace) -> None:
    for number in (100, 101):
        folder = files.folder
        for _ in range(number):
            folder /= "a"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "b").write_text("x")
        except OSError:
            pytest.skip("this system has no such long paths")
    assert files.read("a/" * 100 + "b") == "x"
    assert files.names("a/**") == ["a/" * 100 + "b"]


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such rights")
def test_a_link_into_a_closed_folder(files: Workspace, monkeypatch: pytest.MonkeyPatch) -> None:
    (files.folder / "shut").symlink_to("src/user/name.py")
    look = os.stat

    def stat(path: Any, *more: Any, **named: Any) -> os.stat_result:
        if str(path).endswith("src/user/name.py"):
            raise PermissionError(13, "Permission denied", str(path))
        return look(path, *more, **named)

    monkeypatch.setattr(os, "stat", stat)
    assert "shut" in files.names()
    assert files.search("def") == (["src/cart.py:1: def total(prices):"], 1, ["shut", "src/user/name.py"])


def test_nobody_looks_where_a_link_leads(files: Workspace, monkeypatch: pytest.MonkeyPatch) -> None:
    try:
        for name, goal in {"in": "src", "far": "../elsewhere", ".venv": "../elsewhere", "file": "README.md"}.items():
            (files.folder / name).symlink_to(goal, target_is_directory=name != "file")
    except OSError:
        pytest.skip("this system makes no links")
    (files.folder.parent / "elsewhere").mkdir()
    look = os.scandir

    class Entry:
        def __init__(self, entry: Any) -> None:
            self.entry, self.name = entry, entry.name

        def __fspath__(self) -> str:
            return str(self.entry.path)

        def is_dir(self, *, follow_symlinks: bool = True) -> bool:
            assert not follow_symlinks, "Windows would call another machine"
            return bool(self.entry.is_dir(follow_symlinks=False))

    @contextlib.contextmanager
    def scandir(path: Any) -> Any:
        with look(path) as found:
            yield map(Entry, found)

    before = files.names()
    monkeypatch.setattr(os, "scandir", scandir)
    assert files.names() == before
    assert {"far", "file", "src/cart.py"} <= set(before) and not {"in", "in/cart.py", ".venv"} & set(before)


def test_a_way_back_hides_no_link(files: Workspace) -> None:
    try:
        (files.folder / "in").symlink_to(files.folder / "README.md")
        (files.folder / "loop").symlink_to(files.folder / "loop")
        (files.folder / "out").symlink_to(files.folder.parent / "outside.txt")
        (files.folder / "far").symlink_to(Path("src/../out"))
        (files.folder / "one").symlink_to(Path("loop/../two"))
        (files.folder / "two").symlink_to(Path("loop/../one"))
    except OSError:
        pytest.skip("this system makes no links")
    for path in ("in", "missing/../in", "in/../in", "loop/../in", "src/../in/"):
        with pytest.raises(Impossible, match=r"is a link to README\.md"):
            files.delete(path)
    for path in ("out", "loop/../out", "far", "loop/../far"):
        with pytest.raises(Refused, match="not a file inside"):
            files.read(path)
    with pytest.raises(Impossible):
        files.read("one")
    assert files.read("in") == "# Shop\n"


def test_rules_and_secrets_that_are_links(files: Workspace) -> None:
    (files.folder / "cognition.toml").unlink()
    (files.folder / ".env").unlink()
    (files.folder / "config/keys").mkdir(parents=True)
    for name in ("rules.toml", "plain.txt", "keys/dev.txt"):
        (files.folder / "config" / name).write_text("sum")
    try:
        (files.folder / "cognition.toml").symlink_to(Path("config/rules.toml"))
        (files.folder / "agent-policy.toml").symlink_to(Path("config/new.toml"))  # it leads to nothing yet
        (files.folder / ".agent-cognition").symlink_to(Path("config/keys"), target_is_directory=True)
        (files.folder / ".env").symlink_to(files.folder / ".env")
        (files.folder / "src/.env").symlink_to(files.folder / "README.md")
    except OSError:
        pytest.skip("this system makes no links")
    files = Workspace(files.folder)
    names = ["cognition.toml", "config/rules.toml", "config/Rules.toml", "agent-policy.toml", "config/new.toml"]
    for path in (*names, "config/keys/dev.txt", "config/keys", ".env", "src/.env", str(files.folder / "src/.env")):
        writes = (lambda one: files.write(one, "x"), lambda one: files.replace(one, "s", ""))
        for act in (files.read, files.delete, *writes):
            with pytest.raises(Refused, match=r"belongs to the rules|may hold a secret"):
                act(path)
    assert files.names("config/**") == ["config/plain.txt"]
    ruled = [name for name in ("rules.toml", "keys/dev.txt", "plain.txt") if files.fixed(f"config/{name}")]
    assert ruled == ["rules.toml", "keys/dev.txt"]  # also for what a command changed
    assert files.search("sum", "config/**") == (["config/plain.txt:1: sum"], 1, [])
    assert (files.folder / "config/rules.toml").read_text() == "sum" and not (files.folder / "config/new.toml").exists()


def test_rules_with_a_name_of_their_own(files: Workspace) -> None:
    (files.folder / "conf").mkdir()
    for name in ("agents.toml", "other.toml"):
        (files.folder / "conf" / name).write_text("")
    some = Workspace(files.folder, rules=[files.folder / "conf/agents.toml", files.folder.parent / "outside.txt"])
    for its in (some, some.only(["conf/**"])):
        assert its.names("conf/**") == ["conf/other.toml"]
        with pytest.raises(Refused, match="belongs to the rules"):
            its.write("conf/agents.toml", "x")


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
    ("held", "old", "new", "then"),
    [
        (b"one\r\ntwo\r\n", "one", "1\n2", b"1\r\n2\r\ntwo\r\n"),  # a part of one line becomes two
        (b"one\r\ntwo", "two", "2\n3", b"one\r\n2\r\n3"),
        (b"one\r\ntwo\nthree\n", "two", "2\n3", b"one\r\n2\n3\nthree\n"),  # as the line that it stands in
        (b"one\r\ntwo\nthree\n", "one\ntwo\nthree", "1", b"1\n"),
        (b"one\ntwo\n", "one\r\ntwo", "1\r\n2", b"1\n2\n"),
        (b"one", "one", "1\n2", b"1\n2"),
        (b"one\r\ntwo\r\n", "\ntwo", "\n2", b"one\r\n2\r\n"),
        (b"a.c\r\nabc\r\n", "a.c\n", "\\1\n", b"\\1\r\nabc\r\n"),  # no sign means more than itself
    ],
)
def test_new_lines_end_as_those_around_them(files: Workspace, held: bytes, old: str, new: str, then: bytes) -> None:
    (files.folder / "some.txt").write_bytes(held)
    files.replace("some.txt", old, new)
    assert (files.folder / "some.txt").read_bytes() == then


def test_a_search_counts_lines_as_reading_does(files: Workspace) -> None:
    (files.folder / "some.txt").write_bytes("a\x0cb\u2028c\r\nhere\n".encode())
    assert files.search("here") == (["some.txt:2: here"], 1, [])
    assert files.read("some.txt", 2) == "(lines 2 to 3 of 3)\nhere\n"


@pytest.mark.skipif(sys.platform != "linux", reason="its files can't have such a name")
def test_a_name_that_is_no_text(files: Workspace) -> None:
    (files.folder / "src" / os.fsdecode(b"x\xff.py")).write_text("sum")
    assert files.names("src/*") == ["src/cart.py"]
    assert files.search("sum", "src/*") == (["src/cart.py:2: return sum(prices)"], 1, ["src/x?.py"])


@pytest.mark.parametrize(
    ("old", "why"),
    [
        ("return 1", "is not in src/cart.py"),
        ("", "is not in"),
        ("prices", "is in src/cart.py 2 times, so take more"),
        ("0\n0", "is in src/cart.py 2 times"),
    ],
)
def test_a_text_that_can_not_be_replaced(files: Workspace, old: str, why: str) -> None:
    files.write("src/cart.py", files.read("src/cart.py") + "0\r\n0\r\n0\r\n")
    before = files.read("src/cart.py")
    with pytest.raises(Impossible, match=why):
        files.replace("src/cart.py", old, "x")
    assert files.read("src/cart.py") == before


def test_what_can_not_be_done(files: Workspace, monkeypatch: pytest.MonkeyPatch) -> None:
    (files.folder / "data.bin").write_bytes(b"\xff\xfe")
    (files.folder / "zero.bin").write_bytes(b"a\0b")
    for path in (
        "src",
        "no.txt",
        "data.bin",
        "zero.bin",
        "",
        "a\nb",
        "a\0b",
        "\ud800",
        "\udcff",
        "a/" * 2500,
        "a/" * 101 + "b",
        "a" * 256,
    ):
        with pytest.raises(Impossible):
            files.read(path)
    for path in ("src", ""):
        with pytest.raises(Impossible):
            files.write(path, "x")
    assert files.search("Shop") == (["README.md:1: # Shop"], 1, ["data.bin", "zero.bin"])
    with pytest.raises(Impossible, match="no file can hold"):
        files.write("README.md", "\ud800")
    assert files.read("README.md") == "# Shop\n"
    for text in ("", "a\nb"):
        with pytest.raises(Impossible):
            files.search(text)
    monkeypatch.setattr(workspace, "LARGEST", 5)
    with pytest.raises(Impossible, match="larger than 5 bytes"):
        files.read("README.md")
    assert files.search("Shop", "*.md") == ([], 0, ["README.md"])


@pytest.mark.skipif(sys.platform == "win32", reason="there are no such files")
def test_a_pipe_is_not_waited_for(files: Workspace) -> None:
    if sys.platform != "win32":
        os.mkfifo(files.folder / "pipe")
    with pytest.raises(Impossible):
        files.read("pipe")
    assert files.search("x")[1] == 1
