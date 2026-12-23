"""What an agent can do in a project, each action labelled by what it can change.

An agent may only look at first.  Whoever starts it says whether it may do more, and no text that it reads can.
"""

import json
import os
import re
import sys
import tempfile
import time
from collections.abc import Callable, Iterable, Mapping, Sequence, Set
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal

from agent_cognition import process, schema
from agent_cognition.contract import Contract
from agent_cognition.events import LogError, Writer
from agent_cognition.settings import SettingsError, tables
from agent_cognition.snapshots import SnapshotError, Snapshots
from agent_cognition.workspace import Impossible, Refused, Workspace, encodes

Change = Literal["nothing", "undoable", "permanent"]
CHANGES: tuple[Change, ...] = ("nothing", "undoable", "permanent")  # from the least to the most
Answer = Literal["done", "failed", "refused"]
ACTION, APPROVAL, OUTCOME, UNDO = "action", "approval", "outcome", "undo"  # events in the log
TIMEOUT = 600.0  # seconds, unless a tool sets its own
LISTED = 500  # names of files that are shown at once
NAMED = 5  # of those that could not be opened
HOLE = re.compile(r"\{(\w+)\}", re.ASCII)
# What tells that a variable holds a secret: its name, or its value, such as the address of a database.
SECRET = re.compile("KEY|TOKEN|SECRET|PASS|_PWD|_PAT$|CREDENTIAL|AUTH(?!ORS?(_|$))|COOKIE", re.IGNORECASE)
PASSWORD = re.compile(r"://[^/@\s]*:[^/@\s]+@")
OPTION = ("-", "/") if sys.platform == "win32" else ("-",)  # how the options of a command begin
OTHERS = 30  # names that an agent is shown if it asked for one that is not there
TEXT, NUMBER = {"type": "string"}, {"type": "integer"}
Arguments = Mapping[str, Any]


@dataclass(frozen=True)
class Tool:
    """Something that an agent can use.  What it does not say about itself counts as the worst."""

    name: str
    description: str
    act: Callable[[Workspace, Arguments], str]  # may raise Refused or Impossible
    changes: Change = "permanent"
    takes: Mapping[str, Any] = field(default_factory=dict)  # the schema of each argument
    needs: Sequence[str] = ()  # the arguments that may not be left out
    files: Callable[[Workspace, Arguments], Iterable[str]] = lambda files, given: ()  # to copy even if Git ignores them
    obeys: bool = False  # it changes files only through the workspace, so what that forbids is somebody else's change

    def schema(self) -> dict[str, Any]:
        """What an agent must answer to use it."""
        return {
            "type": "object",
            "description": self.description,
            "required": ["tool", *self.needs],
            "additionalProperties": False,
            "properties": {"tool": {"const": self.name}, **self.takes},
        }


@dataclass(frozen=True)
class Action:
    """One use of a tool, before it happens."""

    tool: str
    arguments: Arguments
    changes: Change

    def record(self) -> dict[str, Any]:
        """The action as schemas/action.json describes it."""
        return {"v": 1, "tool": self.tool, "arguments": dict(self.arguments), "changes": self.changes}


@dataclass(frozen=True)
class Outcome:
    answer: Answer
    text: str  # what the agent is shown
    seconds: float = 0.0
    before: str | None = None  # the copy of the files from before, if the action could change them
    after: str | None = None  # the copy from after it, if there could be one
    changed: Sequence[str] = ()  # the files that differ between the two
    detail: str | None = None  # what only a person is told, because it can name files that the agent may not see

    def record(self) -> dict[str, Any]:
        """The outcome as schemas/outcome.json describes it."""
        found: dict[str, Any] = {"v": 1, "answer": self.answer, "text": self.text, "seconds": self.seconds}
        found |= {} if self.detail is None else {"detail": self.detail}
        found |= {} if self.before is None else {"before": self.before}
        return found | ({} if self.after is None else {"after": self.after, "changed": list(self.changed)})


