"""Gives a conversation to a model of any vendor, as plain text, and takes plain text back.

Two formats are spoken, because nearly every server knows one of them: chat completions, and Anthropic's Messages.  A
model that does not run on this machine gets nothing until agent-policy.toml lists its vendor.
"""

import ipaddress
import json
import os
import re
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from http.client import HTTPException, HTTPResponse
from pathlib import Path
from typing import Any, Literal
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from agent_cognition import __version__, policy, schema
from agent_cognition.contract import Call, Message
from agent_cognition.events import Writer
from agent_cognition.settings import SettingsError, tables

KIND = "model-call"  # of the events in the log
COUNTS = ("input_tokens", "cached_tokens", "written_tokens", "output_tokens")
WINDOW = 128_000  # tokens, for a model whose settings don't say how many it can read and write at once
TRIES = 3  # how often a request is sent, if the server could not take it
LONGEST_WAIT = 60.0  # seconds; a server that asks for more is not asked again
PAID = (504, 524)  # a gateway gave up, and the model may still be at work, so it is not asked again
LARGEST = 32 * 1024 * 1024  # bytes of an answer
VERSION = "2026-10-21"  # of the Messages format, the newest on https://platform.claude.com/docs/en/api/versioning
Tier = Literal["small", "standard", "frontier"]  # how much can be asked of a model at once
TIERS: tuple[Tier, ...] = ("small", "standard", "frontier")
Problem = Literal["not allowed", "refused", "cut off", "failed"]
ENDS: dict[Any, Problem | None] = {  # why a model stopped, in both formats; only None means that its answer is whole
    "stop": None,
    "end_turn": None,
    "stop_sequence": None,
    "length": "cut off",
    "max_tokens": "cut off",
    "model_context_window_exceeded": "cut off",
    "content_filter": "refused",
    "refusal": "refused",
}
ESCAPED = re.compile(r'\\(?:u([0-9a-fA-F]{4})|(["\\/]))')  # as JSON writes a sign
URL = re.compile(r"(https?)://(\[[0-9A-Fa-f:]+\]|[\w.-]+)(:\d{1,5})?(/[\w/.~:@%+-]*)(\?[\w.~%&=+-]*)?", re.ASCII)
SHAPE = {
    "type": "object",
    "required": ["url", "model"],
    "additionalProperties": False,
    "properties": {
        "url": {"type": "string"},
        "model": {"type": "string", "minLength": 1},
        "vendor": {"type": "string", "minLength": 1},
        "key": True,
        "tier": {"enum": list(TIERS)},
        "tokens": {"type": "integer", "minimum": 1},
        "timeout": {"type": "number", "exclusiveMinimum": 0},
        "window": {"type": "integer", "minimum": 1},
        "extra": {"type": "object"},
        "cache": {"type": ["boolean", "string"]},
        "price": {
            "type": "object",
            "required": ["input", "output"],
            "additionalProperties": False,
            "properties": {name: {"type": "number", "minimum": 0} for name in ("input", "cached", "written", "output")},
        },
    },
}


