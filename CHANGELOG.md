# Changelog

Before 1.0 a minor version may change the interface, so pin the minor version.

## 0.1.21

- `agent-cognition bench --cost 5` begins no other try once those in the log cost that much together. With `--try-cost` you say what one try can cost: that much has to be left, and a try that doesn't tell its cost counts as this much.
- An agent hears of the limit on failures in a row at the latest when one is left. When a run stops because its actions brought nothing new, the reason says so.
- The log of the benchmark holds each try from before it begins, as [bench-try.json](src/agent_cognition/schemas/bench-try.json) says. So one that was cut off is known, and counts for the limit.

## 0.1.20

- A run also ends when its agent goes round in circles without doing exactly the same: an action that shows only what was shown before, and leaves the files as they were before, counts as a failure in a row. `docs/LIMITS.md` says when an action brings something new.
- `agent-cognition run` also says so if a new attempt begins as soon as a run goes on.

## 0.1.19

- `agent-cognition run` can begin anew when an attempt has failed: the files go back, and the model doesn't see what it said before. `[attempts]` in `cognition.toml` sets how often, after how many failed checks, and what the next attempt is told. Without it, the model goes on as before. What decides over the agent, such as `cognition.toml`, does not go back.
- The result of a run says how many attempts were begun.

## 0.1.18

- **Fixed:** a run no longer ends as "reached" if a check failed and then could not run any more, such as because the agent had removed the command. Such a run did say that it could not be checked, and its exit code was 2, but the failure was not mentioned. Now the check has to pass, or the agent says that the goal is not reached, or a limit ends the run.

## 0.1.17

- **Changed:** a check no longer gets the environment variables that look like a secret, such as `SOME_API_KEY`. It runs what an agent wrote, and what a failing check prints was shown to the model and kept in the log. If a check needs such a variable, name it with `keep`, as for a command: `keep = ["DATABASE_URL"]`. **Look for tests that are skipped without their variable** before you update: they are skipped now, and the check still passes.
- `agent-cognition run` doesn't begin if commands and checks would get the key of its model, because nothing about its variable says that it holds a secret. Use a name that ends in `_KEY`.
- `agent-cognition bench` keeps such variables from the hidden check too.

## 0.1.16

- `agent-cognition bench` shows whether a memory helps. A task can name a folder with what its project knows from before, and only an agent with `{memory}` in its command gets it.
- The repository holds ten such tasks in `bench/memory`: what a person decided, what was tried and failed, and what no longer holds.
- If `agent-cognition measure` refuses a name for `--leave-out`, it also says on how many pull requests it is not known which checks ran.

## 0.1.15

- `agent-cognition measure` takes `--branch` to count for another branch than the default one, and `--leave-out` for a check whose failures don't count, such as a review that is a check too.
- `agent-cognition usage` no longer calls a sum unknown because of one call that lacks it. It shows what the others took, with a `+` behind it, and `--json` has that in `partly`. It also says if a crash has cut off some events of the log.
- `agent-cognition hook` no longer says that an agent ended its turn outside of its project, if `--settings` holds a full path into a part of a project without Git.

## 0.1.14

- `agent-cognition usage` counts from the log what the calls of models took, for each run, day or model: tokens, what came from a server's cache, and cost. It tells if a server could have kept much more of what it read.
- `agent-cognition hook` runs the checks again in the next turn if a file changed while they ran.
- If another agent has started Codex and `CLAUDE_PROJECT_DIR` names that agent's project, `agent-cognition hook` runs the checks of that project, and none if Codex works outside of it.
- `agent-cognition hook` tells you now also in a project without Git if an agent ended its turn outside of it.

## 0.1.13

- `agent-cognition hook` runs the checks whenever Claude Code, Codex, Gemini CLI or Cursor ends its turn, and sends the agent back to work if one fails, three times at most.

## 0.1.12

