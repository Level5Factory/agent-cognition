# Roadmap

Each package is one issue, opened when its milestone starts. Each milestone is a new minor version. The design is in [ARCHITECTURE.md](ARCHITECTURE.md), and the reasons are in [PLAN.md](PLAN.md).

**Done:** C1 to C4 in v0.1.0, C5 in v0.1.1, and C6 in v0.1.2, which completes milestone 0. The 40 tasks of C6 came just after that version, so take them from the repository. C7 is in v0.1.3, C8 in v0.1.4, C9 in v0.1.5, and C10 in v0.1.6 and v0.1.7. C11 is in v0.1.8 and v0.1.9, and C12 in v0.1.10, but for its baseline: nobody has measured yet how many tasks the plain loop solves. C15 is in v0.1.11, ahead of its milestone, C13 in v0.1.12, and C14 in v0.1.13, which completes milestone 1. C32 is in v0.1.14, C33 in v0.1.15, and C34 in v0.1.16. C35 is in v0.1.18, with the repair of a fault that it brought to light. Of C16, beginning anew is in v0.1.19. The comparison with going on is still open, and so is a diagnosis. C37 is in v0.1.20.

| Milestone | What a project can do afterwards |
| --- | --- |
| 0 Checks that work alone | Prove its work with one command, without a model, and measure whether anything helps |
| 1 The plain loop | Hand a task to a small loop with any model, within limits and in a sandbox |
| 2 Repair | Find why a step failed, try again in the way that solves most, and use a deeper model only when needed |
| 3 Perceive and focus | Work on long tasks within a small context, and settle doubts before acting |
| 4 Plan and search | Do work with many steps, rehearse what cannot be undone, and back out of dead ends |
| 5 Connect and release | Share work between agents, with memory and rule checks, installed from PyPI |

Milestones 2 and 3 do not depend on each other.

## Packages

S is one pull request, M is two to four, and L is five or more.

| Package | Work | Milestone | Size | Needs |
| --- | --- | --- | --- | --- |
| C1 | Architecture and roadmap | 0 | S | |
| C2 | Package skeleton, tested on Linux and Windows | 0 | S | C1 |
| C3 | Shared records as JSON Schema, event log and replay | 0 | M | C2 |
| C4 | The `check` command | 0 | M | C3 |
| C5 | The `measure` command | 0 | M | C3 |
| C6 | Benchmark runner and 40 development tasks | 0 | L | C4 |
| C7 | Text contracts: the parser, its repair log, and asking again | 1 | M | C3 |
| C8 | Model calls: two adapters, a scripted model for tests, three tiers and a probe | 1 | M | C7 |
| C9 | Actions labelled by what they can change, read-only by default | 1 | M | C3 |
| C10 | Sandbox with snapshots, and scripts for exact work | 1 | M | C9 |
| C11 | Governor: limits, loop detection, approval, and permissions by role | 1 | M | C3 |
| C12 | The five call points, the plain loop on them, its command line, and the baseline | 1 | M | C6 to C11 |
| C13 | The MCP server, which offers the checks | 1 | S | C4 |
| C14 | Hook adapters for existing coding agents | 1 | M | C4, C12 |
| C15 | Checks inside the loop, and changed tests flagged | 2 | M | C4, C12 |
| C32 | The `usage` command: tokens, what came from a cache, and cost, for each run, model and day, from the log | 2 | S | C12 |
| C33 | `measure` for a branch of your choice, and without the failures of a check that you name | 2 | S | C5 |
| C34 | Tasks for a memory in the benchmark: the same work with and without it, such as a rejected approach that should not come back | 2 | S | C6 |
| C35 | The rules that must never break, tested in every case: who may do what, which answer a report gives, that a run does not reach its goal against a failed check, and what a log holds after a crash | 2 | S | C11, C15 |
| C16 | Trying again after a failure: beginning anew against going on, what the new attempt is told, and a simple diagnosis, which is for people and goes into the loop only if it solves more. It ends when an attempt brings nothing new | 2 | M | C15 |
| C37 | Noticing an agent that goes round in circles without doing exactly the same | 2 | S | C12 |
| C17 | Model routing: cheap first, deeper when a check fails, and only where a switch is worth more than the cache | 2 | S | C8, C16 |
| C18 | Readers, state and the list of possible actions | 3 | M | C12 |
| C19 | Ranking, in the loop and as the `rank` command | 3 | S | C3 |
| C20 | Token budget, and rules and knowledge loaded for each step without changing what a server has kept, also from folders in the Open Knowledge Format | 3 | M | C18, C19 |
| C21 | Separate contexts for long tool loops | 3 | M | C20 |
| C22 | Open questions, and reading before acting | 3 | M | C18 |
| C23 | Task graph with a check on every step | 4 | M | C15, C20 |
| C24 | Rehearsal before permanent actions | 4 | M | C9, C23 |
| C25 | Search over candidate actions, with undo | 4 | L | C10, C23 |
| C26 | Agent cards and handoff briefs | 5 | M | C23 |
| C36 | Shared state for agents that work at the same time: who does what, what is agreed on, and checks before their work is put together | 5 | M | C26 |
| C27 | Review by a model from another lab | 5 | S | C8, C15 |
| C28 | agent-memory connected | 5 | M | C20 |
| C29 | agent-verifier connected | 5 | S | C15 |
| C30 | Outside benchmark, and results with each module switched off | 5 | M | C17, C21, C22, C24 to C29, C36 |
| C31 | PyPI release and guides | 5 | M | C30 |

A package may start as soon as what it needs exists, even ahead of its milestone.

## How a module earns its place

At the end of milestones 2 to 5, each new module is compared with the plain loop on the same tasks, for success and for cost, on models from two labs. A module that helps only some models is on for those alone. One that helps none is removed, or stays switched off. Then the evidence is looked up again, and the numbers are compared with those of the milestone before, as [the plan](PLAN.md#how-this-project-gets-better) says.
