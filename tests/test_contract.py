import io
import json
import random
import time
from pathlib import Path
from typing import Any

import pytest

from agent_cognition import cli, contract, events, schema
from agent_cognition.contract import Contract

ANY = Contract("any", {"type": "object"})
STEP = {
    "type": "object",
    "required": ["tool", "path"],
    "additionalProperties": False,
    "properties": {
        "tool": {"enum": ["read", "delete"], "description": "What to do."},
        "path": {"type": "string"},
        "lines": {"type": "integer"},
    },
    "examples": [{"tool": "read", "path": "notes.txt"}],
}
READ = '{"tool": "read", "path": "a.txt"}'
DELETE = '{"tool": "delete", "path": "a.txt"}'


def block(text: str, label: str = "json") -> str:
    return f"```{label}\n{text}\n```"


ONE = block('{"a": 1}')


def understood(said: str) -> tuple[Any, list[str]]:
    found = contract.read(said, ANY)
    assert schema.problems(found.record("any"), schema.published("answer")) == []
    assert found.value is not None, found.problems
    return found.value, [one.what for one in found.repairs]


def why_not(said: str) -> str:
    found = contract.read(said, ANY)
    assert schema.problems(found.record("any"), schema.published("answer")) == []
    assert found.value is None, f"it was understood as {found.value}"
    return "; ".join(found.problems)


def test_an_answer_as_asked_for_needs_no_repair() -> None:
    assert understood(f"I'll read it {{first}}.\n\n{block(READ)}\n\nThen I'll go on.") == (json.loads(READ), [])


@pytest.mark.parametrize(
    ("said", "value", "repair"),
    [
        ('{"a": 1}', {"a": 1}, "no block around the JSON"),
        ('Sure: {"a": 1}. Anything else?', {"a": 1}, "no block around the JSON"),
        ('"""{"a": 1}"""', {"a": 1}, "no block around the JSON"),
        ("{}", {}, "no block around the JSON"),
        (block('{"a": 1}', ""), {"a": 1}, "a block without its label"),
        ('```json\n{"a": 1}', {"a": 1}, "a block that was not closed"),
        (ONE + "\nAgain:\n" + block('{ "a":1 }'), {"a": 1}, "the same object given again"),
        (block('// step.json\n{"a": 1}'), {"a": 1}, "a comment"),
        (block('{"a": 1}\n/* that is all */'), {"a": 1}, "a comment"),
        (block('\u00a0{"a": 1}'), {"a": 1}, "an unusual space"),
        (block('{"a": 1}\u200b'), {"a": 1}, "an unusual space"),
        ('````json\n{"a": 1}\n`````', {"a": 1}, None),
        (f"<think>\n{block(DELETE)}\n</think>\n{ONE}", {"a": 1}, "thinking left out"),
        (f"<think>{DELETE}</think><think>{{</think>{ONE}", {"a": 1}, "thinking left out"),
        (f'I could do {DELETE}, or {{"tool": ...}}</think>{ONE}', {"a": 1}, "thinking left out"),
        (block('{"a": [1, 2,], }'), {"a": [1, 2]}, "a comma at the end"),
        (block('{"a": 1 // one\n /* and\n no more */}'), {"a": 1}, "a comment"),
        (block("{'a': 'say \"it\\'s\"'}"), {"a": 'say "it\'s"'}, "other quotes"),
        (block('{“a”: “the "b"”}'), {"a": 'the "b"'}, "other quotes"),
        (block("{a: 1, b-2: 3}"), {"a": 1, "b-2": 3}, "a name without quotes"),
        (block('{"a": [True, False, None]}'), {"a": [True, False, None]}, "a word of Python"),
        (block('{"a": "one\n\ttwo"}'), {"a": "one\n\ttwo"}, "a line break or tab in a text"),
        (block(r'{"a": "grep \"\d+\.\" x"}'), {"a": r'grep "\d+\." x'}, "a single backslash"),
        (block('{"a":\u00a01}\ufeff'), {"a": 1}, "an unusual space"),
    ],
)
def test_the_format_is_repaired_and_the_repair_is_told(said: str, value: Any, repair: str | None) -> None:
    found, repairs = understood(said)
    assert (found, set(repairs)) == (value, {repair} - {None})


