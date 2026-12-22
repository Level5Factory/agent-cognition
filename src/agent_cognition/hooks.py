"""Runs the checks when an agent that somebody else built ends its turn, and sends it back to work if one fails.

Such an agent starts a command at certain points, tells it what happens, and does what it answers: a hook.  This one
never stands in the agent's way when it can't tell something.  It says so to the person instead.
"""

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent_cognition import checks, schema, settings
from agent_cognition.events import Writer, read
from agent_cognition.snapshots import SnapshotError, Snapshots, content
from agent_cognition.workspace import home

KIND = "turn"
TIMES = 3  # how often an agent is sent back to the same work
BACK = """The work is not proven yet, because the project's checks fail:

{}

Mend the work, not the checks. If you can't, or if this has nothing to do with your work, say so and end."""


class HookError(ValueError):
    """Nobody can tell what the agent wants."""


@dataclass(frozen=True)
class Kind:
    """What the hooks of some agents have in common.  An answer without a word lets the agent end its turn."""

    session: str  # the name under which the conversation is known
    again: Callable[[Mapping[str, Any]], bool]  # whether a hook has sent the agent back in this turn
    back: Callable[[str], dict[str, Any]]  # sends the agent back to work
    tell: Callable[[str], dict[str, Any]]  # shows a text to the person
    broken: Callable[[Mapping[str, Any]], bool] = lambda said: False  # whether a person or an error ended the turn


def _refused(word: str) -> Kind:
    return Kind(
        "session_id",
        lambda said: said.get("stop_hook_active") is True,
        lambda text: {"decision": word, "reason": text},
        lambda text: {"systemMessage": text},
    )


FOLLOWED = Kind(
    "conversation_id",
    lambda said: bool(said.get("loop_count")),
    lambda text: {"followup_message": text},
    lambda text: {},  # it has no way to show a text, so only its log of the hooks has it
    lambda said: said.get("status", "completed") != "completed",
)
KINDS = {  # by the name of the event at the end of a turn
    "Stop": _refused("block"),  # Claude Code and Codex
    "SubagentStop": _refused("block"),
    "AfterAgent": _refused("deny"),  # Gemini CLI
    "stop": FOLLOWED,  # Cursor
    "subagentStop": FOLLOWED,
}


def answer(line: bytes, folder: Path, file: Path | None = None, times: int = TIMES) -> tuple[dict[str, Any], str]:
    """What to answer to a hook, and what a person should know."""
    try:
        said = schema.parse(line)
        kind = KINDS[said["hook_event_name"]]
    except (ValueError, TypeError, KeyError) as error:
        known = ", ".join(KINDS)
        raise HookError(f"this is no hook at the end of a turn, one of {known}: {error!r}") from None
    if kind.broken(said):
        return {}, ""
    try:
        back, told = _judge(said, kind, file or _nearest(folder), times)
    except (ValueError, OSError) as error:
        back, told = "", f"not checked: {error}"
    return {**(kind.back(back) if back else {}), **(kind.tell(told) if told else {})}, told


def _judge(said: Mapping[str, Any], kind: Kind, file: Path, times: int) -> tuple[str, str]:
    """What sends the agent back to work, if anything, and what the person should know."""
    folder, chosen = file.absolute().parent, checks.load(file)
    log = Writer(home(folder) / "turns.jsonl", re.sub("[^A-Za-z0-9._-]", "-", str(said.get(kind.session)))[:64])
    ends = [event for event in read(log.path).events if event.kind == KIND] if log.path.exists() else []
    before = ends[-1].data["files"] if ends else None
    mine = [event.data for event in ends if event.run == log.run]
    sent = mine[-1]["sent"] if mine and kind.again(said) else 0  # how often it was sent back in this turn
    files = _copy(folder)
    if _same(files, before) and not sent:
        last = ends[-1].data["answer"]  # nothing was done in this turn, so it still holds
        still = f"The work is not proven. No file has changed since the checks said {last}."
        return "", "" if last == "pass" else still
    report = checks.run(chosen, folder)
    log.add(checks.KIND, report.record())
    idle = sent and _same(files, mine[-1]["files"])  # it was sent back and changed nothing
    back = report.answer == "fail" and sent < times and not idle
    log.add(KIND, {"v": 1, "answer": report.answer, "sent": sent + 1 if back else 0, "files": _copy(folder)})
    told = "" if back or report.answer == "pass" else f"The work is not proven. {report.answer}: {report.reason}."
    if files and before and _changed(folder, file.name, before, files):
        told = f"{file.name}, which says what proves the work, has changed since the last turn. {told}".strip()
    return BACK.format(report.shown()) if back else "", told


def _copy(folder: Path) -> str | None:
    """A name for the files as they are.  Without Git there is none."""
    try:
        return Snapshots(folder).take()
    except SnapshotError:
        return None


def _same(copy: str | None, other: str | None) -> bool:
    return bool(copy and other and content(copy) == content(other))


def _changed(folder: Path, name: str, before: str, now: str) -> bool:
    try:
        return name in Snapshots(folder).changed(before, now)
    except SnapshotError:  # such as when somebody has cleared the copies
        return False


def _nearest(folder: Path) -> Path:
    """The settings of the project that a folder is in.  Outside a repository, nothing above the folder is trusted."""
    places = [folder, *folder.parents]
    top = next((place for place in places if (place / ".git").exists()), folder)
    inside = places[: places.index(top) + 1]
    return next((place / settings.FILE for place in inside if (place / settings.FILE).is_file()), top / settings.FILE)
