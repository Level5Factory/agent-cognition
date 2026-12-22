import subprocess
import sys

from agent_cognition import __version__


def test_version() -> None:
    done = subprocess.run([sys.executable, "-m", "agent_cognition", "--version"], capture_output=True, text=True)
    assert (done.returncode, done.stdout.strip()) == (0, __version__)
