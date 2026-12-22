"""Checks JSON against a schema, with the standard library alone.

It knows a part of JSON Schema: the keywords in `KEYWORDS`, as drafts 7, 2019-09 and 2020-12 define them.  A schema that
uses anything else is refused, because ignoring a keyword would let bad data pass.
"""

import json
import math
from collections.abc import Callable, Iterator
from functools import cache
from importlib import resources
from typing import Any
from urllib.parse import unquote

from agent_cognition import pattern

DIALECTS = {f"json-schema.org/{draft}/schema" for draft in ("draft-07", "draft/2019-09", "draft/2020-12")}
SHOWN = 12  # names that a problem lists at most
NOTES = {"$schema", "$id", "$comment", "title", "description", "default", "examples"}  # they do not limit the value
NOTES |= {"deprecated", "readOnly", "writeOnly"}


class SchemaError(ValueError):
    """The schema can't be used, so nothing was checked."""


class LimitError(ValueError):
    """It may be JSON, but it is more than Python can read."""


def parse(text: str | bytes) -> Any:
    """Read JSON strictly: a repeated name, NaN and Infinity are errors."""

    def pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
        found = dict(items)
        if len(found) != len(items):
            raise ValueError("a name is repeated in one object")
        return found

    def constant(name: str) -> None:
        raise ValueError(f"{name} is not JSON")

    def integer(digits: str) -> int:
        try:
            return int(digits)
        except ValueError:
            raise LimitError("a number in it is too long") from None

    def fraction(digits: str) -> float:
        if math.isinf(found := float(digits)):
            raise LimitError("a number in it is too large")
        return found

    hooks: dict[str, Any] = {"parse_constant": constant, "parse_int": integer, "parse_float": fraction}
    try:
        return json.loads(text, object_pairs_hook=pairs, **hooks)
    except RecursionError:
        raise LimitError("it is nested too deeply") from None


@cache
def published(name: str) -> Any:
    """One of the schemas that this package publishes, such as "event"."""
    return parse(resources.files(__package__).joinpath("schemas", f"{name}.json").read_bytes())


def problems(value: Any, schema: Any) -> list[str]:
    """What is wrong with the value, each with its place.  Raises SchemaError if the schema can't be used."""
    try:
        _usable(schema, schema, "#", set())
        return list(_problems(value, schema, schema, "$"))
    except RecursionError:
        raise SchemaError("the schema or the value is nested too deeply") from None


def _number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


TYPES: dict[str, Callable[[Any], bool]] = {
    "null": lambda v: v is None,
    "boolean": lambda v: isinstance(v, bool),
    "string": lambda v: isinstance(v, str),
    "number": _number,
    "integer": lambda v: _number(v) and (isinstance(v, int) or v.is_integer()),
    "array": lambda v: isinstance(v, list),
    "object": lambda v: isinstance(v, dict),
}


def _same(value: Any) -> Any:
    """A key that is equal for equal JSON values: 1 is 1.0, but true is not 1."""
    if isinstance(value, dict):
        return "object", frozenset((k, _same(v)) for k, v in value.items())
    if isinstance(value, list):
        return "array", tuple(_same(v) for v in value)
    return "number" if _number(value) else type(value).__name__, value


def _target(root: Any, ref: str) -> Any:
    if ref != "#" and not ref.startswith("#/"):
        raise SchemaError(f"it points outside itself, to {ref!r}")
    found = root
    for part in ref.split("/")[1:]:
        name = unquote(part).replace("~1", "/").replace("~0", "~")
        try:
            found = found[int(name)] if isinstance(found, list) else found[name]
        except (KeyError, IndexError, ValueError, TypeError):
            raise SchemaError(f"it points to {ref!r}, which is not there") from None
    return found


def _count(value: Any) -> bool:
    return TYPES["integer"](value) and value >= 0


def _types(value: Any) -> bool:
    names = value if isinstance(value, list) else [value]
    return bool(names) and all(isinstance(name, str) and name in TYPES for name in names)


