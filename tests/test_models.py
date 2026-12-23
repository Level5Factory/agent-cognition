import contextlib
import json
import socket
import sys
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import date
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from agent_cognition import contract, events, governor, models, policy, schema, usage
from agent_cognition.contract import Contract, Message
from agent_cognition.models import CallError, Model, Reply, Scripted
from agent_cognition.policy import Vendor
from agent_cognition.settings import SettingsError

HELLO: list[Message] = [{"role": "user", "content": "Hello, wörld"}]
KEY = "sk-secret-123"
ESCAPED = "\\u0073k-secret-123"  # the same, as JSON may write it
VENDORS = {"some": Vendor(date(2026, 12, 22))}
Answer = tuple[int, dict[str, str], bytes]


@dataclass
class Server:
    """A server that gives the answers in turn, the last one for ever, and keeps what it was sent."""

    url: str
    answers: list[Answer] = field(default_factory=list)
    asked: list[tuple[str, dict[str, str], Any]] = field(default_factory=list)
    before: Callable[[BaseHTTPRequestHandler], None] = lambda _: None


@pytest.fixture
def server() -> Iterator[Server]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            sent = self.rfile.read(int(self.headers["Content-Length"]))
            headers = {name.lower(): value for name, value in self.headers.items()}
            found.asked.append((self.path, headers, json.loads(sent)))
            found.before(self)
            status, more, body = found.answers.pop(0) if len(found.answers) > 1 else found.answers[0]
            self.send_response(status)
            for name, value in {"Content-Length": str(len(body)), **more}.items():
                self.send_header(name, value)
            with contextlib.suppress(OSError):  # nobody waits for it any more
                self.end_headers()
                self.wfile.write(body)

        def log_message(self, *_: Any) -> None:
            pass

    web = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    web.daemon_threads = True
    found = Server(f"http://127.0.0.1:{web.server_port}/v1")
    thread = threading.Thread(target=web.serve_forever, args=(0.01,))
    thread.start()
    yield found
    web.shutdown()
    thread.join()
    web.server_close()


def ok(body: Any) -> Answer:
    return 200, {}, json.dumps(body).encode()


def error(status: int, message: str, **headers: str) -> Answer:
    named = {name.replace("_", "-"): value for name, value in headers.items()}
    return status, named, json.dumps({"error": {"message": message}}).encode()


def chat(text: Any = "Hi", end: Any = "stop", **more: Any) -> Answer:
    parts = {"cached_tokens": 5, "cache_write_tokens": 4}
    used = {"prompt_tokens": 12, "completion_tokens": 7, "prompt_tokens_details": parts}
    choice = {"index": 0, "message": {"role": "assistant", "content": text, **more}, "finish_reason": end}
    return ok({"model": "deep-1-0", "choices": [choice], "usage": used})


def anthropic(*texts: str, end: Any = "end_turn", **more: Any) -> Answer:
    thinking = {"type": "thinking", "thinking": "", "signature": "x"}
    content = [thinking, *({"type": "text", "text": text} for text in texts)]
    counts = {"input_tokens": 3, "cache_creation_input_tokens": 4, "cache_read_input_tokens": 5, "output_tokens": 7}
    return ok({"model": "deep-1-0", "content": content, "stop_reason": end, "usage": counts, **more})


def model(server: Server, form: str = "chat/completions", **more: Any) -> Model:
    return Model("deep", f"{server.url}/{form}", "deep-1", **{"vendor": "some", "key": "SOME_KEY", **more})


@pytest.fixture(autouse=True)
def key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOME_KEY", KEY)


def said(one: Model, log: events.Writer | None = None) -> tuple[Reply, list[float]]:
    waited: list[float] = []
    reply = models.say(one, VENDORS, HELLO, log, waited.append)
    assert schema.problems(reply.record(one, HELLO), schema.published("model-call")) == []
    assert KEY not in repr(reply)
    return reply, waited


def problem(one: Model) -> tuple[str | None, str]:
    reply, _ = said(one)
    return reply.problem, reply.reason