- `agent-cognition mcp` offers the checks as a tool to every agent that speaks the Model Context Protocol, in the revision 2026-07-28 and in those before it that begin with a handshake.
- `agent-cognition check --stdin` reads the settings from the input, so that nobody can change them meanwhile.
- A part that you wrote is asked before the checks run a command too, as the `permanent` action `points.CHECKS`. In a loop of your own, `Proof` needs the `box` for that.
- If a run is cut off while the checks run, the log says that they had begun. So it is known that they may have changed tests.

## 0.1.11

- `agent-cognition run` runs the project's checks when the model says that the goal is reached, and lets it go on if one fails. They run what the agent wrote, so its role must allow what is `permanent`, or a person is asked. `--unproven` leaves them out. If something could not be checked, the exit code is 2.
- The end of a run names the tests from before the run that it has changed or removed, because a check proves less if it runs them.
- `proof.Proof` and `proof.ChangedTests` do the same in an agent loop of your own.
- A run goes on with another role only if that one may use each tool that was used. The log says each time with which model, role, limits and context it goes on.
- A run that was cut off in a very long action no longer sends more than the model can read, and neither does one that reads a file full of backticks.

## 0.1.10

- `agent-cognition run` gives a goal to any model, which works on it one action at a time until it is reached or a limit ends the run. A run that was stopped or cut off can go on, also with another model, if that one may see the same files and has the same tools.
- `points.Points` gives any other agent loop the same: it is asked before and after a call of the model, before and after an action, and before the agent is done.
- The conversation of a run only grows at its end, so a server can read the rest from its cache. The result tells how many tokens came from there.
- `agent-cognition bench` tells how many of the tokens that an agent's model read came from a cache, if the agent says so, and what each solved task took in money and tokens.
- A model whose answer can't be used is told what is wrong, and no longer the whole format again, which it can still see.
- A model's settings can name its `window`, the most tokens that it can read and write at once.
- `list` shows an agent what files there are if it asked for a name that no file has.
- `agent-cognition bench` takes `gave_up` for an agent: the exit codes with which it says that it could not do the task. Such a try counts as not solved, also if nothing was changed.

## 0.1.9

- `cognition.toml` can give each agent a role under `[roles.NAME]`: its tools, the files that it may see and change, how much it may do at once, and what needs a person's approval.
- `Toolbox` asks a person through `approve`, and the log keeps the answer.
- If a command that counts as `undoable` changes the project's rules, a file that may hold a secret, or one that its role may not change, all its changes are taken back. So they are if nobody can tell what it changed, which left them in place before. The outcome names the copy that holds what was there. The same goes for a `Tool` of your own, unless it says with `obeys` that it changes files only through its workspace.
- `Workspace.only` takes the place of the attribute `paths`, and `Workspace.sees_all` tells whether there are any such limits.
- In a run without actions, an answer that can be used ends a row of failures. And if nobody can tell what an action changed, the same action is not refused as a repeat.

## 0.1.8

- `governor.Governor` keeps a run within limits on steps, tokens, cost, time and failures in a row, which `cognition.toml` sets under `[limits]`. It counts from the log, so a run that goes on after a crash keeps its limits.
- An action that was tried three times while no file changed is refused, and the agent is told why.
- With a `price` in a model's settings, the log tells what each call cost. It also tells the most that a model can have written, if its server didn't count or the answer was lost, and the limits go by that.
- On Linux and macOS, only you can open a new log. One that is there already keeps its rights.
- A `Writer` shows each event to those who `watch`, and `Toolbox` takes `guards`, which can refuse an action.
- A script can't make a file in a folder that nobody can list, because an undo could not take it away.

## 0.1.7

