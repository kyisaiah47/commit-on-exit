[← Back to README](../README.md)

# Claude Code setup

## Plugin

Install the plugin from a Claude Code session:

```text
/plugin marketplace add kyisaiah47/commit-on-exit
/plugin install commit-on-exit@commit-on-exit
```

The plugin registers three hooks: `start` on `SessionStart`, and `check` then `reconcile` on `Stop`. It also adds the `commit-on-exit` skill, which tells the agent what to do when a stop is blocked. With no config, every git repo a session writes to is checked and `reconcile` does nothing.

## By hand

Clone this repository, copy the script to a stable path, and add the hooks from `examples/claude-code/settings.json` to `~/.claude/settings.json`:

```sh
mkdir -p ~/.commit-on-exit
cp commit-on-exit/coe/commit_on_exit.py ~/.commit-on-exit/commit_on_exit.py
```

```json
{
  "hooks": {
    "SessionStart": [
      { "hooks": [ { "type": "command", "command": "python3 ~/.commit-on-exit/commit_on_exit.py start", "timeout": 10 } ] }
    ],
    "Stop": [
      { "hooks": [
        { "type": "command", "command": "python3 ~/.commit-on-exit/commit_on_exit.py check", "timeout": 120 },
        { "type": "command", "command": "python3 ~/.commit-on-exit/commit_on_exit.py reconcile", "timeout": 600 }
      ] }
    ]
  }
}
```

Leave out the `reconcile` line if you do not want shared checkouts reconciled.

## Config

The hook looks for a config in this order:

1. `COMMIT_ON_EXIT_CONFIG`
2. `.commit-on-exit.json` in the session's working directory
3. `~/.config/commit-on-exit/config.json`

| Key | Default | Meaning |
|-----|---------|---------|
| `roots` | `[]` (any repo) | Only repos under these folders are checked. |
| `exclude` | `[]` | Repos under these folders are never inspected. |
| `declaration_file` | `.machine-written` | Per-repo file of regular expressions for machine-written paths. |
| `shared_checkouts` | `[]` | Checkouts `reconcile` keeps in step with the remote. |
| `remote` | `origin` | Remote named in the block message. |
| `leave_ttl_minutes` | `120` | How long a leave lasts. |
| `max_blocks` | `3` | Blocks before the stop goes through with a warning. `0` blocks until resolved. |
| `slack_seconds` | `120` | Clock skew allowed between the transcript and the filesystem. |
| `attribute_generators` | `false` | A generator command adopts every changed path in its repo. |
| `backup_dir` | `<state>/backups` | Where `reconcile` backs up files before clearing them. |

State, including session start times, block counts, leaves, and backups, lives under `~/.local/state/commit-on-exit/` or `COMMIT_ON_EXIT_STATE`.

## Tools that start their own sessions

A tool that starts headless agent sessions to review or judge something can leave the hook unchanged because a session that writes nothing is never blocked. To turn the hook off for a process anyway, set `COMMIT_ON_EXIT_SKIP=1` in its environment.

## Checking it

Edit a file in a new session and ask the agent to stop without committing. The stop is blocked with the path listed. The tests run every hook end to end against throwaway repos:

```sh
python3 -m unittest discover -s tests
```

---

[← Prev](threat-model.md) (Threat model) | [Next →](codex.md) (Codex setup)
