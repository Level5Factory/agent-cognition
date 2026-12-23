"""Runs the checks when an agent that somebody else built ends its turn, and sends it back to work if one fails.

Such an agent starts a command at certain points, tells it what happens, and does what it answers: a hook.  This one
never stands in the agent's way when it can't tell something.  It says so to the person instead.
"""

import hashlib
import os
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

    root: str  # the variable that names the folder in which the person started the agent
    session: str  # the name under which the conversation is known
    again: Callable[[Mapping[str, Any]], bool]  # whether a hook has sent the agent back in this turn
    back: Callable[[str], dict[str, Any]]  # sends the agent back to work
    tell: Callable[[str], dict[str, Any]]  # shows a text to the person
    broken: Callable[[Mapping[str, Any]], bool] = lambda said: False  # whether a person or an error ended the turn


def _refused(word: str, root: str) -> Kind:
    return Kind(
        root,
        "session_id",
        lambda said: said.get("stop_hook_active") is True,
        lambda text: {"decision": word, "reason": text},
        lambda text: {"systemMessage": text},
    )


KINDS = {  # by the name of the event at the end of a turn
    "Stop": _refused("block", "CLAUDE_PROJECT_DIR"),  # Claude Code and Codex
    "AfterAgent": _refused("deny", "GEMINI_PROJECT_DIR"),  # Gemini CLI
    "stop": Kind(  # Cursor
        "CURSOR_PROJECT_DIR",
        "conversation_id",
        lambda said: bool(said.get("loop_count")),
        lambda text: {"followup_message": text},
        lambda text: {},  # it has no way to show a text, so only its log of the hooks has it
        lambda said: said.get("status", "completed") != "completed",
    ),
}


def answer(line: bytes, folder: Path, file: Path | None = None, times: int = TIMES) -> tuple[dict[str, Any], str]:
    """What to answer to a hook that was started in the folder, and what a person should know."""
    try:
        said = schema.parse(line)
        kind = KINDS[said["hook_event_name"]]
    except (ValueError, TypeError, KeyError) as error:
        known = ", ".join(KINDS)
        raise HookError(f"this is no hook at the end of a turn, one of {known}: {error!r}") from None
    if kind.broken(said):
        return {}, ""
    root = file.parent if file and file.is_absolute() else _root(said, kind, folder)
    try:
        back, told = _judge(said, kind, root / file if file else _nearest(root), times)
    except (ValueError, OSError) as error:
        back, told = "", f"not checked: {error}"
    # With a full path of the settings, the root may be only a part of the project.
    named = Path(os.environ.get(kind.root) or (folder if "turn_id" in said else root))
    if not _belongs(folder, named if _belongs(root, named) else root):
        elsewhere = f"The agent ended its turn in {folder}, which is not part of the project."
        told = f"{told} {elsewhere} Nothing was checked there.".strip()
    return {**(kind.back(back) if back else {}), **(kind.tell(told) if told else {})}, told


def _judge(said: Mapping[str, Any], kind: Kind, file: Path, times: int) -> tuple[str, str]:
    """What sends the agent back to work, if anything, and what the person should know."""
    try:
        held = file.read_bytes()
    except FileNotFoundError:
        raise settings.SettingsError(f"there is no {file}") from None
    folder, chosen, rules = file.absolute().parent, checks.load(file, held), hashlib.sha256(held).hexdigest()
    conversation = re.sub("[^A-Za-z0-9._-]", "-", str(said.get(kind.session)))[:64]
    log = Writer(home(folder) / "turns.jsonl", conversation or "-")
    ends = [event for event in read(log.path).events if event.kind == KIND] if log.path.exists() else []
    last = ends[-1].data if ends else {"answer": "not checked", "files": None, "settings": rules}
    mine = [event.data for event in ends if event.run == log.run]
    sent = mine[-1]["sent"] if mine and kind.again(said) else 0  # how often it was sent back in this turn
    files = _copy(folder)
    done = _same(files, last["files"]) and last.get("steady") and rules == last["settings"]
    if done and not sent:  # nothing was changed in this turn
        still = f"The work is not proven. No file has changed since the checks said {last['answer']}."
        return "", "" if last["answer"] == "pass" else still
    report = checks.run(chosen, folder)
    log.add(checks.KIND, report.record())
    idle = sent and _same(files, mine[-1]["files"])  # it was sent back and changed nothing
    back = report.answer == "fail" and sent < times and not idle
    after = _copy(folder)
    end = {"answer": report.answer, "sent": sent + 1 if back else 0, "settings": rules}
    log.add(KIND, {"v": 1, **end, "files": after, "steady": _same(files, after)})
    told = "" if back or report.answer == "pass" else f"The work is not proven. {report.answer}: {report.reason}."
    if rules != last["settings"]:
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


def _root(said: Mapping[str, Any], kind: Kind, folder: Path) -> Path:
    """The folder in which the person started the agent.  It may be in another one by now, such as a stranger's."""
    named, codex = os.environ.get(kind.root), "turn_id" in said
    if codex and not named:
        return folder  # Codex names none, but it stays in that one
    if not named:
        raise HookError(f"the agent does not say which project it works on: {kind.root} is not set")
    if codex and not _belongs(folder, Path(named)):  # another agent, which works on that project, has started it
        raise HookError(f"the agent works in {folder}, but {kind.root} names another project")
    return Path(named)


def _belongs(folder: Path, root: Path) -> bool:
    """Whether a folder is part of the project that holds the root.  A repository inside of a project is none."""
    top = _repository(root)
    return _repository(folder) == top and (top is not None or folder.resolve().is_relative_to(root.resolve()))


def _repository(folder: Path) -> Path | None:
    """The top of the repository that a folder is in, if it is in one."""
    places = [folder.resolve(), *folder.resolve().parents]
    return next((place for place in places if (place / ".git").exists()), None)


def _nearest(folder: Path) -> Path:
    """The settings of the project that a folder is in.  Outside a repository, nothing above the folder is trusted."""
    places = [folder, *folder.parents]
    top = next((place for place in places if (place / ".git").exists()), folder)
    inside = places[: places.index(top) + 1]
    return next((place / settings.FILE for place in inside if (place / settings.FILE).is_file()), top / settings.FILE)
