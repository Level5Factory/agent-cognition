"""What an agent in some role may do in a project, as the project's settings say.  Without them it may only look."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent_cognition.actions import CHANGES, Action, Approval, Change, Tool, Toolbox, named
from agent_cognition.settings import SettingsError
from agent_cognition.workspace import Workspace

TEXTS = {"type": "array", "items": {"type": "string", "minLength": 1}}
SHAPE = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "tools": TEXTS,
        "allowed": {"enum": list(CHANGES)},
        "asks": {"enum": list(CHANGES)},
        "paths": TEXTS,
        "change": TEXTS,
    },
}


@dataclass(frozen=True)
class Role:
    name: str
    tools: tuple[str, ...] | None = None  # their names, if not all
    allowed: Change = "nothing"  # the most that it may change at once
    asks: Change | None = None  # the most that it may change after a person has approved it
    paths: tuple[str, ...] | None = None  # patterns of the files that it may see, if not all
    change: tuple[str, ...] | None = None  # and of those that it may change, if not all that it sees

    def __post_init__(self) -> None:
        if self.asks is not None and CHANGES.index(self.asks) <= CHANGES.index(self.allowed):
            raise SettingsError(f"the role {self.name!r}: 'asks' must name more than 'allowed', which is the rest")

    def toolbox(
        self,
        files: Workspace,
        tools: Iterable[Tool],
        approve: Callable[[Action], Approval] | None = None,
        guards: Iterable[Callable[[Action], str]] = (),
    ) -> Toolbox:
        """What this role may use of these tools, on what it may see and change of these files."""
        held = list(tools)
        if unknown := sorted(set(self.tools or ()).difference(tool.name for tool in held)):
            raise SettingsError(f"the role {self.name!r}: there is no tool {unknown[0]!r}")
        its = [tool for tool in held if self.tools is None or tool.name in self.tools]
        asks = self.asks or self.allowed
        return Toolbox(files.only(self.paths, self.change), its, self.allowed, guards, asks, approve)


def load(path: Path) -> dict[str, Role]:
    """The roles that a settings file names."""
    found = {}
    for name, table in named(path, "roles", SHAPE).items():
        held: dict[str, Any] = {key: tuple(value) if isinstance(value, list) else value for key, value in table.items()}
        found[name] = Role(name, **held)
    return found
