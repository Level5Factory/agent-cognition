"""Gives an agent what agent-memory finds for its task, at the end of what it reads.  For `agents.toml`:

run = ["python", "{here}/with_memory.py", "{memory}", "VENDOR", "the", "command", "of", "the", "agent"]

VENDOR is the one that makes the agent's model, or `here` for a model on this machine.  The command `agent-memory` must
be installed: https://github.com/Level5Factory/agent-memory

The exit code is that of the agent, or 70 if it could not be started or had no memory.  Leave that one out of `gave_up`.
"""

import subprocess
import sys

BROKEN = 70
BEFORE = "What this project decided or tried before, as far as it was found. It may not fit, or be out of date:"


def main() -> int:
    memory, vendor, *command = sys.argv[1:]
    task = sys.stdin.buffer.read().decode("utf-8")
    reader = ["--here"] if vendor == "here" else ["--vendor", vendor]
    recall = ["agent-memory", "recall", "--project", memory, *reader, "--text", "--", task]
    try:
        found = subprocess.run(recall, stdout=subprocess.PIPE, encoding="utf-8", check=True).stdout
        text = f"{task}\n{BEFORE}\n\n{found}"
        return subprocess.run(command, input=text, encoding="utf-8", check=False).returncode
    except (OSError, ValueError, subprocess.CalledProcessError) as error:  # or what was found is no UTF-8
        print(f"the agent was not tried: {error}", file=sys.stderr)
        return BROKEN


if __name__ == "__main__":
    sys.exit(main())
