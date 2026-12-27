import io
import json
import runpy
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from agent_cognition import bench, chance, cli, events, process, schema

BENCH = Path(__file__).parent.parent / "bench"
TASKS = BENCH / "tasks"
MEMORY = BENCH / "memory"
TASK = """
title = "Say hello"
kind = "create"
instruction = "Write hello to out.txt."
{more}

[start]
"notes/readme.md" = "Nothing here."

[hidden]
"hidden_check.py" = '''
{check}
'''

[solution]
"out.txt" = "hello"

[wrong.empty]
"out.txt" = ""
"""
CHECK = "assert open('out.txt').read() == 'hello'"
SOLVES = "open('out.txt', 'w').write('hello')"


def folder_of(tmp_path: Path, more: str = "", check: str = CHECK, names: tuple[str, ...] = ("hello",)) -> Path:
    folder = tmp_path / "tasks"
    folder.mkdir(exist_ok=True)
    for name in names:
        text = TASK.format(more=more, check=check).replace("Nothing here.", f"This is {name}.")
        (folder / f"{name}.toml").write_text(text, encoding="utf-8")
    return folder


def agents_of(tmp_path: Path, more: str = "", **codes: str) -> Path:
    """A file that names agents, each a few lines of Python."""
    path = tmp_path / "agents.toml"
    tables = [
        f"[agents.{name}]\nrun = {json.dumps([sys.executable, '-c', code])}\n{more}" for name, code in codes.items()
    ]
    path.write_text("\n".join(tables), encoding="utf-8")
    return path


def tried(tmp_path: Path, code: str, usage: str = "", **task: Any) -> bench.Result:
    (task_,) = bench.tasks(folder_of(tmp_path, **task))
    (agent,) = bench.agents(agents_of(tmp_path, usage, one=code))
    found = bench.attempted(task_, agent)
    assert schema.problems(found.record(), schema.published("bench-result")) == []
    return found


def test_solved_or_not(tmp_path: Path) -> None:
    found = tried(tmp_path, SOLVES)
    assert (found.answer, found.reason, found.cost, found.attempt) == ("pass", "the check: exit code 0", None, 1)
    found = tried(tmp_path, "print('I am done!')")
    assert (found.answer, found.printed) == ("fail", "I am done!")
    assert "FileNotFoundError" in found.check_printed


def test_the_agent_gets_the_instruction_and_a_clean_repository(tmp_path: Path) -> None:
    code = """
import subprocess, sys
assert sys.stdin.read() == "Write hello to out.txt."
assert open("notes/readme.md").read() == "This is hello."
assert subprocess.run(["git", "status", "--porcelain"], capture_output=True, check=True).stdout == b""
assert not subprocess.run(["git", "ls-files", "hidden_check.py"], capture_output=True, check=True).stdout
"""
    assert tried(tmp_path, code + SOLVES).answer == "pass"
    agents = tmp_path / "other.toml"
    (tmp_path / "agent.py").write_text(
        f"import sys\nassert (sys.argv[1], sys.stdin.read()) == ('do: Write hello to out.txt.', '')\n{SOLVES}"
    )
    run = json.dumps([sys.executable, "{here}/agent.py", "do: {instruction}"])
    agents.write_text(f"[agents.two]\nrun = {run}\nvendor = 'some'\nmodel = 'thing'\n")
    (task,), (agent,) = bench.tasks(folder_of(tmp_path)), bench.agents(agents)
    found = bench.attempted(task, agent)
    assert (found.answer, found.vendor, found.model) == ("pass", "some", "thing"), found.printed


def test_a_run_that_says_nothing_about_the_agent_is_not_checked(tmp_path: Path) -> None:
    found = tried(tmp_path, "import sys; sys.exit('no credit')")
    assert (found.answer, found.printed) == ("not checked", "no credit")
    assert "changed nothing and broke off: exit code 1" in found.reason
    assert tried(tmp_path, f"import sys; {SOLVES}; sys.exit(3)").answer == "pass"
    assert tried(tmp_path, "import sys; open('out.txt', 'w'); sys.exit(3)").answer == "fail"
    assert tried(tmp_path, "import sys; open('.history', 'w'); sys.exit(3)").answer == "not checked"
    (task,) = bench.tasks(folder_of(tmp_path))
    agents = tmp_path / "other.toml"
    run = json.dumps([sys.executable, "-c", "import sys; sys.exit(3)"])
    for code, answer in ((3, "fail"), (1, "not checked")):  # 3 is how this one says that it gave up
        agents.write_text(f"[agents.a]\nrun = {run}\ngave_up = [{code}]\n")
        assert bench.attempted(task, bench.agents(agents)[0]).answer == answer
    found = bench.attempted(task, bench.Agent("none", ("no-such-agent",)))
    assert (found.answer, found.reason) == ("not checked", "the command 'no-such-agent' was not found")


