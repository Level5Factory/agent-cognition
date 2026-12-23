# Hand a task to the loop, or put the engine into yours

The engine has a small loop of its own: a model picks one action, sees what came of it, and picks the next, until the goal is reached or a limit ends the run. It works with any model that can write text. If you have an agent already, its loop can ask the engine at the same five points.

## Give a goal to a model

1. **Say what there is** in `cognition.toml`: a [model](MODELS.md#name-your-models), a [role](ACTIONS.md#give-each-agent-a-role), and the commands that it may use. A hosted model also needs its vendor in [`agent-policy.toml`](MODELS.md#say-who-may-receive-the-projects-data).

   ```toml
   [models.here]
   url = "http://localhost:11434/v1/chat/completions"
   model = "qwen3:8b"
   window = 32000

   [tools.tests]
   description = "Runs all tests."
   run = ["python", "-m", "pytest", "-q"]

   [roles.builder]
   allowed = "undoable"
   asks = "permanent"
   change = ["src/**"]
   ```

   The tests run what the agent wrote in `src`, with your rights, so here you are asked each time. In a container or a virtual machine where nothing can be lost, `allowed = "permanent"` saves you that.

2. **Run it** from that folder. What the agent does is shown while it does it.

   ```sh
   agent-cognition run "The test in tests/test_dates.py passes." --model here --role builder
   ```

3. **Prove the work** with [`agent-cognition check`](../README.md#check-an-agents-work). The exit code of `run` only tells what the model says.

| Ending | Exit code | Meaning |
| --- | --- | --- |
| reached | 0 | The model says that the goal is reached |
| not reached | 1 | The model says that it can't be reached, and why |
| stopped | 1 | A [limit](LIMITS.md) ended the run |
| broken off | 2 | The model gave no answer, such as when its server is gone. The same code tells that there was no run at all, because of a mistake in the settings |

| Option | Meaning |
| --- | --- |
| `--role NAME` | What the agent may do. Without a role it may only look |
| `--settings FILE`, `--folder DIR` | The settings and the project, if they are not in the current folder. Whoever keeps the settings elsewhere can use the same ones for many projects |
| `--context NAME=VALUE` | Where the run stands in your work, such as `stage=build` or `task=2.1`. It is kept in the log, so that you can count by it later. A name may be given several times. `--role` is kept there as `role`, so that can't be given twice |
| `--log FILE` | The event log, `.agent-cognition/log.jsonl` in the project unless you name another. It holds all that the model was shown and said, so keep it out of Git. If you put it elsewhere in the project, an undo takes it back too, and an action that is repeated isn't noticed |
| `--run ID` | The name of the run in the log. A run that was stopped, broken off or cut off goes on where it was if you give its name and the same goal again. If a [limit](LIMITS.md) stopped it, raise that first, or it stops again at once. Only one program may work on a run at a time |
| `--json` | Prints the result as [this format](../src/agent_cognition/schemas/run-end.json) says, with the tokens, the cost and the time that the model used |

Good to know:

- **If the role lets the agent ask,** you are shown the action and type `yes`, or say why not. When nobody is there to answer, such as in CI, the agent isn't offered what would need an approval.
- **Without an argument, the goal is read from the input,** as UTF-8. That suits a long one, and [the benchmark](../bench/README.md).
- **The conversation only grows.** It begins with the rules, how to answer and the goal. Each action and what came of it are added at the end, and nothing before them changes, so [a server can keep what it has read](MODELS.md#pay-less-for-what-the-model-has-read-already) and you pay less for it. The result tells how many tokens came from its cache. The engine sends the whole conversation each time, because a model remembers nothing by itself.
- **When it gets too long** for the model's `window`, the older actions are cut to a few lines each, and the oldest are left out. About half of the room is free then, so this is seldom, because the server has to read all of it anew after that.
- **A run can go on with another model,** such as a larger one. That model is shown all that the run holds so far. So it must be allowed to see the same files, by the `paths` of its [vendor](MODELS.md#say-who-may-receive-the-projects-data) and of the role, and have each tool that was used. Else nothing is sent, and you begin a new run.
- **Nobody knows whether an action was done if the run was cut off in the middle of it.** The model is told so, and looks first.

## In your own loop

`points.Points` puts the parts of the engine together. Your loop asks it at each of the five points, and does what it says:

```python
from agent_cognition import governor, models
from agent_cognition.actions import Action, Outcome
from agent_cognition.points import Points

here = models.Model("here", "http://localhost:11434/v1/chat/completions", "qwen3:8b")
points = Points("log.jsonl", [governor.Governor(governor.Limits(steps=20))])


def step(ask, do):
    """One step of your loop: `ask` calls your model, and `do` does what it said."""
    said = points.before_model()
    if said.stop:
        return said.stop
    messages = [{"role": "user", "content": f"What next?\n{said.note}"}]
    text = ask(messages)
    points.after_model(here, messages, models.Reply(text))
    if text == "done":
        return points.before_done().refuse or "done"
    said = points.before_action(Action("shell", {"line": text}, "permanent"))
    if not (said.stop or said.refuse):
        points.after_action(Outcome("done", do(text)))
    return said.stop or said.refuse
```

| Point | What your loop does with the answer |
| --- | --- |
| `before_model()` | `stop`: end the run and show a person why. `note`: put it into the prompt |
| `after_model(model, messages, reply)` | It has none. Give the tokens in the reply if you know them |
| `before_action(action)` | `stop` as above. `refuse`: don't do it, and show the agent why |
| `after_action(outcome)` | It has none. Leave this out if the action was refused |
| `before_done()` | `refuse`: the work is not done yet, so show the agent why and go on |

If your loop uses the engine's `Toolbox` or `models.connect`, give them `points.log`, and the `Toolbox` also `guards=[points.guard]`. They then report by themselves, and your loop only asks before a call of the model and before the end. With `contract.ask`, set `times=1`, so that this holds for each new try too.

**To add a rule of your own**, write a part. It learns what happens from the events of the log, and may answer at any of the points:

```python
from agent_cognition.points import Part, Say


class NoFriday(Part):
    def before_action(self, action):
        return Say(refuse="nothing is published on a Friday") if action.tool == "publish" else Say()
```

Give it to `Points`, or to the engine's loop as `loop.start(..., parts=[NoFriday()])`. Keep what a part knows in `see(event)` alone. A run that goes on after a crash shows it the same events again.
