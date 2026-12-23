"""Reads what a model answers in plain text, against what it was asked for.

Only the format is repaired, and each repair is reported.  An answer that has no single meaning is never used: the model
is told why, and is asked again.
"""

import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import accumulate
from typing import Any

from agent_cognition import schema
from agent_cognition.events import Writer

KIND = "answer"  # of the events in the log
TIMES = 3  # how often a model is asked, unless the caller says otherwise
SHOWN = 10  # faults that a model is told at once
JSON = ("json", "jsonc", "json5")  # the labels of a block that holds the answer
PYTHON = {"True": "true", "False": "false", "None": "null"}
OTHER_MEANINGS = set("01234567aevxuUN'\r\n")  # after a backslash, in Python, JavaScript or a shell, but not in JSON
DEEPEST = 64  # objects and lists inside each other
CLOSING = {"{": "}", "[": "]"}
DOUBTS = 100  # after so many failed reads, the rest is not read, because each may take as long as the whole answer
Message = dict[str, str]  # its role, "user" or "assistant", and its content
Call = Callable[[Sequence[Message]], str]  # gives a conversation to a model, and returns what it says

TOKEN = re.compile(
    r"""
    (?P<space>[ \t\r\n]++)
    | (?P<odd>[\s\ufeff\u200b]++)
    | (?P<comment>//[^\n]*+|/\*.*?\*/)
    | (?P<mark>[{}\[\]:,])
    | "(?P<double>(?:[^"\\]|\\.)*+)"
    | '(?P<single>(?:[^'\\]|\\.)*+)'
    | “(?P<curly>(?:[^”\\]|\\.)*+)”
    | (?P<number>-?[0-9][0-9.eE+-]*+)
    | (?P<word>[A-Za-z_$][\w$-]*+)
    """,
    re.VERBOSE | re.DOTALL,
)
# What may stand before the JSON in a block, or after it.  No comment goes past a fence, because each block could take
# as long to read as the whole answer then.
SPACE = re.compile(r"(?:\s|\ufeff|\u200b|//(?:(?!`{3}|~{3})[^\n])*+|/\*(?:(?!\*/|`{3}|~{3}).)*+\*/)*+", re.DOTALL)
SKIPPED = {"odd": "an unusual space", "comment": "a comment"}  # what TOKEN calls them, and how the repair is named
NAME = re.compile(r"""(?:["'“]([^"'“”\n]*+)["'”]|(?<=[{,])\s*+([\w$-]++))\s*+:""")
IN_TEXT = re.compile(r'\\(u[0-9a-fA-F]{4}|.)|[\x00-\x1f"]', re.DOTALL)
# All that can begin, end or hide an answer.  "json" is a bracket that JSON could follow.  "part" ends a name, unless
# it only leads to a block, as in: This is for "a.txt":
MARK = re.compile(
    r"""
    (?P<fence>`{3,}|^[ \t]*~{3,})[ \t]*(?P<label>[\w+\#.-]*)
    | (?P<thinking><think(?:ing)?>)
    | (?P<thought></think(?:ing)?>)
    | (?P<json>\{(?=\s*(?:["'“}]|//|/\*|[\w$-]+\s*:))|\[(?=\s*[\[{"'“]))
    | (?P<open>[{\[])
    | (?P<close>[}\]])
    | (?P<part>["'”]\s*:(?![ \t\r]*+\n\s*+(?:`{3}|~{3})))
    """,
    re.VERBOSE | re.MULTILINE,
)


class Unclear(ValueError):
    """The answer has no single meaning.  The text says why, for the model that gave it."""


@dataclass(frozen=True)
class Repair:
    what: str
    times: int
    line: int  # of the answer, where it was first needed


@dataclass(frozen=True)
class Answer:
    """What a model said, as it was understood.  Without a value, it can't be used, and the problems say why."""

    said: str
    value: dict[str, Any] | None
    repairs: tuple[Repair, ...] = ()
    problems: tuple[str, ...] = ()

    def record(self, contract: str, attempt: int = 1) -> dict[str, Any]:
        """The answer as schemas/answer.json describes it."""
        repairs = [{"what": one.what, "times": one.times, "line": one.line} for one in self.repairs]
        found = {"value": self.value, "repairs": repairs, "problems": list(self.problems), "said": self.said}
        return {"v": 1, "contract": contract, "attempt": attempt, **found}


