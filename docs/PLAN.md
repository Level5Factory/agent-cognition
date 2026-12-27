# Plan

How the [specification](SPEC.md) becomes software, and why it is done this way. The design is in [ARCHITECTURE.md](ARCHITECTURE.md), and the packages and their order are in [ROADMAP.md](ROADMAP.md).

This file holds the current plan. Work that changes the plan changes this file in the same pull request.

## In short

- Checks come first, then one small control loop, then the other modules. Each milestone gives other projects something that they can use.
- A project takes one part at a time, for the place where it loses most work, and keeps it only if its own numbers improve.
- Python's standard library is enough for the core. There is no agent framework in it, because the loop is what this project designs.
- agent-verifier judges rules. The engine runs only a project's own tests, compilers and schemas.
- No vendor is built in, and results are compared on models from two labs.
- The first field is changing and fixing code in a repository, because tests and compilers can prove the result there.

## Where a project gains

| Where work is lost | Part to try | Works with | Ready in |
| --- | --- | --- | --- |
| Faults found after a merge or a release | `check` | Any agent, and CI | Milestone 0 |
| Many review rounds | `check` before each review, then diagnosis of what failed | Any agent | Milestones 0 and 2 |
| Nobody knows how well an agent or a model does | Benchmark runner, with planted faults | Any agent | Milestone 0 |
| Runs that loop or overspend | Limits on each run | A loop that uses the call points | Milestone 1 |
| Simple work done by a costly model | Model routing: cheap first, deeper when a check fails | A loop that uses the call points | Milestone 2 |
| Rules missed or repeated | `rank`, to pick the rules that fit a message | Any agent | Milestone 3 |
| Guesses that turn out wrong | Open questions, settled by reading before acting | A loop that uses the call points | Milestone 3 |
| Long sessions that cost much or lose the thread | Token budget, and context rebuilt at each step | A loop that lets the engine build the prompt | Milestone 3 |
| Stuck on work with many steps | Task graph, and search with undo | The engine's own loop | Milestone 4 |
| Work lost between one agent and the next | Handoff briefs | Any agent | Milestone 5 |
| The same mistake in a later session | [agent-memory](https://github.com/Level5Factory/agent-memory) | Any agent | Its phase 1 |

An agent whose loop can't be changed can still hand the engine a whole task and get the result back.

## How a project tries a part

1. **Measure first.** The `measure` command reads the last 20 merged pull requests, and `tools/look_back.py --days 30` those of the last 30 days. Both need no model, and ask only GitHub. If what the part is meant to prevent hardly ever happens, there is nothing to win, and the trial ends here.
2. **Pick one part and one measure**, and write down how much better it has to get.
3. **Take turns.** Do 20 tasks with the part and 20 without it, with the same agent and model, or stop after four weeks.
4. **Keep, change or drop.** If the chosen measure doesn't improve enough, or another one gets worse, the part is switched off. A part that is off makes no files and no calls.

A trial of the engine or of agent-memory takes its measure from this list, so that results can be put side by side. Beside each count stands another one that shows whether the problem has only moved. Only numbers leave the project.

| Count | Told by | Look at this too |
| --- | --- | --- |
| Pull requests in which a check failed at the first push | [`tools/look_back.py`](../tools/look_back.py) | Checks that were skipped or taken out |
| Review rounds before a merge | `measure` | Later fixes: a lax review has few rounds too |
| The same check failing again | `measure` | Checks that were skipped or taken out |
| Later fixes and reverts | `measure` | Review rounds, and cost |
| Comments by people, as far as they are on GitHub | `measure` | Comments that were made elsewhere |
| Questions to a person that were asked again | The project's own agent, by hand | Work that went on with a decision that no longer held |
| Decisions that were broken | The project's own agent, by hand | How many decisions were recorded |
| Recorded failures that happened again | The project's own agent, by hand | How many failures were recorded |
| Tokens and cost for each finished task | `usage`, for calls through the engine | Later fixes |

`measure --compare` tells the counts of both groups. `look_back.py` doesn't know the groups, but it names each pull request that failed at its first push and each one of which that is not known, so the shares can be worked out by hand.

**Asked again** is a question to a person whose answer was written down before, if those words alone decide it and the reasons still hold. What needs a yes each time, such as a release or a payment, is never one. A decision counts once, whatever reminders follow, and a case in doubt is counted as unclear. So the project reports three numbers: asked, asked again and unclear.

Twenty tasks each way show only a large change, so smaller gains are tested on the benchmark. Impressions don't count: in [METR's 2025 trial](https://metr.org/blog/2026-02-24-uplift-update/) tasks took 19% longer with AI, and METR found that people's own estimates can be quite unreliable.

## Use from other projects

A project installs a tagged version, adds one settings file, and can start. Nothing about any project is built into the engine.

| Way in | Who it is for | Where it runs |
| --- | --- | --- |
| Python library | Projects on Python 3.11 or later | In the project's environment |
| Call points in the library | An existing agent loop or router, which calls only the points it wants | Inside that loop |
| Command line, with JSON in and out | Scripts, CI, and projects in any language | In its own environment |
| MCP server, which offers the checks | Any agent that speaks MCP | In its own environment |

- **Settings:** `cognition.toml` names the commands that prove the work, the tools and paths allowed, the limits, the models, and what needs approval. Each module has its own switch. A second file, `agent-policy.toml`, lists the vendors that may receive the project's data, and agent-memory reads it too.
- **Versions:** semantic versions, tagged by the shared release action. Before 1.0 a minor version may change the interface, so projects pin the minor version.
- **Installing:** from a pinned Git tag, starting with v0.1.0. PyPI follows in milestone 5; the name `agent-cognition` was free there on 22 December 2026.
- **Privacy:** logs stay in the project's own folder and out of Git, with secrets removed. Nothing is sent anywhere except to the vendors on the project's list and, once a project connects it, to its own memory in a private repository. No detail from a private project goes into this public repository.
- **Same approach as agent-memory:** both packages use the same ways in, versions and tags, so a project learns them once.

### What projects need

Projects that may use the engine were asked what they need. Two answers are firm rules, and the others are suggestions.

| Need | How the plan meets it |
| --- | --- |
| Checks usable alone | A `check` command in v0.1.0, with JSON and clear exit codes. It needs no model and no key |
| Deterministic checks decide | No model can overrule a failed check, and "not checked" is never a pass |
| No service to keep running, and no tie to Python | A command that starts and ends, with its records published as JSON Schema |
| Limits on each run | Caps on cost, tokens and time, with a warning at 80% and a stop at 100%; the cost is reported |
| Tools and paths by role, read-only by default | Set per role in the settings file; the current step and role are passed to each tool |
| Choosing the instructions that fit a message | A `rank` command that returns ids and scores, locally and without a model |
| Windows, and Python 3.11 to 3.13 | Tested on Linux and Windows for every change |
| Confidential work stays confidential (firm) | One local log per project, and nothing passes between projects. A project can keep content out of its log, and gives up replay. Nothing goes to a model until the project lists its vendor and the paths it may read |
| Permissive licences only (firm) | Checked for every dependency |

## Working with agent-memory

agent-cognition owns everything inside one live run, and agent-memory everything that outlives it. The engine calls agent-memory in five ways, and never the reverse:

| Call | When | Rule |
| --- | --- | --- |
| `recall` | At the start of a step, and for a handoff brief | The engine sets the token budget and names the vendor that will read the result; memory ranks, packs, and leaves out what that vendor may not see |
| `get` | When it needs one decision, or an agent's past results | Exact key. An assumed entry is treated as an open question |
| `preflight` | Before an action | Local and under 10 ms; a learned rule can only make the engine more careful |
| `record` | As events happen, with a mark when a task closes | Never blocks the run; a person's decision is marked as theirs, not the agent's |
| `feedback` | After a step | Says which memories were used and how the step ended |

Four points keep the two from overlapping:

- **Working memory:** the engine decides what is in the active context. Memory keeps the scratchpad interface, and the engine's live state fills it, so there is one live copy.
- **Conflicts:** what the engine observes now wins over a stored belief for that run. Memory receives it as evidence.
- **Failures:** the engine finds the cause within a run. Memory turns causes that recur across runs into rules.
- **Skills:** memory stores and promotes them. The engine runs them as typed tools in its sandbox.

If memory is slow, fails or is switched off, the run continues under the engine's own rules. The gap is logged, and never counts as an approval.

## Project knowledge in the Open Knowledge Format

The [Open Knowledge Format](https://github.com/open-knowledge-format/open-knowledge-format/blob/main/SPEC.md) (OKF) is an open specification for knowledge that people and agents can both read: a folder of Markdown files, each with a few fields at its top. agent-memory writes its record in it. The engine reads it, version 0.3, so a project can keep its rules and facts in one place for every vendor's agent, with or without agent-memory.

| Where | What the engine does | Package |
| --- | --- | --- |
| Rules and knowledge for a step | Loads only the entries whose `type` and `tags` fit the step. A `deprecated` one is passed over for the one that replaced it. One that is past its `stale_after` date, still a `draft`, or of an unknown status becomes an open question instead of a fact | C20, C22 |
| A handoff brief | Copies each fact with its `type`, `status`, `sources`, `generated` and `verified`, so the receiver sees where it came from and who confirmed it | C26 |
| Numbers with one approved way to compute them | Nothing at first. OKF can hold such a computation, and the sandbox could run it with the agent's values, once a project needs it | C10 |
| Checking the folder itself | Nothing of its own. OKF has validators, and `check` can run one like any other command | C4 |

- **An entry never makes itself a rule.** The settings file names the folders to read, and which of them hold rules. Everything else in them is data, whatever its `type` says.
- **Trust is a hint, not a permission.** An entry that a person confirmed ranks higher, and still allows nothing.
- **No YAML library in the core.** The engine reads plain words and values written as JSON, which is how agent-memory writes them. It reports each line that it can't read, and never guesses; an optional extra reads all of YAML. Both packages are tested with the same sample files, and neither imports the other.
- **The event log stays as it is.** OKF is for knowledge that people read, and a log of every step is not that.
- **OKF tools don't know `agent-policy.toml`.** So the engine leaves out what the vendor of the model may not see before it hands anything on.
- **It is not at 1.0 yet**, so a new version may break the old one. All of it stays in one module.

## Any vendor's AI

The core names no vendor, and nothing in it needs Claude or Claude Code. This matters for quality too. In a [study of 66 pairings](https://arxiv.org/pdf/2610.00917), Claude scored 7.9 points above GPT in one harness and 30.2 points below it in another. So results are kept per model, and a module can be on for one model and off for another.

The first four rows are design constraints of the specification. The fifth, about caches, is [the next section](#prompts-that-a-server-can-keep).

| Rule | How | Shown by |
| --- | --- | --- |
| Plain text only | One chat call, text in and text out. No vendor's tool calling, memory or hidden reasoning. Two small adapters: the chat completions format, which [Gemini](https://docs.cloud.google.com/vertex-ai/generative-ai/docs/migrate/openai/overview) and [Ollama](https://docs.ollama.com/api/openai-compatibility) also accept, and Claude's own API, because Anthropic calls its chat completions layer [a tool for testing](https://platform.claude.com/docs/en/cli-sdks-libraries/libraries/openai-sdk.md) | The whole loop passes with a stand-in model that returns only text |
| Prompts that fit the model | Three tiers: small, standard and frontier. A small model gets short prompts, an example, flat fields and one action at a time. The settings name the tier, or a short `probe` measures it; the model's name alone never does | The same tasks, run on a deep and a small model |
| Small footprint | Python's standard library, one process and plain files. Adapters are optional | A test that the core imports nothing else and leaves no process running |
| Works inside any agent loop | Five call points: before and after a model call, before and after an action, and before "done". Small adapters connect the hooks of Claude Code, Codex, Gemini CLI and Cursor | Recorded hook messages from each agent, replayed in the tests |
| Hooks can fail | In [Claude Code, Codex and Cursor](https://www.developersdigest.tech/blog/coding-agent-hooks-fail-open-vs-fail-closed-2026) a crashed hook lets the action through by default. So a hook is an early warning, and the check before a merge decides | A broken hook never turns into a pass |
| One set of instructions | Written in `AGENTS.md`. Claude Code [reads it too](https://infoworld.com/article/4224410/claude-code-now-also-accepts-instructions-in-openais-agents-md-format.html) where there is no `CLAUDE.md` | No instruction names one vendor's tool |
| Known author | Each record names the agent, the vendor and the model. No output is trusted more because of who made it | Results reported per model |
| Data goes only where allowed | `agent-policy.toml` lists the vendors that may receive a project's data. With no list, no hosted model is called | A call to a vendor that isn't listed is refused |

The list prevents mistakes. It can't stop a dishonest agent, because a caller names its own vendor.

## Prompts that a server can keep

A model reads its whole prompt again at every step. Many servers keep what they have read. When a new prompt begins the same way, Anthropic and OpenAI charge 2.5% to 10% of the price for that part on their current models, and a server on your own machine saves the time. So the order of a prompt matters as much as its length.

**How far a prompt has to be the same** differs by vendor. The strictest rule decides, so that one design suits all:

| Server | Finds a beginning again | Has to be asked | Charges more to keep it |
| --- | --- | --- | --- |
| [Claude](https://platform.claude.com/docs/en/build-with-claude/prompt-caching) | At the end of a block or message, from 512 to 4,096 tokens on | Yes, `cache_control` | 25% for five minutes, 100% for an hour |
| [GPT from 5.6 on](https://developers.openai.com/api/docs/guides/prompt-caching) | At the end of what the user said, from 1,024 tokens on | No | 25% |
| [Gemini](https://ai.google.dev/gemini-api/docs/caching) | From 2,048 or 4,096 tokens on; the page does not say where | No | Not said on that page |
| [Grok](https://docs.grok.com/developers/advanced-api-usage/prompt-caching/best-practices) | Up to the first message that changed | It wants a name for the conversation | Not said on that page |
| [DeepSeek](https://api-docs.deepseek.com/guides/kv_cache) | At the end of an earlier prompt or answer | No | Not said on that page |

**The order of a prompt** follows from that:

1. The engine's rules, and how to answer with the list of tools. They are the same for every run of a role.
2. What agent-memory gives at the start, and the project's rules that always apply. They are read once, and stay as they are for the whole run.
3. The goal.
4. What the model said and what came of it, step after step. Whatever is new goes into the newest message: an outcome, a limit that is near, a rule that the next step needs, a memory that was looked up. Nothing before it is changed, not even to correct it; the correction is added.

**Four modules want to change the beginning.** Each may do so only where that pays off. The numbers are for a conversation of 40,000 tokens, with 1,000 new ones and 300 written at each step, at the prices of Claude Opus 5.6 on 22 December 2026: a million tokens cost $4 to read, $0.20 from the cache, $5 to put there and $20 to write.

| Wish | What it costs | So |
| --- | --- | --- |
| Pack the working memory anew at each step (module 2) | Reading 40,000 kept tokens costs $0.008. Reading only 2,000 fresh ones costs the same | The conversation grows until its room is used, and is then cut to half at once. The room depends on the model, because small ones lose the thread sooner |
| Load a rule only for the step that needs it (module 2) | At the top it would make the server read all of it anew, for $0.20. At the end it costs what the rule itself costs | A rule goes into the newest message, and stays there. It isn't given again while it can still be seen |
| Send an easy step to a cheaper model (module 6) | A cache belongs to one model. The step costs $0.019 on Opus. On Sonnet 5.6, at half of the price for each token, it costs $0.106, because Sonnet has to read everything first. On Haiku 5.5, at a fortieth, it costs $0.005 | The engine works out both from the prices in the settings, and for as many steps as the switch will last. A cheaper model mostly gets a short brief of its own, not the conversation |
| Give a long tool loop a context of its own (module 2) | It starts without a cache, but it is short, and only its summary comes back | This fits well: the main conversation stays as it is |

**What shows that it works:** each call has its cached, kept and other tokens in the log, with the cost, and so has each run and each agent in the benchmark. A test fails if anything before the newest message changes between two steps. Whether a cheaper prompt also solves as many tasks is measured like everything else.

**It is measured on every change, for every module.** `bench/prompts.toml` holds how many characters the engine adds to a prompt at the start and at each step, and which share of a prompt is the same as in the call before. A test measures them without a model on every pull request. A module that adds something to a prompt adds a case of its own there. Whoever makes a number worse writes down what it buys. A better number is written down too, so it can only be given up on purpose.

**A shorter prompt has to solve as much.** So the benchmark counts what each solved task took, with the tries that failed. Texts of the engine are shortened only if the same tasks are still solved, and a longer one stays if it saves more steps than it costs.

A cache may forget at any time, and a short prompt is not kept at all. So nothing but the price and the time may depend on it.

## Design choices and evidence

The strongest evidence is against building too much: extra steps often cost more and improve nothing. So each module has to earn its place.

| Choice | Evidence |
| --- | --- |
| Every module can be switched off, and is measured that way | In Anthropic's support-desk test, a reviewer on every tool call [raised cost by about 89%](https://infoq.com/news/2026/12/anthropic-agent-harnesses) with no gain in accuracy |
| A small loop of its own, without an agent framework | A working coding agent [fits in 131 lines](https://www.oreilly.com/radar/stop-overengineering-your-agent-harness/) of Python |
| Actions are asked for as text, not through a vendor's tool calling | Over 14 models, text scored [62.3% against 47.4%](https://arxiv.org/abs/2607.03953) for structured calls. Small models gained most; some frontier models gained little or lost, so each tier is measured |
| The parser repairs format only and logs each repair; a clearer contract comes before a cleverer parser | For one small model, adding a single required field cut broken calls [from 93% to 0%](https://neurips.cc/virtual/2026/171301), which beat silent repair |
| Open questions are settled before the first change | With details left out of the task, a coding agent solved [54.8% instead of 70.8%](https://www.alphaxiv.org/abs/2603.26233.md); an agent that asked about them got back to 69.4% |
| Doubt is measured from evidence: missing facts, failed checks, disagreement | Agents that succeeded 22% of the time [predicted 77%](https://arxiv.org/abs/2602.06948) |
| Results are checked by tools; the model's opinion of its own work does not count | Models [struggle to correct their reasoning](https://arxiv.org/abs/2310.01798) without outside feedback, and a 2024 position paper argues that planning also needs [outside verifiers](https://arxiv.org/abs/2402.01817) |
| A model from another lab reviews what tools can't check | One review each from two labs found [56.7% of planted errors, against 42.7%](https://arxiv.org/pdf/2610.01471) for two reviews by one model. A review from the other lab helped on documents and not on code, in a small study |
| A cheap model starts, and a deeper one takes over early if it struggles | On one coding benchmark a small model solved [55.6% for $17 and a frontier model 70.4% for $391](https://arxiv.org/pdf/2607.00053) |
| Search over several actions only when the engine is stuck, and within a budget | Search raised success [by 39.7% relative](https://arxiv.org/abs/2407.01476) on one web benchmark with a 2024 model; budget-aware search [beat baselines](https://arxiv.org/abs/2603.12634) given four times the resources |
| Diagnosis starts from rules and the full log, and may answer "unknown" | The best early method found the decisive failing step [14.2% of the time](https://arxiv.org/pdf/2505.00212); full logs [raise that to about 30%](https://aclanthology.org/2026.acl-long.912.pdf) |
| An agent gets only a few tries at a failure. Going on is compared with beginning anew, and a simple diagnosis goes into the loop only if it solves more there (C16) | Most models lost [60 to 80% of their skill at repair within two or three tries](https://arxiv.org/abs/2506.18403v2). Small models did better by [trying again without seeing what failed](https://arxiv.org/pdf/2607.26117). On 75 real bugs, no kind of note about the failure was [significantly better than a plain new attempt](https://arxiv.org/pdf/2610.41433) |
| A separate context only for long tool loops, returning a short summary | Useful summaries are [often 1,000 to 2,000 tokens](https://anthropic.com/engineering/effective-context-engineering-for-ai-agents); forced delegation [raised cost by about 55%](https://infoq.com/news/2026/12/anthropic-agent-harnesses) |
| A container with no network and no credentials first; stronger isolation as an option | A container shares the host's kernel. [gVisor or a microVM](https://fly.io/learn/firecracker-vs-gvisor/) is for code that may try to escape |

## The specification, item by item

All 21 items of the [specification](SPEC.md) are here. Each has a first version, and a planted fault that its test must catch.

| Spec item | First version | The test must show |
| --- | --- | --- |
| **1** Normalized ingestion | Readers for text, tool output, file diffs and event streams, each giving a short typed record | A malformed reply becomes a typed error and never enters the state |
| **1** Salience filtering | Ranks by change, error and link to the current step, and keeps a link to the original. Also usable alone, as the `rank` command | One error in 10,000 lines of output reaches the model, and the full output can still be opened |
| **1** Affordance mapping | A list of the actions possible now, with the limits and the conditions that must stay true | A file changed behind the agent's back is marked stale, and an action that is no longer possible isn't offered |
| **1** Untrusted input | Text from outside is marked as data, and permission comes only from settings or a person | An instruction hidden in a file is reported and not followed |
| **2** Working-memory budget | A token share for goal, limits, state, memory and tool output | A huge tool output never pushes out the goal |
| **2** Scoped sub-contexts | Long tool loops run in a context of their own and return a summary with evidence | No raw log line from the inner loop appears in the outer one |
| **2** Dynamic rule injection | Each step starts with only its own rules and schemas | The rule a step needs is present, and an unrelated one is absent |
| **3** Uncertainty quantification | Each step lists its facts, assumptions and unknowns. A fact needs a source, so the model's own confidence doesn't count | A planted missing prerequisite is listed before the first change |
| **3** Active information seeking | While a step depends on an open question, only reading, searching and asking are allowed, within the step limit | The agent reads the missing file before it edits, and stops looking at its limit |
| **4** Hierarchical decomposition | A task graph where every step has its own check; replanning touches only unfinished steps | A cycle, or a step without a check, is refused |
| **4** Mental rehearsal | Before a permanent action: the expected change, what else it touches and how it can fail. Approval is still needed | An action that reaches further than allowed is stopped before it runs |
| **4** Multi-path search and backtracking | Two to four candidates scored for gain, cost and risk, tried in a snapshot | The obvious path is a dead end, and the agent backs out without a trace and finds the other |
| **4** Budget and stop-loss guards | Hard caps on steps, tokens, cost, time, retries and repeats, then a person is asked | An endless loop stops within its limit |
| **5** Text-first contracts | One JSON block in Markdown. The parser repairs format, logs each repair, and asks again when the meaning is unclear | A reply with two possible meanings is asked for again and never run |
| **5** Deterministic offloading | Maths, parsing, validation and batch work run as scripts in a container with a time limit | A write outside the workspace and a network call both fail |
| **6** External verification | The project's own tests, compilers, linters and schemas, also usable alone as the `check` command; rules through agent-verifier | "Done" with a failing test is not done, and a test edited to pass is flagged |
| **6** Causal failure diagnosis | A simple one with four causes: bad assumption, missing context, tool fault, unknown. It is built for people, and for the comparison in C16. Only if it solves more there, the next attempt gets one new constraint from it | One planted fault of each kind gets the right cause |
| **6** Adaptive mode switching | A ladder: cheap model, deeper model, search, ask a person | Easy tasks stay on the first rung, and hard ones climb |
| **7** Capability and role modelling | A card for each agent: vendor, model, context limit, permissions and measured results | A task is never given to an agent that lacks the permission or the room for it |
| **7** Minimal handoff packets | Goal, verified facts, limits and expected output in one file. Memory is asked with the receiver's vendor in mind | A new agent finishes from the brief alone, and no internal note is in it |
| **7** Cross-agent verification | A model from another lab reviews what no tool can check. It can object, and never overrules a check | An error planted in a document, missed by the author's model, is found |

The plan adds six things that the specification does not mention: the event log, the label for what an action can change, the `measure` command, the benchmark, the trials in other projects, and shared state for agents that work at the same time.

## Measuring it

Every module is compared with the plain loop on the same tasks, for success and for cost, and separately for each model.

- **Development tasks:** 40, public, used every day while building.
- **Gate tasks:** 40, private, run only at a gate, so the engine isn't tuned to them.
- **Outside benchmark:** Terminal-Bench 4.1 in milestone 5. It has [66 tasks, and a separate set of 63 that need no GPU](https://snorkel.ai/blog/terminal-bench-4-1-hardens-the-verifiers-behind-the-scores/), and its runner [accepts a custom agent](https://mintlify.com/harbor-framework/harbor/guides/custom-agents). SWE-bench Verified is left out: OpenAI stopped using it after finding [flawed tests in 59.4% of the hard problems it audited](https://openai.com/index/why-we-no-longer-evaluate-swe-bench-verified/).

Each development or gate task is a small invented repository, an instruction and a hidden check. A quarter of them carry a planted fault: a stale file, a failing tool, a missing fact, bait for a loop, or an instruction hidden in tool output.

Each task runs three times per setup and model, which makes 120 runs for each model at a gate. That can show a difference of about 12 percentage points or more. If the gains are smaller, the benchmark needs more tasks.

## What is not proven yet

The table of [choices](#design-choices-and-evidence) names what others have found. What follows are assumptions about this engine. Each has a test, and a consequence if it is wrong.

| Assumption | What is known so far | How it is tested | If it is wrong |
| --- | --- | --- | --- |
| The modules solve more tasks together than the plain loop does | Nothing measured here. Published results [point both ways](#design-choices-and-evidence) | The gate at the end of each milestone | The module is off or gone |
| The development tasks tell something about real work | An opinion: they are small, and invented for this purpose | The outside benchmark in milestone 5, and the trials in projects | Other tasks take their place |
| Checks before a review save rounds of review | An opinion | `measure` in a project, 20 pull requests with them and 20 without | The guides stop recommending them for that |
| A diagnosis of the failure helps the next attempt | Nothing measured here. Published results are mixed: where one helped, [advice for another failure helped as much](https://arxiv.org/pdf/2611.06863) in a study with robots | The same tasks four ways, within the same budget: going on with the report of the checks, as now, or beginning anew from clean files with nothing, with that report, or with a diagnosis (C16) | The cheapest way that solves as many tasks stays, and the diagnosis is only for people |
| To begin with a cheap model costs less for each solved task | Published for [one benchmark](https://arxiv.org/pdf/2607.00053) | The development tasks, with the time and the cache counted too (C17) | The settings name one model |
| A memory helps an agent, and does no harm when it is out of date | Not known: no trial here was large enough to tell | The ten tasks with a memory, then a trial in a project | A project leaves it out |
| Fewer characters in a prompt mean lower cost | An opinion. It can be wrong between languages and models. And where a server keeps the beginning of a prompt, changing that can cost more than the characters that it saves | `usage` counts the tokens of real calls, and what came from a cache | The limits in `bench/prompts.toml` count tokens |

## How this project gets better

- **Facts, assumptions and opinions are told apart.** A fact names its source, or a test that anybody can run. What has neither is called an assumption or an opinion, and an assumption that a choice rests on goes into the table above.
- **A choice names the alternatives, and what decided between them.** If they could not be measured, it says so.
- **An experiment says before it starts** what it asks, what counts as success, and how many runs, how much money and how much time it may take. Then it ends, whatever it has shown. What it showed goes into this file, also if it was nothing.
- **The state of the art is looked up again** before a package of size M or L starts, and at the end of each milestone: what is new, and what speaks against the choices here. Where nothing published answers a question, an experiment here is to do so, with tasks and a method that others can repeat.
- **Each milestone ends with a look back** at the numbers below. The worst one gets one change, and only one, or nobody can tell what helped.
- **Rules that must never break are checked for every case**, not only for examples, where the cases can be counted: who may do what, which answer a report gives, and what a log holds after a crash. [`tests/test_every_case.py`](../tests/test_every_case.py) does that, and works out what is right in another way than the engine does. A model checker such as TLA+ is for the point where several agents change the same state (C36).
- **Work that brings nothing ends.** Two attempts at the same fault without something new are enough. Then the reason is looked for, or a person is asked. A review that finds only what is not in the way ends the work on a change.

| What should get better | Measure | Told by |
| --- | --- | --- |
| Quality | Solved tasks. Fixes and reverts after a merge | `bench`, `measure` |
| Reliability | Planted faults that are caught. Runs that break off, and answers that are "not checked" | The tests, `bench` and the log |
| Cost | Tokens and money for each solved task. How much of a prompt comes from a cache | `bench`, `usage` |
| Usefulness | Parts that a project keeps after its trial. Corrections by a person | The trials, `measure` |
| The work on the engine itself | Rounds of review for each pull request. The same check failing again | `measure` on this repository |

## Risks

| Risk | Response |
| --- | --- |
| Modules add cost and no gain | Gates against the plain loop; a module that doesn't pay is off or gone |
| Plain text costs more than a vendor's own tool calling on frontier models | Measured once in milestone 1, against a throwaway version that uses tool calling. If the gap is large, the owner decides whether the rule stays |
| Repairing a broken reply changes what the model meant | The parser repairs format only, logs each repair, and asks again when the meaning is unclear |
| A project's trial has too few tasks to show a small gain | The measure and the size of the gain are set before the start, and small gains are tested on the benchmark |
| The agent obeys an instruction hidden in a file, a web page or a memory | Such text is data. Permission comes only from the settings file or a person, and the sandbox has no network or credentials |
| The agent edits a test so that it passes | Changes to tests are flagged, and benchmark checks are hidden from the agent |
| Undo misses something, such as a sent message | Permanent actions are never part of a search, and need approval |
| agent-memory or agent-verifier isn't ready | Each sits behind an interface with a simple stand-in, so nothing before milestone 5 waits for them |
| Private project data reaches this public repository | Logs stay in the project, and all benchmark tasks are invented |
| Work on the engine goes round in circles, or polishes what nobody needs | Limits for each experiment, an end after two attempts without something new, and the numbers of the [table above](#how-this-project-gets-better) |
| The engine uses prompt-engineering to pick rules, and it has no licence file | Add `MIT OR Apache-2.0` there before C20 |

## Sources

The pages were opened on 22 December 2026, and those about trying again on 27 December.

- Research: [self-correction](https://arxiv.org/abs/2310.01798), [planning with outside verifiers](https://arxiv.org/abs/2402.01817), [tree search for agents](https://arxiv.org/abs/2407.01476), [budget-aware search](https://arxiv.org/abs/2603.12634), [failure attribution, 2025](https://arxiv.org/pdf/2505.00212), [failure attribution with full logs, 2026](https://aclanthology.org/2026.acl-long.912.pdf), [agent overconfidence](https://arxiv.org/abs/2602.06948), [skill at repair, try by try](https://arxiv.org/abs/2506.18403v2), [trying again against repairing](https://arxiv.org/pdf/2607.26117), [notes about a failure](https://arxiv.org/pdf/2610.41433), [what makes a new try succeed](https://arxiv.org/pdf/2611.06863), [how runs of coding agents fail](https://arxiv.org/pdf/2607.09510), [cognitive architectures for language agents](https://arxiv.org/abs/2309.02427)
- Practice: [context engineering](https://anthropic.com/engineering/effective-context-engineering-for-ai-agents), [harness design for long-running apps](https://anthropic.com/engineering/harness-design-long-running-apps), [harness anti-patterns](https://infoq.com/news/2026/12/anthropic-agent-harnesses), [agent framework comparison](https://pydantic.dev/articles/best-python-ai-agent-frameworks), [sandbox comparison](https://fly.io/learn/firecracker-vs-gvisor/)
- Any vendor: [model and harness pairings](https://arxiv.org/pdf/2610.00917), [text against structured tool calls](https://arxiv.org/abs/2607.03953), [silent repair by parsers](https://neurips.cc/virtual/2026/171301), [review by a second model](https://arxiv.org/pdf/2610.01471), [routing between models](https://arxiv.org/pdf/2607.00053), [asking or assuming](https://www.alphaxiv.org/abs/2603.26233.md), [hooks that fail open](https://www.developersdigest.tech/blog/coding-agent-hooks-fail-open-vs-fail-closed-2026)