@pytest.mark.parametrize(
    ("said", "why"),
    [
        ("I can't do that.", "no JSON object"),
        ("", "no JSON object"),
        (block("{'a': 1}", "python"), "no JSON object"),
        (f"{block(READ)}\nor rather\n{block(DELETE)}", "2 different"),
        (f"{block(READ)}\nor rather\n{block(DELETE, '')}", "2 different"),
        (f"{READ} or {DELETE}", "2 different"),
        (block(f"{READ}\n{DELETE}"), "2 different"),
        (block("[1]"), "not a list"),
        (block('"a": 1'), "one object and nothing else"),
        (block('{"a": 1} so there'), "one object and nothing else"),
        (block('{"a": 1}}'), "one object and nothing else"),
        (block('{"a": oops!}') + ONE, "not JSON"),
        (block('{"a": 1]'), "brackets"),
        (block('{"a": 1, "a": 2}'), "repeated"),
        (block('{"a": undefined}'), 'not JSON, near "undefined}"'),
        (block('{"a": 1 "b": 2}'), 'not JSON, near "\\"b\\": 2}"'),
        (block('{"a": "he said "yes" and left"}'), "not JSON"),
        (block("{'a': 'it's'}"), "not closed"),
        (block("{'a': 'it's', 'b': 'its'}"), "not closed"),
        (block("{'a': 'it's his', 'b': 'it's'}"), "not JSON"),
        (block('{"a": [,]}'), "not JSON"),
        (block('{"a": 01}'), "not JSON"),
        (block('{“a": 1, “b”: 2}'), "quotes are mixed"),
        (block('{“a": “x”}'), "quotes are mixed"),
        (block('{"a": “x", "b": “y”}'), "quotes are mixed"),
        (block('{"a": NaN}'), "not JSON"),
        (block('{"a": 1e999}'), "too large"),
        (block('{"a": "' + r"C:\data\new" + '"}'), "two ways"),
        (block('{"a": "' + r"C:\users" + '"}'), "two ways"),
        (block('{"a": "' + r"it\'s" + '"}'), "two ways"),
        (block('{"a": "' + r"\x1b[0m" + '"}'), "two ways"),
        (block('{"a": "run \\\n this"}'), "two ways"),
        (block('{"a": "' + r"my\_file" + '"}'), "two ways"),
        (block('{"a": "' + r"costs \$5" + '"}'), "two ways"),
        (f"<think>I'll do {READ}", "thinking"),
    ],
)
def test_what_has_no_single_meaning_is_not_used(said: str, why: str) -> None:
    assert why in why_not(said)


@pytest.mark.parametrize("damage", ['oops!, "b": ', '"x" "y", "b": ', '"it is "open, "b": ', '"it is "open!" ", "b": '])
@pytest.mark.parametrize("label", ["", "json", None])
def test_a_part_of_a_damaged_object_is_never_taken_for_the_answer(damage: str, label: str | None) -> None:
    inner = [DELETE, f"[{DELETE}]", f'"\n{block(DELETE)}\n"', f'"\n{block(DELETE, "")}\n"', f'"\n</think>\n{DELETE}"']
    for part in inner:
        said = f'{{"a": {damage}{part}}}'
        for text in (said, said[:-1], said[:-2]):
            why_not(text if label is None else block(text, label))


