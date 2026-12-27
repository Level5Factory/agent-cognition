---
id: concepts-proof
type: concept
title: Proof
description: How the checks of a project prove an agent's work, and what each answer means.
tags: [checks, proof]
links:
  - rel: references
    to: processes-run
  - rel: references
    to: concepts-rights
verified:
  - by: openwiki/0.11.0
    at: 2026-12-27T15:57:14.187Z
sources:
  - id: openwiki-source-c2501d1e8dda2d9c402b1282
    resource: repo://src/agent_cognition/checks.py
  - id: openwiki-source-f05bf7fe8f74b3c60be0a035
    resource: repo://src/agent_cognition/cli.py
  - id: openwiki-source-052194f8113372830a428c51
    resource: repo://src/agent_cognition/loop.py
  - id: openwiki-source-657c155b94a072b45c26db58
    resource: repo://src/agent_cognition/process.py
  - id: openwiki-source-e1354f13c8c852609dcb8ab7
    resource: repo://src/agent_cognition/proof.py
  - id: openwiki-source-4cbcb854b16487a1680c6f33
    resource: repo://src/agent_cognition/settings.py
  - id: openwiki-source-09e39dae07050fc5f70ad7bf
    resource: repo://src/agent_cognition/snapshots.py
generated: { by: "coding-agent/openwiki-0.11.0", at: "2026-12-27T15:57:14.187Z" }
---

# Proof

An agent that says "it is done" may be wrong. The engine does not ask a model about that. It runs the checks that the project names in `cognition.toml`, and takes their answer.

## One check

A check is either a command, or JSON files with the schema that they must match. A command passes with exit code 0. If it could not start, was not found, took too long or was stopped by a signal, the answer is "not checked", and so it is for exit codes that the project names for this. Any other exit code is a fail.

JSON files are compared in a process of their own, because a pattern in a schema can keep Python busy for hours. So that too can be stopped after its time.

A mistake in the settings of a check, such as a key that nobody knows, is an error, and then no check runs. So none is left out without a word.

## All checks together

The report fails if one check fails. If none fails but one could not be checked, the whole is "not checked". It only passes if at least one check ran and all that were chosen passed. If a caller chose some checks by name, the report lists the others as left out.

When its time is over, a command is stopped with what it started, as far as the system allows: a program that took care to leave its group can go on, and one that runs as another user can't be stopped. Only the end of what it printed is kept.

A check gets no environment variable that looks like a secret, by its name or because its value is an address with a password, unless its settings name it with `keep`. The report doesn't say what was held back. So if a check can't find a variable that is set, look there first.

## In a run

In [a run](../processes/run.md), the part `Proof` runs the checks when the agent says that the goal is reached. It leaves them out for an agent that may change nothing and has changed nothing, and `--unproven` leaves them out for all.

- **If one fails**, the agent is told what failed, and the run goes on.
- **If none fails but something could not be checked**, the run ends, because an agent can seldom mend that. The result says so.
- **The checks run what the agent wrote.** So this counts as an action that can change something for good, and needs [the right to that](rights.md) or a person's approval. Otherwise the commands are "not checked".
- **An agent that may not see every file** is only told which check failed, not what it printed.

A test proves less if the agent has changed it. The part `ChangedTests` compares the first copy of the files in the run with the last one, and names the tests from before that were changed or removed. It goes by the names of the files. If one of these two copies is missing, it says that nobody can tell.

## Where to change it

| To change | Look at |
| --- | --- |
| The settings of a check | `checks.load` |
| How a command is started and stopped | `process.run` |
| Which variables look like a secret | `SECRET` and `PASSWORD` in `process.py`, for the commands of an agent too |
| What counts as a test | `TEST` in `proof.py` |
| The form of the report | `schemas/check-report.json`, which other programs read |

How to use the checks is in the [README](../../README.md#check-an-agents-work).