@dataclass(frozen=True)
class Contract:
    """What a model is asked for: one object that fits a schema.  The first of the schema's examples is shown to it."""

    name: str
    schema: Mapping[str, Any]

    def __post_init__(self) -> None:
        if not isinstance(self.schema, dict) or self.schema.get("type") != "object":
            raise schema.SchemaError(f"the schema of {self.name!r} must have the type 'object'")
        schema.problems({}, self.schema)
        for example in self.schema.get("examples", []):
            if wrong := schema.problems(example, self.schema):
                raise schema.SchemaError(f"an example of {self.name!r} does not fit its own schema: {wrong[0]}")

    def asks(self) -> str:
        """The part of a prompt that says how to answer.

        A model without hidden thinking gets hard questions wrong if the object is the first thing that it may write.
        """
        examples = self.schema.get("examples", [])
        lines = [
            "You may think first, in a few lines. "
            "Then answer with one object in one block of JSON, which begins with ```json and ends with ```."
        ]
        if examples:
            lines += ["For example:", "", f"```json\n{json.dumps(examples[0], ensure_ascii=False, indent=2)}\n```"]
        named = _kinds(self.schema)
        if (_flat(self.schema) or named) and (about := self.schema.get("description")):
            lines += ["", f"What it is: {about}"]
        if _flat(self.schema):
            closed = self.schema.get("additionalProperties") is False
            if listed := _listed(self.schema):
                lines += ["", f"What it holds{', and nothing else' if closed else ''}:", "", *listed]
            elif closed:
                lines += ["", "It holds nothing."]
        elif named:
            name, those = named
            closed = all(held.get("additionalProperties") is False for held in those.values())
            only = " It may hold nothing else than what is listed there." if closed else ""
            lines += ["", f"What it holds depends on {json.dumps(name)}, which must be one of these.{only}", ""]
            for text, held in those.items():
                note = f": {held['description']}" if "description" in held else ""
                lines.append(f"- {json.dumps(text, ensure_ascii=False)}{note}")
                lines += [f"  {line}" for line in _listed(held, name)]
                if held.get("additionalProperties") is False and not closed:
                    lines.append("  - nothing else")
        else:
            whole = {name: held for name, held in self.schema.items() if name not in ("$schema", "$id", "examples")}
            lines += ["", f"It must fit this JSON Schema: {json.dumps(whole, ensure_ascii=False)}"]
        return "\n".join(lines)

    def asks_again(self, answer: Answer) -> str:
        """What to say to a model whose answer can't be used, if it can't see any more how to answer."""
        return f"{_faults(answer.problems)}\n\nGive it again, whole. {self.asks()}"


def _listed(whole: Mapping[str, Any], known: str = "") -> list[str]:
    """What an object holds, line by line, but for one name that is known already."""
    lines = []
    for name, held in whole.get("properties", {}).items():
        if name != known:
            needed = "" if name in whole.get("required", []) else ", may be left out"
            lines.append(f"- {json.dumps(name, ensure_ascii=False)}{needed}: {_described(held)}")
    return lines


def _kinds(whole: Mapping[str, Any]) -> tuple[str, dict[str, Any]] | None:
    """The kinds of object that a schema allows, if lists of names and types say all that it asks for."""
    if whole.keys() - {"type", "oneOf"} - schema.NOTES or "oneOf" not in whole:
        return None
    named = schema.kinds(whole["oneOf"], whole)
    return named if named and all(_flat(held) for held in named[1].values()) else None