def test_chat_completions(server: Server) -> None:
    server.answers = [chat("Hi, wörld")]
    reply, _ = said(model(server, tokens=99, extra={"reasoning_effort": "low"}))
    path, headers, body = server.asked[0]
    assert (path, headers["authorization"]) == ("/v1/chat/completions", f"Bearer {KEY}")
    assert headers["user-agent"].startswith("agent-cognition/")
    assert body == {"model": "deep-1", "messages": HELLO, "max_completion_tokens": 99, "reasoning_effort": "low"}
    assert (reply.text, reply.problem, reply.served, reply.tries) == ("Hi, wörld", None, "deep-1-0", 1)
    assert (reply.input_tokens, reply.cached_tokens, reply.written_tokens, reply.output_tokens) == (12, 5, 4, 7)


def test_messages(server: Server) -> None:
    server.answers = [anthropic("Hi, ", "wörld")]
    reply, _ = said(model(server, "messages", tokens=99))
    path, headers, body = server.asked[0]
    assert (path, headers["x-api-key"], headers["anthropic-version"]) == ("/v1/messages", KEY, "2026-10-21")
    assert "authorization" not in headers
    assert body == {"model": "deep-1", "messages": HELLO, "max_tokens": 99}
    assert (reply.text, reply.problem, reply.served, reply.tries) == ("Hi, wörld", None, "deep-1-0", 1)
    assert (reply.input_tokens, reply.cached_tokens, reply.written_tokens, reply.output_tokens) == (12, 5, 4, 7)


@pytest.mark.parametrize(
    ("form", "more", "sent"),
    [
        ("messages", {}, {"cache_control": {"type": "ephemeral"}}),
        ("messages", {"cache": False}, {}),
        ("messages", {"cache": "session"}, {"cache_control": {"type": "ephemeral"}, "session": "run-1"}),
        ("messages", {"extra": {"cache_control": {"ttl": "1h"}}}, {"cache_control": {"ttl": "1h"}}),
        ("messages", {"cache": False, "extra": {"cache_control": {"ttl": "1h"}}}, {"cache_control": {"ttl": "1h"}}),
        ("chat/completions", {}, {}),
        ("chat/completions", {"cache": "prompt_cache_key"}, {"prompt_cache_key": "run-1"}),
    ],
)
def test_a_server_is_asked_to_keep_a_conversation_that_goes_on(
    server: Server, form: str, more: dict[str, Any], sent: dict[str, Any]
) -> None:
    server.answers = [anthropic("Hi") if form == "messages" else chat()]
    one = model(server, form, **more)
    models.connect(one, VENDORS, run="run-1")(HELLO)
    models.connect(one, VENDORS)(HELLO)
    (_, _, asked), (_, _, once) = server.asked
    known = {"model", "messages", "max_tokens", "max_completion_tokens"}
    assert {name: value for name, value in asked.items() if name not in known} == sent
    assert not once.keys() - known


def test_the_count_of_cached_tokens_may_have_another_name(server: Server) -> None:
    used = {"prompt_tokens": 12, "completion_tokens": 7, "prompt_cache_hit_tokens": 5, "prompt_cache_miss_tokens": 7}
    server.answers = [ok({**json.loads(chat()[2]), "usage": used})]
    reply, _ = said(model(server))
    assert (reply.input_tokens, reply.cached_tokens, reply.written_tokens) == (12, 5, None)


def test_a_model_without_a_key_gets_none(server: Server) -> None:
    server.answers = [chat()]
    assert problem(model(server, key="", vendor="")) == (None, "")
    assert "authorization" not in server.asked[0][1]


def test_nothing_is_sent_to_a_vendor_that_is_not_allowed(server: Server) -> None:
    server.answers = [chat()]
    kind, reason = problem(model(server, vendor="other"))
    assert (kind, "'other'" in reason, "nothing was sent" in reason) == ("not allowed", True, True)
    assert models.say(model(server), {}, HELLO).problem == "not allowed"
    assert server.asked == []


@pytest.mark.parametrize("value", [None, "", "  ", "sk-1\nX-Other: 2", "sk-ü"])
def test_nothing_is_sent_without_a_key(server: Server, monkeypatch: pytest.MonkeyPatch, value: str | None) -> None:
    if value is None:
        monkeypatch.delenv("SOME_KEY")
    else:
        monkeypatch.setenv("SOME_KEY", value)
    assert problem(model(server)) == ("failed", "the environment variable that 'key' names holds no key")
    assert server.asked == []


