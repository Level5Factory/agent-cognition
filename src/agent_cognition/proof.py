"""Proving an agent's work with the checks of its project, before its run may end."""

from collections.abc import Sequence
from pathlib import Path

from agent_cognition import checks
from agent_cognition.checks import Check
from agent_cognition.points import Part, Say


class Proof(Part):
    """Runs the checks when the agent says that the goal is reached.  If one fails, the work is not done yet.

    What could not be checked is no reason for the agent to go on, because it can seldom change that.  The log says so,
    and so does the end of the run.
    """

    def __init__(self, chosen: Sequence[Check], folder: Path) -> None:
        self.checks = tuple(chosen)
        self.folder = folder

    def before_done(self) -> Say:
        if not self.checks:
            return Say()
        report = checks.run(self.checks, self.folder)
        self.log.add(checks.KIND, report.record())
        return Say(refuse=report.shown()) if report.answer == "fail" else Say()