- `sandbox.load` lets an agent write scripts of the kinds that `cognition.toml` names under `[scripts.NAME]`. They run in a container of Docker or Podman, without a network and on a copy of the project's files.
- Two tools with one name are refused.
- `delete` takes a file of any size, because an undo brings it back.
- A path with more than 100 folders is refused, because some of Python's functions break on a thousand.
- `list` also names a link to a folder outside the project, but nothing behind it. On Windows, `list` and `search` no longer look where a link leads if that is another machine.
- If the files can't be copied, an agent that may see only some of them is no longer told which file it was. `Outcome.detail` tells the person who runs it.
- For tools of your own in Python: `Tool.files`, a function that gives the names of the files that a tool will change, takes the place of `Tool.paths`. Instead of `paths=["path"]`, write `files=lambda files, given: [files.place(given["path"])[1]]`. `Workspace.place` takes the place of `Workspace.name`, and gives the full path and the name.

## 0.1.6

- Before an action that can change files, the engine keeps a copy of them, and `Toolbox.undo` brings it back. An outcome names that copy and the files that changed. Git keeps the copies, apart from the project's own history.
- So such an action, also one that runs a command labelled `permanent`, now needs Git 2.28 or newer. It fails if a file or folder can't be read, unless `.gitignore` has always named it.
- A path with a name of more than 255 characters is refused, and copies such as `.env~~` count as files that often hold secrets.

## 0.1.5

- `actions.Toolbox` gives a model tools for the files of a project, and commands that `cognition.toml` names under `[tools.NAME]`. Each action is labelled by what it can change, and only looking is allowed at first.
- `workspace.Workspace` keeps an agent inside the project's folder, and away from its rules, its history and files that often hold secrets.
- A schema may list several kinds of object under `oneOf`. If a required constant tells them apart, only the problems of the kind that was meant are named.
- If an object holds a name that is not allowed, the problem tells which ones are.
- A busy server that names a time, and not a number of seconds, is asked again at that time. A model whose address has a host or port that can't exist is refused.
- The settings of a model are refused if its `extra` holds the field that `cache` names. Take it out of `extra`: the engine sets it.
- A key is taken out of what a server says about an error also if the server wrote some of its letters in another way.

## 0.1.4

- Models of any vendor can be called, through chat completions or Anthropic's Messages, without a vendor's package. `cognition.toml` names them, and no hosted model is called until `agent-policy.toml` lists its vendor.
- `agent-cognition probe` measures how much can be asked of a model at once: small, standard or frontier.
- `models.Scripted` stands in for a model in tests.
- A conversation that goes on is kept by its server between the calls, where the server can do that. The log tells how many tokens came from its cache, and how many were put there.
- What `agent-cognition answer --ask` prints now begins by saying that the model may think first, in a few lines.
- An answer is refused in two more cases in which it could be a part of other, damaged JSON.

## 0.1.3

- `agent-cognition answer` reads what a model says in plain text. It repairs the format, reports each repair, checks the result against a JSON Schema, and says what to tell the model if its answer can't be used.
- A check of the benchmark still gives an answer if the agent closed a folder or removed a file that the check needs to lay down.
- `agent-cognition measure` counts a commit status that failed also if it passed later on the same commit.
- The repository holds 40 development tasks in `bench/tasks`, ten of them with a planted fault.

## 0.1.2

- `agent-cognition bench` lets agents try tasks with a known answer, and counts what each one solves, costs and takes. Any agent that starts from a command line can be tried.
- `agent-cognition measure` counts a check that failed also if it passed when it was run again on the same commit. It sees reverts among the commits of a merge, leaves out those of other repositories, and no longer depends on two more settings of Git. If GitHub lists more than it can read, it says so.
- On Windows with Python 3.11, a check finds a program that is named by its path without its ending. A program that is only named by its name is no longer looked for in the current folder; write `./tool` for one that lies there.

## 0.1.1

- `agent-cognition measure` counts review rounds, repeated failures, comments by people, reverts and later fixes for the last merged pull requests on GitHub. It can compare those that carry a label with the others.

## 0.1.0

The first release. It needs no model.

- `agent-cognition check` runs the tests, compilers and schemas that `cognition.toml` names, and answers pass, fail or not checked.
- The event log, which is only ever added to, and the formats of its events and of the check report as JSON Schema.
