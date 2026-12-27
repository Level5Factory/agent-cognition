"""Proving an agent's work with the checks of its project, before its run may end."""

import re
from collections.abc import Sequence
from contextlib import suppress
from pathlib import Path

from agent_cognition import actions, checks
from agent_cognition.actions import Action, Toolbox
from agent_cognition.checks import Check, Report
from agent_cognition.events import Event
from agent_cognition.points import CHECKS, Part, Say
from agent_cognition.snapshots import SnapshotError, Snapshots

TEST = re.compile(  # in the names of tests, whatever the language
    r"(?i:(?<![a-z])test(?:s|data)?(?![a-z])|(?:^|/)spec/|[._-]spec\.|conftest|__snapshots__)|[a-z0-9]Tests?\."
)


class Proof(Part):
    """Runs the checks when the agent says that the goal is reached.  If one fails, the work is not done yet.

    What could not be checked is no reason for the agent to go on, because it can seldom change that.  A note says so,
    and `answer` too.  But a check that has failed must pass before the goal is reached, or an agent could get rid of a
    failure by breaking the check.

    A check runs what the agent wrote.  With the `box` of the agent, it is therefore an action like any other: it needs
    the right to change something for good, or a person's approval, and no guard may refuse it.  An agent that may not
    see every file is only told which check failed.  One that has changed nothing, and can't, has nothing to prove.
    """

    def __init__(self, chosen: Sequence[Check], folder: Path, box: Toolbox | None = None) -> None:
        self.checks = tuple(chosen)
        self.folder = folder
        self.box = box
        self.answer: checks.Answer | None = None  # to what the agent has done until now; None if no check ran
        self._changed = False
        self._failed: set[str] = set()  # the checks that have failed, and not passed since

    def see(self, event: Event) -> None:
        if event.kind == actions.ACTION:
            self.answer = None
            self._changed = self._changed or event.data["changes"] != "nothing"
        elif event.kind == checks.KIND:
            self.answer = event.data["answer"]
            found = {one["name"]: one["answer"] for one in event.data["checks"]}
            self._failed |= {check.name for check in self.checks if found.get(check.name) == "fail"}
            self._failed -= {name for name, answer in found.items() if answer == "pass"}

    def before_done(self) -> Say:
        idle = self.box and not self._changed and all(tool.changes == "nothing" for tool in self.box.usable())
        if (idle and not self._failed) or not self.checks:
            return Say()
        report = self._report()
        if report.answer == "fail" or self._failed:
            hidden = "What the checks printed is left out, because you may not see every file."
            sees_all = not self.box or not self.box.workspace.shown()
            why = report.shown() if sees_all else f"{report.answer}: {report.reason}. {hidden}"
            return Say(refuse=why if report.answer == "fail" else f"{why}\n{self._lost()}")
        return Say() if report.answer == "pass" else Say(note=f"{report.answer}: {report.unproven()}.")

    def _lost(self) -> str:
        """What the agent is told if a check that failed can't be run any more."""
        names = ", ".join(sorted(self._failed))
        return f"Before that, {names} failed. That has to pass now, or say that the goal is not reached."

    def _report(self) -> Report:
        """Run the checks.  They can change tests too, so the log names copies from before and after that."""
        commands = {check.name: list(check.run) for check in self.checks if check.run}
        why = self.box.permit(Action(CHECKS, commands, "permanent"), self.log) if self.box and commands else ""
        if why or not commands:
            report = checks.run(self.checks, self.folder, barred=why and f"it runs what the agent wrote, and {why}")
            self.log.add(checks.KIND, report.record())
            return report
        before = self._copy()
        self.log.add(checks.BEGIN, {"v": 1, "before": before})  # or nobody would know of it if the run is cut off now
        report = checks.run(self.checks, self.folder)
        self.log.add(checks.KIND, {**report.record(), "before": before, "after": self._copy()})
        return report

    def _copy(self) -> str:
        with suppress(SnapshotError, OSError):
            return Snapshots(self.folder).take()
        return ""  # nobody can tell then


class ChangedTests(Part):
    """Knows which tests from before the run are not as they were.  A check proves less if it runs them.

    It goes by the copies that the outcomes of a `Toolbox` name, and those of `Proof`.
    """

    def __init__(self, folder: Path) -> None:
        self.copies = Snapshots(folder)
        self._seen: list[str] = []  # copies from before and after each change; "" is unknown
        self._open = False  # whether a change has begun of which nobody knows yet how it ended

    @property
    def start(self) -> str | None:
        """The copy of the files from before the run changed any.  Empty if nobody knows, None if it changed none."""
        return self._seen[0] if self._seen else "" if self._open else None

    @property
    def now(self) -> str | None:
        """The same as the last change that the log tells of left them."""
        return "" if self._open else self._seen[-1] if self._seen else None

    def see(self, event: Event) -> None:
        data = event.data
        if event.kind == actions.ACTION:
            self._seen += [""] if self._open else []  # the run was cut off in that change
            self._open = data["changes"] != "nothing"
        elif event.kind == actions.OUTCOME:
            begun = data["answer"] != "refused" and data.get("begun", True)
            if "before" in data or (self._open and begun):
                self._seen += [data.get("before", ""), data.get("after", "")]
            self._open = False
        elif event.kind == checks.BEGIN:
            self._seen += [*([""] if self._open else []), data["before"]]  # the change before may have no known end
            self._open = True
        elif event.kind == checks.KIND and "before" in data:
            self._seen += [data["before"], data["after"]]
            self._open = False
        elif event.kind == actions.UNDO:
            self._seen += [*([""] if self._open else []), data["to"]]
            self._open = False

    def changed(self) -> tuple[str, ...] | None:
        """The names of those that were changed or removed.  None if nobody can tell."""
        seen = [*self._seen, *([""] if self._open else [])]
        if not seen:
            return ()
        try:
            changed = self.copies.changed(seen[0], seen[-1], made=False)
        except (SnapshotError, OSError):
            return None
        return tuple(name for name in changed if TEST.search(name))

    def before_done(self) -> Say:
        changed = self.changed()
        if changed is None:
            return Say(note="Nobody can tell whether tests were changed.")
        return Say(note=f"These tests were changed or removed: {', '.join(changed)}." if changed else "")