@dataclass(frozen=True)
class Approval:
    """What a person said to one action."""

    approved: bool
    by: str
    reason: str = ""  # the agent is told this if the answer is no, but not whose answer it was

    def record(self) -> dict[str, Any]:
        """The answer as schemas/approval.json describes it."""
        return {"v": 1, "approved": self.approved is True, "by": self.by, "reason": self.reason}


class Toolbox:
    """The tools that an agent has in a project, and the most that it may change with them.

    For more than is `allowed`, and up to `asks`, `approve` asks a person before each action.
    """

    def __init__(
        self,
        workspace: Workspace,
        tools: Iterable[Tool],
        allowed: Change = "nothing",
        guards: Iterable[Callable[[Action], str]] = (),
        asks: Change = "nothing",
        approve: Callable[[Action], Approval] | None = None,
    ) -> None:
        self.workspace = workspace
        self.tools: dict[str, Tool] = {}
        for tool in tools:
            if tool.name in self.tools:
                raise SettingsError(f"two tools have the name {tool.name!r}")
            self.tools[tool.name] = tool
        self.allowed = allowed
        self.guards = tuple(guards)  # each may say why an action is refused
        self.asks = asks
        self.approve = approve
        self.copies = Snapshots(workspace.folder)
        self._waited = 0.0  # seconds, for a person's answer

    def may(self, changes: Change) -> bool:
        """Whether an agent may do this at once."""
        return CHANGES.index(changes) <= CHANGES.index(self.allowed)

    def may_ask(self, changes: Change) -> bool:
        """Whether there is a person who can approve this."""
        return self.approve is not None and CHANGES.index(changes) <= CHANGES.index(self.asks)

    def known(self) -> list[str]:
        """The names of the tools that it may use, also if a person must approve that and nobody is there now."""
        most = max(map(CHANGES.index, (self.allowed, self.asks)))
        return [tool.name for tool in self.tools.values() if CHANGES.index(tool.changes) <= most]

    def usable(self) -> list[Tool]:
        """The tools that change no more than is allowed, or than somebody can approve."""
        return [tool for tool in self.tools.values() if self.may(tool.changes) or self.may_ask(tool.changes)]

    def contract(self) -> Contract:
        """What to ask a model for, so that it picks one action.  Tools that it may not use are not offered."""
        usable = self.usable()
        if not usable:
            raise ValueError(f"no tool changes as little as is allowed here, which is {self.allowed}")
        offered = {tool.name: tool.schema() for tool in usable}
        examples = [{"tool": "read", "path": "README.md"}] if offered.get("read") == LOOKING[1].schema() else []
        return Contract("action", {"type": "object", "oneOf": list(offered.values()), "examples": examples})

    def action(self, value: Mapping[str, Any]) -> Action:
        """The action that a model asked for."""
        arguments = {name: held for name, held in value.items() if name != "tool"}
        return Action(value["tool"], arguments, self.tools[value["tool"]].changes)

    def act(self, action: Action, log: Writer | None = None) -> Outcome:
        """Do it, unless it could change more than is allowed and no person approves it.

        The log learns of it before it happens, so that a crash does not hide it.
        """
        if tool := self.tools.get(action.tool):  # whatever the action says of itself
            action = replace(action, changes=tool.changes)
        begins = log.add(ACTION, action.record()) if log else None
        outcome = self._done(action, log)
        if log and begins:
            log.add(OUTCOME, {**outcome.record(), "action": begins.seq})
        return outcome

    def undo(self, before: str, log: Writer | None = None) -> list[str]:
        """Bring back the files of a copy that an outcome names, and say which.  What was there is kept too."""
        now, files = self.copies.restore(before)
        try:
            if log:
                log.add(UNDO, {"v": 1, "to": before, "from": now, "changed": files})
        except (LogError, OSError) as error:  # such as a log that went back with the files
            raise SnapshotError(
                f"the files are back, but the log can't say so: {error} (what was there until now is in the copy {now})"
            ) from None
        return files

    def _done(self, action: Action, log: Writer | None) -> Outcome:
        tool = self.tools.get(action.tool)
        if not tool:
            return Outcome("refused", f"there is no tool {action.tool!r}")
        if wrong := schema.problems({**action.arguments, "tool": action.tool}, tool.schema()):
            return Outcome("refused", f"the arguments do not fit: {'; '.join(wrong)}")
        if why := self._forbids(action):
            return Outcome("refused", why)
        for guard in self.guards:
            if why := guard(action):
                return Outcome("refused", why)
        if why := self._asked(action, log):
            return Outcome("refused", why)
        if tool.changes == "nothing":
            return self._tried(tool, action.arguments)
        try:
            files = list(tool.files(self.workspace, action.arguments))
            before = self.copies.take(files)
        except Refused as error:
            return Outcome("refused", str(error))
        except (Impossible, SnapshotError, OSError) as error:
            text, detail = self._told(error)
            return Outcome("failed", text, detail=detail)
        outcome = replace(self._tried(tool, action.arguments), before=before)
        judged = tool.changes == "undoable" and not tool.obeys  # what is done for good stays, so its files stay too
        try:
            now = list(tool.files(self.workspace, action.arguments))
            after, changed = self.copies.take_again(before, now, set(now).difference(files))
        except (Refused, Impossible, SnapshotError, OSError) as error:
            text, detail = self._told(error)
            unknown = f"which files it changed is not known: {text}"
            if judged:  # it may have changed what it may not
                return self._taken_back(replace(outcome, detail=detail), before, unknown)
            return replace(outcome, text=f"{outcome.text}\n({unknown})", detail=detail)
        outcome = replace(outcome, after=after, changed=changed)
        wrong = [why for name in changed if (why := self.workspace.fixed(name))] if judged else []
        return self._taken_back(outcome, before, wrong[0]) if wrong else outcome

    def permit(self, action: Action, log: Writer | None = None) -> str:
        """Why the engine may not do this for the agent, or nothing.  A person is asked if need be."""
        return self._forbids(action) or self._asked(action, log)

    def _forbids(self, action: Action) -> str:
        if self.may(action.changes) or self.may_ask(action.changes):
            return ""
        what = {"undoable": "files", "permanent": "something for good"}.get(action.changes)
        return f"{action.tool} can change {what}, and that is not allowed here"

    def _asked(self, action: Action, log: Writer | None) -> str:
        if self.may(action.changes):
            return ""
        if not self.approve:
            return "there is nobody to ask"
        begun = time.monotonic()
        said = self.approve(action)
        self._waited += time.monotonic() - begun
        if log:
            log.add(APPROVAL, said.record())
        if said.approved is True:
            return ""
        return f"the person who was asked said no{': ' if said.reason else ''}{said.reason}"

    def _taken_back(self, outcome: Outcome, before: str, why: str) -> Outcome:
        """The files as they were before an action that changed what it may not, or may have.

        Nobody can tell its changes from those that somebody else made meanwhile, so a person is told which copy has
        all of them.
        """
        try:
            now, files = self.copies.restore(before)
        except (SnapshotError, OSError) as error:
            text, detail = self._told(error)
            text = f"{outcome.text}\n({why}, but its changes could not be taken back: {text})"
            told = "; ".join(dict.fromkeys(filter(None, (outcome.detail, detail)))) or None
            return replace(outcome, answer="failed", text=text, detail=told)
        text = f"{outcome.text}\n(all changes to the files since it began were taken back: {why})"
        told = f"the copy {now} holds what was taken back: {', '.join(files) or 'nothing'}"
        told = f"{outcome.detail}; {told}" if outcome.detail else told
        return replace(outcome, answer="failed", text=text, after=before, changed=(), detail=told)

    def _told(self, error: Exception) -> tuple[str, str | None]:
        """What the agent is told of an error, and what only a person is, because it can name any file."""
        if isinstance(error, SnapshotError) and not self.workspace.sees_all():
            return "the files could not be copied, and the person who runs this can see why", str(error)
        return why(error), None

    def _tried(self, tool: Tool, arguments: Arguments) -> Outcome:
        begun = time.monotonic() - self._waited  # a person may be asked meanwhile, and that takes no work
        answer: Answer = "done"
        try:
            text = tool.act(self.workspace, arguments)
        except Refused as error:
            answer, text = "refused", str(error)
        except (Impossible, OSError) as error:
            answer, text = "failed", why(error)
        return Outcome(answer, text, round(time.monotonic() - self._waited - begun, 3))