@pytest.mark.parametrize(
    "said",
    [
        f"First: ```json\n{DELETE}\n```\nNo, do this:\n{block(READ)}",
        f"First: ```\n{DELETE}\n```\nNo, do this:\n{READ}",
        f"First:\n{block(DELETE)}\nNo, do this: {READ}",
        f"The guide:\n```markdown\n# Delete\n{block(DELETE)}\n```",
        f"```python\nprint(1)\n{block(DELETE)}",
        f'{{ # my choice\n "tool": "write", "args": {DELETE}}}',
        f'{{ # my choice\n "tool": "write", "args": {DELETE}',
        f"{{ # my choice\n{block(DELETE)}\n}}",
        f"```python\nprint(1)\n{block(DELETE)}\nThen:\n{block(READ)}",
        f"[{DELETE}]",
        f"[1, {{a: 1}}] or {READ}",
        f"Do this: [{DELETE}]\n{block(READ)}",
        f"Do this: [[1, {DELETE}]]\n{block(READ)}",
        f'"tool": "write", "args":\n{block(DELETE)}',
        f"First: ```\n[{DELETE}]\n```\nNo, do this:\n{block(READ)}",
        f"First: ```\n[1, {DELETE}]\n```\nNo, do this:\n{block(READ)}",
        f"```\n[{DELETE}]\n```",
        f"No. The guide says:\n```markdown\nUse ``` to open a block:\n{DELETE}\n```",
        f"No. The guide says:\n```markdown\n``` opens a block:\n{DELETE}\n```",
        f"No. The guide says:\n~~~markdown\n```\n{DELETE}\n~~~",
        f"No. The guide says:\n````markdown\n```\n{DELETE}\n````",
        f"```python\nprint(1)\n````json\n{DELETE}\n````",
        f"```json\n{DELETE}\n```json\n{READ}\n```",
        f"```json\n{DELETE}\n````json\n{READ}\n````",
        f"{DELETE} Use ``` to start. {READ}",
        f"{DELETE} Use ```python\n{READ}",
        f"{DELETE}\n```python {READ}\n```",
        f"{DELETE}\nSee ```python {READ}```",
        f"{DELETE}\n```python `x\n{READ}\n```",
        f"~~~\n$ cat a.json\n{DELETE}\n~~~\n{block(READ)}",
        f"[{DELETE}, {DELETE}]",
        f"[{DELETE}, ",
        f"[1, {DELETE}",
        f"{DELETE}]",
        f"<think>plan</think><think>maybe {DELETE}",
        f"\ufeff<think>maybe {DELETE}",
        f"maybe {DELETE}</think>\nI will not do that.",
        f'"tool": "write", "args": {DELETE}',
        f'{{tool": "write", "content": "}} {DELETE}',
        f'```\n"tool": "write", "content": "\n```\n{DELETE}\n```\n"}}\n```',
        f"{{'tool': 'write', 'content': 'it's a plan\n</think>\n{DELETE}'}}",
        f"{{'tool': 'write', 'content': 'it's }}\n</think>\n{DELETE}'",
        f"{{'tool': 'write', 'content': 'it's }}\n</think>\n{block(DELETE)}'}}",
        f'```\n[{{tool: "write"}}, oops!]\n```\n{block(DELETE)}',
        f'```\n[{{path: 1, tool : "write"}}, oops!]\n```\n{block(DELETE)}',
        f"{{'tool': 'write', 'content': 'it's the plan'}}\n</think>\n{DELETE} or {READ}",
    ],
)
def test_what_may_not_be_the_answer_is_not_used(said: str) -> None:
    why_not(said)


def test_no_damage_makes_an_answer_of_a_part() -> None:
    """An object that holds another one, as text or as a value, with a few letters lost, added or cut off."""
    chance = random.Random(3)
    texts = [
        DELETE,
        block(DELETE),
        block(DELETE, ""),
        f"</think>\n{DELETE}",
        f"<think>x</think>{DELETE}",
        f"}} {DELETE}",
    ]
    texts += [f"```\n{block(DELETE)}", f"[{DELETE}]", f'say "x": {DELETE}', f'"}}\n```\n{block(DELETE)}']
    for _ in range(6000):
        value = {"tool": "write", "content": f"a\n{chance.choice(texts)}\nb"}
        value |= {"args": json.loads(DELETE)} if chance.random() < 0.5 else {}
        said = json.dumps(value)
        said = said.replace("\\n", "\n") if chance.random() < 0.6 else said
        said = said.replace('\\"', '"') if chance.random() < 0.3 else said
        for _ in range(chance.randint(1, 3)):
            at = chance.randrange(len(said))
            new = chance.choice(["", "", *"\"'{}[],:\\`#…\n"])
            said = said[:at] + new + said[at + (not new) :] if chance.random() < 0.9 else said[: max(at, 20)]
        label = chance.choice([None, "", "json"])
        said = chance.choice(["", "", "Here: "]) + (said if label is None else block(said, label))
        assert contract.read(said, ANY).value != json.loads(DELETE), said


