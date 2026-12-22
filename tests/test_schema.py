from typing import Any

import pytest

from agent_cognition.schema import SHOWN, LimitError, SchemaError, parse, problems, published


@pytest.mark.parametrize("name", ["event", "check-report"])
def test_published_schemas_can_be_used(name: str) -> None:
    assert problems({}, published(name))


@pytest.mark.parametrize(
    ("good", "bad", "schema"),
    [
        (1, "1", {"type": "integer"}),
        (1.0, 1.5, {"type": "integer"}),
        (0, False, {"type": "number"}),
        (None, 0, {"type": ["null", "string"]}),
        (1.0, True, {"const": 1}),
        ([1], [True], {"enum": [[1], "x"]}),
        ("abc", "abc\n", {"pattern": "^[a-c]+$"}),
        ("a$", "a", {"pattern": r"^a[$]$"}),
        ("7", "\u0967", {"pattern": r"^\d$"}),
        ("a", "\u00a0", {"pattern": r"^\S$"}),
        ("\ufeff", "s", {"pattern": r"^[\s]$"}),
        ("s", " ", {"pattern": r"^[\\s]$"}),
        ("-", "a", {"pattern": r"^[\s-]$"}),
        ("-", "a", {"pattern": r"^[-\s]$"}),
        ("ab", "a\r", {"pattern": "^a.$"}),
        ("aab", "b", {"pattern": "^(?:a{1,2}?|[^b])b$"}),
        ("\U0001f600", "ab", {"maxLength": 1}),
        (3, 2, {"exclusiveMinimum": 2}),
        ([1, 2], [1, 1.0], {"uniqueItems": True}),
        ([1, "x"], [1], {"contains": {"type": "string"}}),
        ({"a": 1}, {}, {"required": ["a"]}),
        ({"a": 1}, {"b": 1}, {"properties": {"a": True}, "additionalProperties": False}),
        ({"x-b": 1}, {"x-b": "1"}, {"patternProperties": {"^x-": {"type": "integer"}}, "additionalProperties": False}),
        ({"a": 1}, {"A": 1}, {"propertyNames": {"pattern": "^[a-z]$"}}),
        (3, 15, {"oneOf": [{"maximum": 5}, {"minimum": 2, "maximum": 1}]}),
        (1, "x", {"not": {"type": "string"}}),
        ([[1]], [["x"]], {"$ref": "#/$defs/a", "$defs": {"a": {"items": {"items": {"type": "integer"}}}}}),
    ],
)
def test_good_and_bad_values(good: Any, bad: Any, schema: Any) -> None:
    assert problems(good, schema) == []
    assert problems(bad, schema) != []


def test_a_problem_names_its_place() -> None:
    schema = {"properties": {"a": {"items": {"type": "integer"}}}}
    assert problems({"a": [1, "x"]}, schema) == ['$.a[1]: "x" is not of type integer']


@pytest.mark.parametrize(
    "schema",
    [
        {"properties": {"never-there": {"format": "email"}}},
        {"typ": "string"},
        {"type": "strin"},
        {"minimum": "1"},
        *({"pattern": text} for text in ["(", r"a\Z", "(?i)a", "(?P<n>a)", "a++", "a{,2}", r"[\S]"]),
        *({"pattern": text} for text in [r"(a)\1", r"\ud83d\ude00", r"\p{L}", r"[\s-\uffff]", r"[\t-\s]"]),
        {"items": [{"type": "string"}]},
        {"$ref": "https://example.com/other.json"},
        {"$ref": "#/$defs/missing"},
        {"$ref": "#"},
        {"$ref": "#/$defs/a", "minimum": 1, "$defs": {"a": True}},
        {"$schema": "http://json-schema.org/draft-04/schema#"},
        "not a schema",
    ],
)
def test_a_schema_that_can_not_be_used_is_refused(schema: Any) -> None:
    with pytest.raises(SchemaError):
        problems({}, schema)


@pytest.mark.parametrize("text", ["[" * 100_000, "9" * 5000, "1e999"], ids=["deep", "long", "large"])
def test_more_than_python_can_read_is_said(text: str) -> None:
    with pytest.raises(LimitError):
        parse(text)


@pytest.mark.parametrize("text", ['{"a": 1, "a": 2}', "NaN", "[Infinity]", "{", b"\xff"])
def test_json_is_read_strictly(text: str | bytes) -> None:
    with pytest.raises(ValueError):
        parse(text)


def kind(name: str, **held: Any) -> dict[str, Any]:
    return {"required": ["tool", *held], "properties": {"tool": {"const": name}, **held}, "additionalProperties": False}


KINDS = {"oneOf": [kind("read", path={"type": "string"}), {"$ref": "#/$defs/test"}], "$defs": {"test": kind("test")}}


@pytest.mark.parametrize(
    ("value", "found"),
    [
        ({"tool": "read", "path": "x"}, []),
        ({"tool": "test"}, []),
        ({"tool": "read", "path": 1}, ["$.path: 1 is not of type string"]),
        ({"tool": "read"}, ["$: 'path' is missing"]),
        ({"tool": "test", "path": "x"}, ["$: 'path' is not allowed, only 'tool'"]),
        ({"tool": "delete"}, ['$.tool: "delete" is not one of "read", "test"']),
        ({"tool": ["read"]}, ['$.tool: ["read"] is not one of "read", "test"']),
        ({"path": "x"}, ["$: 'tool' is missing"]),
        ("read", ["$: it fits 2 of the kinds allowed here, not exactly one"]),
    ],
)
def test_what_is_wrong_with_one_of_several_kinds(value: Any, found: list[str]) -> None:
    assert problems(value, KINDS) == found


@pytest.mark.parametrize(
    "parts",
    [
        [kind("a"), kind("a")],
        [kind("a"), {"properties": {"tool": {"const": "b"}}}],
        [kind("a"), {"required": ["tool"], "properties": {"tool": {"const": 1}}}],
        [kind("a"), {"required": ["tool"], "properties": {"tool": {"type": "string"}}}],
        [kind("a"), {"required": ["tool"], "properties": {"tool": True}}],
        [kind("a"), {"required": ["tool"]}],
        [kind("a"), True],
        [True, kind("a")],
    ],
)
@pytest.mark.parametrize("value", [{"tool": "a"}, {"tool": 1}, {}])
def test_kinds_that_nothing_tells_apart(value: Any, parts: list[Any]) -> None:
    fitting = sum(not problems(value, part) for part in parts)
    told = [] if fitting == 1 else [f"$: it fits {fitting} of the kinds allowed here, not exactly one"]
    assert problems(value, {"oneOf": parts}) == told


@pytest.mark.parametrize(
    ("known", "says"), [(0, ""), (2, ", only 'a0', 'a1'"), (SHOWN, ", only 'a0', "), (SHOWN + 1, "")]
)
def test_a_name_that_is_not_allowed_is_told_which_ones_are(known: int, says: str) -> None:
    names: dict[str, object] = {f"a{number}": {} for number in range(known)}
    (found,) = problems({"b": 1}, {"properties": names, "additionalProperties": False})
    assert found.startswith(f"$: 'b' is not allowed{says}") and ("only" in found) == bool(says)
