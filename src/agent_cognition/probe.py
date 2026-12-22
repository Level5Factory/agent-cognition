"""Measures how much can be asked of a model at once, with nine short questions that have one right answer each."""

import json
import tomllib
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from importlib import resources
from typing import Any

from agent_cognition import contract, schema
from agent_cognition.contract import Call, Contract
from agent_cognition.events import Writer
from agent_cognition.models import TIERS, CallError, Tier

KIND = "probe"  # of the events in the log


@dataclass(frozen=True)
class Question:
    name: str
    tier: Tier
    prompt: str
    contract: Contract
    answer: Any


@dataclass(frozen=True)
class Tried:
    question: str
    tier: Tier
    right: bool
    reason: str


@dataclass(frozen=True)
class Probed:
    """The tier that a model reached, or None if even the easiest questions are too hard for it."""

    tier: Tier | None
    tried: tuple[Tried, ...]

    def record(self) -> dict[str, Any]:
        """The result as schemas/probe-report.json describes it."""
        return {"v": 1, "tier": self.tier, "tried": [asdict(one) for one in self.tried]}


def questions() -> Iterator[Question]:
    text = resources.files(__package__).joinpath("questions.toml").read_text(encoding="utf-8")
    for one in tomllib.loads(text)["question"]:
        wanted = Contract(one["name"], schema.parse(one["schema"]))
        yield Question(one["name"], one["tier"], one["prompt"].strip(), wanted, schema.parse(one["answer"]))


def probe(call: Call, log: Writer | None = None) -> Probed:
    """Ask the questions of each tier, and stop after the first tier in which one answer is wrong.

    Each question is asked once.  A model that is right only now and then belongs in the tier below, where less is
    asked of it at once.  A CallError is raised if the model can't be reached.
    """
    reached: Tier | None = None
    tried: list[Tried] = []
    for tier in TIERS:
        these = [_tried(call, one, log) for one in questions() if one.tier == tier]
        tried += these
        if not all(one.right for one in these):
            break
        reached = tier
    found = Probed(reached, tuple(tried))
    if log:
        log.add(KIND, found.record())
    return found


def _tried(call: Call, question: Question, log: Writer | None) -> Tried:
    try:
        answer = contract.ask(call, question.prompt, question.contract, times=1, log=log)
    except CallError as error:
        if error.reply.problem not in ("cut off", "refused"):
            raise
        return Tried(question.name, question.tier, False, error.reply.reason)
    if answer.value is None:
        return Tried(question.name, question.tier, False, f"the answer can't be read: {answer.problems[0]}")
    if answer.value != question.answer:
        return Tried(question.name, question.tier, False, f"the answer was {json.dumps(answer.value)}")
    return Tried(question.name, question.tier, True, "the answer is right")