@pytest.mark.parametrize(
    ("answer", "kind", "reason"),
    [
        (chat("Hi", "length"), "cut off", "no more than 16000 tokens"),
        (chat("Hi", "content_filter"), "refused", "refused to answer"),
        (chat(None, "stop", refusal="I can't help with that."), "refused", "I can't help with that."),
        (chat(None, "tool_calls"), "failed", '"tool_calls"'),
        (chat("Hi", None), "failed", "null"),
        (chat(["Hi"]), "failed", "format"),
        (ok({"choices": []}), "failed", "format"),
        (ok([]), "failed", "format"),
        ((200, {}, b"<html>Sign in</html>"), "failed", "format"),
        ((200, {}, b""), "failed", "format"),
    ],
)
def test_an_answer_of_chat_completions_that_can_not_be_used(
    server: Server, answer: Answer, kind: str, reason: str
) -> None:
    server.answers = [answer]
    found = problem(model(server))
    assert (found[0], reason in found[1]) == (kind, True), found
    assert len(server.asked) == 1


@pytest.mark.parametrize(
    ("answer", "kind", "reason"),
    [
        (anthropic("Hi", end="max_tokens"), "cut off", "no more than 16000 tokens"),
        (anthropic("Hi", end="model_context_window_exceeded"), "cut off", "the model's limit"),
        (anthropic(end="refusal"), "refused", "refused to answer"),
        (anthropic(end="refusal", stop_details={"explanation": "It is unsafe."}), "refused", "It is unsafe."),
        (anthropic(end="refusal", stop_details=None), "refused", "refused to answer"),
        (anthropic("Hi", end="pause_turn"), "failed", '"pause_turn"'),
        (anthropic("Hi", end=["stop"]), "failed", '["stop"]'),
        (chat(), "failed", "format"),
    ],
)
def test_an_answer_of_messages_that_can_not_be_used(server: Server, answer: Answer, kind: str, reason: str) -> None:
    server.answers = [answer]
    found = problem(model(server, "messages"))
    assert (found[0], reason in found[1]) == (kind, True), found


def test_a_server_that_counts_nothing(server: Server) -> None:
    server.answers = [ok({"choices": [{"message": {"content": "Hi"}, "finish_reason": "stop"}], "usage": None})]
    reply, _ = said(model(server))
    assert (reply.text, reply.served, reply.input_tokens, reply.output_tokens) == ("Hi", None, None, None)
    server.answers = [ok({"content": [{"type": "text", "text": "Hi"}], "stop_reason": "end_turn", "model": 5})]
    reply, _ = said(model(server, "messages"))
    assert (reply.text, reply.served, reply.input_tokens, reply.output_tokens) == ("Hi", None, None, None)


def test_a_count_that_can_not_be_one_is_unknown(server: Server) -> None:
    choice = {"message": {"content": "Hi"}, "finish_reason": "stop"}
    counts = {"prompt_tokens": "12", "completion_tokens": -1, "prompt_tokens_details": {"cached_tokens": True}}
    server.answers = [ok({"choices": [choice], "usage": counts})]
    reply, _ = said(model(server))
    assert (reply.text, reply.input_tokens, reply.cached_tokens, reply.output_tokens) == ("Hi", None, None, None)


PRICE = {"input": 2.0, "cached": 0.2, "written": 2.5, "output": 10.0}


def test_what_a_call_costs(server: Server) -> None:
    def cost(answer: Answer, **more: Any) -> float | None:
        server.answers = [answer]
        return said(model(server, **more))[0].cost

    million = 1_000_000
    assert cost(chat()) is None  # nobody told what it costs
    assert cost(chat(), key="", vendor="") == 0  # on this machine
    assert cost(chat(), price=PRICE) == pytest.approx((3 * 2 + 5 * 0.2 + 4 * 2.5 + 7 * 10) / million)
    assert cost(chat(), price={"input": 2, "output": 10}) == pytest.approx((12 * 2 + 7 * 10) / million)
    assert cost(error(400, "No"), price=PRICE) == cost(error(400, "No")) == 0
    sent = sum(len(message["content"].encode()) + 10 for message in HELLO)
    uncounted = {"message": {"content": "Hi"}, "finish_reason": "stop"}
    most = pytest.approx((sent * 2.5 + 99 * 10) / million)
    assert cost(ok({"choices": [uncounted]}), price=PRICE, tokens=99) == most
    server.before = lambda handler: handler.connection.shutdown(socket.SHUT_RDWR)
    assert cost(chat(), price=PRICE, tokens=99) == most  # the connection broke, but it may be paid for
    assert cost(error(504, "Too late"), price=PRICE, tokens=99) == most
    assert cost(chat()) is None