@dataclass(frozen=True)
class Model:
    """One model, as the settings name it."""

    name: str
    url: str  # the whole address, whose end tells the format
    model: str  # what its server calls it
    vendor: str = ""  # who receives what is sent; may only be left out for a model on this machine
    key: str = ""  # the environment variable that holds the key
    tier: Tier | None = None
    tokens: int = 16_000  # the most that it may write, with its hidden thinking
    timeout: float = 600.0  # seconds
    extra: Mapping[str, Any] = field(default_factory=dict)  # sent as it is, for what only this model knows
    window: int | None = None  # the most that it can read and write at once
    cache: bool | str = True  # whether its server keeps what it has read; a text names the field that takes the run
    price: Mapping[str, float] | None = None  # of a million tokens, by "input", "cached", "written" and "output"

    def __post_init__(self) -> None:
        parts = URL.fullmatch(self.url)
        if not parts or not parts[4].endswith(("/chat/completions", "/messages")):
            raise SettingsError("'url' must be a whole address that ends with /chat/completions or /messages")
        try:
            (urlsplit(self.url).hostname or "").encode("idna")
            _ = urlsplit(self.url).port
        except ValueError:
            raise SettingsError("'url' has a host or a port that can't exist") from None
        if not self.local and (parts[1] != "https" or not self.vendor):
            raise SettingsError("a model that is not on this machine needs a 'vendor' and an address with https")
        if not re.fullmatch(r"([A-Za-z_]\w*)?", self.key, re.ASCII):
            raise SettingsError("'key' must be the name of an environment variable, and never the key itself")
        if self.window is not None and self.window <= self.longest:
            raise SettingsError(f"'window' must be more than an answer can have, which is {self.longest} tokens")
        named = {self.cache} if isinstance(self.cache, str) else set()
        if not all(name.isidentifier() for name in named) or named & self._set:
            raise SettingsError("'cache' must be true, false or the name of a field, such as 'prompt_cache_key'")
        if taken := sorted(self.extra.keys() & (self._set | named)):
            raise SettingsError(f"'extra' can't hold {taken[0]!r}, because the engine sets it")

    @property
    def local(self) -> bool:
        host = urlsplit(self.url).hostname or ""
        try:
            return host == "localhost" or ipaddress.ip_address(host).is_loopback
        except ValueError:
            return False

    @property
    def chat(self) -> bool:
        """Whether it speaks chat completions, and not Messages."""
        return urlsplit(self.url).path.endswith("/chat/completions")

    def cost(self, reply: "Reply", messages: Sequence[Message]) -> float | None:
        """What a call cost.  If its server did not count the tokens, this is the most that it can have cost."""
        if self.price is None:
            return None if self.vendor else 0.0  # only a model on this machine has no vendor
        price = {name: self.price.get(name, self.price["input"]) for name in ("input", "cached", "written")}
        read, cached, written = reply.input_tokens, reply.cached_tokens or 0, reply.written_tokens or 0
        if read is None:
            total = most_tokens(messages) * max(price.values())
        else:
            rest = max(0, read - cached - written)
            total = rest * price["input"] + cached * price["cached"] + written * price["written"]
        wrote = self.longest if reply.output_tokens is None else reply.output_tokens
        return (total + wrote * self.price["output"]) / 1_000_000

    def counted(self, reply: "Reply", messages: Sequence[Message]) -> "Reply":
        """The reply with its cost and the most that the model can have written, unless it tells them already."""
        cost = self.cost(reply, messages) if reply.cost is None else reply.cost
        wrote = self.longest if reply.output_tokens is None else reply.output_tokens
        return replace(reply, cost=cost, output_most=wrote if reply.output_most is None else reply.output_most)

    @property
    def longest(self) -> int:
        """The most tokens that an answer can have.  A server may go by a field in `extra`, if it doesn't know ours."""
        told = [self.extra.get(name) for name in ("max_tokens", "max_completion_tokens")]
        return max([self.tokens, *(count for count in told if type(count) is int)])

    @property
    def reads(self) -> int:
        """The most tokens that a prompt can have, so that there is room for the answer."""
        return (self.window or max(WINDOW, 2 * self.longest)) - self.longest

    @property
    def _most(self) -> str:
        return "max_completion_tokens" if self.chat else "max_tokens"

    @property
    def _set(self) -> set[str]:
        """The fields that the engine sets by itself."""
        return {"model", "messages", "stream", self._most}

    def request(self, messages: Sequence[Message], key: str, run: str = "") -> Request:
        """What is sent for a conversation.  It is said to go on if it has a run."""
        extra = {name: held for name, held in self.extra.items() if run or name != "cache_control"}
        body: dict[str, Any] = {}
        if run and self.cache and not self.chat:  # this format keeps nothing unless it is asked to
            body["cache_control"] = {"type": "ephemeral"}
        if run and isinstance(self.cache, str):
            body[self.cache] = run
        body |= {**extra, "model": self.model, "messages": [_whole(one) for one in messages], self._most: self.tokens}
        headers = {"Content-Type": "application/json", "User-Agent": f"agent-cognition/{__version__}"}
        if not self.chat:
            headers["anthropic-version"] = VERSION
        if key:
            headers |= {"Authorization": f"Bearer {key}"} if self.chat else {"x-api-key": key}
        return Request(self.url, json.dumps(body).encode(), headers)


@dataclass(frozen=True)
class Reply:
    """What a model said.  With a problem, it can't be used, and the reason says why."""

    text: str = ""
    problem: Problem | None = None
    reason: str = ""
    served: str | None = None  # the model that answered, as its server calls it
    input_tokens: int | None = None  # all that it read, also from a cache
    cached_tokens: int | None = None
    written_tokens: int | None = None  # those that were put into a cache, which some servers charge more for
    output_tokens: int | None = None  # all that it wrote, with its hidden thinking
    output_most: int | None = None  # the most that it can have written, also if nobody counted or the answer was lost
    tries: int = 0  # how often the request was sent
    seconds: float = 0.0
    cost: float | None = None  # in the currency of the model's price, if the settings give one

    def record(self, model: Model, messages: Sequence[Message]) -> dict[str, Any]:
        """The call as schemas/model-call.json describes it."""
        asked = {"v": 1, "name": model.name, "vendor": model.vendor or None, "model": model.model}
        counts = {name: getattr(self, name) for name in COUNTS}
        said = {"sent": list(messages), "said": self.text, "problem": self.problem, "reason": self.reason}
        return {
            **asked,
            "served": self.served,
            **said,
            **counts,
            "output_most": self.output_most,
            "tries": self.tries,
            "seconds": self.seconds,
            "cost": self.cost,
        }


