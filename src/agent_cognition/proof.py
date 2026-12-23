"""Proving an agent's work with the checks of its project, before its run may end."""

import re
from collections.abc import Sequence
from pathlib import Path

from agent_cognition import actions, checks
from agent_cognition.actions import Action, Toolbox
from agent_cognition.checks import Check, Report
from agent_cognition.events import Event
from agent_cognition.points import Part, Say
from agent_cognition.snapshots import SnapshotError, Snapshots

TEST = re.compile(  # in the names of tests, whatever the language
    r"(?i:(?<![a-z])test(?:s|data)?(?![a-z])|(?:^|/)spec/|[._-]spec\.|conftest|__snapshots__)|[a-z0-9]Tests?\."
)


class Proof(Part):
    """Runs the checks when the agent says that the goal is reached.  If one fails, the work is not done yet.

    What could not be checked is no reason for the agent to go on, because it can seldom change that.  A note says so,
    and `answer` too.

    A check runs what the agent wrote.  With the `box` of the agent, it is therefore an action like any other: it needs
    the right to change something for good, or a person's approval.  An agent that may not see every file is only told
    which check failed.  One that has changed nothing, and can't, has nothing to prove.
    """

    def __init__(self, chosen: Sequence[Check], folder: Path, box: Toolbox | None = None) -> None:
        self.checks = tuple(chosen)
        self.folder = folder
        self.box = box
        self.answer: checks.Answer | None = None  # to what the agent has done until now; None if no check ran
        self._changed = False

    def see(self, event: Event) -> None:
        if event.kind == actions.ACTION:
            self.answer = None
            self._changed = self._changed or event.data["changes"] != "nothing"
        elif event.kind == checks.KIND:
            self.answer = event.data["answer"]

    def before_done(self) -> Say:
        idle = self.box and not self._changed and all(tool.changes == "nothing" for tool in self.box.usable())
        if idle or not self.checks:
            return Say()
        report = self._report()
        self.log.add(checks.KIND, report.record())
        if report.answer == "fail":
            hidden = "What the checks printed is left out, because you may not see every file."
            sees_all = not self.box or not self.box.workspace.shown()
            return Say(refuse=report.shown() if sees_all else f"{report.answer}: {report.reason}. {hidden}")
        return Say() if report.answer == "pass" else Say(note=f"{report.answer}: {report.reason}.")

    def _report(self) -> Report:
        commands = {check.name: list(check.run) for check in self.checks if check.run}
        if self.box and commands and (why := self.box.permit(Action("check", commands, "permanent"), self.log)):
            return Report("not checked", f"the checks run what the agent wrote, and {why}")
        return checks.run(self.checks, self.folder)


class ChangedTests(Part):
    """Knows which tests from before the run are not as they were.  A check proves less if it runs them.

    It goes by the copies that the outcomes of a `Toolbox` name.
    """

    def __init__(self, folder: Path) -> None:
        self.copies = Snapshots(folder)
        self._seen: list[str] = []  # copies from before and after each change; "" is unknown
        self._open = False  # whether a change has begun of which nobody knows yet how it ended

    def see(self, event: Event) -> None:
        data = event.data
        if event.kind == actions.ACTION:
            self._seen += [""] if self._open else []  # the run was cut off in that change
            self._open = data["changes"] != "nothing"
        elif event.kind == actions.OUTCOME:
            if "before" in data or (self._open and data["answer"] != "refused"):
                self._seen += [data.get("before", ""), data.get("after", "")]
            self._open = False
        elif event.kind == actions.UNDO:
            self._seen.append(data["to"])

    def changed(self) -> tuple[str, ...] | None:
        """The names of those that were changed or removed.  None if nobody can tell."""
        seen = [*self._seen, *([""] if self._open else [])]
        if not seen:
            return ()
        try:
            changed = self.copies.changed(seen[0], seen[-1], made=False)
        except SnapshotError:
            return None
        return tuple(name for name in changed if TEST.search(name))

    def before_done(self) -> Say:
        changed = self.changed()
        if changed is None:
            return Say(note="Nobody can tell whether tests were changed.")
        return Say(note=f"The agent changed these tests: {', '.join(changed)}." if changed else "")