def _flat(whole: Mapping[str, Any]) -> bool:
    """Whether a list of names and types says all that the schema asks for."""
    simple = {"type", "properties", "required", "additionalProperties"} | schema.NOTES
    words = {"type", "enum", "const"} | schema.NOTES
    held = whole.get("properties", {}).values()
    return (
        whole.keys() <= simple
        and not isinstance(whole.get("additionalProperties"), dict)
        and set(whole.get("required", [])) <= whole.get("properties", {}).keys()
        and all(
            isinstance(one, dict) and one.keys() <= words and one.get("type") not in ("array", "object") for one in held
        )
    )


def _described(held: Mapping[str, Any]) -> str:
    names = {"string": "a text", "integer": "a whole number", "number": "a number", "boolean": "true or false"}
    types = held.get("type", [])
    if "const" in held or "enum" in held:
        kind = " or ".join(json.dumps(one, ensure_ascii=False) for one in held.get("enum", [held.get("const")]))
    else:
        kind = " or ".join(names.get(one, one) for one in ([types] if isinstance(types, str) else types)) or "anything"
    note = held.get("description")
    return f"{kind}. {note}" if note else kind


def read(said: str, contract: Contract) -> Answer:
    """Find the one object in an answer.  It is used only if it has one meaning and fits what was asked for."""
    try:
        value, notes = _only(said)
    except Unclear as error:
        return Answer(said, None, problems=(str(error),))
    repairs = _repairs(said, notes)
    if wrong := schema.problems(value, contract.schema):
        more = [f"and {len(wrong) - SHOWN} more"] if len(wrong) > SHOWN else []
        return Answer(said, None, repairs, (*wrong[:SHOWN], *more))
    return Answer(said, value, repairs)


def ask(
    call: Call,
    prompt: str | Sequence[Message],
    contract: Contract,
    times: int = TIMES,
    log: Writer | None = None,
    before: int = 0,
) -> Answer:
    """Ask a model until its answer can be used, or as often as allowed.  Every answer is added to the log.

    A new try shows the model its last answer and what was wrong with it, and no older one.  A prompt may also be a
    conversation, for a model that is asked again and again.  Its first message must hold `contract.asks()` then.
    `before` tells how often it was asked for this answer already.
    """
    if times < 1:
        raise ValueError("a model must be asked at least once")
    if isinstance(prompt, str):
        prompt = [{"role": "user", "content": f"{prompt}\n\n{contract.asks()}"}]
    messages = list(prompt)
    for attempt in range(before + 1, before + times + 1):
        answer = read(call(messages), contract)
        if log:
            log.add(KIND, answer.record(contract.name, attempt))
        if answer.value is not None:
            break
        messages = refused(prompt, answer.said, answer.problems, attempt)
    return answer


def refused(asked: Sequence[Message], said: str, problems: Sequence[str], count: int = 1) -> list[Message]:
    """A conversation that goes on after an answer that can't be used, the last of `count` in a row.

    The count also keeps two prompts from being the same, to which many models would give the same answer.
    """
    many = f"This is number {count} in a row, so don't give the same one. " if count > 1 else ""
    how = "Give the whole object again, without these mistakes, in one block from ```json to ```."
    again = f"{_faults(problems)}\n\n{many}{how}"
    if said.strip():
        return [*asked, {"role": "assistant", "content": said}, {"role": "user", "content": again}]
    # Some models refuse a message without a text.
    return [*asked[:-1], {"role": "user", "content": f"{asked[-1]['content']}\n\n{again}"}]


def _faults(problems: Sequence[str]) -> str:
    said = "Your answer can't be used, and nothing was done with it:"
    return "\n".join([said, "", *(f"- {problem}" for problem in problems)])


Notes = list[tuple[str, int]]  # what was repaired, and where


@dataclass(frozen=True)
class _Found:
    value: Any
    start: int
    end: int
    notes: Notes


def _repairs(said: str, notes: Notes) -> tuple[Repair, ...]:
    places: dict[str, list[int]] = {}
    for what, place in notes:
        places.setdefault(what, []).append(place)
    return tuple(Repair(what, len(at), said.count("\n", 0, at[0]) + 1) for what, at in places.items())


