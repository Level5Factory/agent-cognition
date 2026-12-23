from pathlib import Path

from agent_cognition import events, schema
from agent_cognition.actions import Action, Outcome
from agent_cognition.events import Event
from agent_cognition.governor import Governor, Limits
from agent_cognition.models import Model, Reply
from agent_cognition.points import Part, Points, Say

LOOK = Action("list", {}, "nothing")
HERE = Model("small", "http://localhost/v1/chat/completions", "m", price={"input": 1.0, "output": 5.0})


class Told(Part):
    """Says the same at every point, and keeps what it has seen."""

    def __init__(self, said: Say) -> None:
        self.said = said
        self.seen: list[Event] = []

    def see(self, event: Event) -> None:
        self.seen.append(event)

    def before_model(self) -> Say:
        return self.said

    def before_action(self, action: Action) -> Say:
        return self.said

    def before_done(self) -> Say:
        return self.said


def test_what_the_parts_say_is_put_together(tmp_path: Path) -> None:
    parts = [Part(), Told(Say(refuse="b", note="one")), Told(Say("stop", "c", "two")), Told(Say("later"))]
    points = Points(tmp_path / "log", parts)
    together = Say("stop", "b", "one\ntwo")
    assert (points.before_model(), points.before_action(LOOK), points.before_done()) == (together, together, together)
    assert points.guard(LOOK) == "stop"
    assert Points(tmp_path / "log", parts[:2]).guard(LOOK) == "b"
    quiet = Points(tmp_path / "log", [Part()])
    assert (quiet.before_model(), quiet.about(LOOK), quiet.before_done(), quiet.guard(LOOK)) == (
        Say(),
        Say(),
        Say(),
        "",
    )


def test_a_loop_of_your_own(tmp_path: Path) -> None:
    points = Points(tmp_path / "log", [Governor(Limits(steps=2, tokens=3_000_000, cost=20))], "mine")
    asked = [{"role": "user", "content": "Hello"}]
    assert points.before_model() == Say()
    points.after_model(HERE, asked, Reply("Hi", input_tokens=1_000_000, output_tokens=1_000_000))
    for _ in range(2):
        assert points.before_action(LOOK) == Say()
        points.after_action(Outcome("done", "a.txt"))
    refused = points.before_action(LOOK)
    assert "2 of 2 steps" in refused.stop
    found = events.read(tmp_path / "log").events
    kinds = ["model-call", *["action", "outcome"] * 3]
    assert [event.kind for event in found] == kinds
    for event in found:
        assert schema.problems(event.data, schema.published(event.kind)) == []
    assert found[-1].data["answer"] == "refused"
    assert [event.data["action"] for event in found if event.kind == "outcome"] == [2, 4, 6]
    assert (found[0].data["cost"], found[0].data["tries"]) == (6, 1)
    points.after_model(HERE, asked, Reply("Hi", cost=0.5, tries=2))
    last = events.read(tmp_path / "log").events[-1].data
    assert (last["cost"], last["tries"], last["output_most"]) == (0.5, 2, HERE.tokens)


def test_the_parts_learn_what_was_before(tmp_path: Path) -> None:
    for run in ("one", "two"):
        points = Points(tmp_path / "log", [Governor(Limits())], run)
        points.before_action(LOOK)
        points.after_action(Outcome("done", run))
    told, limits = Told(Say()), Governor(Limits())
    again = Points(tmp_path / "log", [told, limits], "two")
    assert [event.data.get("text") for event in told.seen] == [None, "two"]
    assert limits.used["steps"] == 1
    again.after_action(Outcome("done", "more"))
    assert (len(told.seen), told.seen[-1].data["text"]) == (3, "more")
    new = Told(Say())
    Points(tmp_path / "log", [new])
    assert new.seen == []


def test_the_action_that_has_begun_counts_once() -> None:
    limits = Governor(Limits(steps=1))
    limits.see(Event(1, "run", 1, "", "action", LOOK.record()))
    assert limits.before_action(LOOK).stop == ""  # it is the one that was just seen
    assert "1 of 1 steps" in limits.before_model().stop
    limits.used["failures"] = limits.limits.failures
    assert "8 of 8 failures" in limits.before_action(LOOK).stop
