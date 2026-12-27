# Rules for agents and contributors working here

What the engine must do is in [`docs/SPEC.md`](docs/SPEC.md), the plan in [`docs/PLAN.md`](docs/PLAN.md), the design in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md), and the work ahead in [`docs/ROADMAP.md`](docs/ROADMAP.md).

- **These files are the current version.** Work that changes the plan, the design or the order changes the file in the same pull request. Only the owner changes the specification.
- **Nothing confidential.** This repository is public. No name, content or detail of a private project appears in its files, commit messages, branch names, issues or pull requests. Examples and test data are invented.
- **Before anything goes out, three separate checks pass:** a guard with a private list of terms, your own reading, and a second reader who looks only for leaks. [This guide](https://github.com/Level5Factory/common-agent-infrastructure-operations/blob/main/docs/going-public.md) says how. It holds for code, commits, names of branches, and all that is written in issues and pull requests. If one fails or can't run, nothing goes out. Tell the owner in private about a leak that may be out already, and never in public.
- **The core installs nothing.** Only Python's standard library, from 3.11. Extras are optional installs.
- **No vendor is built in.** No instruction, prompt or part of the core needs one vendor's model, tool or agent.
- **"Not checked" is never a pass.** When you cannot tell, say so.
- **Keep the layers.** A part imports only the layers above its own in the architecture's table. A new part is added to that table and to the test.
- **Tests plant a fault.** Each test must be able to fail. Never skip or loosen one to get a pass.
- **Tokens cost money.** `bench/prompts.toml` holds what the engine adds to a prompt, and a test measures it. If a number gets worse, say in that file what it buys. The beginning of a prompt stays the same from call to call.
- **Licences.** Permissive ones only, such as MIT, BSD, Apache-2.0 or ISC. Code without a licence is not used.
- **Changes.** Each pull request closes its issue. A change under `src/` raises the version and adds a section to `CHANGELOG.md`. The main branch is never rewritten, and nobody pushes a tag by hand.
- **Before you say that work is done:** `agent-cognition check` passes. It needs `pip install -e . pytest mypy ruff`.

## Review and merge

Mark a pull request ready when it is finished. Claude then reviews it, and it merges by itself once every check has passed. If it stays open after that, or if the workflow could give no review, use [these commands](https://github.com/Level5Factory/agent-infrastructure-operations#review-and-merge). They merge only what a fresh reviewer has approved and what has passed every check. Merge in no other way.

- **Each round of review costs money.** Correct all that a review names in one push, and don't push only for what it calls "not in the way".
- **A merge by the workflow starts no release and no code scan,** because GitHub lets its token start nothing. After such a merge, run the workflows `release` and `code scanning` on `main`.