def test_the_most_that_was_written(server: Server) -> None:
    def used(answer: Answer, **more: Any) -> tuple[int | None, float]:
        """The most that was written, and what a governor counts for the call."""
        server.answers = [answer]
        called = model(server, tokens=99, **more)
        reply = said(called)[0]
        guard = governor.Governor(governor.Limits())
        guard.see(events.Event(1, "run", 1, "", models.KIND, reply.record(called, HELLO)))
        return reply.output_most, guard.used["tokens"]

    sent = models.most_tokens(HELLO)
    uncounted = ok({"choices": [{"message": {"content": "Hi"}, "finish_reason": "stop"}]})
    assert used(chat()) == (7, 12 + 7)
    assert used(uncounted) == (99, sent + 99)
    assert used(uncounted, extra={"max_tokens": 200}) == (200, sent + 200)
    assert used(ok({})) == (99, sent + 99)  # there was an answer, but in another format
    assert used(error(400, "No")) == (0, sent)
    assert used(error(504, "Too late")) == (99, sent + 99)
    server.before = lambda handler: handler.connection.shutdown(socket.SHUT_RDWR)
    assert used(chat()) == (99, sent + 99), "the connection broke, but the answer may have been written"


def test_what_was_not_sent_costs_nothing(server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    reply = models.say(model(server, price=PRICE), {}, HELLO)
    assert (reply.cost, reply.output_most) == (0, 0)
    monkeypatch.delenv("SOME_KEY")
    reply = said(model(server, price=PRICE))[0]
    assert (reply.cost, reply.output_most) == (0, 0)


def test_a_scripted_model_keeps_what_it_was_asked_then() -> None:
    model, messages = Scripted("Hi"), [dict(message) for message in HELLO]
    model(messages)
    messages[0]["content"] = "Bye"
    assert model.asked == [HELLO]


def test_a_busy_server_is_asked_again(server: Server) -> None:
    server.answers = [error(529, "Overloaded"), error(429, "Slow down", retry_after="7"), chat()]
    reply, waited = said(model(server))
    assert (reply.text, reply.tries, waited) == ("Hi", 3, [1.0, 7.0])
    assert server.asked[0] == server.asked[2]


@pytest.mark.parametrize(("seconds", "least", "most"), [(20, 15, 20), (-20, 0, 0)])
def test_a_busy_server_can_name_a_time(server: Server, seconds: int, least: float, most: float) -> None:
    server.answers = [error(503, "Later", retry_after=formatdate(time.time() + seconds, usegmt=True)), chat()]
    reply, (waited,) = said(model(server))
    assert (reply.text, least <= waited <= most) == ("Hi", True), waited


def test_a_time_without_a_zone_is_that_of_greenwich(server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    if sys.platform != "win32":
        monkeypatch.setenv("TZ", "UTC+9")
        time.tzset()
    server.answers = [error(503, "Later", retry_after=time.asctime(time.gmtime(time.time() + 20))), chat()]
    reply, waited = said(model(server))
    if sys.platform != "win32":
        monkeypatch.undo()
        time.tzset()
    assert (reply.text, len(waited)) == ("Hi", 1) and 15 <= waited[0] <= 20


def test_a_busy_server_is_not_asked_for_ever(server: Server) -> None:
    server.answers = [error(500, "Oh no")]
    reply, waited = said(model(server))
    assert (reply.problem, reply.reason, reply.tries) == ("failed", "the server answered 500: Oh no", 3)
    assert waited == [1.0, 2.0]


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (error(400, "max_tokens:\n\x1b[31m too large"), "the server answered 400: max_tokens: [31m too large"),
        (error(401, f"{KEY} is no key"), "the server answered 401: (the key) is no key"),
        (error(429, "Slow down", retry_after="3600"), "the server answered 429: Slow down"),
        (error(429, "Slow down", retry_after="nan"), "the server answered 429: Slow down"),
        (error(504, "Gateway timeout"), "the server answered 504: Gateway timeout"),
        ((524, {}, b""), "the server answered 524"),
        ((404, {}, b"no such page " * 100), "the server answered 404: " + ("no such page " * 100)[:300]),
        ((403, {}, b""), "the server answered 403"),
        (
            (400, {}, json.dumps({"sent": KEY}).replace(KEY[0], f"\\u{ord(KEY[0]):04x}").encode()),
            'the server answered 400: {"sent": "(the key)"}',
        ),
        ((400, {}, b'{"error": "bad"}'), 'the server answered 400: {"error": "bad"}'),
        ((400, {}, f'{{"sent": "{ESCAPED}"'.encode()), 'the server answered 400: {"sent": "(the key)"'),  # cut short
        (error(400, json.dumps({"sent": ESCAPED})), 'the server answered 400: {"sent": "(the key)"}'),  # JSON in JSON
        ((400, {}, ("\\u005c" + "u005c" * 9).encode()), "the server answered 400"),
    ],
)
def test_an_error_that_waiting_does_not_mend(server: Server, answer: Answer, reason: str) -> None:
    server.answers = [answer]
    reply, waited = said(model(server))
    assert (reply.problem, reply.reason, reply.tries, waited) == ("failed", reason, 1, [])