def why(error: Exception) -> str:
    """What an agent is told of an error.  The system's own text can hold paths of this machine."""
    return (error.strerror if isinstance(error, OSError) else None) or str(error)


def some(names: Sequence[str]) -> str:
    """The first of some names, and how many more there are."""
    return ", ".join(names[:NAMED]) + (f" and {len(names) - NAMED} more" if len(names) > NAMED else "")


def _list(files: Workspace, given: Arguments) -> str:
    names = files.names(given.get("files", "**"))
    more = [f"(and {len(names) - LISTED} more, so ask for fewer with 'files')"] if len(names) > LISTED else []
    more += ["(a name with / at its end is a folder that can't be opened)"] if any(n[-1] == "/" for n in names) else []
    return "\n".join([*names[:LISTED], *more]) or _others(files)


def _search(files: Workspace, given: Arguments) -> str:
    pattern = given.get("files", "**")
    found, count, unread = files.search(given["text"], pattern)
    if not found:  # an agent that asked for too few files would take it for a proof
        searched = len(set(files.names(pattern)).difference(unread))
        found = [f"no line holds it, in {searched} file{'' if searched == 1 else 's'}"]
    more = [f"({count - len(found)} more lines hold it)"] if count > len(found) else []
    if unread:
        more += [f"(not searched, because they are too large, closed or not text in UTF-8: {some(unread)})"]
    return "\n".join([*found, *more])


