# agent-cognition

A light engine that helps AI agents do better work, with any vendor's model. It is built in small parts, and a project uses only those that help it.

**What works today:** `agent-cognition check`, which proves an agent's work, also as a tool over MCP, `agent-cognition measure`, which counts whether anything helps in your project, `agent-cognition bench`, which compares agents on tasks with a known answer, `agent-cognition answer`, which reads what any model says in plain text, and `agent-cognition usage`, which counts what the calls of models took. None of these needs a model of its own. Two more call a model that you name: `agent-cognition probe` measures how much can be asked of it at once, and `agent-cognition run` hands it a task. The rest is on the [roadmap](docs/ROADMAP.md).

## Check an agent's work

An agent often says that it is done when it is not. This command runs your project's own tests, compilers and schemas, and gives one answer that a program can act on. It needs no model, no key and no network of its own, and it works for a project in any language.

1. **Install it** in an environment of its own, so that your project gets no new dependency. It needs Python 3.11 or later.

   ```sh
   uv tool install git+https://github.com/Level5Factory/agent-cognition@v0.1.21
   ```

   `pipx install` takes the same address.

2. **Name what proves your work** in `cognition.toml`, at the top of your project:

   ```toml
   [checks.tests]
   run = ["python", "-m", "pytest", "-q"]
   timeout = 300        # seconds; 600 unless you set it
   not_checked = [5]    # pytest ends with 5 when it found no test

   [checks.build]
   run = ["cargo", "build", "--locked"]

   [checks.settings]
   json = ["config/*.json"]
   schema = "schemas/config.json"
   ```

3. **Run it** from that folder, or let your agent do so. A line in `AGENTS.md` is enough: "Before you say that work is done, run `agent-cognition check` and fix what fails."

   ```sh
   agent-cognition check            # all checks
   agent-cognition check tests      # only this one; the answer says what was left out
   agent-cognition check --json     # for a program
   agent-cognition check --log .agent-cognition/log.jsonl
   ```

| Answer | Exit code | Meaning |
| --- | --- | --- |
| pass | 0 | Every check ran and passed |
| fail | 1 | At least one check ran and failed |
| not checked | 2 | Nothing failed, but something could not be checked: a command is missing, time ran out, no file was found, the settings hold a mistake, or no check is set up |

Good to know:

