---
id: components-models
type: component
title: Models
description: How a model of any vendor is called, how its answer is read, and how its cost is counted.
tags: [models, vendors, caching, cost]
links:
  - rel: references
    to: processes-run
verified:
  - by: openwiki/0.11.0
    at: 2026-12-27T15:57:14.187Z
sources:
  - id: openwiki-source-f05bf7fe8f74b3c60be0a035
    resource: repo://src/agent_cognition/cli.py
  - id: openwiki-source-b565be97b0b8791a628d17b2
    resource: repo://src/agent_cognition/contract.py
  - id: openwiki-source-052194f8113372830a428c51
    resource: repo://src/agent_cognition/loop.py
  - id: openwiki-source-1cb3040197a8aee7e4393153
    resource: repo://src/agent_cognition/models.py
  - id: openwiki-source-d0f412c98fec19e2bc7c8c57
    resource: repo://src/agent_cognition/policy.py
  - id: openwiki-source-7041ed7c7d5e494918b1afa2
    resource: repo://src/agent_cognition/probe.py
  - id: openwiki-source-657c155b94a072b45c26db58
    resource: repo://src/agent_cognition/process.py
  - id: openwiki-source-48add1135acc473effc9f449
    resource: repo://src/agent_cognition/questions.toml
  - id: openwiki-source-7061093728bb1db06aeb62c0
    resource: repo://src/agent_cognition/schema.py
  - id: openwiki-source-82bea160f4a17b95ff776fbc
    resource: repo://src/agent_cognition/usage.py
generated: { by: "coding-agent/openwiki-0.11.0", at: "2026-12-27T15:57:14.187Z" }
---

# Models

The engine gives a model plain text and takes plain text back. It uses no vendor's tool calling or memory. So a model can be used if it can write JSON, and its server speaks one of two common formats.

## A call

`models.say` sends a conversation in one of two formats, which the end of the address decides: chat completions, or Anthropic's Messages. A model that is not on this machine needs an address with `https`.

- **A model of a vendor gets nothing until a person has allowed that.** `agent-policy.toml` must list the vendor with the day on which somebody read its terms. A mistake in that file allows nobody. A model on this machine needs no vendor. If its server passes requests on to one, name that vendor.
- **The settings name the variable that holds a key**, never the key itself. If a server repeats the key in an error, it is taken out of the text. A run does not begin if that variable is set but does not [look like a secret](../concepts/proof.md#all-checks-together), because commands and checks would get it. As a rule its name has to tell, such as one that ends in `_KEY`.
- **If a server names another address, the request does not follow**, because that could be another receiver.
- **It is sent again only if that is safe.** A server that is busy or broken is asked up to three times. If the connection broke while an answer may have been on its way, the call may be paid for already, so it is not sent again.

Whatever goes wrong is told in the `Reply`. If there is a log, each call is an event in it, with the messages that were sent.

## Reading an answer

A `Contract` holds the JSON Schema of what is asked for, and writes the part of the prompt that says how to answer. `contract.read` looks for the one object in the answer. It mends the format where only one meaning is possible, and reports each repair. If more than one meaning is possible, or the object doesn't fit the schema, the answer is not used. The model is told what is wrong and asked again, three times in all unless the caller says otherwise. Of the answers that can't be used, it sees only the last.

`schema.py` has the parts of JSON Schema that the engine knows. A schema with any other part is refused.

## Cost and cache

A server that keeps the beginning of a conversation reads it again for less. So [a run](../processes/run.md) asks for what its server needs: `cache_control` in the Messages format, unless the settings say `cache = false`, and a field with the name of the run if the settings name one. Most other servers need nothing.

The cost of a call comes from the price in the settings. If the server did not count, it is the most that the call can have cost. A model without a price has an unknown cost if it has a vendor, and costs nothing if it has none. A call that was not sent costs nothing either, and neither does one that the server answered with an error, unless a gateway only gave up waiting.

`agent-cognition usage` adds up the log for each run, day or model. It compares how much of all that was sent was also in the call before with how much really came from a cache. If the second is much smaller, a line below the table says so, unless the prompts are short.

## How much a model can take

`agent-cognition probe` has nine short questions in three tiers, from small to frontier. It stops after the first tier with a wrong answer. The tier that was reached says how much can be asked of the model at once.

[The guide](../../docs/MODELS.md) has examples of the settings, and what the common servers need.