def most_tokens(messages: Iterable[Mapping[str, str]]) -> int:
    """More tokens than a model can read here: none is shorter than a byte, and a message has a few of its own."""
    return sum(len(message["content"].encode("utf-8", "replace")) + 10 for message in messages)


class CallError(RuntimeError):
    """A model gave no answer that can be used."""

    def __init__(self, reply: Reply) -> None:
        super().__init__(f"{reply.problem}: {reply.reason}")
        self.reply = reply


def load(path: Path) -> dict[str, Model]:
    """Read the models from a settings file, by name.  Every mistake in it is a SettingsError."""
    found = {}
    for name, table in tables(path, "models").items():
        try:
            json.dumps(table, allow_nan=False)
            if wrong := schema.problems(table, SHAPE):
                raise SettingsError(wrong[0].removeprefix("$: ").removeprefix("$."))
            if not isinstance(table.get("key", ""), str):
                raise SettingsError("'key' must be the name of an environment variable")
            found[name] = Model(name, **table)
        except (TypeError, ValueError) as error:  # a day, or a number that JSON does not have
            raise SettingsError(f"{path}: the model {name!r}: {error}") from None
    return found


def connect(model: Model, vendors: policy.Vendors, log: Writer | None = None, run: str = "") -> Call:
    """A function that gives a conversation to this model, as `contract.ask` needs it.  It may raise a CallError.

    Name the run if each conversation goes on where the last one ended.  Its server is then asked to keep it.
    """

    def call(messages: Sequence[Message]) -> str:
        reply = say(model, vendors, messages, log, run=run)
        if reply.problem:
            raise CallError(reply)
        return reply.text

    return call


class Scripted:
    """A model for tests, or to go through a log again: it gives these answers in turn, and keeps what it was asked."""

    def __init__(self, *answers: str) -> None:
        self.answers = answers
        self.asked: list[list[Message]] = []

    def __call__(self, messages: Sequence[Message]) -> str:
        self.asked.append([dict(message) for message in messages])
        if len(self.asked) > len(self.answers):
            raise CallError(Reply(problem="failed", reason=f"the script holds only {len(self.answers)} answers"))
        return self.answers[len(self.asked) - 1]


def say(
    model: Model,
    vendors: policy.Vendors,
    messages: Sequence[Message],
    log: Writer | None = None,
    wait: Callable[[float], None] = time.sleep,
    run: str = "",
) -> Reply:
    """Give a conversation to a model.  Whatever goes wrong is told in the reply, and each call is added to the log."""
    if not messages or messages[-1]["role"] != "user":
        raise ValueError("a conversation must end with what the user says")
    begun = time.monotonic()
    reply = _allowed(model, vendors) or _asked(model, messages, wait, run)
    reply = replace(model.counted(reply, messages), seconds=round(time.monotonic() - begun, 3))
    if log:
        log.add(KIND, reply.record(model, messages))
    return reply


def _allowed(model: Model, vendors: policy.Vendors) -> Reply | None:
    if not model.vendor or model.vendor in vendors:
        return None
    why = f"{policy.FILE} does not list {model.vendor!r} with the day on which a person checked its terms"
    return Reply(problem="not allowed", reason=f"{why}, so nothing was sent", cost=0.0, output_most=0)


class _Stay(HTTPRedirectHandler):
    """Another address could be another receiver, so no request is passed on."""

    def redirect_request(self, *_: Any) -> None:
        return None


def _asked(model: Model, messages: Sequence[Message], wait: Callable[[float], None], run: str) -> Reply:
    key = os.environ.get(model.key, "").strip() if model.key else ""
    if model.key and not (key and key.isascii() and key.isprintable()):
        why = "the environment variable that 'key' names holds no key"
        return Reply(problem="failed", reason=why, cost=0.0, output_most=0)
    request = model.request(messages, key, run)
    opener = build_opener(_Stay, *([ProxyHandler({})] if model.local else []))
    tries = 0
    while True:
        tries += 1
        lost = False  # whether there may have been an answer that never came here
        try:
            with opener.open(request, timeout=model.timeout) as response:
                return replace(_reply(model, _body(response, model.timeout)), tries=tries)
        except HTTPError as error:
            reason, pause = f"the server answered {error.code}{_told(error, key)}", _pause(error, tries)
            lost = error.code in PAID
        except URLError as error:  # it did not get all of the request
            reason, pause = f"no connection to {request.host}: {error.reason}", 2.0 ** (tries - 1)
        except (OSError, HTTPException) as error:  # it may be paid for already, so it is not sent again
            reason, pause = f"the connection broke before the answer was there: {error or type(error).__name__}", None
            lost = True
        if pause is None or tries == TRIES:
            found = Reply(problem="failed", reason=reason, tries=tries)
            return found if lost else replace(found, cost=0.0, output_most=0)  # a server takes no money for an error
        wait(pause)


