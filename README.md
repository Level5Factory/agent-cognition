# agent-cognition

A light engine that helps AI agents do better work, with any vendor's model. It is built in small parts, and a project uses only those that help it.

**What works today:** `agent-cognition check`, which proves an agent's work without a model. The rest is on the [roadmap](docs/ROADMAP.md).

## Check an agent's work

An agent often says that it is done when it is not. This command runs your project's own tests, compilers and schemas, and gives one answer that a program can act on. It needs no model, no key and no network of its own, and it works for a project in any language.

1. **Install it** in an environment of its own, so that your project gets no new dependency. It needs Python 3.11 or later.

   ```sh
   uv tool install git+https://github.com/Level5Factory/agent-cognition@v0.1.0
   ```

   `pipx install` takes the same address.

2. **Name what proves your work** in `cognition.toml`, at the top of your project:

   ```toml
   [checks.tests]
   run = ["python", "-m", "pytest", "-q"]
   timeout = 300        # seconds; 600 unless you set it
   not_checked = [5]    # pytest ends with 5 when it found no test

   [checks.build]
   run = ["cargo", "build", "--locked"]

   [checks.settings]
   json = ["config/*.json"]
   schema = "schemas/config.json"
   ```

3. **Run it** from that folder, or let your agent do so. A line in `AGENTS.md` is enough: "Before you say that work is done, run `agent-cognition check` and fix what fails."

   ```sh
   agent-cognition check            # all checks
   agent-cognition check tests      # only this one; the answer says what was left out
   agent-cognition check --json     # for a program
   agent-cognition check --log .agent-cognition/log.jsonl
   ```

| Answer | Exit code | Meaning |
| --- | --- | --- |
| pass | 0 | Every check ran and passed |
| fail | 1 | At least one check ran and failed |
| not checked | 2 | Nothing failed, but something could not be checked: a command is missing, time ran out, no file was found, the settings hold a mistake, or no check is set up |

Good to know:

- **It runs the commands in `cognition.toml`.** Use it only in a project whose settings you trust, as you would with a makefile.
- **A command is a list, not a line for a shell.** For a pipe, name the shell yourself: `["sh", "-c", "..."]`.
- **The report holds the end of each check's output.** Keep the log out of Git if your checks may print anything private.
- **JSON files are checked against a part of JSON Schema.** A schema that uses anything else, such as `format` or `if`, is reported as not checked rather than half checked. The keywords it knows are in [`schema.py`](src/agent_cognition/schema.py).
- **The formats are published** as JSON Schema: the [report](src/agent_cognition/schemas/check-report.json) and an [event of the log](src/agent_cognition/schemas/event.json).

## More

- What it must do: [docs/SPEC.md](docs/SPEC.md)
- How and why it is built this way: [docs/PLAN.md](docs/PLAN.md)
- The design: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- The work ahead: [docs/ROADMAP.md](docs/ROADMAP.md)
- Rules for contributors, human or not: [AGENTS.md](AGENTS.md)

## Licence

Licensed under either of the Apache License, Version 2.0 ([LICENSE-APACHE](LICENSE-APACHE)) or the MIT licence ([LICENSE-MIT](LICENSE-MIT)), at your option (SPDX: `MIT OR Apache-2.0`).

Unless you explicitly state otherwise, any contribution intentionally submitted for inclusion in the work by you, as defined in the Apache-2.0 licence, shall be dual licensed as above, without any additional terms or conditions.
