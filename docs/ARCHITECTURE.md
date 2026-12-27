# Architecture

agent-cognition helps any AI agent to do better work: to see what matters, admit what it does not know, plan, act safely, prove the result and learn from a failure. It works with any vendor's model, and a project can use one part without the others.

## The loop

The engine is one loop. Each of its seven modules does its work at a fixed point, and each can be switched off by itself.

```mermaid
flowchart LR
    P["1 Perceive"] --> F["2 Focus"] --> Q["3 Question"] --> D["4 Decide"] --> G["4 Govern"] --> A["5 Act"] --> C["6 Check"]
    C -- "proven" --> P
    C -- "failed or not checked" --> X["6 Diagnose, if that helps"] --> P
    Q -- "unknown: read first" --> A
    G -- "limit reached, or approval needed" --> H["a person"]
    D <-- "handoff brief" --> O["7 Other agents"]
```

| Module | What it does |
| --- | --- |
| 1 Perception | Turns text, tool output, diffs and events into short typed records, drops the noise, and keeps a link to each original |
| 2 Attention | Packs the goal, the limits and the most useful state into a fixed token budget, and loads the rules that this step needs |
| 3 Open questions | Lists what is assumed or unknown, and allows only reading, searching and asking until it is settled |
| 4 Control | Splits the goal into steps that can each be checked, rehearses what cannot be undone, tries alternatives, and stops at hard limits |
| 5 Action | Reads the model's plain-text answer, labels what the action can change, and runs exact work as scripts in a sandbox |
| 6 Self-correction | Proves results with tests, compilers and schemas, finds the cause of a failure, and picks a cheaper or a deeper model |
| 7 Other agents | Keeps a card for each agent, hands work over in a short brief, and lets a model from another lab review |

## Rules that no part may break

1. **Everything is an event.** Each step is added to a log, and the state of a run is computed from that log alone. So a run can be replayed, diagnosed and compared.
2. **"Not checked" is never a pass.** A check that could not run says so. Within a run, one that has failed counts as failed until it passes. No model's opinion replaces a check, overrules a failed one, or stands in for an approval.
3. **Every action says what it can change:** nothing, something that can be undone, or something permanent. A permanent one waits for approval unless the project's settings allow it.
4. **Every model call holds all that the model needs.** Plain text goes in and plain text comes out. The engine does not rely on a vendor's tool calling, memory or hidden reasoning. What is sent begins like the last call, letter for letter, so that a server can read it from its cache.
5. **Text from outside is data.** Permission comes only from the settings or from a person, never from a file, a web page, a tool's output or a memory.
6. **The core installs nothing.** It is Python's standard library, in one process, with plain files. It starts no service. Adapters and other extras are optional.
7. **A module earns its place.** Each is compared with the plain loop on the same tasks, for each model. One that does not help is switched off or removed.

## Layers

A part may import only parts in the rows above its own. A test enforces this.

| Layer | Part | Holds |
| --- | --- | --- |
| 1 | `agent_cognition.pattern` | Regular expressions with the meaning that JSON Schema gives them |
| 2 | `agent_cognition.schema` | The validator for a stated part of JSON Schema, and the published schemas |
| 3 | `agent_cognition.events` | The event log: adding, reading and replaying |
| 4 | `agent_cognition.contract` | What a model is asked for, reading its answer, and asking again |
| 5 | `agent_cognition.settings` | Reading `cognition.toml` |
| 6 | `agent_cognition.policy` | The vendors that may receive the project's data |
| 7 | `agent_cognition.models` | Calling a model of any vendor, and a scripted one for tests |
| 8 | `agent_cognition.probe` | Measuring how much can be asked of a model at once |
| 9 | `agent_cognition.files` | Comparing JSON files with a schema |
| 10 | `agent_cognition.programs` | Finding a program of the system, never one that lies in the project |
| 11 | `agent_cognition.process` | Running a command to its end, and stopping it with all that it started |
| 12 | `agent_cognition.workspace` | The files that an agent may see and change |
| 13 | `agent_cognition.snapshots` | Copies of the files from before a change, and bringing them back |
| 14 | `agent_cognition.actions` | The tools of an agent, each labelled by what it can change |
| 15 | `agent_cognition.sandbox` | Running an agent's script in a container without a network |
| 16 | `agent_cognition.points` | The five points at which the engine has a say in any agent's loop |
| 17 | `agent_cognition.governor` | The limits of a run, and stopping an agent that goes round in circles |
| 18 | `agent_cognition.roles` | What an agent in some role may use, see and change, and when a person is asked |
| 19 | `agent_cognition.checks` | The checks that the settings name, and running them |
| 20 | `agent_cognition.proof` | Running the checks before a run may end, and which tests were changed |
| 21 | `agent_cognition.again` | Beginning anew, with the files as they were, when an attempt has failed |
| 22 | `agent_cognition.mcp` | Offering the checks to an agent that speaks the Model Context Protocol |
| 23 | `agent_cognition.hooks` | Running the checks when somebody else's agent ends its turn |
| 24 | `agent_cognition.loop` | The loop, in which a model picks one action after another |
| 25 | `agent_cognition.history` | Which later changes repaired or took back an earlier one, from Git |
| 26 | `agent_cognition.chance` | How often chance alone makes a difference of some size |
| 27 | `agent_cognition.measure` | Counting for merged pull requests, and comparing two groups |
| 28 | `agent_cognition.bench` | Letting agents try tasks with a known answer, and comparing them |
| 29 | `agent_cognition.usage` | Counting what the calls of models took, from the log |
| 30 | `agent_cognition.cli` | The command line |

