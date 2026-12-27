"""Beginning anew when an attempt has failed: the files go back, and the model starts without what it said before.

A model that goes on after a failure keeps its first idea in sight, right or wrong.  Whether a fresh start solves more
differs from model to model, so it is off unless the settings name `attempts`.
"""

import json
from dataclasses import dataclass
from pathlib import Path

from agent_cognition import actions, checks, schema, snapshots
from agent_cognition.actions import Toolbox
from agent_cognition.events import Event
from agent_cognition.governor import Governor
from agent_cognition.points import AGAIN, DONE, Part, Say
from agent_cognition.proof import ChangedTests
from agent_cognition.settings import SettingsError, table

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
    held = table(path, "attempts")
    if not held:
        return None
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
    came to nothing.  The limits hold for all attempts together.  The run stops when no attempt is left, when one ended
    with the same files as one before it, because the next would hardly bring anything new, or if the files can't go
    back.  This part must stand before the governor, which would end the run for the same failures in a row.
    """

    def __init__(self, attempts: Attempts, governor: Governor, changed: ChangedTests, box: Toolbox) -> None:
        self.attempts = attempts
        self.governor = governor
        self.changed = changed
        self.box = box
        self.number = 1
        self._files = START  # what names the files as the last action or check left them; "" is unknown
        self._ends: list[str] = []  # the same at the end of the attempts before this one
        self._failed = 0  # times that the checks failed in this attempt
        self._report = ""  # what the agent was told when they did
        self._done = False  # whether the action that has begun is the one by which the agent ends its work

    def see(self, event: Event) -> None:
        data = event.data
        if event.kind == AGAIN:
            self._ends.append(self._left())
            self.number, self._files, self._failed, self._report = data["attempt"], START, 0, ""
        elif event.kind == actions.ACTION:
            self._done = data["tool"] == DONE
        elif event.kind in (actions.OUTCOME, checks.KIND) and "before" in data:
            self._files = snapshots.content(data.get("after", ""))
        if event.kind == checks.KIND:
            self._failed += data["answer"] == "fail"
        elif event.kind == actions.OUTCOME and self._done and data["answer"] == "refused":
            self._report = data["text"]

    def before_model(self) -> Say:
        why = self._over()
        if not why or self.governor.stop(besides="failures"):  # then the run ends, and the files stay as they are
            return Say()
        if self.number >= self.attempts.most:
            return Say(stop=f"the last of {self.attempts.most} attempts has failed: {why}")
        if self._left() and self._left() in self._ends:
            return Say(stop=f"attempt {self.number} ended with the same files as one before it: {why}")
        start = self.changed.start
        try:
            if start == "":
                raise snapshots.SnapshotError("nobody knows how the files were at the start")
            if start:
                self.box.undo(start, self.log)
        except (snapshots.SnapshotError, OSError) as error:
            return Say(stop=f"attempt {self.number} has failed, and no other can begin: {error}")
        told = {"report": self._report} if self.attempts.tell == "report" else {}
        self.log.add(AGAIN, {"v": 1, "attempt": self.number + 1, "most": self.attempts.most, "why": why, **told})
        return Say()

    def _left(self) -> str:
        """What names the files that this attempt leaves, or nothing if nobody knows."""
        start = self.changed.start
        return START if start and self._files == snapshots.content(start) else self._files

    def _over(self) -> str:
        """Why this attempt has failed, or nothing."""
        if self._failed >= self.attempts.checks:
            return f"its checks failed {self._failed} of {self.attempts.checks} times"
        row = int(self.governor.used["failures"])
        return f"{row} answers and actions in a row came to nothing" if row >= self.governor.limits.failures else ""