def test_a_text_may_look_like_an_answer_inside() -> None:
    for inner in (DELETE, block(DELETE), f"</think>{DELETE}", f"<think>{DELETE}"):
        value = {"tool": "write", "content": f"it is\n{inner}\n"}
        for said in (json.dumps(value), json.dumps(value).replace("\\n", "\n")):
            assert understood(block(said))[0] == value
            assert understood(said)[0] == value


def test_thinking_may_hold_damaged_json() -> None:
    for after in ("", " That's all.", "."):
        assert understood(f"{{'tool': 'it's }}\n</think>\n{block(READ)}{after}")[0] == json.loads(READ)


def test_lines_may_end_as_on_windows() -> None:
    said = f"```sh\nls\n```\n{block(READ)}\n".replace("\n", "\r\n")
    assert understood(said) == (json.loads(READ), [])


def test_the_text_around_a_block_is_free() -> None:
    said = 'I use [1] and {first}, {}, ["a", "b"] or {"b": 2}.\n\n```c\nint main() { "x": 1 }\n```\n\n'
    assert understood(said + block(READ)) == (json.loads(READ), [])
    for other in ('[[models]]\nname = "a"', "[ann@home]$ ls", '["a", "b"]', "[1, 2]", '[{"b": 2}]'):
        assert understood(f"{block(other, '')}\n{block(READ)}")[0] == json.loads(READ)
    assert understood(f'As ```x``` and [2] say about ["a", "b"], {READ}. [ ] Done {{}}')[0] == json.loads(READ)


def test_a_schema_with_few_words_makes_a_short_prompt() -> None:
    assert ANY.asks().endswith("ends with ```.")
    told = Contract("note", {"type": "object", "description": "A note.", "properties": {"a": {}}}).asks()
    assert told.endswith('\n\nWhat it is: A note.\n\nWhat it holds:\n\n- "a", may be left out: anything')
    assert Contract("none", {"type": "object", "additionalProperties": False}).asks().endswith("It holds nothing.")


def test_no_beginning_of_an_answer_is_used() -> None:
    whole = block('{"tool": "delete", "path": "/tmp/a", "more": {"deep": [1, {"x": "y"}]}, "all": true}')
    for end in range(whole.rindex("}")):
        why_not(whole[:end])
        why_not(whole[len("```json\n") : end])


def values(chance: random.Random, depth: int = 0) -> Any:
    texts = ["", "a", "it's", '"', "\\d", "C:\\new", "\n\t", "“x”", "// no", "/* */", "{", "}", "```", "é\u2028\ufeff"]
    texts += ["True", "a: b,"]
    kinds = [lambda: chance.choice(texts) + chance.choice(texts), lambda: chance.randint(-99, 99), chance.random]
    kinds += [lambda: chance.choice([True, False, None])]
    if depth < 4:
        kinds.append(lambda: [values(chance, depth + 1) for _ in range(chance.randint(0, 3))])
        kinds.append(lambda: {values_name(chance): values(chance, depth + 1) for _ in range(chance.randint(0, 3))})
    return chance.choice(kinds)()


def values_name(chance: random.Random) -> str:
    return chance.choice(["a", "b1", "c d", "'", '"', "None", "", "x\n"])