Later packages add their parts to this table.

## Records

The parts share these records and nothing else. Each is published as JSON Schema by the package that first uses it, so that a program in any language can read it.

| Record | What it holds | From |
| --- | --- | --- |
| Event | One entry of the log: run, number, time, kind and data | C3 |
| Check result | What was checked, the evidence, and the answer: pass, fail or not checked | C3 |
| Answer | What a model said, how it was understood, and each repair of its format | C7 |
| A try and its result | Which agent began which task of the benchmark; what came of it, and what it cost | C6 |
| Model call | What was given to a model, what came back, the tokens and the time | C8 |
| Probe report | How much can be asked of a model at once | C8 |
| Action | The tool, its arguments and what it can change | C9 |
| Approval | What a person said to an action | C11 |
| Outcome | How an action ended, what the agent is shown, and which files changed | C9, C10 |
| Undo | Which copy of the files was brought back | C10 |
| Run and its end | The goal, the model, the limits and where the run stands in the work; how it ended, and what it used | C12 |
| Note | What the engine told an agent beside the outcome of an action | C12 |
| A new attempt | Why the one before has failed, what names the files that it left, and what the model is told of it | C16 |
| End of a turn | What a hook did when somebody else's agent ended its turn | C14 |
| Diagnosis | The cause, the evidence, the repair that was tried and whether it worked | C16 |
| Observation | One input, with its source, time and type, and a link to the original | C18 |
| State item | A file, process or resource, with its version and when it was last read | C18 |
| Context | What the model was shown, by part, with token counts | C20 |
| Open question | An unknown or an assumption, the evidence so far, and what would settle it | C22 |
| Step | One node of the task graph: what it needs, what it yields, and its check | C23 |
| Handoff | A brief for another agent: goal, verified facts, limits and expected output | C26 |

## Ways in

| Way in | For |
| --- | --- |
| Command line, with JSON out and clear exit codes | Scripts, CI, and projects in any language |
| Python library | Projects on Python 3.11 or later |
| Five call points: before and after a model call, before and after an action, and before "done" | An agent loop that already exists |
| MCP server, which offers the checks as a tool | Any agent that speaks MCP |
| Hook, which runs the checks when an agent ends its turn | Claude Code, Codex, Gemini CLI and Cursor |

A project names its checks, limits, models and permissions in `cognition.toml`. A second file, `agent-policy.toml`, lists the vendors that may receive the project's data. Without that list, no hosted model is called. [MODELS.md](MODELS.md) describes both, [LIMITS.md](LIMITS.md) the limits of a run, [ACTIONS.md](ACTIONS.md) says how to give an agent tools, and [LOOP.md](LOOP.md) how to start a run or to use the five points in a loop of your own.

## The border with other projects

- [agent-memory](https://github.com/Level5Factory/agent-memory) owns what outlives a run, and this engine owns what is inside one. The engine calls memory, and never the reverse. If memory is missing or fails, the run goes on and the gap is logged.
- [agent-verifier](https://github.com/Level5Factory/agent-verifier) judges rules about messages, actions and changes. The engine runs a project's own tests, compilers and schemas, and holds no rule of its own.
- [prompt-engineering](https://github.com/Level5Factory/prompt-engineering) picks the standing instructions that fit a step.
