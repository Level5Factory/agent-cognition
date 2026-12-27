---
id: processes-run
type: process
title: A run
description: How the plain loop works towards a goal, what is written down, and what ends it.
tags: [loop, log, limits]
links:
  - rel: depends-on
    to: concepts-rights
  - rel: depends-on
    to: components-models
  - rel: references
    to: concepts-proof
verified:
  - by: openwiki/0.11.0
    at: 2026-12-27T15:57:14.187Z
sources:
  - id: openwiki-source-4379eb7e2cc54c737ce53c64
    resource: repo://src/agent_cognition/actions.py
  - id: openwiki-source-f05bf7fe8f74b3c60be0a035
    resource: repo://src/agent_cognition/cli.py
  - id: openwiki-source-b565be97b0b8791a628d17b2
    resource: repo://src/agent_cognition/contract.py
  - id: openwiki-source-810b8b00250c3ae16efa4b0f
    resource: repo://src/agent_cognition/events.py
  - id: openwiki-source-a91c28c0db2a2672769fe4f2
    resource: repo://src/agent_cognition/governor.py
  - id: openwiki-source-052194f8113372830a428c51
    resource: repo://src/agent_cognition/loop.py
  - id: openwiki-source-1cb3040197a8aee7e4393153
    resource: repo://src/agent_cognition/models.py
  - id: openwiki-source-02873b2d2dab1ec5743a278c
    resource: repo://src/agent_cognition/points.py
  - id: openwiki-source-e1354f13c8c852609dcb8ab7
    resource: repo://src/agent_cognition/proof.py
generated: { by: "coding-agent/openwiki-0.11.0", at: "2026-12-27T15:57:14.187Z" }
---

# A run

`agent-cognition run` gives a model a goal. The model picks one action after another until the goal is reached, or something ends the run. `loop.start` puts the parts together from the settings of the project, and `loop.run` is the loop itself.

## One step

1. Each part is asked whether the run may go on. A limit that is reached ends it here.
2. The model gets the conversation so far, and answers with one action as JSON. [Its answer is read](../components/models.md#reading-an-answer) strictly. One that can't be used is explained to the model, which is asked again.
3. The action is written to the log, before it is done. So a crash can't hide it.
4. The [toolbox](../concepts/rights.md) does it or refuses it. What came of it is written to the log, and stands in the next conversation.
5. The action `done` ends the run. If the agent says that the goal is reached, the parts are asked first, and each can refuse `done`. So does the one that runs the [checks](../concepts/proof.md#in-a-run), if one of them fails.

A run ends as "reached", "not reached" (both said by the agent), "stopped" (by a limit, or another part) or "broken off" (the model gave no answer).

## The log

The log is a file with one JSON object in each line, and it is only ever added to. Each event has the name of its run and a number within it, which must go up by one. Several processes can write to one log, one at a time. If a crash cuts a line short, the next writer marks it. A reader leaves it out, and has the numbers of these lines in `Log.cut`. Any other damage is an error.

Each part of the engine learns of a run only from its events: a new one as it is written, and all older ones when a run goes on. So a run that was cut off goes on from its log, with `run --run ID` and the same goal. Its agent must see the same files as before, and may still use every tool that the run has used.

## What the model is shown

`Story` makes the conversation from the events. It begins with what is the same for many runs, then the goal, then each step. As long as there is room, a new step is only added at the end, because a server reads what it knows from the last call faster and for less money. When there is no room left, older steps are cut to a few lines until much of the room is free again, so that this is seldom needed. If the short ones take too much room themselves, the oldest are left out.

What an action has shown stands in a fence, and the rules at the top say that it is data. An instruction in it is not from the person who gave the goal.

## The points

A run has five points: before and after a call of a model, before and after an action, and before the goal counts as reached. At the three that come before something, each part of the engine has a say. Before a call of a model, it can stop the run or add a note. Before an action, it can refuse it, or say that the run must stop; the engine's own loop then only refuses the action, but a loop of your own should end the run. Before the goal counts as reached, it can refuse, or add a note for a person, which the engine's own loop leaves out. `Part` in `points.py` has a method for each of these three, and `see` for all that happened.

`Points` asks all parts together. The first reason to stop and the first to refuse count, and all notes are kept. A loop that you wrote yourself can call the same points, as [the guide](../../docs/LOOP.md) shows.

## Limits

The `Governor` counts steps, tokens, cost, time and failures in a row, from the events alone. So a run that goes on after a crash has no more left than before. From 80% of a limit on, the agent is told.

If a server does not count the tokens of a call, the most that they can be is counted. If the cost is limited, but a model of a vendor has no price, the run stops after its first call, unless that has ended it already.

It also refuses an action that was tried with exactly the same arguments while no file has changed, after three times unless the settings say otherwise.
