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
- **What `.gitignore` names is not covered**, nor is a repository inside the project or a folder such as `node_modules`. Only a file that `write`, `replace` or `delete` changes, or that a script can see, is kept in any case, from before its first change. An undo leaves the others as they are, also if `.gitignore` has changed since. So call a command `undoable` only if it changes no other files.
- **Files that the agent may not see are copied too**, such as `.env`, because a command can change them. The copies stay on this machine, and your own Git passes over them, whatever your `.gitignore` says. On Linux and macOS only you can open their folder. On Windows, see to its rights yourself.
- **Only files go back.** A folder that an undo leaves empty goes too, even if it was there before, because Git keeps no folders. A message that was sent, or a row in a database, does not. On Windows, the files behind a junction go back too.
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
- **Secrets stay behind.** A command does not get the variables whose names hold KEY, TOKEN, SECRET, PASS, _PWD, CREDENTIAL, AUTH (but not AUTHOR) or COOKIE, or end in _PAT, or whose value is an address with a password in it. The same holds for the [checks](../README.md#check-an-agents-work). That keeps a secret out of what is printed by accident. It does not stop a program that looks for one: it runs as the same user as the engine, and Linux shows such a program the variables of the engine too. Use a container or a virtual machine for an agent that you don't trust, with a key that can spend little.

## Let an agent write scripts

A model is bad at exact work, such as adding up a thousand numbers. A script is not. This lets an agent write one, which runs in a container of [Docker](https://docs.docker.com/engine/) or [Podman](https://podman.io):

```toml
[scripts.python]
description = "Runs a script in Python 3.13, with its standard library."
image = "python:3.13-slim"
run = ["python", "-"]
```

| Setting | Meaning |
| --- | --- |
| `description` | What the agent is told about it. The engine adds what follows from the other settings |
| `image` | An image that is on this machine. The engine never downloads one, so run `docker pull python:3.13-slim` once |
| `run` | The command that reads the script from its input |
| `changes` | `nothing` unless you set `undoable`. Then the changes of a script that ends well are kept |
| `timeout` | Seconds until it is stopped; 60 unless you set it |
| `memory` | The most that it may use, such as `512m`; `1g` unless you set it |
| `program` | `docker` unless you set `podman` |

- **There is no network in the container**, no key and none of your environment variables.
- **It works on a copy** of the files that the agent may see, so files with secrets are not there. The copy may have 200 MB. Folders such as `node_modules` are left out.
- **Changes come back only by the rules for an agent.** If one of them is not allowed, such as a new `cognition.toml` or a link, none is kept. What a script writes to a folder that `list` leaves out, such as `__pycache__`, is not kept either, and the agent is told. Nor are the rights of a file.
- **Only files come back.** An empty folder that a script makes does not, and a folder that it empties or deletes stays as an empty one.
- **A script does not overwrite what others did meanwhile.** If somebody else changed a file while it ran, and it changed that file too, none of its changes is kept.
- **It never runs as root.** It runs as you, or as a user without rights (number 65534) if you are root or on Windows. In Docker's rootless mode a script can only look, because its user there is not you; use Podman instead.
- **A script whose time is over is stopped**, and its container is removed. If Docker or Podman does not do that within 30 seconds, the agent is told the container's name, because it may still run. The copy of the files then stays too, in a folder of that name among the temporary files of your system.
- **A container shares the kernel of your machine.** That stops mistakes and most attacks, but not every one. For code that you expect to attack you, set up [gVisor](https://gvisor.dev) as Docker's runtime.
- **Disk space is not limited**, except by the time that a script has. But if it leaves more than 200 MB, or more than 100,000 new files and folders, none of its changes is kept.
- **A project with a repository inside it** can have scripts that change nothing, but no others.
- **A script does not see a link to a folder**, and can't write through one, because no copy might hold what it changes there.

## Give each agent a role

An agent that reviews needs to change nothing, and one that repairs code should not change the tests that judge it. In `cognition.toml`:

```toml
[roles.reviewer]
tools = ["list", "read", "search", "changes"]

[roles.builder]
allowed = "undoable"
asks = "permanent"
paths = ["src/**", "tests/**", "docs/**"]
change = ["src/**", "docs/**"]
```

| Setting | Meaning | Unless you set it |
| --- | --- | --- |
| `tools` | The tools that it has, by name | All that its program gives it |
| `allowed` | The label of the most that it may do at once | `nothing` |
| `asks` | The label of the most that it may do after a person has approved the action | The same as `allowed` |
| `paths` | The files that it may see, as patterns: `*` is any name, and `**` any number of folders | All |
| `change` | The files that it may change, among those that it sees | All that it sees |

- **A command keeps to `change` too.** If one that is `undoable` changes another file, the rules of the project, or a file that may hold a secret, all its changes are taken back, and the agent is told why. The same happens if the engine can't tell what it changed. This covers what [an undo](#take-a-change-back) covers.
- **A `permanent` command does not keep to it.** What it did for good can't be taken back, so its files stay as they are. The outcome lists them.
- **What you change while an `undoable` command runs goes back with its changes**, because nobody can tell whose change it was. It is not lost: the `detail` of the outcome names the files, and the copy that holds them as they were. `box.undo` with this copy brings them back.
- **If the changes can't be taken back**, for example because a file can't be read any more, they stay. The action counts as failed, and the outcome says so. Look at the files yourself then.
- **For scripts and the engine's own tools nothing is taken back.** They look at `change` before they write a file, so a change elsewhere is somebody else's. If you write a tool in Python that changes files only through the `Workspace` that it is given, say so with `obeys=True`.
- **`paths` holds for the engine's own tools and for scripts.** A command can open every file, and shows what it prints. It can also change a file that only the vendor may not see, if the role doesn't forbid it.
- **A role never widens anything.** What a vendor may not see, and what no agent can reach, stays out of reach.

## What an agent can't reach

- **Anything outside the folder**, also through a link. `list` names such a link, but nothing behind it. The engine does not even look at a path outside, or follow a link to another machine, because on Windows that alone would call the machine.
- **What decides over it:** `cognition.toml`, `agent-policy.toml`, `.git`, `.agent-cognition`, and the files that `agent-cognition run` is given as `--settings` and `--log`.
- **Files that often hold secrets**, such as `.env`, private keys and what Terraform knows, and copies of them such as `.env~`. This goes by the name alone, so a secret in another file is seen.
- **What a link with such a name leads to**, if the link is at the top of the folder.
- **A file below more than 100 folders.** `list` and `search` leave it out.
- **Files that its model's vendor may not see**, if [`paths`](MODELS.md#say-who-may-receive-the-projects-data) names those that it may.

`list` and `search` also leave out folders that others fill: those whose names begin with a dot, except `.github`, and `node_modules`, `__pycache__` and `venv`. An agent can still read a file in them by its name. If a file could not be searched, or a folder can't be opened, the agent is told which.

All this holds for the engine's own tools. A command of yours can open any file that you can, and what it prints is shown to the agent. For an agent that you don't trust, prefer scripts to commands.

## In Python

```python
from pathlib import Path

from agent_cognition import actions, contract, events, models, policy, roles, sandbox, workspace

log = events.Writer(".agent-cognition/log.jsonl")
model = models.load(Path("cognition.toml"))["deep"]
vendors = policy.load(Path("agent-policy.toml"))
call = models.connect(model, vendors, log)

files = workspace.Workspace(Path("."), vendors[model.vendor].paths if model.vendor else None)
settings = Path("cognition.toml")
tools = [*actions.LOOKING, *actions.CHANGING, *actions.load(settings), *sandbox.load(settings)]


def approve(action):
    print(action.tool, dict(action.arguments))
    return actions.Approval(input("Do it? Type yes: ") == "yes", by="Ana")


box = roles.load(settings)["builder"].toolbox(files, tools, approve)

answer = contract.ask(call, "The test in tests/test_date.py fails. What do you do first?", box.contract(), log=log)
if answer.value is not None:
    outcome = box.act(box.action(answer.value), log)
    print(outcome.answer, outcome.text)
```

- **`outcome.before`** and **`outcome.after`** name the copies from before and after a change, and **`outcome.changed`** the files that differ.
- **`approve`** asks a person, and its answer is in the log, in a [published format](../src/agent_cognition/schemas/approval.json). The agent is told a no and its reason, but not who said it. Without it nobody can be asked, and the agent is not even told about a tool that needs it. Never let a model give this answer.
- **Without roles**, `actions.Toolbox(files, tools, allowed="undoable")` does the same for all files. `allowed` is `nothing` unless you set it.
- **An outcome is `done`, `failed` or `refused`.** Its text is meant for the agent, so that it can go on.
- **The log holds the action before it happens**, and its outcome afterwards. An undo is noted once it is done, so one that did not finish leaves no entry. The formats are published: [action](../src/agent_cognition/schemas/action.json), [outcome](../src/agent_cognition/schemas/outcome.json) and [undo](../src/agent_cognition/schemas/undo.json). The outcome names the number of its action. Its `detail` is for you alone: it can name a file that the agent may not see. An action without an outcome may have happened or not.
- **The log holds private things too:** each text that the agent read or wrote, and what commands printed. So keep it out of Git and to yourself. On Linux and macOS only you can open a log that the engine makes. The best place is `.agent-cognition`. An undo takes back a log that is elsewhere in the project, and then ends with an error, because such a log can't be added to any more. The files are back all the same.