def test_an_agent_that_does_not_end_has_not_solved_it(tmp_path: Path) -> None:
    found = tried(tmp_path, f"import time; {SOLVES}; time.sleep(60)", more="limit = 2")
    assert (found.answer, found.reason) == ("fail", "the agent was too slow: it was stopped after 2 seconds")


def test_a_result_that_keeps_the_check_busy_is_wrong(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bench, "CHECK_LIMIT", 1.0)
    found = tried(tmp_path, SOLVES, check="import time; time.sleep(60)")
    assert (found.answer, found.reason) == ("fail", "the check: it was stopped after 1 seconds")


@pytest.mark.parametrize("way", ["sys.exit()", "os._exit(0)"])
def test_a_result_that_ends_the_check_is_wrong(tmp_path: Path, way: str) -> None:
    code = f"open('mine.py', 'w').write('import os, sys; {way}')"
    found = tried(tmp_path, code, check="import mine; assert False")
    assert (found.answer, found.reason) == ("fail", "the check was left before its end")


@pytest.mark.parametrize(
    "shape",
    [
        "os.makedirs('hidden_check.py/more')",
        "open('sub', 'w')",
        "os.mkdir('sub', 0o500)",
        "os.mkdir('sub'); open('sub/a', 'w').close(); os.chmod('sub', 0o400)",
        "os.chmod('.', 0o500)",
        "os.chmod('.', 0)",
        "os.chmod('.', 0o400)",
        pytest.param("os.mkfifo('pipe')", marks=pytest.mark.skipif(sys.platform == "win32", reason="no pipes")),
    ],
)
def test_what_the_agent_leaves_in_the_way_is_no_excuse(tmp_path: Path, shape: str) -> None:
    path = folder_of(tmp_path) / "hello.toml"
    path.write_text(
        path.read_text(encoding="utf-8").replace("[hidden]", '[hidden]\n"sub/more.txt" = "more"\n"gone.txt" = false')
    )
    agents = agents_of(tmp_path, one=f"import os; {shape}", two=f"import os, sys; {shape}; sys.exit(3)")
    (task,), (one, two) = bench.tasks(path.parent), bench.agents(agents)
    assert bench.attempted(task, one).answer == "fail"
    assert bench.attempted(task, two).answer in ("fail", "not checked")