@pytest.mark.parametrize("status", [301, 302, 307, 308])
def test_a_request_is_not_passed_on_to_another_address(server: Server, status: int) -> None:
    server.answers = [(status, {"Location": f"{server.url}/elsewhere"}, b""), chat()]
    assert problem(model(server)) == ("failed", f"the server answered {status}")
    assert len(server.asked) == 1


def test_a_request_that_may_be_paid_for_is_not_sent_again(server: Server) -> None:
    server.answers = [chat()]
    server.before = lambda handler: handler.connection.shutdown(socket.SHUT_RDWR)
    kind, reason = problem(model(server))
    assert (kind, reason.startswith("the connection broke before the answer was there")) == ("failed", True), reason
    assert len(server.asked) == 1


def test_an_answer_of_which_a_part_is_missing(server: Server) -> None:
    _, _, body = chat()
    server.answers = [(200, {"Content-Length": str(len(body) + 9), "Connection": "close"}, body)]
    server.before = lambda handler: setattr(handler, "close_connection", True)
    kind, reason = problem(model(server))
    assert (kind, reason.endswith("9 bytes are missing")) == ("failed", True), reason


def test_a_model_that_takes_too_long(server: Server) -> None:
    server.answers = [chat()]
    server.before = lambda _: time.sleep(0.5)
    kind, reason = problem(model(server, timeout=0.1))
    assert (kind, "timed out" in reason) == ("failed", True), reason
    assert len(server.asked) == 1


def test_an_answer_that_trickles_in(server: Server) -> None:
    def trickle(handler: BaseHTTPRequestHandler) -> None:
        handler.send_response(200)
        handler.end_headers()
        for _ in range(50):
            handler.wfile.write(b" ")
            time.sleep(0.02)

    server.answers = [chat()]
    server.before = trickle
    kind, reason = problem(model(server, timeout=0.2))
    assert (kind, "timed out" in reason) == ("failed", True), reason


