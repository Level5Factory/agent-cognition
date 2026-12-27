"""The five points at which the engine has a say in a run, whichever loop the agent has.

They are: before and after a call of the model, before and after an action, and before the agent is done.  A part of the
engine learns what has happened from the events of the run, and may answer before something happens.
"""

import os
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace

from agent_cognition import actions, events, models
from agent_cognition.actions import Action, Outcome
from agent_cognition.contract import Message
from agent_cognition.events import Event, Writer
from agent_cognition.models import Model, Reply

DONE = "done"  # the tool with which an agent ends its run in the engine's own loop
CHECKS = "the checks"  # what running them is called, as an action of the engine
AGAIN = "again"  # an event: an attempt has failed, and the next one begins


@dataclass(frozen=True)
class Say:
    """What the engine says at a point.  Nothing is said if it has no objection."""

    stop: str = ""  # why the run must end here, for a person
    refuse: str = ""  # why the action may not be done, or the work is not done yet, for the agent
    note: str = ""  # what else the agent should know, or a person when it is done


class Part:
    """A part of the engine.  Each of these does nothing unless the part has a use for it."""

    log: Writer  # of the run, for a part that does something itself; `Points` sets it

    def see(self, event: Event) -> None:
        """Learn what has happened.  All that a part knows of a run comes from here, so that a run can go on later."""

    def before_model(self) -> Say:
        return Say()

    def before_action(self, action: Action) -> Say:
        return Say()

    def before_done(self) -> Say:
        return Say()


class Points:
    """The points of one run.  The log keeps all that happens at them."""

    def __init__(self, path: str | os.PathLike[str], parts: Sequence[Part], run: str | None = None) -> None:
        """If the log holds a part of this run already, the parts learn of that first."""
        self.parts = tuple(parts)
        self.log = Writer(path, run, watch=[part.see for part in parts])
        self._begun: int | None = None  # the action that has no outcome yet
        for part in parts:
            part.log = self.log
        if run and os.path.exists(path):
            for event in events.read(path).events:
                if event.run == run:
                    for part in parts:
                        part.see(event)

    def before_model(self) -> Say:
        return _together(part.before_model() for part in self.parts)

    def after_model(self, model: Model, messages: Sequence[Message], reply: Reply) -> None:
        """Say what a model answered.  `models.say` with this log does so by itself."""
        counted = model.counted(replace(reply, tries=reply.tries or 1), messages)
        self.log.add(models.KIND, counted.record(model, messages))

    def before_action(self, action: Action) -> Say:
        """Ask before a tool of your own is used.  If it is refused or the run stops, don't use it."""
        self._begun = self.log.add(actions.ACTION, action.record()).seq
        said = self.about(action)
        if why := said.stop or said.refuse:
            self.after_action(Outcome("refused", why))
        return said

    def after_action(self, outcome: Outcome) -> None:
        """Say how the last action that you asked about ended.  A `Toolbox` with this log does so by itself."""
        self.log.add(actions.OUTCOME, outcome.record() | ({"action": self._begun} if self._begun else {}))
        self._begun = None

    def before_done(self) -> Say:
        return _together(part.before_done() for part in self.parts)

    def about(self, action: Action) -> Say:
        return _together(part.before_action(action) for part in self.parts)

    def guard(self, action: Action) -> str:
        """The same for the tools of a `Toolbox`, as one of its guards.

        No limit keeps an agent from ending its run, or its work from being checked then.
        """
        said = self.about(action)
        return said.refuse if action.tool in (DONE, CHECKS) else said.stop or said.refuse


def _together(said: Iterable[Say]) -> Say:
    """The first reason to stop, the first to refuse, and all notes."""
    every = list(said)
    stops, refusals = [one.stop for one in every if one.stop], [one.refuse for one in every if one.refuse]
    return Say("".join(stops[:1]), "".join(refusals[:1]), "\n".join(one.note for one in every if one.note))