def _only(said: str) -> tuple[dict[str, Any], Notes]:
    """The one object that an answer holds, however often, and what was repaired to read it."""
    blocks, bare, notes = _objects(said)
    if blocks:  # an object in the text is another answer only if it looks like one
        names = {name for one in blocks for name in _names(one.value)}
        found = blocks + [one for one in bare if names & _names(one.value)]
    else:
        found = [one for one in bare if one.value] or bare
    if not found:
        raise Unclear("it holds no JSON object")
    if any(not isinstance(one.value, dict) for one in found):
        raise Unclear("it must hold one JSON object, and not a list")
    if len({json.dumps(one.value, sort_keys=True) for one in found}) > 1:
        raise Unclear(f"it holds {len(found)} different JSON objects, so it is not clear which one counts")
    again = [("the same object given again", one.start) for one in found[1:]]
    return found[0].value, notes + [note for one in found for note in one.notes] + again


def _names(value: Any) -> set[str]:
    """The names in an object, or in all objects of a list."""
    if isinstance(value, list):
        return {name for one in value for name in _names(one)}
    return set(value) if isinstance(value, dict) else set()


def _objects(said: str) -> tuple[list[_Found], list[_Found], Notes]:
    """What stands in blocks of JSON, what stands in the text, and what was left out.

    Nothing is taken from inside anything else.  A part of a damaged object, or an example in a text, can look just like
    an answer, so an object only counts if every bracket before it is closed.
    """
    blocks: list[_Found] = []
    bare: list[_Found] = []
    doubts: list[Unclear | None] = []  # each failed read, and nothing where that says nothing about the answer
    settled = 0  # the doubts about what turned out to be thinking
    notes: Notes = []
    unlabelled: list[str] = []  # blocks that hold something else
    closers: list[str] = []  # of the brackets that are open
    at = 0
    while len(doubts) < DOUBTS and (mark := MARK.search(said, at)):
        start, at = mark.start(), mark.end()
        if mark["thinking"]:
            end = re.compile("</think(?:ing)?>").search(said, at)
            if not end:
                raise Unclear("it ends before the thinking does")
            at = end.end()
            notes.append(("thinking left out", start))
        elif mark["thought"]:  # all before it was thinking, although nothing said so; an open bracket stays open
            blocks, bare, unlabelled, notes, settled = [], [], [], [("thinking left out", 0)], len(doubts)
        elif mark["fence"]:
            if closers:
                doubts.append(Unclear("a block stands inside a bracket that is not closed before it"))
            found, at = _block(said, mark, doubts)
            if mark["label"] or any(isinstance(one.value, dict) for one in found):
                blocks += found
            elif any(_names(one.value) for one in found):
                bare += found  # a list of objects is an answer only if it looks like one
            else:
                unlabelled.append(said[start:at])
        elif mark["json"] and not closers:
            try:
                bare.append(_value(said, start))
            except Unclear as error:
                doubts.append(error)
                closers.append(CLOSING[said[start]])
                continue
            at = bare[-1].end
            bare[-1].notes.append(("no block around the JSON", start))
            if isinstance(bare[-1].value, list) and "{" not in said[start:at]:
                bare.pop()  # such as a list of names in a sentence
        elif mark["json"] or mark["open"]:
            if mark["json"]:
                doubts.append(Unclear(f"an object or list stands inside another bracket{_near(said, start)}"))
            closers.append(CLOSING[said[start]])
        elif mark["part"]:
            doubts.append(Unclear(f"a part of other JSON stands beside it{_near(said, max(0, start - 20))}"))
        elif closers and closers[-1] == said[start]:
            closers.pop()
        elif not closers and (blocks or bare):
            doubts.append(Unclear(f"a bracket is closed that was never opened{_near(said, start)}"))
    for doubt in doubts[settled:]:
        if doubt:
            raise doubt
    if len(doubts) >= DOUBTS:
        raise Unclear("it holds too much that can't be read")
    last = max((one.end for one in blocks + bare), default=0)
    if any(doubts[:settled]) and re.compile(r"""\s*+["'”]""").match(said, last):  # the rest of a damaged object
        raise Unclear("a text ends after the JSON, so it can be a part of other JSON that can't be read")
    names = {name for one in blocks for name in _names(one.value)}  # without a block, any name can be a part of more
    others = ({name for both in NAME.findall(text) for name in both if name} for text in unlabelled)
    if any(names & found if blocks else bare and found for found in others):
        raise Unclear("a block without a label holds other JSON, or a part of it")
    return blocks, bare, notes