def test_an_answer_without_end(server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(models, "LARGEST", 1000)
    server.answers = [chat("x" * 1000)]
    kind, reason = problem(model(server))
    assert (kind, "longer than 1000 bytes" in reason) == ("failed", True), reason


def test_a_server_that_is_not_there() -> None:
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    reply, waited = said(Model("deep", f"http://127.0.0.1:{port}/chat/completions", "deep-1"))
    assert (reply.problem, reply.tries, waited) == ("failed", 3, [1.0, 2.0])
    assert reply.reason.startswith(f"no connection to 127.0.0.1:{port}: ")


def test_a_proxy_never_sees_what_stays_on_this_machine(server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("http_proxy", "HTTP_PROXY", "all_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.delenv("NO_PROXY", raising=False)
    server.answers = [chat()]
    assert problem(model(server)) == (None, "")


@pytest.mark.parametrize("messages", [[], [*HELLO, {"role": "assistant", "content": "Hi"}]])
def test_a_conversation_ends_with_the_user(server: Server, messages: list[Message]) -> None:
    with pytest.raises(ValueError, match="must end with what the user says"):
        models.say(model(server), VENDORS, messages)


def test_a_call_is_in_the_log(server: Server, tmp_path: Path) -> None:
    server.answers = [chat('```json\n{"a": "1"}\n```'), chat('```json\n{"a": 1}\n```')]
    log = events.Writer(tmp_path / "log.jsonl")
    wanted = Contract("one", {"type": "object", "properties": {"a": {"type": "integer"}}})
    call = models.connect(model(server), VENDORS, log)
    assert contract.ask(call, "One, please.", wanted, log=log).value == {"a": 1}
    found = events.read(log.path).events
    assert [event.kind for event in found] == ["model-call", "answer", "model-call", "answer"]
    calls = [event.data for event in found if event.kind == models.KIND]
    assert [schema.problems(call, schema.published("model-call")) for call in calls] == [[], []]
    assert [message["role"] for message in calls[1]["sent"]] == ["user", "assistant", "user"]
    assert KEY not in log.path.read_text(encoding="utf-8")

    again = Scripted(*(call["said"] for call in calls))
    assert contract.ask(again, "One, please.", wanted).value == {"a": 1}
    assert again.asked == [call["sent"] for call in calls]
    with pytest.raises(CallError, match="holds only 2 answers"):
        again(HELLO)


def test_an_answer_that_can_not_be_used_is_an_error(server: Server) -> None:
    server.answers = [chat("Hi", "length")]
    with pytest.raises(CallError, match="cut off: the answer is not whole") as found:
        models.connect(model(server), VENDORS)(HELLO)
    assert (found.value.reply.text, found.value.reply.output_tokens) == ("Hi", 7)


@pytest.mark.parametrize(
    ("url", "local"),
    [
        ("http://localhost:11434/v1/chat/completions", True),
        ("http://127.0.0.2/v1/messages", True),
        ("http://[::1]:80/v1/messages", True),
        ("https://api.example.com/v1/chat/completions", False),
        ("https://example.com:8443/openai/v1/chat/completions?api-version=1", False),
        ("https://localhost.example.com/v1/messages", False),
    ],
)
def test_which_model_is_on_this_machine(url: str, local: bool) -> None:
    assert Model("x", url, "x", vendor="some").local is local
    if local:
        Model("x", url, "x")
    else:
        with pytest.raises(SettingsError, match="needs a 'vendor'"):
            Model("x", url, "x")


@pytest.mark.parametrize(
    "url",
    [
        "http://api.example.com/v1/messages",
        "http://192.168.1.5/v1/messages",
        "http://127.1/v1/messages",
        "http://localhost@example.com/v1/messages",
        "http://localhost\\@example.com/v1/messages",
        "http://example.com#@localhost/v1/messages",
        "http://localhost /v1/messages",
        "http://localhost/v1/messages\n",
        "https://user:pass@example.com/v1/messages",
        "https://example.com/v1",
        "https://example.com/v1/responses",
        "file:///v1/messages",
        "example.com/v1/messages",
        "https://example..com/v1/messages",
        "https://example.com:99999/v1/messages",
    ],
)
def test_an_address_that_is_not_taken(url: str) -> None:
    with pytest.raises(SettingsError) as found:
        Model("x", url, "x", vendor="some")
    assert "pass" not in str(found.value)


LOCAL = "url = 'http://localhost/v1/messages'\nmodel = 'x'\n"


def loaded(folder: Path, text: str) -> dict[str, Model]:
    path = folder / "cognition.toml"
    path.write_text(text, encoding="utf-8")
    return models.load(path)


def test_the_models_of_the_settings(tmp_path: Path) -> None:
    text = f"""
[checks.tests]
run = ["pytest"]

[models.near]
{LOCAL}
[models.far]
url = "https://api.example.com/v1/chat/completions"
model = "far-1"
vendor = "example"
key = "EXAMPLE_KEY"
tier = "frontier"
tokens = 500
timeout = 30
price = {{ input = 4, output = 20.5 }}
extra = {{ reasoning_effort = "high" }}
"""
    assert loaded(tmp_path, text) == {
        "near": Model("near", "http://localhost/v1/messages", "x"),
        "far": Model(
            "far",
            "https://api.example.com/v1/chat/completions",
            "far-1",
            vendor="example",
            key="EXAMPLE_KEY",
            tier="frontier",
            tokens=500,
            timeout=30,
            price={"input": 4, "output": 20.5},
            extra={"reasoning_effort": "high"},
        ),
    }
    assert loaded(tmp_path, "") == {}


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("url = 'http://localhost/v1/messages'", "'model' is missing"),
        (f"{LOCAL}keys = 'X'", "'keys' is not allowed"),
        (f"{LOCAL}tier = 'large'", 'tier: "large" is not one of'),
        (f"{LOCAL}tokens = 0", "tokens: 0 is less than 1"),
        (f"{LOCAL}tokens = 1.5", "tokens: 1.5 is not of type integer"),
        (f"{LOCAL}timeout = 0", "timeout: 0 is not more than 0"),
        (f"{LOCAL}timeout = inf", "not JSON compliant"),
        (f"{LOCAL}vendor = ''", 'vendor: "" is shorter than 1'),
        (f"{LOCAL}key = 'sk-secret-123'", "'key' must be the name of an environment variable, and never the key"),
        (f"{LOCAL}key = ['sk-secret-123']", "'key' must be the name of an environment variable"),
        (f"{LOCAL}price = {{ input = 4 }}", "price: 'output' is missing"),
        (f"{LOCAL}price = {{ input = -4, output = 1 }}", "price.input: -4 is less than 0"),
        (f"{LOCAL}extra = {{ day = 2026-12-22 }}", "date is not JSON serializable"),
        (f"{LOCAL}cache = 'key'\nextra = {{ key = 'x' }}", "'extra' can't hold 'key'"),
        (f"{LOCAL}extra = {{ stream = true }}", "'extra' can't hold 'stream'"),
        (f'{LOCAL}cache = "messages"', "'cache' must be true, false or the name of a field"),
        (f'{LOCAL}cache = ""', "'cache' must be true, false or the name of a field"),
        (f"{LOCAL}cache = 5", "cache"),
        (f"{LOCAL}extra = {{ max_tokens = 5 }}", "'extra' can't hold 'max_tokens'"),
    ],
)
def test_a_mistake_in_the_settings(tmp_path: Path, text: str, reason: str) -> None:
    with pytest.raises(SettingsError) as found:
        loaded(tmp_path, f"[models.x]\n{text}")
    assert reason in str(found.value)
    assert "the model 'x': " in str(found.value)
    assert KEY not in str(found.value)


def test_an_older_server_gets_the_limit_that_it_knows() -> None:
    old = Model("x", "http://localhost/v1/chat/completions", "x", extra={"max_tokens": 5})
    sent = old.request(HELLO, "").data
    assert isinstance(sent, bytes) and json.loads(sent)["max_tokens"] == 5


def test_the_guide(tmp_path: Path) -> None:
    text = (Path(__file__).parent.parent / "docs" / "MODELS.md").read_text(encoding="utf-8")
    named, listed = (block.split("```")[0] for block in text.split("```toml\n")[1:])
    (tmp_path / policy.FILE).write_text(listed, encoding="utf-8")
    vendors = policy.load(tmp_path / policy.FILE)
    assert {name: one.vendor in vendors for name, one in loaded(tmp_path, named).items()} == {
        "deep": True,
        "quick": True,
        "here": False,
    }


def test_usage_counts_what_the_engine_wrote(server: Server, tmp_path: Path) -> None:
    """The tests of `usage` write their events themselves, so here are true ones."""
    server.answers = [chat("No JSON."), chat("```json\n{}\n```"), error(400, "No.")]
    log = events.Writer(tmp_path / "log.jsonl")
    call = models.connect(model(server), VENDORS, log)
    assert contract.ask(call, "Hello", Contract("nothing", {"type": "object"}), log=log).value == {}
    with pytest.raises(CallError):
        call(HELLO)
    (use,) = usage.uses(events.read(log.path).events)
    found = use.record()
    assert (found["calls"], found["unusable"], found["partly"]["input_tokens"]) == (3, 1, {"calls": 2, "sum": 24})
    first, second = (sum(len(message["content"]) for message in asked[2]["messages"]) for asked in server.asked[:2])
    assert use.shares == (first / (first + second), 10 / 24)


def test_half_of_a_sign_is_not_sent() -> None:
    sent = Model("a", "http://localhost/v1/messages", "m").request(
        [{"role": "user", "content": "ab\ud83d\U0001f600"}], ""
    )
    assert isinstance(sent.data, bytes)
    assert json.loads(sent.data)["messages"] == [{"role": "user", "content": "ab?\U0001f600"}]
