"""What the calls of models took, from the log: tokens, what came from a cache, and cost, for each run, day or model."""

from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from agent_cognition import contract, models
from agent_cognition.contract import Message
from agent_cognition.events import Event

By = Literal["run", "day", "model"]
BY: tuple[By, ...] = ("run", "day", "model")
LONG = 4096  # tokens; some servers keep nothing of a shorter prompt


@dataclass
class Use:
    """What some calls took together.  None is unknown, because one of them did not tell."""

    name: str
    calls: int = 0
    unusable: int = 0  # answers that could not be used, so that the model was asked again
    input_tokens: int | None = 0
    cached_tokens: int | None = 0
    written_tokens: int | None = 0
    output_tokens: int | None = 0
    cost: float | None = 0
    seconds: float = 0
    stable: int = field(default=0, repr=False)  # characters that were sent in the call before, too
    later: int = field(default=0, repr=False)  # characters of all calls that had one before
    sent: int = field(default=0, repr=False)  # and of all calls

    @property
    def stable_share(self) -> float | None:
        """How much of a prompt is the same as in the call before.  A server can keep no more than that."""
        return self.stable / self.later if self.later else None

    @property
    def cached_share(self) -> float | None:
        return self.cached_tokens / self.input_tokens if self.input_tokens and self.cached_tokens is not None else None

    @property
    def missed(self) -> bool:
        """Whether a server read much again that it could have kept."""
        if self.cached_share is None or not self.input_tokens or self.input_tokens < LONG * self.calls:
            return False
        return self.stable > (2 * self.cached_share + 0.1) * self.sent

    def record(self) -> dict[str, Any]:
        shares = {"stable_share": self.stable_share, "cached_share": self.cached_share}
        return {name: held for name, held in asdict(self).items() if name not in ("stable", "later", "sent")} | shares


def uses(log: Iterable[Event], by: By = "run") -> list[Use]:
    """What each run, day or model used, in the order in which the log first names them."""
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
        use = last[event.run] = found.setdefault(name, Use(name))
        use.calls += 1
        use.seconds += data["seconds"]
        for count in (*models.COUNTS, "cost"):
            known, now = getattr(use, count), data.get(count)
            setattr(use, count, None if known is None or now is None else known + now)
        size = sum(len(message["content"]) for message in data["sent"])
        use.sent += size
        if (event.run, data["name"]) in before:
            use.later += size
            use.stable += same(before[event.run, data["name"]], data["sent"])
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
