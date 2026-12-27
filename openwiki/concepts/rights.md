---
id: concepts-rights
type: concept
title: Rights and copies
description: What an agent may see, do and change, who decides that, and how a change is taken back.
tags: [rights, tools, sandbox, undo]
links:
  - rel: references
    to: processes-run
verified:
  - by: openwiki/0.11.0
    at: 2026-12-27T15:57:14.187Z
sources:
  - id: openwiki-source-4379eb7e2cc54c737ce53c64
    resource: repo://src/agent_cognition/actions.py
  - id: openwiki-source-f05bf7fe8f74b3c60be0a035
    resource: repo://src/agent_cognition/cli.py
  - id: openwiki-source-052194f8113372830a428c51
    resource: repo://src/agent_cognition/loop.py
  - id: openwiki-source-02873b2d2dab1ec5743a278c
    resource: repo://src/agent_cognition/points.py
  - id: openwiki-source-d0f412c98fec19e2bc7c8c57
    resource: repo://src/agent_cognition/policy.py
  - id: openwiki-source-657c155b94a072b45c26db58
    resource: repo://src/agent_cognition/process.py
  - id: openwiki-source-e1354f13c8c852609dcb8ab7
    resource: repo://src/agent_cognition/proof.py
  - id: openwiki-source-d37028838cb5828b91a37240
    resource: repo://src/agent_cognition/roles.py
  - id: openwiki-source-d9dd51b61f2c61a49aad4213
    resource: repo://src/agent_cognition/sandbox.py
  - id: openwiki-source-09e39dae07050fc5f70ad7bf
    resource: repo://src/agent_cognition/snapshots.py
  - id: openwiki-source-4928021c4f25592497805459
    resource: repo://src/agent_cognition/workspace.py
generated: { by: "coding-agent/openwiki-0.11.0", at: "2026-12-27T15:57:14.187Z" }
---

# Rights and copies

Four things stand between an agent and the project: the label of each tool, the role of the agent, the workspace that knows the files, and a copy from before each change.

## Tools and their labels

Each tool says what it can change: nothing, something that can be undone, or something permanent. A tool in Python or a command that does not say so counts as permanent. The label comes from the tool and never from what the agent says about its action.

A `Toolbox` holds the tools of one agent. An action is refused at the first of these steps that it does not pass:

1. There is such a tool, and the arguments fit its schema.
2. A change of this size is allowed, or a person may be asked for it.
3. No guard objects, such as [a limit of the run](../processes/run.md#limits).
4. If a person must be asked, the person says yes.
5. The workspace lets the tool open or change the file.

So a person is not asked about an action that a guard refuses. Tools that the agent may not use are not even offered to its model.

## Roles

A role in `cognition.toml` names the tools, the most that the agent may change at once, the most after a person's approval, and which files it may see and change. Without a role, an agent may only look.

## The workspace

The engine's own tools reach files only through the `Workspace`. **A command that the settings offer to an agent does not:** it can open every file that the person who started the engine can. So offer only commands that you trust with that. It gets no environment variable that [looks like a secret](proof.md#all-checks-together), unless its settings name it with `keep`.

The workspace looks at each path after its links are followed, so none can lead out of the project's folder. Two kinds of files are closed to every agent, whatever its role says:

- **The rules and the history:** `.git`, `.agent-cognition`, `cognition.toml`, `agent-policy.toml`, and the settings and the log of the run if they have other names. Otherwise an agent could give itself rights.
- **What may hold a secret**, by its name, such as `.env` or a private key, and copies of these.

A role can limit the files further, and so can `agent-policy.toml` for the models of one vendor.

## Scripts in a container

A project can let agents write scripts of a kind that it names. A script runs in a container without a network, on a copy of only those files that the agent may see. It is never root there, and its memory, time and number of processes are limited.

What a script changes is thrown away, unless the settings of its kind say that it is kept. Then it comes into the project only if the script ended well, and by the same rules as a change of the engine's own tools. If one of them is not allowed, none is kept.

## Copies and taking back

Before a tool that can change something is used, the engine copies the files. If it can't, the tool is not used. Afterwards it copies them again, and the outcome names both copies and the files that differ. If the second copy can't be made, the outcome says that it is not known which files changed. (Only the checks at the end of a run go on if no copy can be made, and then nobody can tell whether they changed tests.)

- **Git keeps the copies** in a repository of their own, in `.agent-cognition/undo.git`. The project's own history is not touched. A store that came with the project, such as in a clone, is refused.
- **The name of a copy has two parts.** The first is the same for the same files, so the engine can tell that nothing has changed.
- **If a command changed what it may not, or nobody can tell**, the copied files go back to how they were before it. This is so only for a command whose changes are labelled as undoable. What a permanent one did stays, in the files too.
- **`Toolbox.undo`** brings a copy back, and keeps what was there until then as another copy. There is no command for it yet.

As a rule, a copy leaves out what `.gitignore` names, folders such as `node_modules` and `venv`, and repositories inside the project. But before one of the engine's own tools changes such a file, that file is copied too, and if it can't be, it is not changed. [The guide](../../docs/ACTIONS.md) says what else an undo can't bring back.
