"""What the engine adds to prompts, against the limits in bench/prompts.toml."""

import io
import json
import tomllib
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest

from agent_cognition import actions, events, hooks, loop, mcp, usage
from agent_cognition.actions import Toolbox
from agent_cognition.contract import Message
from agent_cognition.governor import Governor, Limits
from agent_cognition.loop import Story
from agent_cognition.models import Scripted
from agent_cognition.points import AGAIN, Points
from agent_cognition.workspace import Workspace

LIMITS = tomllib.loads((Path(__file__).parent.parent / "bench" / "prompts.toml").read_text(encoding="utf-8"))
GOAL = "Each line of a.txt is a number."


def said(**action: Any) -> str:
    return f"```json\n{json.dumps(action)}\n```"


DONE = said(tool="done", reached=True, text="It is.")


def run(folder: Path, *answers: str, room: int = loop.ROOM, limits: Limits | None = None) -> list[list[Message]]:
    """What a model is asked in a run in which it gives these answers."""
    (folder / "a.txt").write_text("".join(f"{number}\n" for number in range(400)), encoding="utf-8")
    log = folder / ".agent-cognition/log.jsonl"
    points = Points(log, [Story(room), Governor(limits or Limits(steps=200, failures=200))])
    model = Scripted(*answers, DONE)
    box = Toolbox(Workspace(folder), [*actions.LOOKING, *actions.CHANGING], "undoable", [points.guard])
    assert loop.run(GOAL, model, box, points).ending == "reached"
    return model.asked


def reads(count: int) -> list[str]:
    return [said(tool="read", path="a.txt", line=1 + 3 * number) for number in range(count)]


def size(messages: list[Message]) -> int:
    return sum(len(message["content"]) for message in messages)


def stable_share(asked: list[list[Message]]) -> float:
    """The part of all prompts but the first that a server may have kept: whole messages that did not change."""
    return round(sum(usage.same(old, new) for old, new in pairwise(asked)) / sum(map(size, asked[1:])), 3)


def start(folder: Path) -> dict[str, float]:
    """The first call, with all tools that come with the engine."""
    return {"fixed_chars": size(run(folder)[0]) - len(GOAL)}


def work(folder: Path) -> dict[str, float]:
    """Thirty steps of an agent that reads."""
    answers = reads(30)
    asked = run(folder, *answers)
    log = events.read(folder / ".agent-cognition/log.jsonl").events
    came = sum(len(event.data["text"]) for event in log[:-3] if event.kind == actions.OUTCOME)  # but not that of `done`
    added = size(asked[-1]) - size(asked[0]) - sum(map(len, answers)) - came
    return {"step_chars": added / 30, "stable_share": stable_share(asked)}


def long(folder: Path) -> dict[str, float]:
    """A hundred steps in a room that holds about ten, so that the older ones are cut again and again."""
    return {"stable_share": stable_share(run(folder, *reads(100), room=32_000))}


def slip(folder: Path) -> dict[str, float]:
    """An answer that can't be read, and is asked for again."""
    asked = run(folder, "I read a.txt.", *reads(1))
    return {"step_chars": size(asked[1]) - size(asked[0]) - len("I read a.txt.")}


def tool(folder: Path) -> dict[str, float]:
    """What an agent that somebody else built is told of the checks, in a project that has one."""
    settings = folder / "cognition.toml"
    settings.write_text('[checks.tests]\nrun = ["pytest"]', encoding="utf-8")
    return {"fixed_chars": len(mcp.USE) + len(json.dumps(mcp.Server(settings, io.BytesIO()).tool))}


def back(folder: Path) -> dict[str, float]:
    """What an agent that somebody else built is told around the report of the checks, when it is sent back to work."""
    return {"step_chars": len(hooks.BACK.format(""))}


def again(folder: Path) -> dict[str, float]:
    """What a new attempt is told of the one before, without why it has failed and what the checks said."""
    story = Story(begins=GOAL)
    before = size(story.told())
    data = {"v": 1, "attempt": 2, "most": 3, "why": "", "left": "", "report": "x"}
    story.see(events.Event(1, "run", 1, "", AGAIN, data))
    return {"fixed_chars": size(story.told()) - before - 1}


SCENARIOS = {one.__name__: one for one in (start, work, long, slip, tool, back, again)}


def test_each_limit_has_a_scenario_and_a_reason() -> None:
    assert LIMITS.keys() == SCENARIOS.keys()
    assert all(one["why"].strip() for one in LIMITS.values())


@pytest.mark.parametrize("name", SCENARIOS)
def test_prompts_do_not_get_worse(name: str, tmp_path: Path) -> None:
    limits = {measure: limit for measure, limit in LIMITS[name].items() if measure != "why"}
    assert SCENARIOS[name](tmp_path) == limits, "write the new numbers into bench/prompts.toml, and why they are worse"
