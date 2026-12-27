"""The package keeps the promises of docs/ARCHITECTURE.md: it installs nothing, starts nothing, and keeps its layers."""

import ast
import subprocess
import sys
from pathlib import Path

import pytest

SOURCE = Path(__file__).parent.parent / "src" / "agent_cognition"
PACKAGE = "agent_cognition"
# Each part may import the parts before it.  This is the table under "Layers" in the architecture.
LAYERS = [
    "pattern",
    "schema",
    "events",
    "contract",
    "settings",
    "policy",
    "models",
    "probe",
    "files",
    "programs",
    "process",
    "workspace",
    "snapshots",
    "actions",
    "sandbox",
    "points",
    "governor",
    "roles",
    "checks",
    "proof",
    "again",
    "mcp",
    "hooks",
    "loop",
    "history",
    "chance",
    "measure",
    "bench",
    "usage",
    "cli",
    "__main__",
]

STARTS_NOTHING = """
import _thread, sys
seen = []

def watch(event, args):
    if event.startswith(("socket.", "subprocess.", "os.fork", "os.posix_spawn", "os.spawn", "os.system", "_thread.")):
        seen.append(event)

def start(*args, original=_thread.start_new_thread):  # Python 3.11 has no event for a new thread
    seen.append("thread")
    return original(*args)

_thread.start_new_thread = start
sys.addaudithook(watch)
{code}
sys.exit(", ".join(seen) or 0)
"""


def imported(tree: ast.AST) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "write imports in full, so that this test can read them"
            assert node.module
            names |= {f"{node.module}.{alias.name}" for alias in node.names}
    return names


def problems(part: str, code: str) -> list[str]:
    found = []
    for name in sorted(imported(ast.parse(code))):
        top, _, rest = name.partition(".")
        other = rest.partition(".")[0]
        if top != PACKAGE:
            if top not in sys.stdlib_module_names:
                found.append(f"{part} imports {name}, which is not in the standard library")
        elif other in LAYERS and LAYERS.index(other) >= LAYERS.index(part):
            found.append(f"{part} imports {other}, which is not below it")
    return found


def test_every_part_has_a_layer() -> None:
    assert {path.stem for path in SOURCE.glob("*.py")} - {"__init__"} <= set(LAYERS)
    assert {path.parent for path in SOURCE.rglob("*.py")} == {SOURCE}


@pytest.mark.parametrize("path", sorted(SOURCE.glob("*.py")), ids=lambda path: path.stem)
def test_imports(path: Path) -> None:
    code = path.read_text(encoding="utf-8")
    if path.stem == "__init__":
        assert imported(ast.parse(code)) == set()
    else:
        assert problems(path.stem, code) == []


@pytest.mark.parametrize(
    ("part", "code"),
    [
        ("checks", "import requests"),
        ("checks", "def later():\n    from yaml import load"),
        ("events", "from agent_cognition import checks"),
        ("schema", "import agent_cognition.events"),
        ("events", "from agent_cognition.cli import main"),
    ],
)
def test_a_wrong_import_is_found(part: str, code: str) -> None:
    assert len(problems(part, code)) == 1


def run(code: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-c", STARTS_NOTHING.format(code=code)], capture_output=True, text=True)


def test_importing_starts_nothing() -> None:
    names = [f"{PACKAGE}.{path.stem}" for path in SOURCE.glob("*.py") if not path.stem.startswith("__")]
    done = run(f"import {', '.join(names)}")
    assert (done.returncode, done.stderr) == (0, "")


@pytest.mark.parametrize(
    "code",
    [
        "import threading; threading.Thread(target=int).start()",
        "import subprocess; subprocess.run([sys.executable, '-c', ''])",
        "import socket; socket.socket().close()",
    ],
)
def test_a_start_is_noticed(code: str) -> None:
    assert run(code).returncode == 1
