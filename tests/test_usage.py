import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from agent_cognition import cli, contract, events, loop, models, schema, usage
from agent_cognition.contract import Message

GOAL = "x" * 9000


def call(sent: Sequence[str], run: str = "one", at: str = "2026-12-22T10:00:00Z", **more: Any) -> events.Event:
    """A call with a conversation of these messages."""
    messages: list[Message] = [
        {"role": ("user", "assistant")[number % 2], "content": text} for number, text in enumerate(sent)
    ]
    data = {"v": 1, "name": "deep", "vendor": "acme", "model": "deep-1", "served": None, "sent": messages}
    data |= {"said": "Hi", "problem": None, "reason": "", "tries": 1, "seconds": 2.0, "cost": 0.5}
    data |= {"input_tokens": 10_000, "cached_tokens": 6000, "written_tokens": 1000, "output_tokens": 30, **more}
    return events.Event(1, run, 1, at, models.KIND, data)


def test_what_each_run_took() -> None:
    log = [call([GOAL]), call(["Another goal."], "two"), call([GOAL, "a" * 500, "b" * 500])]
    two, one = usage.uses(log)  # the one with the latest call is the last, so that `--last` finds it
    assert (one.name, one.calls, one.input_tokens, one.output_tokens, one.cost, one.seconds) == (
        "one",
        2,
        20_000,
        60,
        1,
        4,
    )
    assert (one.repeated_share, one.cached_share) == (9000 / 19_000, 0.6)  # of both calls
    assert (two.name, two.repeated_share) == ("two", 0)
    assert schema.problems(usage.report("run", [one, two]), schema.published("usage-report")) == []


def test_only_whole_messages_from_the_beginning_count_as_the_same() -> None:
    (use,) = usage.uses([call(["a" * 50, "b" * 25, "c" * 25]), call(["a" * 50, "B" + "b" * 24, "c" * 25])])
    assert use.repeated_share == 0.25


def test_a_day_and_a_model_add_up_runs() -> None:
    late = "2026-12-23T00:00:01Z"
    log = [call([GOAL]), call([GOAL], "two", late), call([GOAL], "two", late, name="small")]
    assert [(use.name, use.calls) for use in usage.uses(log, "day")] == [("2026-12-22", 1), ("2026-12-23", 2)]
    assert [(use.name, use.calls, use.repeated_share) for use in usage.uses(log, "model")] == [
        ("deep", 2, 0),  # each run has its own conversation, and each model its own cache
        ("small", 1, 0),
    ]


@pytest.mark.parametrize("count", [*models.COUNTS, "cost"])
def test_a_sum_without_one_of_its_parts_is_unknown(count: str) -> None:
    untold: dict[str, Any] = {count: None}
    (use,) = usage.uses([call([GOAL], **untold), call([GOAL])])
    assert getattr(use, count) is None
    if count in ("input_tokens", "cached_tokens"):
        assert use.cached_share is None and not use.missed


def test_what_was_not_sent_took_nothing() -> None:
    assert usage.uses([call([GOAL], tries=0, problem="not allowed")]) == []


def test_answers_that_can_not_be_used_are_counted() -> None:
    def answer(value: Any, run: str = "one") -> events.Event:
        return events.Event(1, run, 1, "2026-12-22T10:00:00Z", contract.KIND, {"value": value})

    log = [answer(None), call([GOAL]), answer(None), call([GOAL]), answer({}), answer(None, "two")]
    assert [use.unusable for use in usage.uses(log)] == [1]


@pytest.mark.parametrize(
    ("calls", "cached", "tokens", "missed"),
    [
        (2, 0.0, 10_000, True),
        (2, 0.2, 10_000, True),
        (2, 0.4, 10_000, False),  # half of it was sent before
        (2, 0.0, 4000, False),  # some servers keep nothing of so little
        (20, 0.46, 10_000, True),
        (20, 0.7, 10_000, True),
        (20, 0.9, 10_000, False),
    ],
)
def test_a_cache_that_does_not_work_is_told(calls: int, cached: float, tokens: int, missed: bool) -> None:
    log = [call([GOAL], cached_tokens=round(cached * tokens), input_tokens=tokens) for _ in range(calls)]
    (use,) = usage.uses(log)
    assert (use.repeated_share, use.cached_share) == (1 - 1 / calls, cached)
    assert use.missed == missed


def test_the_command_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.chdir(tmp_path)
    assert cli.main(["usage"]) == 2 and "nothing was counted" in capsys.readouterr().err
    writers = [events.Writer(cli.LOG, run) for run in ("one", "two", "three")]
    writers[0].add(loop.RUN, {"v": 1, "goal": GOAL})
    assert cli.main(["usage"]) == 2 and "holds no call of a model" in capsys.readouterr().err
    for writer in writers:
        for sent in ([GOAL], [GOAL, "a", "b"]):
            writer.add(models.KIND, call(sent, cost=None, cached_tokens=0).data)
    assert cli.main(["usage", "--last", "2"]) == 0
    head, two, three, advice = capsys.readouterr().out.splitlines()
    assert head.split()[:3] == ["run", "calls", "unusable"] and len(head) == len(two) == len(three)
    assert two.split() == ["two", "2", "0", "20,000", "50%", "0%", "60", "unknown", "4"]
    assert advice.startswith("two, three: the server could have kept much more")
    assert cli.main(["usage", str(cli.LOG), "--by", "model", "--json"]) == 0
    found = json.loads(capsys.readouterr().out)
    assert (found["by"], found["uses"][0]["calls"]) == ("model", 6)