def _block(said: str, mark: re.Match[str], doubts: list[Unclear | None]) -> tuple[list[_Found], int]:
    """The JSON in a block, if that is what it holds, and where the block ends."""
    fence, label = mark["fence"].strip(), mark["label"].casefold()
    inside, skipped = _past_space(said, mark.end())
    if label in JSON or (not label and said.startswith(("{", "["), inside)):
        try:
            found = _in_block(said, inside, fence)
        except Unclear as error:
            doubts.append(error if label or said[inside] == "{" else None)
        else:
            found[0].notes[:0] = skipped if label else [("a block without its label", mark.start()), *skipped]
            return found, found[-1].end
    try:
        end = _end(said, mark)
    except Unclear as error:
        doubts.append(error)
        return [], mark.end()
    if any(one["label"].casefold() in JSON for one in MARK.finditer(said, mark.end(), end) if one["fence"]):
        doubts.append(Unclear("a block of JSON stands inside another block"))
    return [], end


def _end(said: str, mark: re.Match[str]) -> int:
    """Where a block ends that holds something else: at a line with nothing but a fence that is not shorter.

    A fence after other words on its line begins a block only if nothing follows it but a label, and if the block ends.
    """
    fence, at = mark["fence"].strip(), mark.end()
    run = rf"|(?!{fence}(?!`))`++" if fence[0] == "`" else "|`"
    line = re.compile(rf"(?:[^`\n]++{run})*+").match(said, at)
    end = line.end() if line else at
    if any(one["json"] for one in MARK.finditer(said, at, end)):
        raise Unclear(f"JSON stands where a block begins{_near(said, mark.start())}")
    if said.startswith(fence, end):  # both are signs for code within a text
        return end + len(fence)
    if fence[0] == "`" and said.find("`", at, end) >= 0:
        raise Unclear(f"it is not clear where a block ends{_near(said, mark.start())}")
    closing = re.compile(rf"^[ \t]*+{fence}{fence[0]}*+[ \t\r]*+$", re.MULTILINE).search(said, at)
    if said[said.rfind("\n", 0, mark.start()) + 1 : mark.start()].strip():
        alone = re.compile(rf"{fence}{re.escape(mark['label'])}[ \t\r]*+$", re.MULTILINE).match(said, mark.start())
        if not (alone and closing):
            raise Unclear(f"it is not clear whether a block begins{_near(said, mark.start())}")
    return closing.end() if closing else len(said)


def _in_block(said: str, at: int, fence: str) -> list[_Found]:
    """The values in a block.  The last one ends where the block does."""
    found: list[_Found] = []
    closing = re.compile(rf"{fence}{fence[0]}*+(\w?)")
    while not found or not (end := closing.match(said, at)):
        if at >= len(said) and found:
            found[-1].notes.append(("a block that was not closed", len(said)))
            return found
        if not said.startswith(("{", "["), at):
            raise Unclear(f"its block of JSON must hold one object and nothing else{_near(said, at)}")
        found.append(_value(said, at))
        at, skipped = _past_space(said, found[-1].end)
        found[-1].notes.extend(skipped)
    if end[1]:
        raise Unclear(f"a block begins before the last one has ended{_near(said, at)}")
    found[-1] = replace(found[-1], end=end.end())
    return found


def _past_space(said: str, at: int) -> tuple[int, Notes]:
    """Where the JSON goes on, and what else than plain space was skipped."""
    found = SPACE.match(said, at)
    end = found.end() if found else at
    tokens = TOKEN.finditer(said, at, end)
    return end, [(SKIPPED[str(one.lastgroup)], one.start()) for one in tokens if not one["space"]]


def _near(said: str, at: int) -> str:
    line = said[at : at + 40].split("\n")[0].strip()
    return f", near {json.dumps(line, ensure_ascii=False)}" if line else ""