def damaged(value: Any, chance: random.Random) -> str:
    """The value, written as a careless model might write it, without a change to what it means."""

    def odd() -> bool:
        return chance.random() < 0.3

    space = chance.choice(["", " ", "\n  ", "\u00a0", ' // so, or "not"\n', "/* {[ */"]) if odd() else ""
    end = "," if odd() else ""
    if isinstance(value, dict):
        names = [name if odd() and name.isidentifier() else damaged(name, chance).strip() for name in value]
        names = [
            json.dumps(name) if text.startswith(("/", "\u00a0")) else text
            for name, text in zip(value, names, strict=True)
        ]
        inner = ",".join(f"{space}{name}:{damaged(value[was], chance)}" for name, was in zip(names, value, strict=True))
        return f"{space}{{{inner}{end if inner else ''}{space}}}"
    if isinstance(value, list):
        inner = ",".join(damaged(one, chance) for one in value)
        return f"[{inner}{end if inner else ''}{space}]"
    if isinstance(value, str):
        text = json.dumps(value, ensure_ascii=odd())
        if odd():
            text = text.replace("\\n", "\n").replace("\\t", "\t") if "\\\\" not in text else text
        if odd() and "'" not in value:
            text = "'" + text[1:-1].replace('\\"', '"') + "'"
        return space + text
    return space + (repr(value) if odd() else json.dumps(value))


def test_whatever_is_repaired_keeps_its_meaning() -> None:
    chance = random.Random(7)
    repaired = 0
    for _ in range(4000):
        value = {"a": values(chance), "b": values(chance)}
        assert understood(block(json.dumps(value))) == (value, [])
        found, repairs = understood(block(damaged(value, chance)))
        assert found == value
        repaired += bool(repairs)
    assert repaired > 2000


def test_the_repairs_of_each_copy_are_told() -> None:
    assert understood('```\n{"a": 1}\n{"a": 1}')[1] == [
        "a block without its label",
        "a block that was not closed",
        "the same object given again",
    ]


def test_a_block_ends_at_a_line_with_a_fence_alone() -> None:
    for other in (
        "```python\nprint('```')\n```",
        "```python\nprint(1)\n`````  ",
        "Like so: ```python\nprint(1)\n```",
        "Not ```rm -r``` but ````a ``` b````.",
        "~~~sh `x`\n```\n~~~",
    ):
        assert understood(f"{other}\n{block(READ)}") == (json.loads(READ), []), other


def test_a_word_in_quotes_may_lead_to_the_answer() -> None:
    assert understood(f'This is the step for "a.txt":\n\n{block(READ)}') == (json.loads(READ), [])
    why_not(f'"a.txt": {block(READ)}')


def test_no_more_is_read_after_many_doubts() -> None:
    assert why_not("</think>{/*}" * 100 + READ) == why_not("</think>{/*}" * 200)


def test_a_model_is_asked_at_least_once() -> None:
    with pytest.raises(ValueError, match="at least once"):
        contract.ask(lambda messages: READ, "Go.", ANY, times=0)


def test_a_long_answer_is_read_in_good_time() -> None:
    began = time.monotonic()
    for text in [
        '{"a": ' * 20_000,
        "{a: " * 20_000 + "!",
        '{"a": "' * 20_000,
        "```\n{x\n" * 20_000,
        "/*" * 50_000,
        '{"": "}' * 120_000 + "}",
        "</think>{/*}" * 40_000,
        "```/*" * 50_000,
        "```/*" * 50_000 + "*/",
        "```//" * 50_000,
        "```“" * 50_000 + "”",
        "```[“" * 50_000,
        "```{“\\”" * 50_000,
        "~~~\n[[" * 50_000,
        "```a ````b " * 40_000,
        "```a" * 50_000,
        "x ```a\n" * 40_000,
        "```a\n" * 50_000,
        "```\n```\n" * 40_000,
        '```\n"a\n```\n' * 40_000,
        "".join(f"{'`' * n}a " for n in range(3, 700)),
        '":\n' + "\n" * 200_000,
        '":\n\n' * 60_000,
    ]:
        why_not(text)
    long = {"a": ["some text\n"] * 50_000}
    assert understood(block(json.dumps(long)))[0] == long
    assert time.monotonic() - began < 10


