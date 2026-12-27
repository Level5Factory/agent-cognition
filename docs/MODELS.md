# Calling a model

The engine gives a model plain text and takes plain text back. It needs no vendor's package, and it speaks the two formats that nearly every server knows: chat completions, and Anthropic's Messages.

## Name your models

In `cognition.toml`, at the top of your project:

```toml
[models.deep]
url = "https://api.anthropic.com/v1/messages"
model = "claude-opus-5-6"
vendor = "anthropic"
key = "ANTHROPIC_API_KEY"

[models.quick]
url = "https://api.openai.com/v1/chat/completions"
model = "gpt-6-luna"
vendor = "openai"
key = "OPENAI_API_KEY"
extra = { reasoning_effort = "low", store = false }

[models.here]
url = "http://localhost:11434/v1/chat/completions"   # Ollama
model = "qwen3:8b"
tier = "small"
```

These are examples. The name after `models.` is yours to choose, and the engine knows no vendor or model by itself.

| Setting | Meaning |
| --- | --- |
| `url` | The whole address that takes the request. Its end tells the format: `/chat/completions` or `/messages` |
| `model` | What the server calls the model |
| `vendor` | Who receives what is sent, in small letters. It may only be left out for a model on this machine |
| `key` | The environment variable that holds the key, and never the key itself. Give it a name that ends in `_KEY`, so that [no command gets it](ACTIONS.md#give-an-agent-your-own-commands). A run doesn't begin if nothing about the variable says that it holds a secret |
| `tier` | `small`, `standard` or `frontier`: how much can be asked of it at once. `agent-cognition probe` measures it |
| `tokens` | The most that it may write, with its hidden thinking; 16000 unless you set it |
| `window` | The most tokens that it can read and write at once; 128000 unless you set it, or twice what it may write if that is more. The engine's own loop cuts older results to stay below it |
| `timeout` | Seconds to wait for an answer; 600 unless you set it |
| `price` | What a million tokens cost, such as `price = { input = 4, cached = 0.2, written = 5, output = 20 }`. With it the log tells what each call cost, and a run can have a [limit on the cost](LIMITS.md). Tokens that came from [the server's cache](#pay-less-for-what-the-model-has-read-already), or were put there, count as `input` if `cached` or `written` is missing |
| `extra` | Fields that are sent as they are, for what only this model knows. An older server that does not know `max_completion_tokens` needs `extra = { max_tokens = 4000 }`. Anthropic refuses `temperature`, `top_p` and `top_k` in [the version of its format](https://platform.claude.com/docs/en/api/versioning) that the engine uses, 2026-10-21 |
| `cache` | [How the server keeps a conversation](#pay-less-for-what-the-model-has-read-already) that goes on. `true` unless you set it, `false` to ask for nothing, or the name of a field |

A model that is not on this machine needs an address with `https`. For a server of your own in the same network, open a tunnel, such as `ssh -L`, and use `localhost`.

## Say who may receive the project's data

No hosted model is called until a person has listed its vendor in `agent-policy.toml`, beside `cognition.toml`. [agent-memory](https://github.com/Level5Factory/agent-memory) reads the same file.

```toml
[vendors.anthropic]
checked = 2026-12-22

[vendors.openai]
checked = 2026-12-22
paths = ["src/**", "docs/**"]
```

- **`checked`** is the day on which a person read the terms of that account: whether the vendor may train on what is sent, and how long it is kept. Accounts of one vendor can differ in this.
- **`paths`** names the files that a hosted model may read; without it, any file. The engine's own [tools](ACTIONS.md) keep to it once they are given it, as shown there. It does not limit what you put into a prompt yourself, or what a command prints.
- **A mistake allows nobody.** A key that is not known, a vendor in capital letters, or a day still to come stops every hosted model. A vendor without a day gets nothing.
- **The list prevents mistakes, not lies.** Whoever writes the settings names the vendor, so nothing can tell if the name is wrong.
- **A server on this machine can pass a request on**, as Ollama does for its cloud models. Then name the vendor, or switch that off, which `OLLAMA_NO_CLOUD=1` does for Ollama.

## Pay less for what the model has read already

A server that keeps the beginning of a conversation reads it again faster, and most hosted ones charge a small part of the price for it. Most do this by themselves. If you name a run, as in `models.connect(model, vendors, log, run="fix-dates")`, the engine also asks for what a server needs beyond that:

| Server | What to set |
| --- | --- |
| [Anthropic](https://platform.claude.com/docs/en/build-with-claude/prompt-caching) and others with `/messages` | Nothing: the engine sends `cache_control`, which keeps the conversation for five minutes after each call. For an hour, set `extra = { cache_control = { type = "ephemeral", ttl = "1h" } }`, which is also sent only if there is a run. A gateway that refuses the field, such as one to Amazon Bedrock, needs `cache = false` |
| [OpenAI](https://developers.openai.com/api/docs/guides/prompt-caching) | `cache = "prompt_cache_key"` helps models before GPT-5.6 to find the conversation again. Newer ones need nothing |
| [xAI](https://docs.grok.com/developers/advanced-api-usage/prompt-caching/best-practices) | `cache = "prompt_cache_key"`, so that each call reaches the server that has the conversation |
| [Gemini](https://ai.google.dev/gemini-api/docs/caching), [DeepSeek](https://api-docs.deepseek.com/guides/kv_cache), and most servers on your machine | Nothing |

- **Only a beginning that is the same is found again.** Add new messages at the end, and never change an older one. Claude, and GPT from 5.6 on, find it only where a message ended before, so a single message that grows is read anew each time.
- **Each model keeps its own.** After a change to another model, all is read at the full price once.
- **Putting something into the cache can cost more** than reading it plainly, at Anthropic and OpenAI a quarter more. It pays off from the second call on, so leave the run out if there is only one.
- **The log tells whether it works.** Each call has its `cached_tokens` and `written_tokens`, or null if the server does not say. A cache may forget at any time, so nothing but the price and the time depends on it.

**See what it costs, and whether it gets better.** This counts, from the log, what each run took:

```sh
agent-cognition usage                      # .agent-cognition/log.jsonl, the last 20 runs
agent-cognition usage LOG --by day         # or by model
```

| Column | What it means |
| --- | --- |
| `unusable` | Answers that could not be used, so that the model was asked again |
| `sent before` | How much of all that was sent the call before had sent, too, so that the server could have kept it |
| `from a cache` | How much of all that the model read came from its server's cache |

The first call of a run counts too, so `sent before` never comes to 100%. If a cache gave more than 20 points less than was sent before, the command says so. The [table of the servers](#pay-less-for-what-the-model-has-read-already) tells what each one needs. It says nothing about prompts of fewer than 4,096 tokens on average, because some servers keep nothing of these. What a server doesn't tell is shown as unknown, never as 0. If only some calls lack a number, such as one that was cut off, a `+` behind the sum says so, and the two shares leave out each call that does not tell what came from a cache. If none tells it, `sent before` is about all calls. With `--json` it prints [this format](../src/agent_cognition/schemas/usage-report.json).

## Measure how much a model can take

A small model needs short prompts with little asked at once, and a deep one can take much more. The engine will fit its prompts to three tiers. A model's name does not tell its tier, so measure it:

```sh
agent-cognition probe here
```

It asks three questions for each tier, from the easiest, and stops after the first tier in which one answer is wrong. The tier before that is the model's. Each question has one right answer, and none holds anything from your project.

| Exit code | Meaning |
| --- | --- |
| 0 | The model's tier is printed. Put it into the settings |
| 1 | Even the easiest questions are too hard for this model |
| 2 | The model could not be asked: it does not answer, its key is missing, its vendor is not allowed, or the settings hold a mistake |

An answer can change from one time to the next. If a model is between two tiers, the lower one is the safe choice.

## In Python

```python
from pathlib import Path

from agent_cognition import contract, events, models, policy

log = events.Writer(".agent-cognition/log.jsonl")
model = models.load(Path("cognition.toml"))["deep"]
call = models.connect(model, policy.load(Path("agent-policy.toml")), log)

step = contract.Contract("step", {"type": "object", "required": ["path"], "properties": {"path": {"type": "string"}}})
answer = contract.ask(call, "Which file should be read first?", step, log=log)
```

- **`models.say`** gives back everything about one call: the text, the tokens, the time, and what went wrong. **`models.connect`** gives a function that returns only the text, and raises a `CallError` if there is no whole answer.
- **What goes wrong has one of four names.** `not allowed`: nothing was sent. `refused`: the model or its server declined. `cut off`: the limit was reached before the answer was whole, so it is never used. `failed`: all else.
- **A busy server is asked again**, at most twice, and as late as it asks for, up to a minute. A request that broke off while the model was answering, or that a gateway gave up on, is not sent again, because it may be paid for already.
- **Every call is in the log**, with what was sent and what came back, in a [published format](../src/agent_cognition/schemas/model-call.json). The key never is. Keep the log out of Git if your prompts hold anything private.
- **For tests**, `models.Scripted("first answer", "second answer")` stands in for a model, and keeps what it was asked. With the answers from a log, it goes through a run again.
