"""The command line."""

import argparse
from collections.abc import Sequence

from agent_cognition import __version__


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agent-cognition", description="Helps an AI agent to do better work.")
    parser.add_argument("--version", action="version", version=__version__)
    parser.parse_args(argv)
    parser.print_help()
    return 0