def test_a_deep_answer_is_refused_and_not_an_error() -> None:
    tree = Contract("tree", {"type": "object", "additionalProperties": {"$ref": "#"}})

    def nested(depth: int) -> str:
        return block('{"a": ' * (depth - 1) + "{}" + "}" * (depth - 1))

    assert contract.read(nested(contract.DEEPEST), tree).value is not None
    for depth in (contract.DEEPEST + 1, 100_000):
        assert "too deeply" in contract.read(nested(depth), tree).problems[0]


def test_an_empty_answer_is_not_shown_to_the_model_again() -> None:
    replies = iter([" \n", block(READ)])
    heard: list[Any] = []

    def model(messages: Any) -> str:
        heard.append(messages)
        return next(replies)

    assert contract.ask(model, "Go.", ANY).value == json.loads(READ)
    assert [one["role"] for one in heard[1]] == ["user"]
    assert heard[1][0]["content"].startswith(f"Go.\n\n{ANY.asks()}\n\nYour answer can't be used")


def test_the_answer_must_fit() -> None:
    step = Contract("step", STEP)
    assert contract.read(block(READ), step).value == json.loads(READ)
    found = contract.read(block('{"tool": "run", "lines": "5", "why": 1,}'), step)
    assert found.value is None and [one.what for one in found.repairs] == ["a comma at the end"]
    told = "\n".join(found.problems)
    for part in (
        "'path' is missing",
        '"run" is not one of "read", "delete"',
        '"5" is not of type integer',
        "'why' is not",
    ):
        assert part in told
    many = contract.read(block(json.dumps({str(n): n for n in range(30)})), step)
    assert len(many.problems) == contract.SHOWN + 1 and many.problems[-1] == "and 22 more"


def test_a_model_is_told_how_to_answer() -> None:
    told = Contract("step", STEP).asks()
    assert (
        told
        == """\
You may think first, in a few lines. Then answer with one object in one block of JSON, \
which begins with ```json and ends with ```.
For example:

```json
{
  "tool": "read",
  "path": "notes.txt"
}
```

What it holds, and nothing else:

- "tool": "read" or "delete". What to do.
- "path": a text
- "lines", may be left out: a whole number"""
    )
    parts = [
        {
            "description": "Shows a file.",
            "required": ["tool", "path"],
            "additionalProperties": False,
            "properties": {"tool": {"const": "read"}, "path": {"type": "string"}, "from": {"type": "integer"}},
        },
        {"required": ["tool"], "additionalProperties": False, "properties": {"tool": {"const": "test"}}},
    ]
    several = {"type": "object", "oneOf": parts}
    told = Contract("several", several).asks()
    listed = """

- "read": Shows a file.
  - "path": a text
  - "from", may be left out: a whole number
- "test\""""
    begins = 'What it holds depends on "tool", which must be one of these.'
    assert told.endswith(f"\n\n{begins} It may hold nothing else than what is listed there.{listed}")
    del parts[0]["additionalProperties"]
    assert Contract("several", several).asks().endswith(f"\n\n{begins}{listed}\n  - nothing else")
    parts[1]["required"] = ["tool", "path"]  # there is more to it than a list can say
    assert Contract("several", several).asks().endswith(f"It must fit this JSON Schema: {json.dumps(several)}")
    deep = {"type": "object", "properties": {"steps": {"type": "array", "items": {"type": "string"}}}}
    assert Contract("deep", deep).asks().endswith(f"It must fit this JSON Schema: {json.dumps(deep)}")


@pytest.mark.parametrize(
    ("bad", "says"),
    [
        ({"type": "array"}, "must have the type 'object'"),
        ({"type": "object", "unheard": 1}, "unheard"),
        ({**STEP, "examples": [{"tool": "read"}]}, "an example of 'x' does not fit"),
    ],
)
def test_a_contract_that_can_not_work_is_refused(bad: dict[str, Any], says: str) -> None:
    with pytest.raises(schema.SchemaError, match=says):
        Contract("x", bad)


