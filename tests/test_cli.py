import re
import subprocess
import sys
from pathlib import Path

from agent_cognition import __version__


def test_version() -> None:
    done = subprocess.run([sys.executable, "-m", "agent_cognition", "--version"], capture_output=True, text=True)
    assert (done.returncode, done.stdout.strip()) == (0, __version__)


def test_the_guide_installs_this_version() -> None:
    text = (Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8")
    assert set(re.findall(r"agent-cognition@v([\d.]+)", text)) == {__version__}
