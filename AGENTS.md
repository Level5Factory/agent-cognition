# Rules for agents and contributors working here

What the engine must do is in [`docs/SPEC.md`](docs/SPEC.md), the plan in [`docs/PLAN.md`](docs/PLAN.md), the design in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md), and the work ahead in [`docs/ROADMAP.md`](docs/ROADMAP.md).

- **These files are the current version.** Work that changes the plan, the design or the order changes the file in the same pull request. Only the owner changes the specification.
- **Nothing confidential.** This repository is public. No name, content or detail of a private project appears in its files, commit messages, branch names, issues or pull requests. Examples and test data are invented.
- **Before anything goes out, three separate checks pass:** a guard with a private list of terms, your own reading, and a second reader who looks only for leaks. [This guide](https://github.com/Level5Factory/common-agent-infrastructure-operations/blob/main/docs/going-public.md) says how. It holds for code, commits, names of branches, and all that is written in issues and pull requests. If one fails or can't run, nothing goes out. Tell the owner in private about a leak that may be out already, and never in public.
- **The core installs nothing.** Only Python's standard library, from 3.11. Extras are optional installs.
- **No vendor is built in.** No instruction, prompt or part of the core needs one vendor's model, tool or agent.
- **"Not checked" is never a pass.** When you cannot tell, say so.
- **Tell facts, assumptions and opinions apart,** in the plan, in issues and in pull requests. A fact names its source, or a test that anybody can run.
- **Choose by evidence.** Name the alternatives, and what decided between them. An experiment says before it starts what it asks, what counts as success, and when it ends. After two attempts at the same fault without something new, look for the reason or ask. [The plan](docs/PLAN.md#how-this-project-gets-better) has more.
- **Keep the layers.** A part imports only the layers above its own in the architecture's table. A new part is added to that table and to the test.
- **Tests plant a fault.** Each test must be able to fail. Never skip or loosen one to get a pass. A rule that must never break is tested in every case, in `tests/test_every_case.py`, if its cases can be counted.
- **Tokens cost money.** `bench/prompts.toml` holds what the engine adds to a prompt, and a test measures it. If a number gets worse, say in that file what it buys. The beginning of a prompt stays the same from call to call.
- **Licences.** Permissive ones only, such as MIT, BSD, Apache-2.0 or ISC. Code without a licence is not used.
- **Changes.** Each pull request closes its issue. A change under `src/` raises the version and adds a section to `CHANGELOG.md`. The main branch is never rewritten, and nobody pushes a tag by hand.
- **Before you say that work is done:** `agent-cognition check` passes. It needs `pip install -e . pytest mypy ruff`.
- **Look back once a week** with `python tools/look_back.py Level5Factory/agent-cognition`. If something stands out, [this guide](https://github.com/Level5Factory/common-agent-infrastructure-operations/blob/main/docs/improving.md#look-back) says what to do.

## Review and merge

Mark a pull request ready when it is finished. Claude then reviews it, and it merges by itself once every check has passed. If it stays open after that, or if the workflow could give no review, use [these commands](https://github.com/Level5Factory/agent-infrastructure-operations#review-and-merge). They merge only what a fresh reviewer has approved and what has passed every check. Merge in no other way.

- **Each round of review costs money.** Correct all that a review names in one push, and don't push only for what it calls "not in the way".
- **A merge by the workflow starts no release and no code scan,** because a push with GitHub's own token starts no workflow. After such a merge, run the workflows `release` and `code scanning` on `main`.

## Wiki

[`openwiki/`](openwiki/quickstart.md) says how the code works now, for whoever changes it. Change it only with `tools/wiki.py` of common-agent-infrastructure-operations, as [its guide](https://github.com/Level5Factory/common-agent-infrastructure-operations/blob/main/docs/documentation.md#keep-the-wiki-true) says. Run `wiki.py due` once a week or after a larger change, not after each pull request. It says whether an update is worth it, and what to do then.

OpenWiki writes the section below. Where it asks for the narrowest validation, that is meant for the time while you work. Before you say that work is done, `agent-cognition check` has to pass.

<!-- OPENWIKI:START -->

## OpenWiki

This repository has a generated `openwiki/` evidence index. It is optional just-in-time context, not required startup reading.

- Do not enumerate, preload, or search wikis at task start. Use retrieval when the user asks for it, when unfamiliar architecture or dependency behavior materially affects the task, or when source inspection leaves an important uncertainty. Stop once the question is grounded.
- When those conditions apply and OpenWiki retrieval tools are available, use `openwiki_search` for just-in-time context and `openwiki_read` for the relevant complete sections. If search returns `workspace_required`, ask which listed workspace to use and retry with its ID.
- Use `openwiki_list_workspaces` or `openwiki_list_wikis` when workspace membership itself needs to be discovered.
- If the retrieval tools are unavailable, read `openwiki/quickstart.md` and follow its links to the relevant pages.
- Treat source code and tests as authoritative. A brief's unknowns and review items are verification gaps, not automatic requirements.
- Prefer the narrowest quiet validation that proves the changed behavior. Preserve complete failure output.

Use the repository's documented maintenance process to refresh generated pages after source changes. Check its configuration and completed runs before relying on automatic updates. Do not hand-edit generated OpenWiki pages unless explicitly asked; prefer updating source code/docs and letting OpenWiki regenerate.

<!-- OPENWIKI:END -->
