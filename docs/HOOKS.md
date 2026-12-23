# Check a coding agent's work at the end of each turn

Coding agents often say that something is done when it is not. Claude Code, Codex, Gemini CLI and Cursor can start a command each time they end their turn. `agent-cognition hook` is such a command: it runs the [checks](../README.md#check-an-agents-work) of your project, and if one fails, the agent is shown why and goes back to work. No model is called for it.

1. [Install the engine](../README.md#check-an-agents-work), and name your checks in `cognition.toml`.
2. Put the settings for your agent into the project, as shown below. The command is the same for all four.
3. Let the agent change something small, and end its turn with a check that fails. It should go on by itself.

## The settings of each agent

**Claude Code**, in `.claude/settings.json` ([its documentation](https://code.claude.com/docs/en/hooks)):

```json
{
  "hooks": {
    "Stop": [{"hooks": [{"type": "command", "command": "agent-cognition hook", "timeout": 900}]}]
  }
}
```

**Codex**, in `.codex/config.toml` ([its documentation](https://learn.chatgpt.com/docs/hooks)). Codex asks you once to trust the hook, with `/hooks`:

```toml
[[hooks.Stop]]
[[hooks.Stop.hooks]]
type = "command"
command = "agent-cognition hook"
timeout = 900
```

**Gemini CLI**, in `.gemini/settings.json` ([its documentation](https://geminicli.com/docs/hooks/reference)). It counts the time in thousandths of a second, and stops the command after a minute unless you say otherwise:

```json
{
  "hooks": {
    "AfterAgent": [{"hooks": [{"type": "command", "command": "agent-cognition hook", "timeout": 900000}]}]
  }
}
```

**Cursor**, in `.cursor/hooks.json` ([its documentation](https://cursor.com/docs/hooks)):

```json
{
  "version": 1,
  "hooks": {
    "stop": [{"command": "agent-cognition hook", "timeout": 900}]
  }
}
```

Give it more time than your checks need together. If an agent stops the command early, it takes that for no answer, and ends.

| Option | Meaning |
| --- | --- |
| `--times N` | How often an agent is sent back in one turn, 3 times unless you say otherwise |
| `--settings FILE` | The settings to use, as seen from the folder in which you started the agent. Without it, the nearest `cognition.toml` from that folder up to the one that holds `.git` |

## What it does

| At the end of a turn | The agent | The person is told |
| --- | --- | --- |
| Every check passed | ends | nothing |
| A check failed | goes back to work, and is told what failed | nothing |
| A check failed again, after 3 times or without any change since the last one | ends | that the work is not proven, and why |
| Something could not be checked, such as for a missing command | ends, because it can seldom mend that | what could not be checked |
| No file has changed since the checks of the last turn began | ends, and nothing is run | nothing, or that the work is still not proven |
| You stopped the agent, or it broke off | ends, and nothing is run | nothing |

- **It is an early warning, not a gate.** An agent goes on without the hook if that breaks, takes too long or is switched off, and an agent may change the checks. So let `agent-cognition check` run in CI too, where the agent can't reach it.
- **Only the checks of the project in which you started the agent run**, wherever the agent has gone since. So a stranger's project inside of yours can't bring its own. If the agent ends its turn in another repository, or outside of a project that has none, you are told that nothing was checked there. Claude Code, Gemini CLI and Cursor name your project to the hook in a variable such as `CLAUDE_PROJECT_DIR`, and Codex starts the hook in it. If an agent does neither, nothing runs, unless `--settings` holds a full path.
- **If `CLAUDE_PROJECT_DIR` is set for Codex too, that project counts.** This can be so if another agent has started it. If Codex works outside of that project, nothing runs, and the hook says why. To run the checks of a certain project all the same, give `--settings` the full path of its `cognition.toml`.
- **If `cognition.toml` is another one than in the last turn, you are told so**, because it says what proves the work. The very first turn has nothing to compare it with.
- **Cursor has no way to show you a text.** It keeps what the hook says in its own list of hooks.
- **The hook starts the commands that `cognition.toml` names, with your rights.** That is why it belongs into the settings of a project that you trust, and not into those of your user account: there it would also run what a stranger's project names, once you start the agent in it.
- **The checks run what the agent wrote, and nobody is asked before.** The agent is also shown what a failing one prints. So use the hook with an agent that may run commands anyway, or in a container where nothing can be lost.
- **An agent that was sent back is always checked again**, even if no file has changed. What it mended may be elsewhere, such as a missing package.
- **Git tells it whether a file has changed.** For that it keeps copies of the project's files, as [an undo](ACTIONS.md#take-a-change-back) does, in a repository of its own. Without Git on the machine, the checks run at every turn. They also run again in the next turn if a file changed while they ran, because nobody can tell if they saw that change. So let Git ignore what your checks write, such as a report. Otherwise they may run at every turn, and if one fails, an agent is sent back that has changed nothing.
- **Each turn is kept** in `.agent-cognition/turns.jsonl`, with the report of the checks. Git passes over that folder. You can delete the file at any time. The next turn runs the checks then, whether a file has changed or not.