# The keywords, and what each must hold.  Those with a schema inside are looked into as well.
ONE = {"additionalProperties", "propertyNames", "items", "contains", "not"}
NAMED = {"properties", "patternProperties", "$defs", "definitions"}
SEVERAL = {"allOf", "anyOf", "oneOf"}
KEYWORDS: dict[str, Callable[[Any], bool]] = {
    **dict.fromkeys(ONE, lambda v: True),
    **dict.fromkeys(NAMED, TYPES["object"]),
    **dict.fromkeys(SEVERAL, lambda v: isinstance(v, list) and bool(v)),
    "$ref": TYPES["string"],
    "type": _types,
    "enum": TYPES["array"],
    "const": lambda v: True,
    "required": lambda v: isinstance(v, list) and all(isinstance(name, str) for name in v),
    "pattern": TYPES["string"],
    "uniqueItems": TYPES["boolean"],
    **dict.fromkeys(("minLength", "maxLength", "minItems", "maxItems", "minProperties", "maxProperties"), _count),
    **dict.fromkeys(("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"), _number),
}


def _usable(schema: Any, root: Any, place: str, seen: set[int]) -> None:
    if isinstance(schema, bool) or id(schema) in seen:
        return
    if not isinstance(schema, dict):
        raise SchemaError(f"at {place} there is no schema")
    seen.add(id(schema))
    dialect = schema.get("$schema", "")
    if schema is root and dialect and str(dialect).split("://")[-1].rstrip("#") not in DIALECTS:
        raise SchemaError(f"it is written for {dialect}, which this validator does not know")
    if schema is not root and {"$id", "$schema"} & schema.keys():
        raise SchemaError(f"at {place} another schema begins, which this validator does not know")
    if "$ref" in schema and schema.keys() - NOTES - {"$ref", "$defs", "definitions"}:
        raise SchemaError(f"at {place} other keywords stand beside $ref, and the drafts disagree on what that means")
    for word, held in schema.items():
        where = f"{place}/{word}"
        if word in NOTES:
            continue
        if word not in KEYWORDS:
            raise SchemaError(f"at {place} it uses {word!r}, which this validator does not know")
        if not KEYWORDS[word](held):
            raise SchemaError(f"at {where} there is a value that {word!r} can't have")
        for text in [held] if word == "pattern" else held if word == "patternProperties" else []:
            try:
                pattern.compiled(text)
            except ValueError as error:
                raise SchemaError(f"at {place} {error}") from None
        if word in ONE:
            _usable(held, root, where, seen)
        elif word in NAMED:
            for name, inner in held.items():
                _usable(inner, root, f"{where}/{name}", seen)
        elif word in SEVERAL:
            for number, inner in enumerate(held):
                _usable(inner, root, f"{where}/{number}", seen)
        elif word == "$ref":
            _usable(_target(root, held), root, held, seen)


def kinds(schema: Any, root: Any) -> tuple[str, dict[str, Any]] | None:
    """The name that tells the kinds of a "oneOf" apart, and the schema of each, if each requires its own text there."""
    parts = [_target(root, part["$ref"]) if isinstance(part, dict) and "$ref" in part else part for part in schema]
    if not all(isinstance(part, dict) for part in parts):
        return None
    for name in parts[0].get("required", []):
        held = [part.get("properties", {}).get(name) for part in parts if name in part.get("required", [])]
        texts = [one["const"] for one in held if isinstance(one, dict) and isinstance(one.get("const"), str)]
        if len(parts) == len(texts) == len(set(texts)):
            return name, dict(zip(texts, parts, strict=True))
    return None


LIMITS: dict[str, tuple[str, Callable[[Any, Any], bool], str]] = {
    "minimum": ("number", lambda v, n: v >= n, "is less than"),
    "maximum": ("number", lambda v, n: v <= n, "is more than"),
    "exclusiveMinimum": ("number", lambda v, n: v > n, "is not more than"),
    "exclusiveMaximum": ("number", lambda v, n: v < n, "is not less than"),
    "minLength": ("string", lambda v, n: len(v) >= n, "is shorter than"),
    "maxLength": ("string", lambda v, n: len(v) <= n, "is longer than"),
    "minItems": ("array", lambda v, n: len(v) >= n, "has fewer items than"),
    "maxItems": ("array", lambda v, n: len(v) <= n, "has more items than"),
    "minProperties": ("object", lambda v, n: len(v) >= n, "has fewer names than"),
    "maxProperties": ("object", lambda v, n: len(v) <= n, "has more names than"),
}


