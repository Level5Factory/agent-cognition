"""Keeps a run within its limits, and tells an agent that goes round in circles.

What was used is counted from the events of the run alone, so a run that goes on after a crash has no more left.
"""

import json
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

from agent_cognition import actions, contract, models, schema, snapshots
from agent_cognition.actions import Action
from agent_cognition.events import Event
from agent_cognition.points import AGAIN, Part, Say
from agent_cognition.settings import SettingsError, table

NEAR = 0.8  # of a limit: from here on the agent is told
SHORT = 200  # characters: up to here, the same answer to another question is news too, such as "ok"
SHAPE = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        **{name: {"type": "integer", "minimum": 1} for name in ("steps", "tokens", "failures", "repeats")},
        **{name: {"type": "number", "exclusiveMinimum": 0} for name in ("cost", "time")},
    },
}


@dataclass(frozen=True)
class Limits:
    """The most that one run may use."""

    steps: int = 50  # actions
    tokens: int = 1_000_000  # read and written by all models
    cost: float | None = None  # in the currency of the models' prices
    time: float = 3600.0  # seconds in which a model or an action was at work
    failures: int = 8  # answers and actions in a row that came to nothing
    repeats: int = 3  # the same action while no file has changed; how often a line, or a state of the files, is new


def load(path: Path) -> Limits:
    """Read the limits from a settings file.  What it does not name is as above."""
    held = table(path, "limits")
    try:
        json.dumps(held, allow_nan=False)
        wrong = schema.problems(held, SHAPE)
    except (TypeError, ValueError) as error:  # a day, or a number that JSON does not have
        wrong = [str(error)]
    if wrong:
        raise SettingsError(f"{path}: limits: {wrong[0].removeprefix('$: ').removeprefix('$.')}")
    return Limits(**held)