def _others(files: Workspace) -> str:
    """What to look at instead, for an agent that guessed a name."""
    names = files.names()
    more = f"\n(and {len(names) - OTHERS} more)" if len(names) > OTHERS else ""
    return "no file has such a name; there are these:\n" + "\n".join(names[:OTHERS]) + more if names else "no file"


def _file(files: Workspace, given: Arguments) -> list[str]:
    return [files.place(given["path"])[1]]


FILES = "Which files, as a pattern: * is any name, and ** any number of folders."
LOOKING = (
    Tool(
        "list",
        "Lists the names of files, but not those in hidden folders.",
        _list,
        "nothing",
        {"files": {**TEXT, "description": FILES}},
    ),
    Tool(
        "read",
        "Shows a file.",
        lambda files, given: files.read(given["path"], int(given.get("line", 1))),
        "nothing",
        {"path": TEXT, "line": {**NUMBER, "description": "Where to begin, if not at line 1."}},
        ["path"],
    ),
    Tool(
        "search",
        "Shows the lines that hold a text, but not those in hidden folders.",
        _search,
        "nothing",
        {"text": {**TEXT, "description": "Taken as it is, not as a pattern."}, "files": {**TEXT, "description": FILES}},
        ["text"],
    ),
)
CHANGING = (
    Tool(
        "write",
        "Writes a whole file, new or not.",
        lambda files, given: files.write(given["path"], given["text"]),
        "undoable",
        {"path": TEXT, "text": TEXT},
        ["path", "text"],
        _file,
        obeys=True,
    ),
    Tool(
        "replace",
        "Replaces a text in a file.",
        lambda files, given: files.replace(given["path"], given["old"], given["new"]),
        "undoable",
        {"path": TEXT, "old": {**TEXT, "description": "It must stand there exactly once."}, "new": TEXT},
        ["path", "old", "new"],
        _file,
        obeys=True,
    ),
    Tool(
        "delete",
        "Deletes a file.",
        lambda files, given: files.delete(given["path"]),
        "undoable",
        {"path": TEXT},
        ["path"],
        _file,
        obeys=True,
    ),
)
SHAPE = {
    "type": "object",
    "required": ["run", "description"],
    "additionalProperties": False,
    "properties": {
        "run": {"type": "array", "minItems": 1, "items": {"type": "string", "minLength": 1}},
        "description": {"type": "string", "minLength": 1},
        "changes": {"enum": list(CHANGES)},
        "takes": {"type": "object", "additionalProperties": {"type": "string"}},
        "timeout": {"type": "number", "exclusiveMinimum": 0},
        "keep": {"type": "array", "items": {"type": "string"}},
    },
}