def _short(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= 60 else text[:57] + "..."


def _problems(value: Any, schema: Any, root: Any, place: str) -> Iterator[str]:
    if isinstance(schema, bool):
        if not schema:
            yield f"{place}: nothing is allowed here"
        return
    if "$ref" in schema:
        yield from _problems(value, _target(root, schema["$ref"]), root, place)
        return
    if "type" in schema:
        types = [schema["type"]] if isinstance(schema["type"], str) else schema["type"]
        if not any(TYPES[name](value) for name in types):
            yield f"{place}: {_short(value)} is not of type {' or '.join(types)}"
            return
    if "const" in schema and _same(value) != _same(schema["const"]):
        yield f"{place}: {_short(value)} is not {_short(schema['const'])}"
    if "enum" in schema and _same(value) not in [_same(v) for v in schema["enum"]]:
        yield f"{place}: {_short(value)} is not one of {', '.join(map(_short, schema['enum']))}"
    for word, (kind, holds, says) in LIMITS.items():
        if word in schema and TYPES[kind](value) and not holds(value, schema[word]):
            yield f"{place}: {_short(value)} {says} {schema[word]}"
    if isinstance(value, str) and "pattern" in schema and not pattern.compiled(schema["pattern"]).search(value):
        yield f"{place}: {_short(value)} does not match {schema['pattern']}"
    if isinstance(value, list):
        yield from _in_list(value, schema, root, place)
    if isinstance(value, dict):
        yield from _in_object(value, schema, root, place)
    yield from _combined(value, schema, root, place)


def _in_list(value: list[Any], schema: dict[str, Any], root: Any, place: str) -> Iterator[str]:
    for number, item in enumerate(value):
        yield from _problems(item, schema.get("items", True), root, f"{place}[{number}]")
    if schema.get("uniqueItems") and len({_same(item) for item in value}) != len(value):
        yield f"{place}: an item is repeated"
    if "contains" in schema and not any(_fits(item, schema["contains"], root) for item in value):
        yield f"{place}: no item fits what it must contain"


def _in_object(value: dict[str, Any], schema: dict[str, Any], root: Any, place: str) -> Iterator[str]:
    known = schema.get("properties", {})
    for name in schema.get("required", []):
        if name not in value:
            yield f"{place}: {name!r} is missing"
    for name, held in value.items():
        if not _fits(name, schema.get("propertyNames", True), root):
            yield f"{place}: the name {name!r} is not allowed"
        patterns = schema.get("patternProperties", {})
        fitting = [inner for text, inner in patterns.items() if pattern.compiled(text).search(name)]
        fitting += [known[name]] if name in known else []
        other = schema.get("additionalProperties", True)
        if not fitting and other is False:
            may = f", only {', '.join(map(repr, known))}" if 0 < len(known) <= SHOWN and not patterns else ""
            yield f"{place}: {name!r} is not allowed{may}"
            continue
        for inner in fitting or [other]:
            yield from _problems(held, inner, root, f"{place}.{name}")


def _combined(value: Any, schema: dict[str, Any], root: Any, place: str) -> Iterator[str]:
    for part in schema.get("allOf", []):
        yield from _problems(value, part, root, place)
    if "anyOf" in schema and not any(_fits(value, part, root) for part in schema["anyOf"]):
        yield f"{place}: it fits none of the kinds allowed here"
    if "oneOf" in schema:
        yield from _in_one(value, schema["oneOf"], root, place)
    if "not" in schema and _fits(value, schema["not"], root):
        yield f"{place}: it is of a kind that is not allowed here"


def _in_one(value: Any, parts: list[Any], root: Any, place: str) -> Iterator[str]:
    if isinstance(value, dict) and (known := kinds(parts, root)):  # so that it can be told what is wrong
        name, those = known
        if name not in value:
            yield f"{place}: {name!r} is missing"
        elif not isinstance(value[name], str) or value[name] not in those:
            yield f"{place}.{name}: {_short(value[name])} is not one of {', '.join(map(_short, those))}"
        else:
            yield from _problems(value, those[value[name]], root, place)
    elif (fits := sum(_fits(value, part, root) for part in parts)) != 1:
        yield f"{place}: it fits {fits} of the kinds allowed here, not exactly one"


def _fits(value: Any, schema: Any, root: Any) -> bool:
    return next(_problems(value, schema, root, "$"), None) is None
