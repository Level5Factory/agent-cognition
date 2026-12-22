import itertools
import json
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from agent_cognition import cli, events, models, probe, schema
from agent_cognition.contract import Message
from agent_cognition.models import CallError, Reply, Scripted
from agent_cognition.probe import Question

QUESTIONS = {one.name: one for one in probe.questions()}


def block(value: object) -> str:
    return f"```json\n{json.dumps(value)}\n```"


RIGHT = [block(one.answer) for one in QUESTIONS.values()]


def test_the_questions() -> None:
    assert [one.tier for one in QUESTIONS.values()] == [tier for tier in models.TIERS for _ in range(3)]
    for one in QUESTIONS.values():
        assert schema.problems(one.answer, one.contract.schema) == []
        assert one.answer not in one.contract.schema["examples"]


@pytest.mark.parametrize(
    ("wrong", "tier", "asked"), [(None, "frontier", 9), (8, "standard", 9), (3, "small", 6), (0, None, 3)]
)
def test_the_tier_is_the_last_without_a_wrong_answer(
    tmp_path: Path, wrong: int | None, tier: str | None, asked: int
) -> None:
    model = Scripted(*(text if number != wrong else block({}) for number, text in enumerate(RIGHT)))
    log = events.Writer(tmp_path / "log")
    found = probe.probe(model, log)
    assert (found.tier, len(found.tried), len(model.asked)) == (tier, asked, asked)
    assert [number for number, one in enumerate(found.tried) if not one.right] == ([] if wrong is None else [wrong])
    assert schema.problems(found.record(), schema.published("probe-report")) == []
    logged = events.read(log.path).events
    assert [event.kind for event in logged] == ["answer"] * asked + ["probe"]
    assert logged[-1].data == found.record()


def test_why_an_answer_is_wrong() -> None:
    texts = iter(["no idea", block({"passed": 1, "failed": 1, "file": "x"})])

    def call(_: Sequence[Message]) -> str:
        for text in texts:
            return text
        raise CallError(Reply(problem="cut off", reason="it is too long"))

    assert [one.reason for one in probe.probe(call).tried] == [
        "the answer can't be read: it holds no JSON object",
        'the answer was {"passed": 1, "failed": 1, "file": "x"}',
        "it is too long",
    ]


def test_a_model_that_can_not_be_reached_has_no_tier() -> None:
    def call(_: Sequence[Message]) -> str:
        raise CallError(Reply(problem="failed", reason="no connection"))

    with pytest.raises(CallError, match="no connection"):
        probe.probe(call)


def test_the_command_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    file, log = tmp_path / "cognition.toml", tmp_path / "log"
    file.write_text("[models.near]\nurl = 'https://example.com/v1/messages'\nmodel = 'x'\nvendor = 'one'\n")
    line = ["probe", "near", "--settings", str(file), "--log", str(log)]
    assert cli.main(line) == cli.NOT_CHECKED
    assert "does not list 'one'" in capsys.readouterr().err
    assert [event.data["problem"] for event in events.read(log).events] == ["not allowed"]
    (tmp_path / "agent-policy.toml").write_text("[vendors.one]\nchecked = 2026-12-22\n")
    seen = []

    def connect(model: models.Model, vendors: object, log: object) -> Scripted:
        seen.append((model.name, vendors))
        return Scripted(*RIGHT[:3], *([block({})] * 3))

    monkeypatch.setattr(models, "connect", connect)
    assert cli.main(line) == cli.PASS
    assert [(name, list(vendors)) for name, vendors in seen if isinstance(vendors, dict)] == [("near", ["one"])]
    shown = capsys.readouterr().out.splitlines()
    assert (len(shown), shown[0]) == (7, "right  small     pick an action: the answer is right")
    assert shown[-1] == f'put tier = "small" under [models.near] in {file}'
    assert cli.main([*line, "--json"]) == cli.PASS
    assert json.loads(capsys.readouterr().out)["tier"] == "small"
    monkeypatch.setattr(models, "connect", lambda *_: Scripted(*["?"] * 3))
    assert cli.main(line) == cli.FAIL
    assert "even the easiest questions are too hard" in capsys.readouterr().out
    assert cli.main(["probe", "far", "--settings", str(file)]) == cli.NOT_CHECKED
    assert "has no model 'far', only near" in capsys.readouterr().err


