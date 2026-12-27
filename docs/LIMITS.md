# Keep a run within limits

A run can go wrong without an error: it costs more than it is worth, or the agent tries the same thing again and again. `governor.Governor` counts what a run uses, says when it must stop, and refuses an action that can bring nothing new.

## Set the limits

In `cognition.toml`, and each one only if you want another number:

```toml
[limits]
steps = 50
tokens = 1_000_000
cost = 2.50
time = 3600
failures = 8
repeats = 3
```

| Setting | The most that one run may use | Unless you set it |
| --- | --- | --- |
| `steps` | Actions | 50 |
| `tokens` | Tokens that all models read and write | 1,000,000 |
| `cost` | Money, in the currency of your [prices](MODELS.md#name-your-models) | No limit |
| `time` | Seconds in which a model or an action was at work. Waiting for a person doesn't count | 3600 |
| `failures` | Actions, answers and calls in a row that came to nothing. Only an action that is done and brings [something new](#when-an-action-brings-something-new) ends the row, or a usable answer if the run has no actions. If the run may [begin anew](LOOP.md#let-it-begin-anew), this ends only the attempt, as long as another is left and no call without an answer is needed to make the row that long | 8 |
| `repeats` | How often exactly the same action is tried while the files are the same, also if it failed. How often the same line, and the same state of the files, is something new | 3 |

- **A limit is checked between two steps.** One long call can therefore go past it, so set `tokens` and `timeout` of a model too.
- **A cost needs a price.** If a model names a `vendor` but no `price`, a run with a limit on the cost stops after its first call. A model without a vendor runs on this machine, and costs nothing.
- **What a server does not count is taken at its most**, so a run stops too early rather than too late. If a connection breaks before the answer is there, the model may have written one all the same. So this call counts as many tokens as the model may write, which is `tokens` in its settings.
- **A change and its reverse count as repeats too**, because the files are then as they were.
- **Only what the agent's own tools change is seen.** If you or another program change a file, or a tool does that is said to change nothing, the governor doesn't know that the same action could now bring something new. The same goes for a web page that changes. Where this matters, set `repeats` higher.

## When an action brings something new

An agent can go round in circles without ever doing exactly the same, such as when it reads a file once from line 1, once from line 2 and so on. So an action that is done still counts as a failure if it brings nothing new. It brings something new if

- it is one that can change files, and leaves them in a state in which such actions left them less than `repeats` times before, or nobody can tell how it left them
- or more than 200 characters of what it shows, or more than a tenth of it, are in lines that were shown less than `repeats` times before
- or it shows no more than 200 characters, and is not exactly what was tried before while the files were the same. So "ok" is news for each file that is checked.

A new attempt has seen and done nothing yet. If a run stops because of this, the reason says how many of the failures were such actions.

Some circles still get past this, and only the limit on the `steps` ends such a run:

- An agent writes something else each time. Only the checks can tell whether that helps.
- It asks one new question after the other and gets a short answer each time, such as a search for the same thing in ever new words that finds nothing.
- It moves through a long file, and each part that it reads shows enough lines that are new.

## In Python

```python
from pathlib import Path

from agent_cognition import actions, events, governor, workspace

settings = Path("cognition.toml")
guard = governor.Governor(governor.load(settings))
path = Path(".agent-cognition/log.jsonl")
log = events.Writer(path, watch=[guard.see])
box = actions.Toolbox(workspace.Workspace(Path(".")), actions.LOOKING, guards=[guard.repeated])

box.act(actions.Action("list", {}, "nothing"), log)  # models.connect takes the same log
print(guard.stop())  # why the run must stop, or nothing
print(guard.near())  # what the agent should know once 80% of a limit is used, or nothing
```

- **Give the same `log` to every action and to every call of a model.** What is not in it is not counted, and no error says so.
- **Look at `stop` before each step.** The governor counts and says so, but it does not end your program.
- **What was used comes from the log alone.** To go on with a run after a crash, show its events to a new governor first: `for event in events.read(path).events: guard.see(event)`, only those of that run, and give the `Writer` the same `run`.
- **A guard is any function** that takes an action and returns why it is refused, or an empty text. So you can add rules of your own to `guards`.
