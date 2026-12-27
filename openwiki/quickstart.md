---
id: quickstart
type: guide
title: Quickstart
description: What the engine is made of, how its parts fit together, and which page answers what.
tags: [overview]
links:
  - rel: references
    to: concepts-proof
  - rel: references
    to: components-ways-in
  - rel: references
    to: processes-run
  - rel: references
    to: concepts-rights
  - rel: references
    to: components-models
  - rel: references
    to: components-measuring
verified:
  - by: openwiki/0.11.0
    at: 2026-12-27T15:57:14.187Z
sources:
  - id: openwiki-source-ae5790439792bdfa44300dc3
    resource: repo://bench/prompts.toml
  - id: openwiki-source-269d2140bdf57c8bb7783788
    resource: repo://bench/README.md
  - id: openwiki-source-c3fd63a875dc4a71e032cd1c
    resource: repo://cognition.toml
  - id: openwiki-source-e8e61d605125cac4d909755e
    resource: repo://docs/ARCHITECTURE.md
  - id: openwiki-source-05ccef8d4cf1698187f20464
    resource: repo://pyproject.toml
  - id: openwiki-source-4379eb7e2cc54c737ce53c64
    resource: repo://src/agent_cognition/actions.py
  - id: openwiki-source-3a2bf503cf436527568d2ec7
    resource: repo://src/agent_cognition/bench.py
  - id: openwiki-source-c2501d1e8dda2d9c402b1282
    resource: repo://src/agent_cognition/checks.py
  - id: openwiki-source-f05bf7fe8f74b3c60be0a035
    resource: repo://src/agent_cognition/cli.py
  - id: openwiki-source-810b8b00250c3ae16efa4b0f
    resource: repo://src/agent_cognition/events.py
  - id: openwiki-source-c5dca796c34f997c13e1e003
    resource: repo://src/agent_cognition/history.py
  - id: openwiki-source-052194f8113372830a428c51
    resource: repo://src/agent_cognition/loop.py
  - id: openwiki-source-c0b154deeab16617861953db
    resource: repo://src/agent_cognition/measure.py
  - id: openwiki-source-1cb3040197a8aee7e4393153
    resource: repo://src/agent_cognition/models.py
  - id: openwiki-source-02873b2d2dab1ec5743a278c
    resource: repo://src/agent_cognition/points.py
  - id: openwiki-source-d0f412c98fec19e2bc7c8c57
    resource: repo://src/agent_cognition/policy.py
  - id: openwiki-source-657c155b94a072b45c26db58
    resource: repo://src/agent_cognition/process.py
  - id: openwiki-source-d9dd51b61f2c61a49aad4213
    resource: repo://src/agent_cognition/sandbox.py
  - id: openwiki-source-7061093728bb1db06aeb62c0
    resource: repo://src/agent_cognition/schema.py
  - id: openwiki-source-4cbcb854b16487a1680c6f33
    resource: repo://src/agent_cognition/settings.py
  - id: openwiki-source-09e39dae07050fc5f70ad7bf
    resource: repo://src/agent_cognition/snapshots.py
  - id: openwiki-source-4928021c4f25592497805459
    resource: repo://src/agent_cognition/workspace.py
  - id: openwiki-source-a691d7f599a83ed4d6313a85
    resource: repo://tests/test_layers.py
  - id: openwiki-source-d3c9c57e1b60bfc378d0ee28
    resource: repo://tests/test_models.py
  - id: openwiki-source-64aba1f6132b3883f1b5fee9
    resource: repo://tests/test_sandbox.py
generated: { by: "coding-agent/openwiki-0.11.0", at: "2026-12-27T15:57:14.187Z" }
---

# Quickstart

This repository holds a small engine that helps an AI agent to work with care: it proves the agent's work with the checks of the project, keeps it within its rights and limits, and writes down each step. It works with a model of any vendor whose server speaks one of two common formats. It is one Python package that needs no other one. Some parts start programs of the system: Git for copies of the files, the benchmark and `measure`, GitHub's `gh` for `measure`, and Docker or Podman for an agent's scripts.

The [README](../README.md) says how to install and use it, and each guide in `docs/` how to use one part. This wiki says how the parts work inside, for somebody who has to change one or wants to know why it did what it did.

## Three ideas that explain most of the code

- **An answer is "pass", "fail" or "not checked".** A check that could not start, took too long or was stopped by a signal is "not checked", and that is never a pass. The command `check` ends with 0, 1 or 2 for these three.
- **The log decides.** Each step of a run is an event in a file that is only ever added to. The parts learn what has happened from these events alone, so a run that was cut off can go on.
- **Text gives no rights.** What an agent may do comes from two settings files and from a person. Nothing that it reads can change that.

## Where things are

| Place | What is in it |
| --- | --- |
| `src/agent_cognition/` | The package. Each module may only import those in the rows above its own in [the table of layers](../docs/ARCHITECTURE.md#layers), and a test enforces that |
| `src/agent_cognition/schemas/` | The published format of each record, as JSON Schema |
| `bench/` | Tasks with a known answer, a memory for some of them, and the limits for the engine's own prompts |
| `docs/` | Specification, plan, roadmap, and guides. For checks, `measure` and the server for MCP, the guide is the README |
| `tests/` | The tests. They need no network and no model: what a model or its server would say is in the tests. Those that start a real container run only if a variable names an image |

A project that uses the engine has two files of its own. `cognition.toml` names its checks, models, roles, tools and limits. `agent-policy.toml` lists the vendors that may receive its data. What the engine keeps for itself, such as its log and the copies of files, is in the folder `.agent-cognition`, which Git passes over. An option can put a log elsewhere, and `bench` writes its log into the current folder.

## Which page to read

- **How work is proven, or why an answer is "not checked":** [Proof](concepts/proof.md).
- **The checks as a tool for another agent, or at the end of its turns:** [Ways into other agents](components/ways-in.md).
- **How a run goes on step by step, and why it stopped:** [A run](processes/run.md).
- **What an agent may see and change, and how a change is taken back:** [Rights and copies](concepts/rights.md).
- **Calling models, reading their answers, and what they cost:** [Models](components/models.md).
- **Whether something helps:** [Measuring](components/measuring.md).

## Before you push

Run the checks that `cognition.toml` names, with `agent-cognition check` or one by one. [AGENTS.md](../AGENTS.md) has the rules for a change.
