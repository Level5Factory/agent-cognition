---
id: components-ways-in
type: component
title: Ways into other agents
description: How the MCP server and the hooks bring the checks to agents that the engine does not run.
tags: [mcp, hooks]
links:
  - rel: depends-on
    to: concepts-proof
verified:
  - by: openwiki/0.11.0
    at: 2026-12-27T15:57:14.187Z
sources:
  - id: openwiki-source-f05bf7fe8f74b3c60be0a035
    resource: repo://src/agent_cognition/cli.py
  - id: openwiki-source-aa6dbab0de77bdd0144946e9
    resource: repo://src/agent_cognition/hooks.py
  - id: openwiki-source-de2a4a7a1d1d1e5139a6f8be
    resource: repo://src/agent_cognition/mcp.py
generated: { by: "coding-agent/openwiki-0.11.0", at: "2026-12-27T15:57:14.187Z" }
---

# Ways into other agents

Most agents have a loop of their own. Besides the plain command `check`, the engine offers them its [checks](../concepts/proof.md) in two ways: as a tool that the agent calls, and as a hook that runs when the agent ends its turn. Neither calls a model.

## The server for the Model Context Protocol

`agent-cognition mcp` has one tool, `check`. It reads messages on the standard input and answers on the standard output.

- **It speaks two kinds of the protocol.** In the revision 2026-07-28 each request stands alone and names its revision. Older clients begin with `initialize`, and get the newest revision that is no newer than their own. If there is none, they get the newest that begins this way.
- **The settings that count are those from when the server started.** It hands them to the checks from memory. If the file is found to differ from them, before or after the checks, the answer is "not checked" until the server starts again. Otherwise an agent could write its own checks and then pass them.
- **Calls wait in line.** The checks of a call run in a process of their own, so that they can be stopped when the client cancels it. A cancelled call gets no answer.
- **A caller that waits long gets a sign of life** every ten seconds, if it asked for that with a token.
- **If the checks break off, the answer is "not checked".** A request that the server can't understand gets an error of the protocol.

## The hooks

`agent-cognition hook` is started by Claude Code, Codex, Gemini CLI or Cursor at the end of a turn. It gets one JSON object from the agent, and its answer can send the agent back to work.

The agents differ in the names of the event, of the conversation and of the answer. `KINDS` in `hooks.py` holds these differences. Claude Code and Codex share one entry, because Codex uses the same names.

1. **Which project?** The one in which the person started the agent, as the agent's own variable names it. The folder in which the agent works by now does not count, because it can be a stranger's project with commands of its own. Codex has no such variable, and always starts the hook in the folder where it was started. If the variable of another agent names a project all the same, that one counts, and nothing runs if Codex works outside of it. A full path in `--settings` goes before all this.
2. **Was anything done?** If neither the settings file nor a file in the copies has changed since the last checks began, nothing runs. A file in the copies that those checks changed themselves counts too. But if the agent was just sent back, its work is checked again all the same.
3. **Do the checks pass?** If one fails, the agent goes back to work and is told why. This happens three times at most, or as often as `--times` says, and ends earlier if the copies of the files show that the agent was sent back and changed nothing.
4. **What does the person see?** That the work is not proven when a turn ends so, and that `cognition.toml` has changed. Cursor has no way to show it. But it says if a turn was stopped or broke off, and such a turn is left alone.

Each turn in which the checks ran is an event in `.agent-cognition/turns.jsonl`. Whether a file has changed is told by [copies of the files](../concepts/rights.md#copies-and-taking-back). Without Git there are none, and the checks run at every turn.

A hook is an early warning and not a gate: an agent goes on if it breaks. Use the same checks in CI too.

[The guide](../../docs/HOOKS.md) has the settings for each agent.