def _value(said: str, at: int) -> _Found:
    """The object or list that begins here, and where it ends.

    It is written anew as strict JSON, where only the format can differ, and the strict parser decides.
    """
    start = at
    notes: Notes = []
    parts: list[str] = []
    places: list[int] = []
    open_: list[str] = []
    word = False  # whether the last part is a word whose meaning the next one tells
    while True:
        found = TOKEN.match(said, at)
        if not found:
            if at >= len(said) or said[at] in "\"'“/":
                raise Unclear("it ends in the middle, or a text in it is not closed")
            raise Unclear(f"it is not JSON{_near(said, at)}")
        kind, text = str(found.lastgroup), found[str(found.lastgroup)]
        if kind in ("space", *SKIPPED):
            if kind != "space":
                notes.append((SKIPPED[kind], at))
            at = found.end()
            continue
        if word and text == ":" and kind == "mark":
            parts[-1] = json.dumps(parts[-1])
            notes.append(("a name without quotes", places[-1]))
        elif word and parts[-1] in PYTHON:
            parts[-1] = PYTHON[parts[-1]]
            notes.append(("a word of Python", places[-1]))
        word = kind == "word"
        if kind == "mark" and text in "{[":
            open_.append(CLOSING[text])
            if len(open_) > DEEPEST:
                raise Unclear(f"it is nested too deeply: {DEEPEST} objects and lists inside each other are the most")
        elif kind == "mark" and text in "}]":
            if open_.pop() != text:
                raise Unclear(f"its brackets do not match{_near(said, at)}")
            if parts[-1] == "," and parts[-2] not in "{[,":
                parts.pop()
                notes.append(("a comma at the end", places.pop()))
        elif kind in ("double", "single", "curly"):
            text = _text(text, kind, at, notes)
        parts.append(text)
        places.append(at)
        at = found.end()
        if not open_:
            return _Found(_strict(said, parts, places), start, at, notes)


def _strict(said: str, parts: Sequence[str], places: Sequence[int]) -> Any:
    try:
        return schema.parse(" ".join(parts))
    except json.JSONDecodeError as error:
        ends = accumulate(len(part) + 1 for part in parts)
        place = next(place for place, end in zip(places, ends, strict=True) if end > error.pos)
        raise Unclear(f"it is not JSON{_near(said, place)}") from None
    except ValueError as error:
        raise Unclear(str(error)) from None


def _text(body: str, kind: str, place: int, notes: Notes) -> str:
    """A text as JSON writes it.

    A single backslash before a letter, as in "\\d", stands for itself, and so do those before a sign in the same text.
    It is unclear beside one that JSON knows, because whoever wrote "C:\\data\\new" did not mean a line break, and
    before a sign alone, because Markdown and shells put one there that is not a part of the text.
    """
    if kind == "curly" and re.search(r'“|(?<!\\)"\s*[:,]', body):
        raise Unclear(f"curly and straight quotes are mixed, so it is not clear where a text ends{_near(body, 0)}")
    quotes = {"double": '"', "single": "\"'", "curly": '"”'}[kind]
    escaped = {found[1] for found in IN_TEXT.finditer(body) if found[1] and found[1] not in quotes}
    single = {one for one in escaped if len(one) == 1 and one not in "\\/bfnrt"}
    if single and (single & OTHER_MEANINGS or single != escaped or not any(one.isalpha() for one in single)):
        raise Unclear(f"a backslash in it can be read in two ways, so write each one as \\\\{_near(body, 0)}")
    if single:
        notes.append(("a single backslash", place))
    if kind != "double":
        notes.append(("other quotes", place))

    def strict(found: re.Match[str]) -> str:
        after = found[1]
        if after is None:
            if found[0] != '"':
                notes.append(("a line break or tab in a text", place))
            return json.dumps(found[0])[1:-1]
        if after in quotes:
            return json.dumps(after)[1:-1]
        return "\\" + found[0] if after in single else found[0]

    return f'"{IN_TEXT.sub(strict, body)}"'
