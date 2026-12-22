# Specification: Lightweight, Model-Agnostic Agent Cognition Engine

What the engine must do. How it is built is in [PLAN.md](PLAN.md). Only the owner of this project changes what is written here.

## Objective
Design and implement a minimal, zero-dependency cognitive runtime that enables any LLM (across different providers, model sizes, and local or cloud endpoints) to perceive, simulate, plan, act, verify, coordinate, and self-correct across complex tasks.

## Scope

This engine is one of two components that work alone or together. The other is [agent-memory](https://github.com/Level5Factory/agent-memory), which has its own specification.

Rules for both:

- **Purpose:** Improve the work, output quality and memory of agentic projects, and be directly usable from their repositories.
- **Selective Adoption:** Each module can be switched on by itself. A project uses only what measurably adds value for it.
- **Any Vendor's AI:** Agents and models from any vendor can use both components.
- **Clear Boundary:** The engine owns state inside a live run. Memory owns what outlives the run. The engine works without memory.
- **Public Repositories:** Both repositories are public. Keep names, content and details of private projects out of them.
- **Build Order (engine):** Standalone checks first, then the control loop, then the other modules.

## Design Constraints (Lightweight & Cross-Lab)
- **Model-Agnostic Interface:** Communicate with underlying models strictly via standard stateless chat/completion primitives and plain JSON/Markdown text contracts—never rely on vendor-specific tool-calling quirks, proprietary memory APIs, or hidden reasoning tokens.
- **Capability-Adaptive Prompts:** Automatically adjust prompt complexity, schema strictness, and step granularity based on the active model's capability tier (e.g., frontier reasoning models vs. fast small models). Set the tier from configuration or a short probe, not from the model's name alone.
- **Minimal Footprint:** Keep the core runtime pure, single-process, and free of third-party dependencies (no heavy orchestration frameworks, mandatory external databases, or background daemons). Provider adapters and other extras are optional installs.
- **Prompt Caching:** Keep the beginning of a prompt identical from call to call, so that a server can read it from its cache: what is stable comes first, what is new comes last, and history is added to, not rewritten. Repack working memory, load rules and switch models only where that is worth more than the cache. A vendor's own cache controls belong in its adapter. Count what came from the cache, and what each run costs.
- **Token Efficiency:** Use tokens and caches sparingly in every module, and keep improving on it. Each change is measured against limits for what the engine adds to a prompt. Fewer tokens never justify solving fewer tasks.
- **Bring-Your-Own-Harness:** Expose clean hooks/call-backs so any existing agent loop, CLI, or multi-agent router can embed the cognitive engine as a thin middleware layer.

## Core Cognitive Modules

### 1. Perception & Environment Modeling
- **Normalized Ingestion:** Convert raw text, tool outputs, file diffs, and event streams into compact, structured state snapshots.
- **Salience Filtering:** Strip boilerplate and low-signal noise so small context windows only process meaningful state changes. Keep a reference to the original, so that nothing filtered out is lost.
- **Affordance Mapping:** Maintain a live list of valid actions, active constraints, and environmental invariants.
- **Untrusted Input:** Treat ingested text as data, never as instructions.

### 2. Attention & Context Routing
- **Strict Working-Memory Budget:** Pack only the active goal, immediate constraints, and top-ranked state slices into the prompt window.
- **Scoped Sub-Contexts:** Isolate noisy execution steps inside ephemeral sub-loops, returning only distilled summaries to the main planner.
- **Dynamic Rule Injection:** Load domain rules and schemas just-in-time for the current step rather than keeping static mega-prompts in context.

### 3. Epistemic Awareness & Curiosity
- **Uncertainty Quantification:** Require the agent to explicitly tag unknowns, missing prerequisites, and low-confidence assumptions before acting. Prefer evidence, such as missing facts, disagreement or failed checks, over the model's own confidence score.
- **Active Information Seeking:** Trigger targeted read-only discovery actions (search, inspect, clarify) whenever uncertainty exceeds a threshold, preventing premature guessing. Discovery counts against the step budget.

### 4. Executive Control, Planning & Mental Simulation
- **Hierarchical Decomposition:** Break macro-goals into a lightweight dependency graph of atomic, verifiable milestones.
- **Mental Rehearsal (Forward Rollout):** Predict expected state changes, blast radius, and failure modes *before* executing irreversible external actions. A prediction never replaces a required human approval.
- **Multi-Path Search & Backtracking:** Evaluate alternative action paths, prune low-utility branches, and revert cleanly when assumptions fail.
- **Budget & Stop-Loss Guards:** Enforce hard caps on steps, tokens, cost, retries, and loop repetition. Stop and escalate to a person when a cap is reached.

### 5. Action & Tool Grounding
- **Text-First Structured Contracts:** Use portable, self-healing JSON/Markdown output parsers that work reliably even on models without native structured-output APIs. Repair format only: an action whose meaning is unclear is rejected and asked for again, never guessed.
- **Deterministic Offloading:** Delegate math, parsing, validation, and batch transforms to local scripts/sandboxes instead of LLM token generation.

### 6. Metacognition & Self-Correction
- **External Deterministic Verification:** Gate step completion on objective checks (exit codes, schemas, tests, invariants) rather than LLM self-approval. A check that could not run is reported as "not checked", never as a pass.
- **Causal Failure Diagnosis:** Classify errors (bad assumption vs. missing context vs. tool fault) and inject targeted corrective constraints into the next attempt.
- **Adaptive Mode Switching:** Dynamically route simple steps to fast/cheap models and escalate high-uncertainty or failed steps to deeper reasoning models.

### 7. Multi-Agent & Social Cognition
- **Capability & Role Modelling:** Track the strengths, context limits, and tool permissions of peer agents across different model providers.
- **Minimal Handoff Packets:** Exchange self-contained, stateless task briefs (goal, verified facts, constraints, expected output contract) without leaking internal scratchpads.
- **Cross-Agent Verification:** Use heterogeneous models (e.g., planner from Lab A, verifier from Lab B) to catch correlated blind spots and hallucinations. A model's verdict can add an objection, but never override a failed or missing deterministic check.