# What follows works the answers out in another way than the questions were written.


def answer(name: str) -> object:
    return QUESTIONS[name].answer


def lines(question: Question, after: str) -> list[str]:
    return question.prompt.split(f"{after}\n\n", 1)[1].split("\n\n")[0].splitlines()


def test_the_failures() -> None:
    found = []
    for line in lines(
        QUESTIONS["list the failures"], "Known faults:\n- KeyError: 'region'\n- timeout in the payment service"
    ):
        if "FAILED" in line and "'region'" not in line and "timeout in" not in line:
            place, test, *_ = line.split()
            file, number = place.split(":")
            found.append({"file": file, "line": int(number), "test": test})
    assert answer("list the failures") == {"failures": sorted(found, key=lambda one: (one["file"], one["line"]))}


def test_the_changes() -> None:
    question = QUESTIONS["follow the changes"]
    files = {name: int(count) for name, count in map(str.split, lines(question, "number of lines:"))}
    for line in lines(question, "one after the other:"):
        match line.split():
            case ["copy", old, new]:
                files[new] = files[old]
            case ["rename", old, new]:
                files[new] = files.pop(old)
            case ["delete", name]:
                del files[name]
            case ["append", count, "lines", "to", name]:
                files[name] += int(count)
            case _:
                raise AssertionError(line)
    assert answer("follow the changes") == {"files": [{"name": k, "lines": n} for k, n in sorted(files.items())]}


def test_the_rules() -> None:
    merge, blocked = [], []
    for line in lines(QUESTIONS["apply the rules"], "The changes:"):
        number, rest = line.removeprefix("- ").split(": ")
        author, approver, size, checks = rest.split(", ")
        author, approver = author.removeprefix("by "), approver.removeprefix("approved by ")
        broken = [
            checks != "checks passed",
            author == approver,
            int(size.split()[0]) > 300 and "documents" not in size,
            '"deploy"' in size and approver != "Ana",
        ]
        assert sum(broken) <= 1
        if any(broken):
            blocked.append({"change": int(number), "rule": broken.index(True) + 1})
        else:
            merge.append(int(number))
    assert answer("apply the rules") == {"merge": merge, "blocked": blocked}


def test_the_plan() -> None:
    rows = [
        [cell.strip() for cell in line.split("|")[1:4]]
        for line in lines(QUESTIONS["plan the work"], "that it needs are finished.")[2:]
    ]
    tasks = {name: (int(hours), [one for one in needs.split(", ") if one]) for name, hours, needs in rows}
    finished: dict[str, int] = {}
    running: dict[str, int] = {}
    hour = 0
    while len(finished) < len(tasks):
        finished |= {name: end for name, end in running.items() if end == hour}
        running = {name: end for name, end in running.items() if end > hour}
        ready = [n for n, (_, needs) in tasks.items() if n not in {*finished, *running} and {*needs} <= {*finished}]
        for name in sorted(ready, key=lambda name: (-tasks[name][0], name))[: 2 - len(running)]:
            running[name] = hour + tasks[name][0]
        hour += 1
    assert answer("plan the work") == {"finished": finished}


def test_the_program() -> None:
    program = QUESTIONS["run a program"].prompt.split("print?\n", 1)[1]
    done = subprocess.run([sys.executable, "-c", program], capture_output=True, text=True, check=True)
    assert answer("run a program") == {"lines": done.stdout.splitlines()}


def test_the_puzzle() -> None:
    services, languages = ("api", "auth", "cart", "mail", "pay"), ("C", "Go", "Java", "Python", "Rust")
    found = []
    for numbers in itertools.permutations(range(1, 6)):
        on = dict(zip(services, numbers, strict=True))
        for order in itertools.permutations(languages):
            written = dict(zip(services, order, strict=True))
            runs = {written[one]: on[one] for one in services}
            if (
                runs["Go"] == on["auth"] + 1
                and on["cart"] % 2 == 0
                and written["cart"] not in ("Java", "Go")
                and runs["Rust"] == 1
                and written["auth"] != "Rust"
                and on["mail"] < on["pay"] < runs["Python"]
                and written["api"] in ("C", "Java")
                and abs(runs["Java"] - runs["Go"]) != 1
            ):
                found.append({one: {"machine": on[one], "language": written[one]} for one in services})
    assert [answer("solve a puzzle")] == [{"services": one} for one in found]
