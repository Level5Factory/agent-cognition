"""What the calls of models took, from the log: tokens, what came from a cache, and cost, for each run, day or model."""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, NamedTuple

from agent_cognition import contract, models
from agent_cognition.contract import Message
from agent_cognition.events import Event

By = Literal["run", "day", "model"]
BY: tuple[By, ...] = ("run", "day", "model")
COUNTS = (*models.COUNTS, "cost")
LONG = 4096  # tokens; some servers keep nothing of a shorter prompt
MUCH = 0.2  # of all that was read.  Less may come from counting letters here and tokens there


class Call(NamedTuple):
    """What one call took."""

    sent: int  # characters
    repeated: int  # those that the call before had sent, too
    seconds: float
    counts: Mapping[str, float | None]  # None is what nobody told


@dataclass
class Use:
    """What some calls took together."""

    name: str
    calls: list[Call] = field(default_factory=list)
    unusable: int = 0  # answers that could not be used, so that the model was asked again

    def told(self, count: str) -> list[float]:
        """This number for each call that has one.  A call that was cut off has none, for example."""
        return [told for call in self.calls if (told := call.counts[count]) is not None]

    @property
    def shares(self) -> tuple[float | None, float | None]:
        """How much of all that was read the server could have kept from the call before, and how much it did keep.

        Both are about the same calls, those that tell the second.  If there is none, the first is about all calls.
        """
        told = self._cached()
        about = told or self.calls
        sent, read = sum(call.sent for call in about), _sum(told, "input_tokens")
        could = sum(call.repeated for call in about) / sent if sent else None
        return could, _sum(told, "cached_tokens") / read if read else None

    @property
    def missed(self) -> bool:
        """Whether a server read much again that it could have kept."""
        (could, did), told = self.shares, self._cached()
        long = _sum(told, "input_tokens") >= LONG * len(told)
        return could is not None and did is not None and long and could - did > MUCH

    def _cached(self) -> list[Call]:
        """The calls that tell how much of what was read came from a cache."""
        return [call for call in self.calls if None not in (call.counts["input_tokens"], call.counts["cached_tokens"])]

    def record(self) -> dict[str, Any]:
        told = {count: self.told(count) for count in COUNTS}
        some = {
            count: {"calls": len(found), "sum": sum(found)}
            for count, found in told.items()
            if 0 < len(found) < len(self.calls)
        }
        could, did = self.shares
        return {
            "name": self.name,
            "calls": len(self.calls),
            "unusable": self.unusable,
            **{count: sum(found) if len(found) == len(self.calls) else None for count, found in told.items()},
            **({"partly": some} if some else {}),
            "seconds": sum(call.seconds for call in self.calls),
            "repeated_share": could,
            "cached_share": did,
        }


def _sum(calls: Iterable[Call], count: str) -> float:
    return sum(call.counts[count] or 0 for call in calls)


def uses(log: Iterable[Event], by: By = "run") -> list[Use]:
    """What each run, day or model used.  The one with the latest call is the last."""
    found: dict[str, Use] = {}
    last: dict[str, Use] = {}  # who made the last call of a run
    before: dict[tuple[str, str], Sequence[Message]] = {}  # a cache belongs to one model
    for event in log:
        data = event.data
        if event.kind == contract.KIND and data["value"] is None and event.run in last:
            last[event.run].unusable += 1
        if event.kind != models.KIND or not data["tries"]:  # it was never sent
            continue
        name = {"run": event.run, "day": event.at[:10], "model": data["name"]}[by]
        use = last[event.run] = found[name] = found.pop(name, Use(name))
        size = sum(len(message["content"]) for message in data["sent"])
        repeated = same(before.get((event.run, data["name"]), ()), data["sent"])
        use.calls.append(Call(size, repeated, data["seconds"], {count: data.get(count) for count in COUNTS}))
        before[event.run, data["name"]] = data["sent"]
    return list(found.values())


def same(old: Sequence[Message], new: Sequence[Message]) -> int:
    """How many characters stand at the beginning of both conversations, in messages that are the same as a whole."""
    count = 0
    for before, now in zip(old, new, strict=False):
        if before != now:
            break
        count += len(now["content"])
    return count


def report(by: By, found: Sequence[Use]) -> dict[str, Any]:
    """The answer as schemas/usage-report.json describes it."""
    return {"v": 1, "by": by, "uses": [use.record() for use in found]}
