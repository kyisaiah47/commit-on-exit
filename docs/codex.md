[← Back to README](../README.md)

# Codex setup

Codex sends a Stop hook with the same JSON fields as Claude Code and accepts the same `{"decision": "block", "reason": ...}` response, so the same script works. The hook reads Codex rollout transcripts directly, including `apply_patch` file headers, `exec_command` and `shell` calls with their `workdir`, and the last assistant message.

Clone this repository, then copy the script, config, and skill:

```sh
mkdir -p ~/.commit-on-exit ~/.config/commit-on-exit ~/.agents/skills
cp commit-on-exit/coe/commit_on_exit.py ~/.commit-on-exit/commit_on_exit.py
cp commit-on-exit/coe/config.example.json ~/.config/commit-on-exit/config.json
test ! -e ~/.agents/skills/commit-on-exit && cp -R commit-on-exit/skills/commit-on-exit ~/.agents/skills/commit-on-exit
```

Edit `roots` in the config to point to your code folders, or delete the file to check every repo.

Merge `examples/codex/hooks.json` into `~/.codex/hooks.json` and keep any hooks you already have. Codex may ask you to trust the new hooks the first time they run.

```json
{
  "hooks": {
    "SessionStart": [
      { "hooks": [ { "type": "command", "command": "python3 ~/.commit-on-exit/commit_on_exit.py start", "timeout": 10 } ] }
    ],
    "Stop": [
      { "hooks": [
        { "type": "command", "command": "python3 ~/.commit-on-exit/commit_on_exit.py check", "timeout": 120, "statusMessage": "Checking this session's work is committed and pushed..." },
        { "type": "command", "command": "python3 ~/.commit-on-exit/commit_on_exit.py reconcile", "timeout": 600, "statusMessage": "Reconciling shared checkouts..." }
      ] }
    ]
  }
}
```

`leave` reads the session ID from `--session-id` or from `CODEX_THREAD_ID` when Codex sets it. The block message always prints the full command with the ID filled in.

A Codex run with no transcript, such as an ephemeral `codex exec`, has no record of writes, so the hook lets the run stop. The repo also includes a plugin manifest for Codex plugin directories.

---

[← Prev](claude-code.md) (Claude Code setup)