def load(path: Path) -> list[Tool]:
    """The commands that a settings file gives to agents."""
    return [_checked(name, table, f"{path}: the tool {name!r}") for name, table in named(path, "tools", SHAPE).items()]


def named(path: Path, part: str, shape: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """The tables of a part of the settings, if all have this shape."""
    found = tables(path, part)
    for name, table in found.items():
        try:
            json.dumps(table, allow_nan=False)
            wrong = schema.problems(table, shape)
        except (TypeError, ValueError) as error:  # a day, or a number that JSON does not have
            wrong = [str(error)]
        if wrong:
            raise SettingsError(f"{path}: {part}.{name}: {wrong[0].removeprefix('$: ').removeprefix('$.')}")
    return found


def _checked(name: str, table: Mapping[str, Any], where: str) -> Tool:
    if name in {tool.name for tool in (*LOOKING, *CHANGING)}:
        raise SettingsError(f"{where} has the name of a tool that the engine brings")
    run, takes = table["run"], table.get("takes", {})
    if HOLE.search(run[0]):
        raise SettingsError(f"{where} must name its program itself")
    if {hole for part in run for hole in HOLE.findall(part)} != takes.keys() or "tool" in takes:
        raise SettingsError(
            f"{where} must describe each {{name}} of 'run' under 'takes', and no other; 'tool' is taken"
        )
    arguments = {one: {**TEXT, "description": text} for one, text in takes.items()}
    act = _command(run, table.get("timeout", TIMEOUT), {name.upper() for name in table.get("keep", [])})
    return Tool(name, table["description"], act, table.get("changes", "permanent"), arguments, tuple(takes))


def _command(run: Sequence[str], timeout: float, keep: Set[str]) -> Callable[[Workspace, Arguments], str]:
    def act(files: Workspace, given: Arguments) -> str:
        filled = [HOLE.sub(lambda hole: str(given[hole[1]]), part) for part in run[1:]]
        for part, whole in zip(run[1:], filled, strict=True):
            if HOLE.match(part) and whole.startswith(OPTION):
                raise Refused(
                    f"{part!r} may not begin with {whole[0]!r}, because the command could take it for an option"
                )
        if any("\0" in one or not encodes(one) for one in given.values()):
            raise Impossible("an argument holds a sign that no command can take")
        program = process.find(run[0], files.folder)
        if not program:
            raise Impossible(f"there is no command {run[0]!r}")
        if given and program.casefold().endswith((".cmd", ".bat")):
            raise Refused(f"{run[0]} is a batch file, and Windows would read a part of an argument as a command")
        secret = {name for name, held in os.environ.items() if SECRET.search(name) or PASSWORD.search(held)}
        kept = {name: held for name, held in os.environ.items() if name not in secret or name.upper() in keep}
        with tempfile.TemporaryFile() as out:
            end = process.run([program, *filled], files.folder, out, timeout, environment=kept, alone=True)
            text, cut = process.ending(out)
        shown = "\n".join([end.reason, *(["(only the end is shown)"] if cut else []), text]).rstrip()
        if end.code != 0:
            raise Impossible(shown)
        return shown

    return act
