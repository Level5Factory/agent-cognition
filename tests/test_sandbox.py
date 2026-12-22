import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from agent_cognition import actions, events, process, sandbox
from agent_cognition.actions import Change, Outcome, Toolbox
from agent_cognition.settings import SettingsError
from agent_cognition.snapshots import SnapshotError
from agent_cognition.workspace import Workspace

IMAGE = os.environ.get("SANDBOX_IMAGE")  # one with Python, which is on this machine
posix = pytest.mark.skipif(sys.platform == "win32", reason="Windows starts no script as a program")

# It stands in for docker: it runs the command in the folder that the container would see
STAND_IN = f"""#!{sys.executable}
import json, os, subprocess, sys
with open(os.environ["CALLS"], "a") as calls:
    calls.write(json.dumps(sys.argv[1:]) + "\\n")
if sys.argv[1] == "run":
    folder = next(one for one in sys.argv if one.startswith("--volume=")).split("=", 1)[1].split(":")[0]
    if "missing" in sys.argv:
        print("No such image")
        sys.exit(125)
    sys.exit(subprocess.run(sys.argv[sys.argv.index("any") + 1 :], cwd=folder).returncode)
"""


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for name, text in {
        "shop/a.csv": "1\n2\n",
        "shop/src/cart.py": "x = 1\n",
        "shop/.env": "PASSWORD=1",
        "shop/.gitignore": "data/\n",
        "shop/data/d.txt": "d",
        "docker": STAND_IN,
    }.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    (tmp_path / "docker").chmod(0o755)
    monkeypatch.setenv("CALLS", str(tmp_path / "calls"))
    (tmp_path / "temporary").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "temporary"))
    return tmp_path / "shop"


def toolbox(folder: Path, allowed: Change = "undoable", **more: Any) -> Toolbox:
    about = {"image": "any", "run": [sys.executable, "-"], "description": "Runs Python.", **more}
    about = {"program": str(folder.parent / "docker"), **about}
    lines = "\n".join(f"{name} = {json.dumps(held)}" for name, held in about.items())
    (folder / "cognition.toml").write_text(
        f"[scripts.look]\n{lines}\n[scripts.edit]\n{lines}\nchanges = 'undoable'\n", encoding="utf-8"
    )
    return Toolbox(Workspace(folder), sandbox.load(folder / "cognition.toml"), allowed)


def ran(box: Toolbox, tool: str, script: str) -> Outcome:
    return box.act(box.action({"tool": tool, "script": script}))


def held(folder: Path) -> dict[str, str]:
    parts = (path for path in folder.rglob("*") if path.is_file() and ".agent-cognition" not in path.parts)
    return {path.relative_to(folder).as_posix(): path.read_text() for path in parts}


