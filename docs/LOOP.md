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

   The tests run what the agent wrote in `src`, with your rights, so here you are asked each time. The same holds for checks at the end. In a container or a virtual machine where nothing can be lost, `allowed = "permanent"` saves you that.

2. **Run it** from that folder. What the agent does is shown while it does it.

   ```sh
   agent-cognition run "The test in tests/test_dates.py passes." --model here --role builder
   ```

3. **Let it prove the work.** Models often say that something is done when it is not. If `cognition.toml` names [checks](../README.md#check-an-agents-work), they run when the model says so. If one fails, the model is shown why and goes on. They run what the agent wrote, with your rights. So the role must allow what is `permanent`, or you are asked before. No [limit](LIMITS.md) keeps them from running.

| Ending | Exit code | Meaning |
| --- | --- | --- |
| reached (the checks passed) | 0 | The model says that the goal is reached, and every check passed |
| reached (it could not be checked) | 2 | The model says so, but a check could not run, such as for a missing command, or because the role doesn't allow it and nobody was there to ask. The model can seldom change that, so a person has to look. A check that has failed before must pass, though, or the goal is not reached |
| reached | 0 | The model says so, and nothing proves it, because there is no check, the agent could only look, or `--unproven` was given |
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
| `--unproven` | Takes the model's word for it, and runs no check |
| `--json` | Prints the result as [this format](../src/agent_cognition/schemas/run-end.json) says, with the tokens, the cost and the time that the model used |

Good to know:

- **Checks can do whatever the agent wrote,** once you or the role let them run. Start an agent that you don't trust in a container or a virtual machine.
- **The model is shown what a failing check prints**, as with any command. That can be a part of any file. If its vendor or its role has `paths`, it is only told which check failed. To let it see more, give it a tool that runs the same command.
- **A check proves less if the agent changed what it runs.** The tests that were there before the run and are not as they were, or gone, are named at the end, also if a check did that itself. What counts as a test goes by its name, such as `tests/`, `spec/`, `test_dates.py` or `dates.spec.ts`, so look yourself if yours have other names. To rule it out, leave them out of `change` in the [role](ACTIONS.md#give-each-agent-a-role).
- **If the role lets the agent ask,** you are shown the action and type `yes`, or say why not. When nobody is there to answer, such as in CI, the agent isn't offered what would need an approval.
- **Without an argument, the goal is read from the input,** as UTF-8. That suits a long one, and [the benchmark](../bench/README.md).
- **The conversation only grows.** It begins with the rules, how to answer and the goal. Each action and what came of it are added at the end, and nothing before them changes, so [a server can keep what it has read](MODELS.md#pay-less-for-what-the-model-has-read-already) and you pay less for it. The result tells how many tokens came from its cache. The engine sends the whole conversation each time, because a model remembers nothing by itself.
- **When it gets too long** for the model's `window`, the older actions are cut to a few lines each, and the oldest are left out. About half of the room is free then, so this is seldom, because the server has to read all of it anew after that.
- **A run can go on with another model,** such as a larger one. That model is shown all that the run holds so far. So it must be allowed to see the same files, by the `paths` of its [vendor](MODELS.md#say-who-may-receive-the-projects-data) and of the role, and its role must allow each tool that was used. Else nothing is sent, and you begin a new run. The log says each time with which model, role, limits and context it goes on.
- **Nobody knows whether an action was done if the run was cut off in the middle of it.** The model is told so, and looks first.

## Let it begin anew

A model that goes on after a failure still sees its first idea, right or wrong. It can also begin anew: its changes to the files are taken back, and it doesn't see what it said before. This is off unless `cognition.toml` asks for it, because [the studies so far](PLAN.md#design-choices-and-evidence) don't agree on whether it solves more, and it can differ from model to model. So compare both on your own tasks, such as with [the benchmark](../bench/README.md).

```toml
[attempts]
most = 3
checks = 2
tell = "report"
```

| Setting | Meaning | Unless you set it |
| --- | --- | --- |
| `most` | How many attempts a run may have | It has to be there |
| `checks` | An attempt has failed when the checks at its end have failed so often. The model can go on after each failure before that | 2 |
| `tell` | What the next attempt is told of the one before: `report` is why it failed, and what the checks said last. With `nothing`, it isn't told that there was one | `report` |

- **Too many failures in a row** end an attempt too, by the same [limit](LIMITS.md) that ends a run without this. A model that gives no answer is no fault of the attempt. So if such calls make the row that long, the run stops as it would without this, and the files stay.
- **An agent that gives up ends the run,** also if attempts are left. That is when it says itself that the goal is not reached.
- **The limits hold for all attempts together.** If one of the others is reached, the run ends, and the files stay as the last attempt left them.
- **It ends early if nothing new comes.** If an attempt ends with the same files as one before it, there is no other.
- **Only files go back**, [as with an undo](ACTIONS.md#take-a-change-back), and with them what you changed in the project since the run first changed something. Only what decides over the agent stays as it is now, whoever changed it, such as `cognition.toml` and `agent-policy.toml`. What a command did beside that stays, and the next attempt may do it again, such as send a message. So leave this off if a command of the agent does something that may happen only once.
- **With `nothing`, the model has to vary its answers.** One that always gives the same answer to the same prompt, as at temperature 0, only repeats its first attempt. It can still learn two things that hold for the whole run: that little of a limit is left, and that a check has failed before if that check can't run now.
- **The log must not lie among the files that go back.** Leave it in `.agent-cognition`, or keep it outside of the project.
- **In a loop of your own** there is no such part yet.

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
        said = points.before_done()
        return said.refuse or said.note or "done"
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
| `before_done()` | `refuse`: the work is not done yet, so show the agent why and go on. `note`: show it to a person, because it says what could not be checked, or which tests were changed |

If your loop uses the engine's `Toolbox` or `models.connect`, give them `points.log`, and the `Toolbox` also `guards=[points.guard]`. They then report by themselves, and your loop only asks before a call of the model and before the end. With `contract.ask`, set `times=1`, so that this holds for each new try too.

**To run the project's checks before the end** in your loop too, add two parts to the list, in this order:

- `proof.Proof(checks.load(settings), folder)` runs them. That is what the agent wrote, with your rights, so ask a person first if your agent may not do that. If it has a `Toolbox`, give it as `box=`, and the role decides as above. Build the box first then, and set `box.guards = (points.guard,)` once there are points. `answer` tells whether they passed.
- `proof.ChangedTests(folder)` names the tests that were changed. It goes by the copies in the outcomes of a `Toolbox`. For a tool of your own, take them yourself, before and after it, with `snapshots.Snapshots(folder).take()`, and give them to the `Outcome` as `before` and `after`. Without them the note may say that nobody can tell. `Proof` takes its own, because a check can change a test too.

**To add a rule of your own**, write a part. It learns what happens from the events of the log, and may answer at any of the points:

```python
from agent_cognition.points import Part, Say


class NoFriday(Part):
    def before_action(self, action):
        return Say(refuse="nothing is published on a Friday") if action.tool == "publish" else Say()
```

Give it to `Points`, or to the engine's loop as `loop.start(..., parts=[NoFriday()])`. It is also asked before a check runs a command, in the engine's loop and wherever `Proof` has the `box`: that is the `permanent` action `points.CHECKS`. The name `log` is taken: `Points` puts the log of the run there, for a part that has something to add to it. Keep what a part knows in `see(event)` alone. A run that goes on after a crash shows it the same events again.
