"""Compares JSON files with the schema that they must match.  `checks` runs this in a process of its own."""

import json
from collections.abc import Sequence
from pathlib import Path

from agent_cognition import schema


def main(arguments: Sequence[str]) -> None:
    """Print the answer, the reason and the details, as a JSON list."""
    print(json.dumps(compare(arguments[0], arguments[1:])))


def compare(rules_path: str, patterns: Sequence[str]) -> tuple[str, str, str]:
    """Look in the current folder, and answer pass, fail or not checked, with the reason and the details."""
    try:
        rules = schema.parse(Path(rules_path).read_bytes())
        schema.problems(None, rules)
    except (OSError, ValueError) as error:
        return "not checked", f"the schema {rules_path} can't be used: {error}", ""
    paths: set[Path] = set()
    unread, wrong = [], []
    for pattern in patterns:
        try:
            found = {path for path in Path().glob(pattern) if not path.is_dir()}
        except (NotImplementedError, ValueError, OSError) as error:
            unread.append(f"{pattern!r} can't be looked for: {error}")
            continue
        if not found:
            unread.append(f"no file matches {pattern!r}")
        paths |= found
    for path in sorted(paths):
        name = path.as_posix()
        try:
            wrong += [f"{name}: {problem}" for problem in schema.problems(schema.parse(path.read_bytes()), rules)]
        except (OSError, schema.SchemaError, schema.LimitError) as error:
            unread.append(f"{name} can't be compared: {error}")
        except ValueError as error:
            wrong.append(f"{name}: it is not JSON: {error}")
    if wrong:
        return "fail", f"{len(wrong)} problem(s) in {len(paths)} file(s)", "\n".join(wrong + unread)
    if unread:
        return "not checked", unread[0], "\n".join(unread[1:])
    return "pass", f"{len(paths)} file(s) match {rules_path}", ""
