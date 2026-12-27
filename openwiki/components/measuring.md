---
id: components-measuring
type: component
title: Measuring
description: How bench and measure show whether something helps, and what keeps the engine's prompts short.
tags: [benchmark, measure, chance]
links:
  - rel: references
    to: components-models
verified:
  - by: openwiki/0.11.0
    at: 2026-12-27T15:57:14.187Z
sources:
  - id: openwiki-source-ae5790439792bdfa44300dc3
    resource: repo://bench/prompts.toml
  - id: openwiki-source-269d2140bdf57c8bb7783788
    resource: repo://bench/README.md
  - id: openwiki-source-3a2bf503cf436527568d2ec7
    resource: repo://src/agent_cognition/bench.py
  - id: openwiki-source-b702ba9eca71f28a43449dd3
    resource: repo://src/agent_cognition/chance.py
  - id: openwiki-source-f05bf7fe8f74b3c60be0a035
    resource: repo://src/agent_cognition/cli.py
  - id: openwiki-source-c5dca796c34f997c13e1e003
    resource: repo://src/agent_cognition/history.py
  - id: openwiki-source-c0b154deeab16617861953db
    resource: repo://src/agent_cognition/measure.py
  - id: openwiki-source-657c155b94a072b45c26db58
    resource: repo://src/agent_cognition/process.py
  - id: openwiki-source-a9c2240ac72de939dcb04dd6
    resource: repo://tests/test_bench.py
  - id: openwiki-source-5faf38664389435a855abe11
    resource: repo://tests/test_prompts.py
generated: { by: "coding-agent/openwiki-0.11.0", at: "2026-12-27T15:57:14.187Z" }
---

# Measuring

A part of the engine is to stay only if it helps. Two commands show that: `bench` on invented tasks, and `measure` on the pull requests of a real project. A test watches the length of the engine's own prompts. What the calls of a run took is counted by `usage`, which belongs to the [models](models.md#cost-and-cache).

## Tasks with a known answer

`agent-cognition bench` lets agents try the same tasks. Any agent that starts from a command line can take part. A task is one TOML file: an invented project, an instruction, a solution, and a check that is not among the files that the agent gets.

- **Each try begins in a new folder**, with a clean Git repository.
- **The check runs on a copy**, after the agent has ended. It has to reach its end: code that leaves the process early with 0 does not pass. It gets no environment variable that looks like a secret. The agent does get them, because it may need a key.
- **`bench --prove` tests the tasks themselves.** Each check has to refuse the start and each wrong result that the task names, and take the solution. The tests of this repository do that for its own tasks.
- **An agent that broke off and changed nothing** is "not checked", because that says nothing about how good it is. Its settings can name exit codes by which it says that it gave up, and then the try counts.
- **The agents take turns**, so that a bad hour of a server hits all of them. A try is not made again if the log has a pass or a fail for it.

Some tasks have a memory: notes of earlier decisions and of what was tried and failed, some of which are out of date. An agent gets them only if its command has a place for `{memory}`. So the same agent can be compared with and without it.

[bench/README.md](../../bench/README.md) says how to write a task.

## Pull requests of a project

`agent-cognition measure` counts for merged pull requests: rounds of review, repeated failures of checks, comments by people, reverts, and later fixes. With `--compare`, it compares those that have a label with those that don't. What can't be known is unknown and never 0, such as later fixes while there is still time for more.

A later change counts as a fix if its subject, or the title of its pull request, calls it one or names a known bug, or if it closes such a bug. It is a later fix of a pull request if it replaces or removes lines of that one within 14 days, or as many as `--days` says. `history.py` has the exceptions, such as a title that begins with `Revert "`, and changed lines that stand together, if only the numbers of versions differ in them. It finds the lines with Git, in a clone that must hold the whole history and be up to date.

## Chance

To compare, both tools shuffle the numbers they have ten thousand times, and say how often chance alone makes a difference of that size. Only below 5% do they call it a difference. `bench` needs ten tasks for which both agents have a number, and `measure` five known values in each group. With fewer, they say that these are too few to tell.

## The engine's own prompts

What the engine adds to a prompt is read, and paid for, at every step. `bench/prompts.toml` holds these numbers for six situations, with a reason for each situation. `tests/test_prompts.py` measures them without a model, and fails if one of them is no longer true. Shorter is no gain by itself: only the tasks tell whether an agent does its work as well as before.