class Governor(Part):
    """Watches the events of one run, as `Points` or `Writer(path, watch=[governor.see])` show them."""

    def __init__(self, limits: Limits) -> None:
        self.limits = limits
        self.used: dict[str, float] = {"steps": 0, "tokens": 0, "cost": 0.0, "time": 0.0, "failures": 0}
        self.unanswered = 0  # calls among the failures in a row that brought no answer, for which no agent can do much
        self.idle = 0  # actions among them that were done, and brought nothing new
        self.unpriced = ""  # a model whose calls cost something, but nobody knows how much
        self._files = ""  # what names the files as they are, once there is a copy
        self._tried: Counter[tuple[str, str]] = Counter()  # by the files that there were, and the action
        self._asked: dict[int, str] = {}  # actions without an outcome yet, by their number
        self._shown: Counter[str] = Counter()  # lines, by how many outcomes showed them
        self._been: Counter[str] = Counter()  # by what names the files as an action has left them

    def see(self, event: Event) -> None:
        """Count an event.  They must come in their order."""
        data = event.data
        if event.kind == models.KIND:
            self.used["tokens"] += _tokens(data)
            self.used["time"] += data["seconds"]
            if data.get("cost") is None:
                self.unpriced = self.unpriced or data["name"]
            self.used["cost"] += data.get("cost") or 0
            if data["problem"]:
                self._ended(well=False, action=False)
                self.unanswered += 1
        elif event.kind == contract.KIND:
            self._ended(well=data["value"] is not None, action=not self.used["steps"])
        elif event.kind == actions.ACTION:
            self.used["steps"] += 1
            self._asked[event.seq] = _key(data["tool"], data["arguments"])
        elif event.kind == actions.OUTCOME:
            self.used["time"] += data["seconds"]
            self._now(data.get("before"))
            tried = self._files, self._asked.pop(data.get("action", 0), "")
            done = data["answer"] == "done"
            news = done and self._news(data, tried)
            self._ended(well=news, action=True)
            self.idle += done and not news
            self._tried[tried] += 1
            self._now(data.get("after"))
            if data.get("before") and not data.get("after"):  # nobody knows what it changed
                self._files = f"after event {event.seq}"
        elif event.kind == actions.UNDO:
            self._now(data["to"])
        elif event.kind == AGAIN:  # what was used stays used, but the new attempt knows nothing of the one before
            self.used["failures"] = self.unanswered = self.idle = 0
            self._tried.clear()
            self._shown.clear()
            self._been.clear()

    def before_model(self) -> Say:
        return Say(stop=self.stop(), note=self.near())

    def before_action(self, action: Action) -> Say:
        return Say(stop=self.stop(begun=1), refuse=self.repeated(action))

    def stop(self, begun: int = 0, besides: str = "") -> str:
        """Why the run may not go on without a person, or nothing.  An action that has begun is counted already.

        One limit can be left out, by its name.
        """
        if self.limits.cost is not None and self.unpriced:
            return f"the cost is limited, but nobody can tell what {self.unpriced!r} costs: its settings lack a price"
        for name, most in self._limits().items():
            used = self.used[name] - (begun if name == "steps" else 0)
            if used >= most and name != besides:
                idle = (
                    f"; {self.idle} of them showed and changed nothing new" if name == "failures" and self.idle else ""
                )
                return f"the limit is reached: {_said(name, used, most)}{idle}"
        return ""

    def near(self) -> str:
        """What an agent should know of its limits before it goes on, or nothing."""
        told = {}
        for name, most in self._limits().items():
            used = self.used[name]
            last = name == "failures" and 0 < used >= most - 1  # one is left, which can be more than NEAR says
            if last or used >= NEAR * most:
                told[name] = _said(name, used, most)
        why = " An action that shows and changes nothing new is a failure too." if "failures" in told else ""
        return f"Little is left: {', and '.join(told.values())}.{why}" if told else ""

    def repeated(self, action: Action) -> str:
        """Why an action can bring nothing new, or nothing."""
        times = self._tried[self._files, _key(action.tool, action.arguments)]
        if times < self.limits.repeats:
            return ""
        return f"exactly this was tried {times} times already, and no file has changed since; do something else"

    def _news(self, data: Mapping[str, Any], tried: tuple[str, str]) -> bool:
        """Whether an action has shown or changed something that was not there `repeats` times before.

        An agent can see the same text again and again without ever doing exactly the same.
        """
        text, after = data["text"], data.get("after")
        lines = text.split("\n")
        fresh = sum(len(line) + 1 for line in lines if self._shown[line.strip()] < self.limits.repeats)
        self._shown.update({line.strip() for line in lines})
        if data.get("before") and not after:  # nobody knows what it changed
            return True
        if after:
            self._been[snapshots.content(after)] += 1
            if self._been[snapshots.content(after)] <= self.limits.repeats:
                return True
        # A few words can be new for each text, such as the numbers of the lines that are shown.
        return fresh > min(SHORT, len(text) // 10) or (len(text) <= SHORT and not self._tried[tried])

    def _ended(self, well: bool, action: bool) -> None:
        if not well:
            self.used["failures"] += 1
        elif action:  # an answer that can be read is no progress yet, unless the run has no actions at all
            self.used["failures"] = self.unanswered = self.idle = 0

    def _now(self, copy: str | None) -> None:
        if copy is None:
            return
        there = snapshots.content(copy)
        if not self._files:  # the first copy shows what was there from the start
            self._tried = Counter({(there, key): times for (_, key), times in self._tried.items()})
        self._files = there

    def _limits(self) -> dict[str, float]:
        named = {one.name: getattr(self.limits, one.name) for one in fields(self.limits) if one.name in self.used}
        return {name: most for name, most in named.items() if most is not None}


def _said(name: str, used: float, most: float) -> str:
    what = {"cost": "of the cost", "time": "seconds", "failures": "failures in a row"}.get(name, name)
    return f"{_number(used)} of {_number(most)} {what}"


def _number(value: float) -> str:
    return f"{round(value, 4):,}".removesuffix(".0")


def _key(tool: str, arguments: Mapping[str, Any]) -> str:
    return json.dumps([tool, arguments], sort_keys=True)


def _tokens(call: Mapping[str, Any]) -> int:
    """What a call used.  If the server did not count, or the answer was lost, this is the most that it can be."""
    if not call["tries"]:
        return 0
    read, wrote = call["input_tokens"], call["output_tokens"]
    if read is None:
        read = models.most_tokens(call["sent"])
    if wrote is None:
        wrote = call.get("output_most", len(call["said"].encode("utf-8", "replace")))  # older logs don't tell
    return int(read + (wrote or 0))