- **It runs the commands in `cognition.toml`.** Use it only in a project whose settings you trust, as you would with a makefile.
- **A command is a list, not a line for a shell.** For a pipe, name the shell yourself: `["sh", "-c", "..."]`.
- **The report holds the end of each check's output.** Keep the log out of Git if your checks may print anything private.
- **A check gets no variable that [looks like a secret](docs/ACTIONS.md#give-an-agent-your-own-commands)**, such as `SOME_API_KEY`, because it runs what the agent wrote, and a model is shown what it prints. If it needs one, name it: `keep = ["DATABASE_URL"]`. A test that is skipped without its variable proves nothing, and the check still passes.
- **JSON files are checked against a part of JSON Schema.** A schema that uses anything else, such as `format` or `if`, is reported as not checked rather than half checked. The keywords it knows are in [`schema.py`](src/agent_cognition/schema.py).
- **The formats are published** as JSON Schema: the [report](src/agent_cognition/schemas/check-report.json) and an [event of the log](src/agent_cognition/schemas/event.json).

**As a tool.** An agent that speaks the [Model Context Protocol](https://modelcontextprotocol.io) can call the checks itself, without a shell. Most of their programs take this in their settings; start it in the project's folder, or name the file with `--settings`:

```json
{"mcpServers": {"agent-cognition": {"command": "agent-cognition", "args": ["mcp"]}}}
```

It offers one tool, `check`, so that it takes little of the model's attention. It runs one call after the other, tells the agent's program every ten seconds that it still works if that asks for it, and stops the checks when nobody waits for them any more. If `cognition.toml` changes, it refuses to run until it is started again, because what proves the work is for a person to decide. An agent that can write files can still change the tests themselves, and the schemas that your settings name, so look at its changes to them.

The checks run what the agent wrote, with your rights, and it is shown what a failing one prints. So offer the tool to an agent that may run commands anyway, or let its program ask you before each call.

**At the end of each turn.** Claude Code, Codex, Gemini CLI and Cursor can run the checks by themselves whenever they end their work, and go on if one fails. A few lines in their settings start `agent-cognition hook` for that: [docs/HOOKS.md](docs/HOOKS.md).

**In CI**, one line does the same, here in a step of GitHub Actions. Only exit code 0 is a pass. Use it instead of the steps that run the same commands, not beside them:

```yaml
- run: pipx run --spec git+https://github.com/Level5Factory/agent-cognition@v0.1.21 agent-cognition check
```

**To remove it**, run `uv tool uninstall agent-cognition`. Then delete `cognition.toml`, the folder `.agent-cognition` if there is one, and the lines that you added to `AGENTS.md`, to CI and to the settings of your agents. It leaves nothing else behind.

## Find out whether something helps

Before you keep a new tool, rule or model, measure it. This counts, for the last merged pull requests of a project, what tends to fall when work gets better. It needs a clone with its full history, and GitHub's command [`gh`](https://cli.github.com), signed in.

```sh
agent-cognition measure OWNER/NAME                                 # the last 20
agent-cognition measure OWNER/NAME --last 40 --compare with-check  # those with this label against the others
```

| Count | What it means |
| --- | --- |
| Review rounds | How many states of the change were reviewed before the merge. If your reviews are comments, `--review-comment` takes a regular expression that finds them. Its first group, if there is one, is the reviewed commit; without one, each such comment is a round |
| Repeated failures | How often a check failed again, on a later commit of the same pull request, even if it passed when it was run again. After a forced push it is unknown, because GitHub no longer names the commits from before. If your review is a check too, leave it out by name, such as `--leave-out "call / review"`, or each round that asks for changes counts twice |
| Comments by people | Comments before the merge that no bot wrote, and that no AI signed in a line of its own, such as "Generated with Claude Code". The names it knows are in [`measure.py`](src/agent_cognition/measure.py) |
| Reverts | Changes within 14 days that take this one back |
| Later fixes | Changes within 14 days that are called a fix, or close an issue with the label `bug`, and replace lines that this one brought in |

For a fair trial, give the label to every other pull request before the work on it starts, and do about 20 of each. The answer says how often chance alone would make a difference of that size, and says "too few tasks to tell" when that is so. What can't be known is shown as unknown, never as 0.

It looks at the default branch; `--branch NAME` takes another one. A review before the first push is only known if it leaves a comment on the pull request, which `--review-comment` can find.

The counts are signs, not proof. A fix that adds lines without replacing any is not seen, for example, and lines where only a version differs are left out. Reverts and later fixes are unknown until the 14 days are over; `--days` sets another number. The [format](src/agent_cognition/schemas/measure-report.json) of `--json` is published.

**Once a week**, [`tools/look_back.py`](tools/look_back.py) says which pull requests are worth a look, so that nobody has to read all reviews. It is in this repository and not in the installed package. It reads what the [shared review action](https://github.com/Level5Factory/agent-infrastructure-operations#review-and-merge) wrote, and names those that stand out, for example after four reviews, or when three of them found a problem in the same file. It also counts in how many a check failed at the first push.

## Compare agents, models or settings

`bench` gives each agent the same tasks: an invented project, an instruction, and a check that the agent never sees. It counts what each one solves, costs and takes, and says whether chance could explain the difference.

```sh
agent-cognition bench bench/tasks --agents agents.toml --times 3
```

An agent is a command, so it can come from any vendor. [bench/README.md](bench/README.md) shows how to name agents and how to write tasks of your own. The 40 tasks are in this repository, not in the installed package, so clone it first.

Ten more tasks, in `bench/memory`, show whether an agent does better [with a memory](bench/README.md#see-whether-a-memory-helps) of what the project decided and tried before.

## Get usable answers from any model

Not every model can be made to answer in a fixed format, and small ones often slip: a comma too much, single quotes, no block around the JSON. `answer` puts such things right, tells you what it repaired, and checks the result against your JSON Schema.

```sh
agent-cognition answer step.json --ask       # what to add to your prompt
agent-cognition answer step.json reply.md    # the object that the model gave
```

It repairs the format only and never guesses. An object in the text around a block is ignored if it shares no name with the one in the block, and so is a block with another label, such as `python`. An answer with two different objects, a missing end, a part of other JSON beside it or a backslash that can be read in two ways is refused with exit code 1, and what is printed then is the text to send back to the model. The answer must be one object, and the first of your schema's `examples`, if it has any, is shown to the model. In Python, `contract.ask` does the whole exchange with any function that calls a model.

## Call a model of any vendor

Name your models in `cognition.toml`, and the vendors that may receive the project's data in `agent-policy.toml`. Without that second file, no hosted model is called. Then measure how much a model can take at once:

```sh
agent-cognition probe NAME
```

[docs/MODELS.md](docs/MODELS.md) shows both files, what the answer means, and how to call a model from Python. No vendor's package is needed.

## Give a model tools that can't do more than you allow

In Python, `actions.Toolbox` offers a model tools to look at a project's files, to change them, to run the commands that you name, and to write scripts that run in a container without a network. Each says what it can change: nothing, something that can be undone, or something for good. Only looking is allowed until you say more, and a changed file can be brought back. A role in the settings can narrow this for each agent, and say when a person is asked. [docs/ACTIONS.md](docs/ACTIONS.md) shows how.

## Hand a task to a model

```sh
agent-cognition run "The test in tests/test_dates.py passes." --model here --role builder
```

The model picks one action after another, with the tools and within the limits that the settings give its role, until the goal is reached or a limit ends the run. If the settings name checks, its word is not enough: the checks run first, and it goes on if one fails. It can be a small one on your own machine. [docs/LOOP.md](docs/LOOP.md) shows how to set it up, and how to put the same rules and limits into an agent loop that you have already.

## Stop a run that costs too much or goes round in circles

In Python, `governor.Governor` counts the steps, tokens, cost, time and failures of a run, and refuses an action that was tried again and again while nothing changed. [docs/LIMITS.md](docs/LIMITS.md) shows how, with any agent loop.

## More

- What it must do: [docs/SPEC.md](docs/SPEC.md)
- How and why it is built this way: [docs/PLAN.md](docs/PLAN.md)
- The design: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- Models and vendors: [docs/MODELS.md](docs/MODELS.md)
- Tools for agents: [docs/ACTIONS.md](docs/ACTIONS.md)
- Checks at the end of each turn of a coding agent: [docs/HOOKS.md](docs/HOOKS.md)
- Limits of a run: [docs/LIMITS.md](docs/LIMITS.md)
- The loop, and the five points for one of your own: [docs/LOOP.md](docs/LOOP.md)
- How the code works, for whoever changes it: [openwiki/quickstart.md](openwiki/quickstart.md)
- The work ahead: [docs/ROADMAP.md](docs/ROADMAP.md)
- Rules for contributors, human or not: [AGENTS.md](AGENTS.md)

## Licence

Licensed under either of the Apache License, Version 2.0 ([LICENSE-APACHE](LICENSE-APACHE)) or the MIT licence ([LICENSE-MIT](LICENSE-MIT)), at your option (SPDX: `MIT OR Apache-2.0`).

Unless you explicitly state otherwise, any contribution intentionally submitted for inclusion in the work by you, as defined in the Apache-2.0 licence, shall be dual licensed as above, without any additional terms or conditions.