def test_what_the_container_is_told(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    told: list[Sequence[str]] = []

    def run(command: Sequence[str], *_: Any, **__: Any) -> process.End:
        told.append(command)
        return process.End(0, "exit code 0")

    monkeypatch.setattr(process, "run", run)
    monkeypatch.setattr(process, "find", lambda name, folder: f"/bin/{Path(name).name}")
    box = toolbox(folder, memory="512m")
    for tool, end in (("look", ":/project:ro,z"), ("edit", ":/project:z")):
        assert ran(box, tool, "").answer == "done"
        command = told.pop()
        assert command[:2] == ["/bin/docker", "run"]
        for flag in ("--network=none", "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges"):
            assert flag in command
        for flag in ("--rm", "--pull=never", "--memory=512m", "--memory-swap=512m"):
            assert flag in command
        for flag in ("--env=HTTPS_PROXY=", "--env=https_proxy=", "--env=NO_PROXY=", "--env=no_proxy="):
            assert flag in command
        assert next(one for one in command if one.startswith("--volume=")).endswith(end)
        assert str(folder) not in " ".join(command)
        assert command[-3:] == ["any", sys.executable, "-"]
        assert "--userns=keep-id" not in command
        if sys.platform == "win32" or os.getuid() == 0:
            assert "--user=65534:65534" in command
        else:
            assert f"--user={os.getuid()}:{os.getgid()}" in command
    if sys.platform != "win32" and os.getuid() != 0:
        ran(toolbox(folder, program="podman"), "look", "")
        assert "--userns=keep-id" in told.pop()


def test_a_script_that_only_looks_is_offered_first(folder: Path) -> None:
    asked = toolbox(folder, "nothing").contract().asks()
    assert "look" in asked and "edit" not in asked and "it can't change them" in asked


@posix
@pytest.mark.parametrize("wrong", ["os.remove('a.csv')", "open('a.csv', 'a').write('3')", "open('b.csv', 'w')"])
def test_a_script_changes_all_that_it_may_or_nothing(folder: Path, wrong: str) -> None:
    box = toolbox(folder)
    box.workspace = box.workspace.only(change=["src/**"])
    before = held(folder)
    outcome = ran(box, "edit", f"import os; open('src/cart.py', 'w').write('x = 2'); {wrong}")
    assert (outcome.answer, "nothing was changed: " in outcome.text) == ("refused", True), outcome.text
    assert held(folder) == before
    assert ran(box, "edit", "open('src/cart.py', 'w').write('x = 2')").changed == ["src/cart.py"]


@posix
def test_a_script_sees_only_what_the_agent_may_see(folder: Path) -> None:
    (folder / "out").symlink_to(folder.parent / "docker")
    text = "import os; print(sorted(os.path.join(f, n) for f, _, names in os.walk('.') for n in names))"
    outcome = ran(toolbox(folder), "look", text)
    assert outcome.text == "exit code 0\n['./.gitignore', './a.csv', './data/d.txt', './src/cart.py']"


@posix
def test_what_a_script_could_not_see_is_told(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    copy, look, box = shutil.copyfile, os.scandir, toolbox(folder)

    def closed_file(old: Path, new: Path) -> object:
        if old.name == "a.csv":
            raise PermissionError(13, "Permission denied", str(old))
        return copy(old, new)

    def closed_folder(path: str | Path | int) -> object:
        if str(path) == str(folder / "data"):  # also asked about folders by their number
            raise PermissionError(13, "Permission denied", str(path))
        return look(path)

    monkeypatch.setattr(shutil, "copyfile", closed_file)
    monkeypatch.setattr(os, "scandir", closed_folder)
    note = "(the script did not have these, because they are closed: a.csv, data/)"
    assert ran(box, "look", "print(1)").text == f"exit code 0\n1\n{note}"
    assert ran(box, "look", "raise SystemExit(3)").text == f"exit code 3\n{note}"
    assert ran(box, "edit", "print(1)").text.startswith("exit code 0")


@posix
@pytest.mark.skipif(sys.platform != "win32" and os.geteuid() == 0, reason="no folder is closed to this account")
def test_a_folder_that_only_tells_its_names(folder: Path) -> None:
    (folder / "data").chmod(0o444)
    outcome = ran(toolbox(folder), "look", "import os; print(os.path.exists('data'))")
    assert outcome.text.endswith("(the script did not have these, because they are closed: data/d.txt)")


@posix
def test_what_a_script_changes(folder: Path) -> None:
    first, box = held(folder), toolbox(folder)
    script = """
import os
open("a.csv", "a").write("3\\n")
open("data/new.txt", "w").write("new")
os.remove("src/cart.py")
os.rmdir("src")
open("data/d.txt", "w").write("e")
print("ä")
"""
    assert ran(box, "look", script).after is None and held(folder)["a.csv"] == "1\n2\n"
    os.utime(folder / ".gitignore", (1, 1))
    outcome = ran(box, "edit", script)
    assert (outcome.answer, outcome.text) == ("done", "exit code 0\nä")
    assert (folder / ".gitignore").stat().st_mtime == 1  # what a script leaves alone is not written
    assert outcome.changed == ["a.csv", "data/d.txt", "data/new.txt", "src/cart.py"]
    now = held(folder)
    assert (now["a.csv"], now["data/d.txt"], now["data/new.txt"], "src/cart.py" in now) == (
        "1\n2\n3\n",
        "e",
        "new",
        False,
    )
    assert outcome.before
    box.undo(outcome.before)
    assert {**held(folder), "cognition.toml": ""} == {**first, "cognition.toml": ""}


@posix
def test_a_file_that_becomes_a_folder(folder: Path) -> None:
    script = "import os; os.remove('a.csv'); os.mkdir('a.csv'); open('a.csv/x', 'w').write('y')"
    assert ran(toolbox(folder), "edit", script).answer == "done"
    assert held(folder)["a.csv/x"] == "y"


@posix
def test_a_folder_that_becomes_a_file(folder: Path) -> None:
    script = "import shutil; shutil.rmtree('src'); open('src', 'w').write('y')"
    box = toolbox(folder)
    outcome = ran(box, "edit", script)
    assert (outcome.answer, held(folder)["src"]) == ("done", "y")
    assert outcome.before and box.undo(outcome.before)
    (folder / "src/.env").write_text("PASSWORD=1")
    outcome = ran(box, "edit", script)
    assert outcome.text.startswith("nothing was changed: src is a folder with files that the script did not have")
    assert held(folder)["src/cart.py"] == "x = 1\n"


@posix
def test_what_others_fill_is_not_kept(folder: Path) -> None:
    script = """
import os
for name in ("src/__pycache__", ".cache/deep", "src/new"):
    os.makedirs(name)
    open(name + "/x", "w").write("x")
"""
    outcome = ran(toolbox(folder), "edit", script)
    assert outcome.text == "exit code 0\n(what it wrote to these folders was not kept: .cache, src/__pycache__)"
    assert outcome.changed == ["src/new/x"] and not (folder / ".cache").exists()


@posix
def test_a_model_that_may_see_some_files(folder: Path) -> None:
    toolbox(folder)
    tools = sandbox.load(folder / "cognition.toml")
    box = Toolbox(Workspace(folder, ["src/*.py"]), tools, "undoable")
    assert ran(box, "edit", "print(1)").text == "exit code 0\n1"
    script = "open('src/cart.py', 'a').write('y = 2'); open('src/new.py', 'w').write('z')"
    outcome = ran(box, "edit", script)
    assert (outcome.answer, outcome.changed) == ("done", ["src/cart.py", "src/new.py"])
    outcome = ran(box, "edit", "open('src/notes.txt', 'w').write('z')")
    assert outcome.text.startswith("nothing was changed: src/notes.txt may not be shown to this agent")
    outcome = ran(box, "edit", "import os; os.mkdir('a.csv'); os.rename('src/cart.py', 'a.csv/x.py')")
    assert outcome.text.startswith("nothing was changed: a.csv/x.py may not be shown to this agent")
    outcome = ran(
        Toolbox(Workspace(folder, ["**/*.py"]), tools, "undoable"),
        "edit",
        "import os; os.mkdir('a.csv'); os.rename('src/cart.py', 'a.csv/x.py')",
    )
    assert outcome.text.startswith("nothing was changed: a.csv is a file that the script did not have")
    assert (folder / "src/cart.py").exists()


@posix
def test_what_others_change_while_a_script_runs_is_not_lost(folder: Path) -> None:
    box = toolbox(folder)
    other = f"import os; there = {str(folder)!r}; open(there + '/a.csv', 'w').write('theirs')\n"
    outcome = ran(box, "edit", other + "open('b.csv', 'w').write('mine')")
    assert (outcome.answer, held(folder)["a.csv"], held(folder)["b.csv"]) == ("done", "theirs", "mine")
    lost = "nothing was changed: somebody else changed a.csv while the script ran\nexit code 0"
    (folder / "a.csv").write_text("1")
    for script in ("open('a.csv', 'w').write('mine')", "os.remove('a.csv')", "os.remove('a.csv'); os.mkdir('a.csv')"):
        (folder / "a.csv").write_text("1")
        outcome = ran(box, "edit", other + script)
        assert (outcome.answer, outcome.text, held(folder)["a.csv"]) == ("refused", lost, "theirs")
    new = other.replace("a.csv", "new.csv") + "open('new.csv', 'w').write('mine')"
    said = "nothing was changed: new.csv is there already, but the script did not have it\nexit code 0"
    assert ran(box, "edit", new).text == said
    assert held(folder)["new.csv"] == "theirs"


@posix
def test_what_others_change_where_a_script_may_not_is_left_alone(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    box = toolbox(folder)
    box.workspace = box.workspace.only(change=["src/**"])
    other = f"import os; there = {str(folder)!r}\n" + "".join(
        f"open(there + '/{name}', 'w').write('theirs')\n" for name in ("a.csv", ".env", "cognition.toml")
    )
    outcome = ran(box, "edit", other + "open('src/cart.py', 'w').write('mine')")
    assert (outcome.answer, outcome.changed) == ("done", [".env", "a.csv", "cognition.toml", "src/cart.py"])
    assert [held(folder)[name] for name in outcome.changed] == ["theirs", "theirs", "theirs", "mine"]
    (folder / "a.csv").write_text("1")
    outcome = ran(box, "edit", other + "open('data/d.txt', 'w').write('mine')")  # refused, and nothing else happens
    assert (outcome.answer, held(folder)["a.csv"], held(folder)["data/d.txt"]) == ("refused", "theirs", "d")

    def fails(*_: Any) -> None:
        raise SnapshotError("a file can't be read")

    monkeypatch.setattr(box.copies, "take_again", fails)
    outcome = ran(box, "edit", other + "open('src/cart.py', 'w').write('again')")
    assert (outcome.answer, held(folder)["src/cart.py"], outcome.after) == ("done", "again", None)
    assert outcome.text.endswith("(which files it changed is not known: a file can't be read)")


@posix
def test_a_change_through_a_link_can_be_undone(folder: Path) -> None:
    (folder / ".gitignore").write_text(".local/\n")
    (folder / ".local").mkdir()
    (folder / ".local/conf.json").write_text("old")
    (folder / "conf.json").symlink_to(".local/conf.json")
    (folder / "same.csv").symlink_to("a.csv")
    box = toolbox(folder)
    outcome = ran(box, "edit", "open('conf.json', 'w').write('new')")
    assert (outcome.answer, outcome.changed) == ("done", [".local/conf.json"]) and outcome.before
    assert (folder / "conf.json").is_symlink() and (folder / ".local/conf.json").read_text() == "new"
    box.undo(outcome.before)
    assert (folder / ".local/conf.json").read_text() == "old"
    assert ran(box, "edit", "open('same.csv', 'w').write('x')").changed == ["a.csv"]
    outcome = ran(box, "edit", "open('same.csv', 'w').write('y'); open('a.csv', 'w').write('z')")
    assert outcome.text == (
        "nothing was changed: same.csv and another name lead to one file, and the script changed them in two ways\n"
        "exit code 0"
    )
    assert (folder / "a.csv").read_text() == "x"


@posix
@pytest.mark.parametrize("tool", ["look", "edit"])
@pytest.mark.parametrize("name", ["d", "d" * 200])  # deeper than functions can call themselves, or than a path can be
def test_folders_that_are_nested_too_deep(folder: Path, tool: str, name: str) -> None:
    script = f"import os\nfor _ in range(1100): os.mkdir({name!r}); os.chdir({name!r})\nopen('x', 'w')"
    outcome = ran(toolbox(folder), tool, script)
    if tool == "edit":
        assert outcome.answer == "failed" and outcome.text.startswith("nothing was changed: ")
        assert outcome.after == outcome.before
    else:
        assert outcome.text == "exit code 0"
    assert not list((folder.parent / "temporary").iterdir())


@posix
def test_a_copy_is_deleted_whatever_is_in_it(folder: Path) -> None:
    outside = folder.parent / "outside"
    outside.mkdir()
    (outside / "x").write_text("mine")
    (outside / "x").chmod(0o640)
    outside.chmod(0o750)
    script = f"""
import os
os.makedirs("one/two/three")
for name in ("", "/x"):
    os.symlink({str(outside)!r} + name, "one/two/link" + name.strip("/"))
os.mkfifo("one/pipe")
open("one/two/x", "w")
for name in ("one/two/x", "one/two/three", "one/two", "one", "."):
    os.chmod(name, 0)
"""
    assert ran(toolbox(folder), "look", script).answer == "done"
    assert not list((folder.parent / "temporary").iterdir())
    assert [place.stat().st_mode & 0o777 for place in (outside, outside / "x")] == [0o750, 0o640]
    assert (outside / "x").read_text() == "mine"


@posix
def test_a_script_that_leaves_very_many_files(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sandbox, "MOST", 6)  # the folders src and data count too
    box = toolbox(folder)
    assert ran(box, "edit", "for n in range(4): open(f'{n}', 'w')").answer == "done"
    outcome = ran(box, "edit", "for n in range(4, 9): open(f'{n}', 'w')")
    assert outcome.text.startswith("nothing was changed: the script left more than 6 new files and folders")


@posix
def test_a_link_to_a_folder_is_not_replaced(folder: Path) -> None:
    (folder / "in").symlink_to("src")
    box, first = toolbox(folder), held(folder)
    why = "leads elsewhere in the project, through a link that the script did not have"
    assert ran(box, "edit", "open('in', 'w').write('x')").text.startswith(f"nothing was changed: in {why}")
    for name in ("cart.py", "new"):
        outcome = ran(box, "edit", f"import os; os.mkdir('in'); open('in/{name}', 'w').write('x')")
        assert outcome.text.startswith(f"nothing was changed: in/{name} {why}")
    assert held(folder) == first


@posix
def test_no_change_goes_where_no_copy_is_kept(folder: Path) -> None:
    (folder / ".gitignore").write_text(".local/\n")
    for name in (".local", "node_modules/a", "empty"):
        (folder / name).mkdir(parents=True)
    (folder / "one").symlink_to(".local")
    (folder / "two").symlink_to("node_modules/a")
    subprocess.run(["git", "init", "-q", str(folder / "empty")], check=True)
    box = toolbox(folder)
    for name, why in {"one": "leads elsewhere", "two": "leads elsewhere", "empty": "is a repository inside"}.items():
        outcome = ran(box, "edit", f"import os; os.mkdir({name!r}); open('{name}/new', 'w').write('x')")
        assert outcome.answer == "refused" and why in outcome.text and not list(folder.rglob("new"))


@posix
def test_a_file_outside_does_not_count(
    folder: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside = tmp_path_factory.mktemp("outside") / "large"
    outside.write_bytes(b"1" * 2000)
    (folder / "out").symlink_to(outside)
    monkeypatch.setattr(sandbox, "LARGEST", 1000)
    look, seen = os.stat, []

    def stat(path: Any, *more: Any, **named: Any) -> os.stat_result:
        seen.append(path)
        return look(path, *more, **named)

    monkeypatch.setattr(os, "stat", stat)
    outcome = ran(toolbox(folder), "edit", "import os; print(os.path.exists('out'))")
    assert outcome.text == "exit code 0\nFalse"
    assert seen and folder / "out" not in {Path(path) for path in seen if not isinstance(path, int)}


@posix
def test_a_folder_with_other_letters(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (folder / "Node_Modules").mkdir()
    look, box = os.listdir, toolbox(folder)  # on a Mac, both names lead to one folder, which is listed as it was made
    monkeypatch.setattr(os, "listdir", lambda place: [name.replace("N", "n") for name in look(place)])
    outcome = ran(box, "edit", "import os; os.mkdir('Node_Modules'); open('Node_Modules/x', 'w'); open('new', 'w')")
    assert outcome.text.startswith("nothing was changed: Node_Modules is a folder that is there already, but its name")
    assert outcome.answer == "refused" and look(folder / "Node_Modules") == [] and not (folder / "new").exists()
    assert ran(box, "edit", "import os; os.mkdir('New'); open('New/x', 'w')").changed == ["New/x"]


@posix
def test_a_name_that_is_no_text_can_be_shown(folder: Path) -> None:
    log = events.Writer(folder / ".agent-cognition/log.jsonl")
    box, script = toolbox(folder), "import os; os.mkdir(b'.\\xff'); open(b'.\\xff/x', 'w')"
    outcome = box.act(box.action({"tool": "edit", "script": script}), log)
    assert outcome.text == "exit code 0\n(what it wrote to these folders was not kept: .?)"
    assert events.read(log.path).events[-1].data["text"] == outcome.text


@posix
def test_a_large_file_can_go(folder: Path) -> None:
    (folder / "data/large").write_bytes(b"1" * 2_000_000)
    box = toolbox(folder)
    outcome = ran(box, "edit", "import os; os.remove('data/large')")
    assert (outcome.answer, outcome.changed) == ("done", ["data/large"]) and outcome.before
    assert box.undo(outcome.before) == ["data/large"] and (folder / "data/large").exists()


@posix
def test_a_disk_that_is_full_halfway(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    put, box = Workspace.put, toolbox(folder)

    def full(files: Workspace, name: str, held: bytes) -> None:
        if name == "b":
            raise OSError(28, "No space left on device", str(folder / name))
        put(files, name, held)

    monkeypatch.setattr(Workspace, "put", full)
    outcome = ran(box, "edit", "for name in 'ab': open(name, 'w').write('x')")
    assert (outcome.answer, outcome.text) == (
        "failed",
        "only a part of what it changed was kept: No space left on device\nexit code 0",
    )
    assert outcome.changed == ["a"]


@posix
def test_a_script_deletes_no_link(folder: Path) -> None:
    (folder / "in").symlink_to("a.csv")
    box, first = toolbox(folder), held(folder)
    outcome = ran(box, "edit", "import os; os.remove('in'); os.remove('data/d.txt')")
    assert (outcome.answer, outcome.text) == (
        "refused",
        "nothing was changed: in is a link, and a link can't be deleted\nexit code 0",
    )
    assert held(folder) == first


@posix
@pytest.mark.parametrize(
    ("script", "answer", "why"),
    [
        ("raise SystemExit(3)", "failed", "exit code 3"),
        ("raise SystemExit(137)", "failed", "more memory than 1g"),
        ("open('cognition.toml', 'w').write('x')", "refused", "belongs to the rules"),
        ("open('.env', 'w').write('x')", "refused", "may hold a secret"),
        ("open('src/.git', 'w').write('gitdir: /x')", "refused", "belongs to the rules"),
        ("import os; os.symlink('a.csv', b'\\xff')", "refused", "made ?, which is neither a file nor a folder"),
        ("raise SystemExit(125)", "failed", "exit code 125"),
        ("open(b'\\xff', 'w').write('x')", "failed", "a sign that no path has"),
        ("print('Text' * 2); open('.env', 'w').write('x')", "refused", "\nexit code 0\nTextText"),
        ("import os; os.makedirs('d/' * 101); open('d/' * 101 + 'x', 'w')", "failed", "more than 100 folders"),
        ("import os; os.symlink('/etc/passwd', 'link')", "refused", "link, which is neither a file nor a folder"),
        ("import os; os.symlink('/etc', 'link')", "refused", "link, which is neither a file nor a folder"),
        ("import os; os.mkfifo('pipe')", "refused", "pipe, which is neither a file nor a folder"),
        ("open('big', 'wb').truncate(300_000_000)", "refused", "more than 200000000 bytes"),
        ("import time; time.sleep(60)", "failed", "stopped after 2 seconds"),
    ],
)
def test_nothing_is_changed_if_a_script_goes_wrong(folder: Path, script: str, answer: str, why: str) -> None:
    box = toolbox(folder, timeout=2)
    first = held(folder)
    outcome = ran(box, "edit", f"open('a.csv', 'w').write('bad')\n{script}")
    assert (outcome.answer, why in outcome.text, outcome.after) == (answer, True, outcome.before)
    assert outcome.text.startswith("nothing was changed: ") is ("exit code 0" in outcome.text)
    assert held(folder) == first


@posix
@pytest.mark.skipif(sys.platform != "win32" and os.geteuid() == 0, reason="no folder is closed to this account")
def test_a_folder_that_a_script_closed(folder: Path) -> None:
    outcome = ran(toolbox(folder), "edit", "import os; os.chmod('src', 0)")
    assert (outcome.answer, outcome.after) == ("failed", outcome.before)


@posix
@pytest.mark.skipif(sys.platform != "win32" and os.geteuid() == 0, reason="no folder is closed to this account")
def test_a_folder_that_nobody_can_list(folder: Path) -> None:
    (folder / "data").chmod(0o300)  # a new file there would be in no copy
    outcome = ran(toolbox(folder), "edit", "import os; os.mkdir('data'); open('data/new', 'w')")
    assert outcome.text.startswith("nothing was changed: ") and not (folder / "data/new").exists()
    (folder / "data").chmod(0o700)


@posix
def test_a_container_that_runs_too_long_is_removed(folder: Path) -> None:
    ran(toolbox(folder, timeout=1), "look", "import time; time.sleep(60)")
    first, second = map(json.loads, (folder.parent / "calls").read_text().splitlines())
    assert second == ["rm", "--force", next(one for one in first if one.startswith("--name=")).removeprefix("--name=")]


@posix
@pytest.mark.parametrize(
    ("then", "said"),
    [
        ("sys.exit(1)", True),
        ("time.sleep(60)", True),
        ("print('Error: No such container: x', file=sys.stderr); sys.exit(1)", False),
    ],
)
def test_a_container_that_can_not_be_removed(
    folder: Path, monkeypatch: pytest.MonkeyPatch, then: str, said: bool
) -> None:
    (folder.parent / "docker").write_text(STAND_IN + f"else:\n    import time\n    {then}\n")
    monkeypatch.setattr(sandbox, "REMOVAL", 1)
    outcome = ran(toolbox(folder, timeout=1), "look", "import time; time.sleep(60)")
    assert outcome.answer == "failed" and "stopped after 1 seconds" in outcome.text
    assert ("could not be removed, so it may still run, and its files stay" in outcome.text) is said
    left = [place.name for place in (folder.parent / "temporary").iterdir()]
    assert all(name in outcome.text for name in left) and len(left) == said


@posix
def test_a_container_that_can_not_start(folder: Path) -> None:
    outcome = ran(toolbox(folder, image="missing"), "look", "")
    text = "exit code 125\nNo such image\n(the container itself probably did not start)"
    assert (outcome.answer, outcome.text) == ("failed", text)
    outcome = ran(toolbox(folder, program="no-such-program"), "look", "")
    assert outcome.text == "scripts need 'no-such-program', which is not here"


def test_too_much_to_copy(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sandbox, "LARGEST", 10)
    monkeypatch.setattr(process, "find", lambda name, folder: "docker")
    assert "too much to copy" in ran(toolbox(folder), "look", "").text


@pytest.mark.parametrize(
    ("more", "why"),
    [
        ({"image": "--privileged"}, "image"),
        ({"memory": "all"}, "memory"),
        ({"network": "host"}, "network"),
    ],
)
def test_a_mistake_in_the_settings(folder: Path, more: dict[str, Any], why: str) -> None:
    with pytest.raises(SettingsError, match=why):
        toolbox(folder, **more)


def test_no_script_may_change_something_for_good(tmp_path: Path) -> None:
    text = "[scripts.x]\nimage = 'x'\nrun = ['x']\ndescription = 'X.'\nchanges = 'permanent'"
    (tmp_path / "cognition.toml").write_text(text)
    with pytest.raises(SettingsError, match='"permanent" is not one of'):
        sandbox.load(tmp_path / "cognition.toml")


def test_two_tools_with_one_name(folder: Path) -> None:
    with pytest.raises(SettingsError, match="two tools have the name 'list'"):
        Toolbox(Workspace(folder), [*actions.LOOKING, *actions.LOOKING])


@pytest.mark.skipif(not IMAGE, reason="SANDBOX_IMAGE names no image")
@pytest.mark.parametrize(
    ("script", "why"),
    [
        ("import urllib.request as web; web.urlopen('http://1.1.1.1', timeout=5)", "unreachable"),
        ("open('/etc/x', 'w')", "Read-only file system"),
        ("open('a.csv', 'w')", "Read-only file system"),
        ("print(len('x' * 2 * 10**9))", "more memory than 1g"),
    ],
)
def test_a_real_container_keeps_a_script_in(folder: Path, script: str, why: str) -> None:
    box = toolbox(folder, program="docker", image=IMAGE, run=["python3", "-"])
    outcome = ran(box, "look", script)
    assert (outcome.answer, why in outcome.text) == ("failed", True), outcome.text


@pytest.mark.skipif(not IMAGE, reason="SANDBOX_IMAGE names no image")
def test_a_real_container_does_its_work(folder: Path) -> None:
    box = toolbox(folder, program="docker", image=IMAGE, run=["python3", "-"], timeout=5)
    outcome = ran(box, "edit", "open('sum', 'w').write(str(sum(map(int, open('a.csv')))))")
    assert (outcome.answer, outcome.changed, (folder / "sum").read_text()) == ("done", ["sum"], "3")
    said = ran(box, "look", "import socket\nprint('in', socket.gethostname(), flush=True)\nwhile True: pass").text
    assert "stopped after 5 seconds" in said
    container = said.split("in ")[-1]
    left = subprocess.run(["docker", "ps", "-a", "--filter", f"id={container}", "-q"], capture_output=True)
    assert (len(container), left.stdout) == (12, b"")
