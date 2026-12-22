# What an agent can do in a project

Every action says beforehand what it can change. An agent may only look at first, and whoever starts it decides whether it may do more. No text that the agent reads can change that.

| Label | What it can change | Tools that the engine brings |
| --- | --- | --- |
| `nothing` | Nothing | `list`, `read` and `search` |
| `undoable` | Files of the project, which the engine can bring back | `write`, `replace` and `delete` |
| `permanent` | Something for good, such as a message that is sent or a package that is published | None. A command counts as this unless its settings say less |

## Take a change back

Before each action that can change something, the engine keeps a copy of the project's files. The outcome names the copy and the files that changed, and `box.undo(outcome.before)` brings them back.

- **Git keeps the copies**, in `.agent-cognition/undo.git`. The project need not use Git, and its own history is not touched. Without Git 2.28 or newer on the machine, nothing can be changed.
- **No copy, no change.** That also holds for a file in a repository inside the project, and if a file or folder can't be read. Open it, or name it in `.gitignore` before the first copy holds it.
- **The copies count only where they were made.** If `undo.git` came with a clone, or you copied or restored the whole project, or gave all its files other rights, nothing can be changed until you delete `undo.git`. The same holds if it belongs to another user, who could read what is in it.
- **All files go back, not only those of one action.** What you changed since then goes back too. The undo keeps a copy of that as well, and its entry in the log names it. If it can't keep something that would be lost, it changes nothing.
- **Give each agent a folder of its own**, such as a Git worktree. What others change at the same time counts as changed by the action, and goes back with it.
- **What `.gitignore` names is not covered**, nor is a repository inside the project or a folder such as `node_modules`. Only a file that `write`, `replace` or `delete` changes is kept in any case, from before its first change. An undo leaves the others as they are, also if `.gitignore` has changed since. So call a command `undoable` only if it changes no other files.
- **Files that the agent may not see are copied too**, such as `.env`, because a command can change them. The copies stay on this machine, and your own Git passes over them, whatever your `.gitignore` says. On Linux and macOS only you can open their folder. On Windows, see to its rights yourself.
- **Only files go back.** A message that was sent, or a row in a database, does not. On Windows, the files behind a junction go back too.
- **Private files stay private.** What was closed to others is closed again, also if it was deleted or made anew. Else a deleted file gets the rights of a new one. Only an administrator (root) can give a file back to the owner that it had. After an undo by anybody else, a file that Git had to make anew is theirs. The group can no longer read it if the file had another owner or group in between, if the group can't be set again, or if it had an access list on Linux. No program gets back the right to run as its owner. macOS and Windows have access lists that an undo doesn't bring back, so look after such files yourself.
- **Don't run it as root in a folder of somebody whom you don't trust.** The engine can't guard against what that user changes there at the same moment.
- **To free the space**, delete the folder `undo.git` between two runs.
- **If the engine was killed**, a file such as `index.lock` can stay in `undo.git`. Then each change fails and names it. Delete it once no Git works there any more.

## Give an agent your own commands

In `cognition.toml`:

```toml
[tools.changes]
description = "Shows the last ten changes of a file."
run = ["git", "log", "-n", "10", "--stat", "--", "{file}"]
takes = { file = "The file." }
changes = "nothing"
```

| Setting | Meaning |
| --- | --- |
| `description` | What the agent is told about it |
| `run` | The command, as a list. `{name}` stands for something that the agent fills in. If a command needs a word in braces of its own, put it in a script |
| `takes` | What each `{name}` is |
| `changes` | One of the three labels; `permanent` unless you set it. The engine can't check it, so say what is true at worst |
| `timeout` | Seconds until it is stopped; 600 unless you set it |
| `keep` | Variables that the command needs although they look like a secret |

- **No shell reads the command**, so nothing that an agent fills in can start a second one. An argument that begins with a `{name}` can't begin with a dash, or on Windows with a slash, because the command would take it for an option. Some programs also read options from a file that is given as `@file`, so look at what yours does.
- **A command sees every file that you can see**, also those that the agent can't reach. With `cat {file}`, an agent could read `.env`.
- **A command that runs files of the project can do whatever they say.** That includes its tests. An agent that may change files writes what such a command does, so the label is `permanent`, unless all of it happens in a container where nothing can be lost.
- **The program's own rules still count.** Never give an agent a command that runs whatever it is given, such as `sh -c {line}`, unless it is meant to do anything at all.
- **Secrets stay behind.** A command does not get the variables whose names hold KEY, TOKEN, SECRET, PASS, _PWD, CREDENTIAL, AUTH (but not AUTHOR) or COOKIE, or end in _PAT, or whose value is an address with a password in it.

## What an agent can't reach

- **Anything outside the folder**, also through a link. The engine does not even look at a path outside, or follow a link to another machine, because on Windows that alone would call the machine.
- **What decides over it:** `cognition.toml`, `agent-policy.toml`, `.git` and `.agent-cognition`.
- **Files that often hold secrets**, such as `.env`, private keys and what Terraform knows, and copies of them such as `.env~`. This goes by the name alone, so a secret in another file is seen.
- **What a link with such a name leads to**, if the link is at the top of the folder.
- **Files that its model's vendor may not see**, if [`paths`](MODELS.md#say-who-may-receive-the-projects-data) names those that it may.

`list` and `search` also leave out folders that others fill: those whose names begin with a dot, except `.github`, and `node_modules`, `__pycache__` and `venv`. An agent can still read a file in them by its name. If a file could not be searched, or a folder can't be opened, the agent is told which.

All this holds for the engine's own tools. A command of yours can open any file that you can, and what it prints is shown to the agent. Until the engine has a sandbox, run an agent that you don't trust in a container.

## In Python

```python
from pathlib import Path

from agent_cognition import actions, contract, events, models, policy, workspace

log = events.Writer(".agent-cognition/log.jsonl")
model = models.load(Path("cognition.toml"))["deep"]
vendors = policy.load(Path("agent-policy.toml"))
call = models.connect(model, vendors, log)

files = workspace.Workspace(Path("."), vendors[model.vendor].paths if model.vendor else None)
tools = [*actions.LOOKING, *actions.CHANGING, *actions.load(Path("cognition.toml"))]
box = actions.Toolbox(files, tools, allowed="undoable")

answer = contract.ask(call, "The test in tests/test_date.py fails. What do you do first?", box.contract(), log=log)
if answer.value is not None:
    outcome = box.act(box.action(answer.value), log)
    print(outcome.answer, outcome.text)
```

- **`outcome.before`** and **`outcome.after`** name the copies from before and after a change, and **`outcome.changed`** the files that differ.
- **`allowed`** is the most that the agent may change: `nothing` unless you set it. It is not even told about a tool that can do more.
- **An outcome is `done`, `failed` or `refused`.** Its text is meant for the agent, so that it can go on.
- **The log holds the action before it happens**, and its outcome afterwards. An undo is noted once it is done, so one that did not finish leaves no entry. The formats are published: [action](../src/agent_cognition/schemas/action.json), [outcome](../src/agent_cognition/schemas/outcome.json) and [undo](../src/agent_cognition/schemas/undo.json). The outcome names the number of its action. An action without an outcome may have happened or not.
- **The log holds private things too:** each text that the agent read or wrote, and what commands printed. So keep it out of Git and to yourself. The best place is `.agent-cognition`, because an undo takes back a log that is elsewhere in the project.