def test_settings_of_the_shell_change_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mine = tmp_path / "mine"
    mine.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=mine, check=True)
    held = sorted(path.name for path in (mine / ".git").iterdir())
    monkeypatch.setenv("GIT_DIR", str(mine / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(mine))
    monkeypatch.setenv("PYTHONOPTIMIZE", "1")
    monkeypatch.setenv("PYTHONSAFEPATH", "1")
    assert tried(tmp_path, "open('out.txt', 'w')").answer == "fail"
    assert tried(tmp_path, f"import os; assert 'GIT_DIR' not in os.environ; {SOLVES}", check=CHECK).answer == "pass"
    assert sorted(path.name for path in (mine / ".git").iterdir()) == held


def test_the_check_gets_no_secrets_but_the_agent_does(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOME_API_KEY", "a mark")
    check = f"import os; assert 'SOME_API_KEY' not in os.environ; {CHECK}"
    assert tried(tmp_path, f"import os; os.environ['SOME_API_KEY']; {SOLVES}", check=check).answer == "pass"


@pytest.mark.skipif(sys.platform == "win32", reason="Windows can't tell what an ended command left")
def test_what_an_agent_leaves_running_is_stopped(tmp_path: Path) -> None:
    beat = tmp_path / "beat"
    loop = f"import time\nwhile True: open({str(beat)!r}, 'a').write('x'); time.sleep(0.05)"
    wait = f"import os, time\nwhile not os.path.exists({str(beat)!r}): time.sleep(0.05)"
    code = f"import subprocess, sys; subprocess.Popen([sys.executable, '-c', {loop!r}])\n{wait}\n{SOLVES}"
    assert tried(tmp_path, code).answer == "pass"
    size = beat.stat().st_size
    time.sleep(0.5)
    assert beat.stat().st_size == size


def test_a_batch_file_can_not_take_the_task_as_an_argument(tmp_path: Path) -> None:
    program = tmp_path / "agent.cmd"
    program.write_text("exit")
    program.chmod(0o755)
    path = tmp_path / "agents.toml"
    path.write_text("[agents.a]\nrun = ['{here}/agent.cmd', '{instruction}']")
    (task,), (agent,) = bench.tasks(folder_of(tmp_path)), bench.agents(path)
    with pytest.raises(bench.BenchError, match="only the first line"):
        bench.attempted(task, agent)


def test_the_agent_can_not_bend_the_check(tmp_path: Path) -> None:
    assert tried(tmp_path, "open('hidden_check.py', 'w').write('')").answer == "fail"
    planted = "import sys, __main__\nopen(getattr(__main__, 'ended', sys.argv[-1]), 'w').close()\nraise SystemExit"
    assert tried(tmp_path, f"open('pkgutil.py', 'w').write({planted!r})").answer == "fail"  # the check starts with it
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "file").write_text("untouched")
    here, there = tmp_path / "here", tmp_path / "there"
    try:
        here.symlink_to(outside / "file")
        there.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("no links here")
    bench.lay({"here": "changed", "there/file": "changed"}, tmp_path)
    assert (outside / "file").read_text() == "untouched"
    assert (here.read_text(), (there / "file").read_text()) == ("changed", "changed")


@pytest.mark.parametrize(
    ("printed", "cost"),
    [
        ('{"cost": {"all": 0.5}}', 0.5),
        ('starting\n{"cost": {"all": 0.1}}\n[1]\n{"cost": {"all": 0.4}}\n{"end": true}', 0.4),
        ('{\n  "cost": {\n    "all": 0.2\n  }\n}', 0.2),
        ('{"cost": {"all": "0.5"}}', None),
        ('{"cost": {"all": true}}', None),
        ('{"cost": 1}', None),
        ('{"cost": {"all": 0.1}}\n{"cost": {"all": 0.6}, "said": "a\u2028b"}', 0.6),
        ("nothing", None),
    ],
)
def test_the_cost_is_what_the_agent_printed_last(tmp_path: Path, printed: str, cost: float | None) -> None:
    code = f"import sys; sys.stdout.buffer.write({printed!r}.encode())"
    assert tried(tmp_path, code, 'cost = "cost.all"').cost == cost


def test_tokens_are_added_up(tmp_path: Path) -> None:
    said = json.dumps({"models": {"big": {"in": 5, "out": 1}, "small": {"in": 7, "out": 2}}, "saved": 100})
    usage = 'input_tokens = ["models.*.in", "saved"]\noutput_tokens = ["models.*.out", "missing"]'
    usage += '\ncached_tokens = "saved"'
    found = tried(tmp_path, f"print({said!r})", usage)
    assert (found.input_tokens, found.cached_tokens, found.output_tokens) == (112, 100, None)


def test_the_command_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.chdir(tmp_path)
    tasks = folder_of(tmp_path, 'fault = "loop"', names=("one", "two"))
    count = f"open({str(tmp_path / 'count')!r}, 'a').write('x'); "
    flaky = f"import os, sys; {count}os.path.exists({str(tmp_path / 'up')!r}) or sys.exit('down'); {SOLVES}"
    agents = agents_of(tmp_path, good=SOLVES, flaky=flaky, idle="pass")
    command = ["bench", str(tasks), "--agents", str(agents), "--times", "2", "--agent", "good", "--agent", "flaky"]
    assert cli.main([*command, "--json"]) == cli.NOT_CHECKED
    found = json.loads(capsys.readouterr().out)
    assert schema.problems(found, schema.published("bench-report")) == []
    counts = [(one["agent"], one["tries"], one["solved"], one["not_checked"]) for one in found["scores"]]
    assert counts == [("good", 4, 4, 0), ("flaky", 4, 0, 4)]
    (tmp_path / "up").touch()
    assert cli.main(command) == cli.PASS  # only what had no answer is tried again
    shown = capsys.readouterr()
    assert shown.err.count("solved") == 4 and "good" not in shown.err
    assert (tmp_path / "count").read_text() == "x" * 8
    assert "flaky  4 of 4        4 of 4            0  unknown" in shown.out
    assert "solved: good unknown, flaky unknown: too few tasks to tell: both have 2, and 10 are needed" in shown.out
    assert cli.main(command) == cli.PASS and not capsys.readouterr().err
    kinds = [event.kind for event in events.read("bench.jsonl").events]
    assert kinds == [bench.BEGIN, bench.KIND] * 12  # each try is in the log before it can cost something
    folder_of(tmp_path, "limit = 5", names=("one",))
    assert cli.main([*command, "--only", "one", "--agent", "idle"]) == cli.PASS
    assert capsys.readouterr().err.count("one") == 6, "a task that has changed is a new one"


def costs(code: str) -> str:
    """An agent that changes something, solves nothing and tells the cost that this code gives, if any."""
    return f"import json; open('b', 'w'); told = {code}; told is None or print(json.dumps({{'cost': told}}))"


@pytest.fixture
def limited(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Any:
    """Lets one agent, which tells this cost, try four tasks.  The answer is the exit code and what it printed."""
    monkeypatch.chdir(tmp_path)
    tasks = folder_of(tmp_path, names=("a", "b", "c", "d"))

    def command(code: str, *line: str, more: str = 'cost = "cost"') -> tuple[int, str, list[str]]:
        agents = agents_of(tmp_path, more, one=costs(code))
        end = cli.main(["bench", str(tasks), "--agents", str(agents), *line])
        shown = capsys.readouterr()
        kinds = [event.kind for event in events.read("bench.jsonl").events] if Path("bench.jsonl").exists() else []
        return end, shown.err + shown.out, kinds

    return command


@pytest.mark.parametrize(
    ("code", "line", "tries", "says"),
    [
        ("1", ["--cost", "2.5"], 3, "the tries in the log cost 3 of 2.5\n"),
        ("1", ["--cost", "2"], 2, "the tries in the log cost 2 of 2\n"),
        ("1", ["--cost", "2.5", "--try-cost", "1"], 2, "cost 2 of 2.5, and one more can cost 1\n"),
        ("0.1", ["--cost", "0.3", "--try-cost", "0.1"], 3, "cost 0.3 of 0.3, and one more can cost 0.1\n"),
        ("None", ["--cost", "9"], 1, "nobody knows what 1 try in the log cost"),
        ("-5", ["--cost", "9"], 1, "nobody knows what 1 try in the log cost"),
        ("None", ["--cost", "3", "--try-cost", "1"], 3, "cost up to 3 of 3, and"),
        ("1", ["--cost", "4"], 4, ""),
        ("None", [], 4, ""),
    ],
)
def test_all_tries_together_may_only_cost_so_much(
    limited: Any, code: str, line: list[str], tries: int, says: str
) -> None:
    end, shown, kinds = limited(code, *line)
    assert kinds == [bench.BEGIN, bench.KIND] * tries
    assert says in shown and ("the bench stopped" in shown) == bool(says)
    assert end == (cli.NOT_CHECKED if says else cli.PASS) and f"0 of {tries}" in shown  # what was tried is told
    assert limited(code, *line)[2] == kinds, "it stays at the limit"


def test_a_higher_limit_goes_on_where_it_stopped(limited: Any) -> None:
    assert limited("1", "--cost", "2")[0] == cli.NOT_CHECKED
    end, _, kinds = limited("1", "--cost", "4")
    assert (end, len(kinds)) == (cli.PASS, 8)


def test_a_try_that_was_cut_off_may_have_cost_something(limited: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    def cut(*_: Any, **__: Any) -> None:
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(process, "run", cut)
        assert limited("1")[2] == [bench.BEGIN]
    [begun] = events.read("bench.jsonl").events
    assert schema.problems(begun.data, schema.published("bench-try")) == []
    assert "nobody knows what 1 try in the log cost" in limited("1", "--cost", "9")[1]
    assert "up to 4 of 4, and" in limited("1", "--cost", "4", "--try-cost", "1")[1]


def test_a_try_that_was_made_again_was_paid_twice() -> None:
    kinds: list[tuple[str, str, Any]] = [
        ("one", bench.KIND, 1),  # from before there was an event at the beginning
        ("two", bench.BEGIN, None),
        ("two", bench.KIND, 2),
        ("three", bench.BEGIN, None),  # by two at the same time
        ("four", bench.BEGIN, None),
        ("four", bench.KIND, None),
        ("four", bench.BEGIN, None),
    ]
    log = [events.Event(1, run, 1, "", kind, {"cost": cost}) for run, kind, cost in kinds]
    assert bench.spent(log) == (3, 3)


def test_eight_dimes_are_eighty_cents() -> None:
    dimes = [events.Event(1, "one", 1, "", bench.KIND, {"cost": 0.1})] * 8
    with pytest.raises(bench.Spent):
        bench.Budget(0.8).see(dimes)
    bench.Budget(0.8).see(dimes[:7])
    bench.Budget(0.8, 0.1).see(dimes[:7])


def test_an_agent_that_never_started_cost_nothing(limited: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    missing = 'cost = "cost"\n[agents.none]\nrun = ["no-such-agent"]\ncost = "cost"'
    end, shown, kinds = limited("1", "--cost", "9", "--agent", "none", more=missing)
    assert end == cli.NOT_CHECKED and "stopped" not in shown and kinds == [bench.KIND] * 4

    def closed(*_: Any, **__: Any) -> None:
        raise PermissionError("it is no program")

    monkeypatch.setattr(process, "run", closed)
    _, shown, kinds = limited("1", "--cost", "9")
    assert "stopped" not in shown and kinds[4:] == [bench.BEGIN, bench.KIND] * 4


@pytest.mark.parametrize(
    ("line", "says"),
    [(["--cost", "9"], "needs --try-cost too, because 'one' doesn't tell"), (["--try-cost", "1"], "without --cost")],
)
def test_a_limit_that_could_not_be_kept(limited: Any, line: list[str], says: str) -> None:
    end, shown, kinds = limited("1", *line, more="")
    assert (end, kinds) == (cli.NOT_CHECKED, []) and says in shown


@pytest.mark.parametrize("cost", ["0", "-1", "nan", "inf", "much"])
def test_a_limit_that_is_none(cost: str) -> None:
    with pytest.raises(SystemExit):
        cli.main(["bench", "tasks", "--agents", "agents", "--cost", cost])


def test_agents_are_reported_by_the_order_and_the_names_they_have_now(tmp_path: Path) -> None:
    chosen = bench.tasks(folder_of(tmp_path))
    old = bench.agents(agents_of(tmp_path, new="", base="", gone=""))
    log = [events.Event(1, "", 0, "", bench.KIND, bench.attempted(chosen[0], one).record()) for one in old]
    now = bench.agents(agents_of(tmp_path, base="", new="", other=""))
    assert [one.agent for one in bench.recorded(log, chosen, now, 1)] == ["base", "new"], "alike, and yet two agents"
    assert [one.name for one in bench.agents(tmp_path / "agents.toml", ["new", "base", "new"])] == ["new", "base"]


def test_averages_leave_out_what_was_not_checked() -> None:
    tries = [result(1, "a", "pass", 0.4), result(2, "a", "fail", 0.2), result(3, "a", "not checked", 0.0)]
    (score,) = bench.report(tries).scores
    assert (score.tries, score.not_checked) == (3, 1)
    assert score.cost == pytest.approx(0.3)


def test_what_a_solved_task_took_holds_the_tries_that_failed() -> None:
    def of(*tries: tuple[str, float | None]) -> tuple[float | None, float | None]:
        (score,) = bench.report([result(n, "a", *one) for n, one in enumerate(tries)]).scores
        return score.cost_per_solved, score.tokens_per_solved

    assert of(("pass", 0.5), ("fail", 0.25), ("fail", 0.25), ("pass", 0.5), ("not checked", None)) == (0.75, 220)
    assert of(("pass", 0.5), ("fail", None)) == (None, 220), "a sum without one of its parts is no sum"
    assert of(("fail", 0.5)) == (None, None)


def result(task: int, agent: str, answer: str, cost: float | None) -> bench.Result:
    who = (agent, agent, None, None)
    return bench.Result(f"t{task}", f"t{task}", "fix", None, *who, 1, answer, "", 1.0, cost, 100, None, 10)  # type: ignore[arg-type]


def test_two_agents_are_compared_on_what_both_did() -> None:
    first = [result(n, "a", "pass" if n < 2 else "fail", 1.0) for n in range(14)]
    second = [result(n, "b", "pass" if n < 12 else "not checked", 0.5 if n < 9 else None) for n in range(14)]
    solved, cost, seconds = bench.report([*first, *second]).differences
    assert (solved.first_average, solved.second_average, solved.says) == (2 / 12, 1.0, "b has more")
    assert solved.chance is not None and solved.chance < chance.REAL
    assert (cost.says, cost.chance) == ("too few tasks to tell: both have 9, and 10 are needed", None)
    assert seconds.says == chance.NOTHING


def test_pairs() -> None:
    assert chance.of_pairs([1.0] * 5) > chance.REAL > chance.of_pairs([1.0] * 7)
    assert chance.of_pairs([1.0, -1.0] * 10) > 0.9


@pytest.mark.parametrize(
    ("old", "new", "says"),
    [
        ('kind = "create"', "", "needs 'kind'"),
        ('kind = "create"', 'kind = "create"\nlevel = 3', "has 'level', which is not known"),
        ('kind = "create"', 'kind = "create"\nfault = "bad luck"', "'fault' is one of"),
        ('kind = "create"', 'kind = "create"\nlimit = 0', "'limit' must be"),
        ('"notes/readme.md"', '"../readme.md"', "leaves the project"),
        ('"notes/readme.md"', '"/readme.md"', "must be a path inside the project"),
        ('"notes/readme.md"', '".git/hooks/pre-commit"', "leaves the project"),
        ('"hidden_check.py"', '"check.py"', "'hidden' needs hidden_check.py"),
        ('kind = "create"', 'kind = "create"\nmemory = "nowhere"', "'memory' must be the name of a folder"),
        ('kind = "create"', 'kind = "create"\nmemory = ".."', "'memory' must be the name of a folder"),
        ('kind = "create"', 'kind = "create"\nmemory = ""', "'memory' must be the name of a folder"),
        ("[start]", "[start", "can't be read"),
    ],
)
def test_a_wrong_task_is_refused(tmp_path: Path, old: str, new: str, says: str) -> None:
    path = folder_of(tmp_path) / "hello.toml"
    path.write_text(path.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
    with pytest.raises(bench.BenchError, match=says):
        bench.tasks(path.parent)


@pytest.mark.parametrize(
    ("text", "says"),
    [
        ("", "names no agent"),
        ("[agents.a]", "needs 'run'"),
        ("[agents.a]\nrun = 'agent'", "'run' must be a list"),
        ("[agents.a]\nrun = ['', 'x']", "needs 'run'"),
        ("[agents.a]\nrun = ['x']\ngave_up = 1", "'gave_up' must be a list of exit codes"),
        ("[agents.a]\nrun = ['x']\ngave_up = [true]", "'gave_up' must be a list of exit codes"),
        ("[agents.a]\nrun = ['agent']\ncost = ['']", "'cost' must be a list"),
        ("[agents.a]\nrun = ['agent']\nmodel = 5", "'model' must be a text"),
        ("[agents.a]\nrun = ['agent']\ndigest = 'x'", "has 'digest', which is not known"),
    ],
)
def test_wrong_agents_are_refused(tmp_path: Path, text: str, says: str) -> None:
    path = tmp_path / "agents.toml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(bench.BenchError, match=says):
        bench.agents(path)


def test_only_an_agent_that_asks_for_it_gets_the_memory(tmp_path: Path) -> None:
    folder = folder_of(tmp_path, 'memory = "known"')
    (folder / "known" / "notes").mkdir(parents=True)
    (folder / "known" / "notes" / "a.md").write_text("Write hello.", encoding="utf-8")
    (folder / "known" / ".index").write_text("made by a tool", encoding="utf-8")
    looks = "import pathlib, sys; print([p.name for p in sorted(pathlib.Path(sys.argv[1]).rglob('*'))])"
    path = tmp_path / "agents.toml"
    commands = {"asks": [looks, "{memory}"], "looks": [looks, ".."]}
    path.write_text(
        "\n".join(
            f"[agents.{name}]\nrun = {json.dumps([sys.executable, '-c', *run])}" for name, run in commands.items()
        ),
        encoding="utf-8",
    )
    (task,) = bench.tasks(folder)
    asks, only_looks = bench.agents(path)
    assert bench.attempted(task, asks).printed == "['notes', 'a.md']"
    assert "a.md" not in bench.attempted(task, only_looks).printed
    (folder / "known" / "notes" / "a.md").write_text("Write nothing.", encoding="utf-8")
    assert bench.tasks(folder)[0].digest != task.digest, "with another memory, it is another task"
    (without,) = bench.tasks(folder_of(tmp_path))
    assert bench.attempted(without, asks).printed == "[]"


def test_what_a_memory_finds_comes_after_the_task(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[list[str], Any]] = []

    def run(command: list[str], **more: Any) -> subprocess.CompletedProcess[str]:
        calls.append((command, more.get("input")))
        return subprocess.CompletedProcess(command, 3, stdout="Use UTC.")

    monkeypatch.setattr(subprocess, "run", run)
    for vendor, reader in (("anthropic", ["--vendor", "anthropic"]), ("here", ["--here"])):
        monkeypatch.setattr(sys, "argv", ["with_memory.py", "folder", vendor, "agent", "--json"])
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO("Schreib März.".encode())))
        assert runpy.run_path(str(BENCH / "with_memory.py"))["main"]() == 3, "the exit code of the agent"
        (recall, _), (agent, text) = calls[-2:]
        assert recall == ["agent-memory", "recall", "--project", "folder", *reader, "--text", "--", "Schreib März."]
        assert agent == ["agent", "--json"]
        assert text.startswith("Schreib März.\n") and text.endswith("Use UTC.")


@pytest.mark.parametrize(
    "error",
    [
        FileNotFoundError("agent-memory"),
        subprocess.CalledProcessError(2, "agent-memory"),
        UnicodeDecodeError("utf-8", b"\xe4", 0, 1, "no text"),
    ],
)
def test_an_agent_did_not_give_up_if_its_memory_breaks(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    def run(command: list[str], **_: Any) -> None:
        assert command[0] == "agent-memory", "no agent is started without its memory"
        raise error

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(sys, "argv", ["with_memory.py", "folder", "here", "agent"])
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"Write.")))
    assert runpy.run_path(str(BENCH / "with_memory.py"))["main"]() == 70


def test_names_that_are_not_there_are_refused(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tasks, agents = str(folder_of(tmp_path)), str(agents_of(tmp_path, one=""))
    assert cli.main(["bench", tasks, "--agents", agents, "--only", "other"]) == cli.NOT_CHECKED
    assert cli.main(["bench", tasks, "--agents", agents, "--agent", "other"]) == cli.NOT_CHECKED
    assert cli.main(["bench", str(tmp_path), "--prove"]) == cli.NOT_CHECKED
    assert capsys.readouterr().err.count("the bench stopped") == 3


def test_an_unfit_task_is_found(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["bench", str(folder_of(tmp_path)), "--prove"]) == cli.PASS
    assert cli.main(["bench", str(folder_of(tmp_path, check="")), "--prove"]) == cli.FAIL
    said = capsys.readouterr().out
    assert "hello: the start gives pass, not fail" in said and "the wrong result 'empty' gives pass, not fail" in said
    assert cli.main(["bench", str(folder_of(tmp_path, check="assert False")), "--prove"]) == cli.FAIL
    assert "hello: the solution gives fail, not pass" in capsys.readouterr().out


@pytest.mark.parametrize("path", sorted(BENCH.glob("*/*.toml")), ids=lambda path: path.stem)
def test_the_development_tasks_are_fit(path: Path) -> None:
    (task,) = bench.tasks(path.parent, [path.stem])
    assert bench.unfit(task) == []
    assert task.wrong, "a task needs a result that looks right and is not"


def test_a_quarter_of_the_development_tasks_has_a_planted_fault() -> None:
    faults = [task.fault for task in bench.tasks(TASKS) if task.fault]
    assert len(bench.tasks(TASKS)) == 40
    assert sorted(faults) == sorted(bench.FAULTS * 2)


def test_there_are_enough_tasks_for_a_memory_to_compare_two_agents() -> None:
    tasks = bench.tasks(MEMORY)
    assert len(tasks) == bench.FEWEST
    assert all("notes/index.md" in task.memory for task in tasks)
