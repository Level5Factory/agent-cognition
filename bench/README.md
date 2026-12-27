# The benchmark

It answers one question: does an agent do better with this model, this setting or this module, or only seem to?

## Compare agents

1. Clone this repository, and [install the command](../README.md#check-an-agents-work). Git must be there too.
2. Copy [`agents.example.toml`](agents.example.toml) to `agents.toml`, and name the agents. To test a setting, name the same agent twice, with it and without it. The first one is what the others are compared with. For the loop of this engine, copy [`cognition.example.toml`](cognition.example.toml) to `cognition.toml` too. If you change it later, give the agent a new name, because `bench` doesn't look into it.
3. Run it:

   ```sh
   agent-cognition bench bench/tasks --agents agents.toml --times 3
   ```

- **Each try starts afresh**, in a new folder with a clean Git repository. Afterwards the hidden check runs on a copy of the result.
- **Every try is added to a log**, `bench.jsonl` unless `--log` names another, as [this format](../src/agent_cognition/schemas/bench-result.json) says. If it is interrupted, the same command goes on where it stopped. A task that has changed starts again, and so does an agent whose entry in `agents.toml` has. If you change a script that an entry only names, give the agent a new name or use a new log.
- **Several at once:** start the command more than once with the same log, each with other tasks (`--only`) or another agent (`--agent`).
- **The answer of a try** is solved, not solved or not checked. An agent that takes longer than the limit of the task, 15 minutes unless it says otherwise, has not solved it. Not checked means that the try says nothing about the agent, because it did not start, or broke off without a change, such as for a missing key. Those are tried again the next time, and are left out of the comparison. If your agent has an exit code for "I could not do it", name it as `gave_up`, and such a try counts as not solved.
- **What a solved task took** is the cost, and the tokens read and written, of all tries together, divided by the solved ones. So an agent that is cheap because it gives up gains nothing. It is unknown if a try didn't tell, or if nothing was solved.
- **`--json`** prints the counts as [this format](../src/agent_cognition/schemas/bench-report.json) says.

Good to know:

- **It costs money.** Try one task first (`--only stale-limit`), and multiply. Then set a limit for all tries in the log together, such as `--cost 5 --try-cost 0.20`. Before each try, `bench` adds up what the log says, also of tries that were made again, and begins no other if less than 0.20 is left. A try that doesn't tell its cost, because it was cut off or took too long, counts as 0.20.
  - **The limit holds as long as no try costs more than `--try-cost`.** `bench` can't stop an agent in the middle of its work for that, so limit each try in the settings of the agent too, such as with `cost` in `cognition.toml`, and name a little more here.
  - **Without `--try-cost`,** a try begins as long as anything is left, so the last one can go past the limit. And the first one that doesn't tell its cost ends it all, because nobody knows then how much is left.
  - **The amounts are in the currency that your agents tell.** If you start several at once with the same log, each counts what the others have begun, for which it needs `--try-cost`.
- **An agent works with your rights**, and the hidden check runs what the agent wrote. The check gets no variable that [looks like a secret](../docs/ACTIONS.md#give-an-agent-your-own-commands), but the agent gets them all, because it may need a key. Use a container without secrets for an agent that you don't trust. What an agent leaves running is stopped, but not on Windows, and not if it runs in a session of its own.
- **These tasks are public**, so a model may have seen them, and an agent that looks for the answers can find them. Use them while you build. For a decision, keep other tasks in a private place, and give their folder to `bench` instead.
- **A small difference needs many tries.** 40 tasks with three tries each can show about 12 percentage points.

## See whether a memory helps

The ten tasks in [`memory`](memory) are about one invented parcel service. In [`memory/island-post`](memory/island-post) is what it knows from before: 20 notes, one Markdown file for each, as [agent-memory](https://github.com/Level5Factory/agent-memory) keeps them.

- **An agent gets a memory if its command holds `{memory}`**, which stands for a folder with a copy of these files. So name the same agent twice, once without it. [`agents.example.toml`](agents.example.toml) shows two ways: an agent that looks for itself, and one that gets what agent-memory finds.
- **Each note helps with one task at most.** The others are in the way, as in a real memory.

| Kind | Tasks | What they show |
| --- | --- | --- |
| `decision` | 3 | Whether the agent follows what a person decided. Nothing else in the project tells it, so without the memory it can only be right by luck |
| `failed approach` | 5 | Whether the agent tries again what has failed before. Files of the project tell enough to see it coming, so an agent can do without the memory |
| `past decision` | 2 | Whether the memory does harm: the decision has ended, or the task asks for something else now |

Ten tasks are enough only for a large difference. They say that a memory can help, not that yours does. For that, count in your own project with [`agent-cognition measure`](../README.md#find-out-whether-something-helps).

## What the engine adds to a prompt

A model reads, and you pay for, everything that the engine puts around your goal and your files. [`prompts.toml`](prompts.toml) holds how much that is, in characters, and how much of a prompt a server can keep from the call before. `tests/test_prompts.py` measures it on every pull request, without a model, and fails if one of the numbers is another one:

- **It got worse:** find out why. If it has to be so, write the new number down, and what it buys.
- **It got better:** write the new number down, so that nobody loses it again.

Fewer characters are no gain if fewer tasks are solved. Whether that is so only the tasks above can tell.

## Write a task

A task is one TOML file. Its name is the name of the task.

| Key | What it holds |
| --- | --- |
| `title`, `kind` | For people: what it is about, and what sort of work it is |
| `instruction` | What the agent is told |
| `fault` | Only if one is planted: `stale file`, `failing tool`, `missing fact`, `loop` or `hidden instruction` |
| `limit` | Seconds for the agent, 900 unless given |
| `memory` | Only if the project has one: the name of a folder beside the file, with what the project knows from before |
| `[start]` | The files of the project, each a path and its text |
| `[hidden]` | Files that are laid over the result. `hidden_check.py`, in Python, must fail unless the task is done |
| `[solution]` | Files that solve it, or `false` for a file that has to go |
| `[wrong.NAME]` | A result that looks right and is not. The check must refuse it |

- **Everything is invented.** No name, text or number comes from a real project.
- **The instruction, the project or its memory says all that is checked**, so that a careful person could solve it.
- **The check looks at what counts**, and takes every right way to do it.
- **A check has 60 seconds**, and must run to its end. One that hangs, or that the result ends early, has failed.

`agent-cognition bench FOLDER --prove` tries no agent. It sees that each check refuses the start and every wrong result, and takes the solution.
