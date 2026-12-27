"""Beginning anew when an attempt has failed: the files go back, and the model starts without what it said before.

A model that goes on after a failure keeps its first idea in sight, right or wrong.  Whether a fresh start solves more
differs from model to model, so it is off unless the settings name `attempts`.
"""

import json
from dataclasses import dataclass
from pathlib import Path

from agent_cognition import actions, checks, schema
from agent_cognition.actions import Toolbox
from agent_cognition.events import Event
from agent_cognition.governor import Governor
from agent_cognition.points import AGAIN, Part, Say
from agent_cognition.proof import ChangedTests
from agent_cognition.settings import SettingsError, read, table
from agent_cognition.snapshots import SnapshotError, content

START = "as at the start"  # what names those files
SHAPE = {
    "type": "object",
    "additionalProperties": False,
    "required": ["most"],
    "properties": {
        "most": {"type": "integer", "minimum": 1},
        "checks": {"type": "integer", "minimum": 1},
        "tell": {"enum": ["report", "nothing"]},
    },
}


@dataclass(frozen=True)
class Attempts:
    """How often a run may begin, and when an attempt has failed."""

    most: int
    checks: int = 2  # the attempt ends when the checks have failed so often in it
    tell: str = "report"  # what the next one is told of it


def load(path: Path) -> Attempts | None:
    """Read `attempts` from a settings file.  None if it does not name them."""
    if "attempts" not in read(path):
        return None
    held = table(path, "attempts")
    try:
        json.dumps(held, allow_nan=False)
        wrong = schema.problems(held, SHAPE)
    except (TypeError, ValueError) as error:  # a day, or a number that JSON does not have
        wrong = [str(error)]
    if wrong:
        raise SettingsError(f"{path}: attempts: {wrong[0].removeprefix('$: ').removeprefix('$.')}")
    return Attempts(**held)


class Again(Part):
    """Ends an attempt that has failed, puts the files back as they were at the start, and lets the next one begin.

    An attempt has failed when the checks have failed too often in it, or when too many answers and actions in a row
    came to nothing.  A model that gives no answer at all does not count, because then only waiting helps.  The limits
    hold for all attempts together.  The run stops when no attempt is left, when one ended with the same files as one
    before it, because the next would hardly bring anything new, or if the files can't go back.

    What decides over the agent stays as it is, because a person may have changed it while the run was stopped.  This
    part must stand before the governor, which would end the run for the same failures in a row.
    """

    def __init__(self, attempts: Attempts, governor: Governor, changed: ChangedTests, box: Toolbox) -> None:
        self.attempts = attempts
        self.governor = governor
        self.changed = changed
        self.box = box
        self.number = 1
        self._ends: list[str] = []  # what names the files that the attempts before this one left; "" is unknown
        self._undone = ""  # the same for this one, if it has failed and its files are gone already
        self._failed = 0  # times that the checks failed in this attempt
        self._report = ""  # what the agent was last told when they had
        self._refuses = False  # whether they have failed since the last action began, so that the agent is told next

    def see(self, event: Event) -> None:
        data = event.data
        if event.kind == AGAIN:
            self._ends.append(data["left"])
            self.number, self._undone, self._failed, self._report = data["attempt"], "", 0, ""
        elif event.kind == actions.UNDO and self._over():
            self._undone = self._undone or content(data["from"])
        elif event.kind == actions.ACTION:
            self._refuses = False
        elif event.kind == checks.KIND and data["answer"] == "fail":
            self._failed, self._refuses = self._failed + 1, True
        elif event.kind == actions.OUTCOME and self._refuses:
            self._report = data["text"]

    def before_model(self) -> Say:
        why = self._over()
        if not why or self.governor.stop(besides="failures"):  # then the run ends, and the files stay as they are
            return Say()
        if self.number >= self.attempts.most:
            return Say(stop=f"the last of {self.attempts.most} attempts has failed: {why}")
        left = self._left()
        if left and left in self._ends:
            return Say(stop=f"attempt {self.number} ended with the same files as one before it: {why}")
        start = self.changed.start
        try:
            if start == "":
                raise SnapshotError("nobody knows how the files were at the start")
            if start:
                self.box.undo(start, self.log, asked=False)
        except (SnapshotError, OSError) as error:
            return Say(stop=f"attempt {self.number} has failed, and no other can begin: {error}")
        about = {"v": 1, "attempt": self.number + 1, "most": self.attempts.most, "why": why, "left": left}
        self.log.add(AGAIN, about | ({"report": self._report} if self.attempts.tell == "report" else {}))
        return Say()

    def _left(self) -> str:
        """What names the files that this attempt leaves, or nothing if nobody knows."""
        start, now = self.changed.start, self.changed.now
        left = self._undone or (START if now is None else content(now))
        return START if start and left == content(start) else left

    def _over(self) -> str:
        """Why this attempt has failed, or nothing."""
        if self._failed >= self.attempts.checks:
            return f"its checks failed {self._failed} of {self.attempts.checks} times"
        row = int(self.governor.used["failures"]) - self.governor.unanswered
        return f"{row} answers and actions in a row came to nothing" if row >= self.governor.limits.failures else ""