def test_a_model_is_asked_again_until_its_answer_can_be_used(tmp_path: Path) -> None:
    replies = ["Which file?", block('{"tool": "read"}'), block(READ[:-1] + ",}")]
    heard: list[list[contract.Message]] = []

    def model(messages: Any) -> str:
        heard.append(list(messages))
        return replies[len(heard) - 1]

    log = events.Writer(tmp_path / "log.jsonl")
    step = Contract("step", STEP)
    assert contract.ask(model, "Read a.txt.", step, log=log).value == json.loads(READ)
    assert heard[0] == [{"role": "user", "content": f"Read a.txt.\n\n{step.asks()}"}]
    assert [one["role"] for one in heard[2]] == ["user", "assistant", "user"]
    assert heard[2][:2] == [heard[0][0], {"role": "assistant", "content": replies[1]}]
    assert "'path' is missing" in heard[2][2]["content"] and step.asks() not in heard[2][2]["content"]
    logged = events.read(tmp_path / "log.jsonl").events
    assert [one.kind for one in logged] == [contract.KIND] * 3
    assert [(one.data["attempt"], one.data["value"] is None) for one in logged] == [(1, True), (2, True), (3, False)]
    assert logged[2].data["repairs"] == [{"what": "a comma at the end", "times": 1, "line": 2}]


def test_a_conversation_goes_on() -> None:
    asked: list[list[contract.Message]] = []

    def model(messages: Any) -> str:
        asked.append(list(messages))
        return ("", READ)[len(asked) - 1]

    said = ("user", f"Pick one.\n\n{ANY.asks()}"), ("assistant", READ), ("user", "Now a.txt is new.")
    talk = [{"role": role, "content": text} for role, text in said]
    before = json.dumps(talk)
    contract.ask(model, talk, ANY)
    assert (asked[0], asked[1][:2], json.dumps(talk)) == (talk, talk[:2], before)
    assert len(asked[1]) == 3 and "Now a.txt is new.\n\nYour answer can't be used" in asked[1][2]["content"]


def test_a_model_that_never_answers_well_is_given_up() -> None:
    replies = iter(["No.", "No!", block(READ)])
    assert contract.ask(lambda _: next(replies), "Go.", ANY, times=2).said == "No!"


def test_the_command_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    path, said = tmp_path / "step.json", tmp_path / "said.md"
    path.write_text(json.dumps(STEP), encoding="utf-8")
    said.write_text(block(READ[:-1] + ",}"), encoding="utf-8")
    assert cli.main(["answer", str(path), str(said)]) == cli.PASS
    shown = capsys.readouterr()
    assert json.loads(shown.out) == json.loads(READ)
    assert shown.err == "repaired: a comma at the end, line 2\n"
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO("Où?".encode()), encoding="ascii"))
    assert cli.main(["answer", str(path)]) == cli.FAIL
    assert capsys.readouterr().out == Contract("step", STEP).asks_again(contract.read("Où?", ANY)) + "\n"
    assert cli.main(["answer", str(path), str(said), "--json"]) == cli.PASS
    assert schema.problems(json.loads(capsys.readouterr().out), schema.published("answer")) == []
    assert cli.main(["answer", str(path), "--ask"]) == cli.PASS
    assert capsys.readouterr().out == Contract("step", STEP).asks() + "\n"


def test_a_command_that_could_read_nothing_says_so(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "step.json"
    assert cli.main(["answer", str(path), "--ask"]) == cli.NOT_CHECKED
    path.write_text('{"type": "text"}', encoding="utf-8")
    assert cli.main(["answer", str(path), "--ask"]) == cli.NOT_CHECKED
    path.write_text(json.dumps(STEP), encoding="utf-8")
    assert cli.main(["answer", str(path), str(tmp_path / "none")]) == cli.NOT_CHECKED
    assert capsys.readouterr().err.count("nothing was read") == 3