def _body(response: HTTPResponse, timeout: float) -> bytes:
    until = time.monotonic() + timeout
    body = bytearray()
    while part := response.read1(65536):
        body += part
        if len(body) > LARGEST:
            raise OSError(f"it is longer than {LARGEST} bytes")
        if time.monotonic() > until:
            raise TimeoutError("timed out")
    if response.length:
        raise ConnectionError(f"{response.length} bytes are missing")
    return bytes(body)


def _pause(error: HTTPError, tries: int) -> float | None:
    """How long to wait before the request is sent again, or None if that is of no use."""
    if error.code in PAID or (error.code not in (408, 409, 429) and error.code < 500):
        return None
    told = error.headers.get("retry-after", "")
    try:
        asked = float(told)
    except ValueError:
        try:
            day = parsedate_to_datetime(told)
            asked = (day.replace(tzinfo=day.tzinfo or UTC) - datetime.now(UTC)).total_seconds()
        except (ValueError, OverflowError):
            return 2.0 ** (tries - 1)
    return max(asked, 0.0) if asked <= LONGEST_WAIT else None


def _told(error: HTTPError, key: str) -> str:
    """What the server said about an error, on one line and without the key."""
    try:
        with error:
            raw = error.read(65536)
    except (OSError, HTTPException):
        return ""
    try:
        found = json.loads(raw)
    except (ValueError, RecursionError):
        text = raw.decode("utf-8", "replace")
    else:
        try:
            text = str(found["error"]["message"])
        except (LookupError, TypeError):
            text = json.dumps(found, ensure_ascii=False)
    for _ in range(5):  # letters can be written as numbers, also in JSON within JSON, and hide the key so
        text = text.replace(key, "(the key)") if key else text
        plain = ESCAPED.sub(lambda sign: sign[2] or chr(int(sign[1], 16)), text)
        if plain == text:
            break
        text = plain
    else:
        return ""
    text = " ".join("".join(sign if sign.isprintable() else " " for sign in text).split())
    return f": {text[:300]}" if text else ""


def _reply(model: Model, body: bytes) -> Reply:
    try:
        found = schema.parse(body)
        reply, end = _from_chat(found) if model.chat else _from_messages(found)
    except (ValueError, LookupError, TypeError, AttributeError):
        return Reply(problem="failed", reason="the server's answer has not the format that its address promises")
    if reply.problem:
        return reply
    problem = ENDS.get(end, "failed") if isinstance(end, str) else "failed"
    reasons = {
        "cut off": f"the answer is not whole, because no more than {model.tokens} tokens or the model's limit fit",
        "refused": "the model or its server refused to answer",
        "failed": f"the model stopped for a reason that the engine does not know, {json.dumps(end)}",
    }
    return replace(reply, problem=problem, reason=reply.reason or reasons[problem]) if problem else reply


def _from_chat(found: Any) -> tuple[Reply, Any]:
    choice = found["choices"][0]
    message, used = choice["message"], found.get("usage") or {}
    refusal, parts = message.get("refusal"), used.get("prompt_tokens_details") or {}
    reply = Reply(
        _text(message.get("content") or ""),
        problem="refused" if refusal else None,
        reason=_text(refusal or ""),
        served=_name(found),
        input_tokens=_count(used.get("prompt_tokens")),
        cached_tokens=_count(parts.get("cached_tokens", used.get("prompt_cache_hit_tokens"))),  # the last is DeepSeek's
        written_tokens=_count(parts.get("cache_write_tokens")),
        output_tokens=_count(used.get("completion_tokens")),
    )
    return reply, choice.get("finish_reason")


def _from_messages(found: Any) -> tuple[Reply, Any]:
    used = found.get("usage") or {}
    names = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
    rest, cached, written = (_count(used.get(name)) for name in names)
    reply = Reply(
        "".join(_text(part["text"]) for part in found["content"] if part["type"] == "text"),
        reason=_text((found.get("stop_details") or {}).get("explanation") or ""),
        served=_name(found),
        input_tokens=None if rest is None else rest + (cached or 0) + (written or 0),
        cached_tokens=cached,
        written_tokens=written,
        output_tokens=_count(used.get("output_tokens")),
    )
    return reply, found.get("stop_reason")


def _text(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError
    return value


def _whole(message: Message) -> Message:
    """A message without halves of a sign, which a model can write and most servers refuse."""
    return {name: text.encode("utf-8", "replace").decode("utf-8") for name, text in message.items()}


def _name(found: Any) -> str | None:
    name = found.get("model")
    return name if isinstance(name, str) else None


def _count(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None
