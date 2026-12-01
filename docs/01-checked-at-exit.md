[← Back to README](../README.md)

# 1. Checked at exit

*The session that made a change checks it before it ends, not a job that runs later.*

<img src="../assets/rule-1.png" width="100%" alt="The image has three panels. In panel 1, a white robot heads for the exit carrying loose grey papers that are its uncommitted work, and a red X stops it at the door. In panel 2, the robot packs the papers into its green box. In panel 3, the robot walks out through the open door carrying the closed green box with a check.">

A cleanup job can find dirty repos, inspect each diff and commit edits that look finished. A nightly job usually leaves most edits alone because it cannot tell finished work from abandoned work. It cannot identify the task for each file or the files that a job writes intentionally. When it guesses, it commits someone's half-finished edit with a message nobody wrote.

The session that made the change has that context only while it is running. The check therefore runs when the session tries to stop.

## The rule

A `Stop` hook runs `commit_on_exit.py check` when the agent tries to end its turn. If this session has uncommitted or unpushed work, the hook returns a block decision. The host keeps the agent running and passes the hook's reason to it as the next instruction.

```json
"Stop": [
  { "hooks": [ { "type": "command", "command": "python3 \"${CLAUDE_PLUGIN_ROOT}/coe/commit_on_exit.py\" check", "timeout": 120 } ] }
]
```

Claude Code and Codex accept the same response from a `Stop` hook:

```json
{"decision": "block", "reason": "You are ending this session with work you did that is uncommitted or unpushed. ..."}
```

## What the agent sees

The reason lists every repo and path that remains open, followed by the steps to finish them. It names the exact commands for the agent.

```text
You are ending this session with work you did that is uncommitted or unpushed. Each path
below was written by this session, during this session, and is not declared machine-written
in the repo's .machine-written:

  /home/you/code/api
      uncommitted  src/login.ts
      unpushed     3f2a91c Fix token refresh

Finish it before you reply:
  1. Stage your paths by name. Never `git add -A` or `git add .`: other sessions may have
     work in the same checkout, and a blanket add commits it.
  2. Commit with a real message, fetch, reconcile with the remote and push. Never reset,
     stash or force-push. ...
```

## Unpushed counts too

The hook counts a commit as unpushed when it is ahead of the branch's upstream, was made during this session, and this session ran a commit. The hook reports a branch with no upstream because nothing committed on that branch can be pushed until an upstream is set.

```python
if repo in session.committed or "*" in session.committed:
    up = git(repo, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}").stdout.strip()
    if up:
        for l in git(repo, "log", "@{u}..HEAD", "--format=%ct%x09%h%x09%s").stdout.splitlines():
            parts = l.split("\t", 2)
            if len(parts) == 3 and float(parts[0]) >= start:
                unpushed.append((parts[1], parts[2]))
```

## It never commits for the agent

The hook only reads. It never stages, commits or pushes. An auto-commit would have to write the commit message, but only the agent has the context for that message.

## It cannot trap a session

A Stop hook that blocks forever is worse than no hook, so three controls keep it from trapping a session:

- After `max_blocks` blocks (default 3), the hook lets the stop through and prints the remaining work in a message the human sees. Set `max_blocks` to 0 to block until the work is finished.
- A crash inside the hook prints a message and exits 0. An error in the guard never wedges a session.
- `COMMIT_ON_EXIT_SKIP=1` turns the hook off for one process that starts a throwaway agent session.

---

[Next →](02-only-your-own-work.md) (2. Only your own work)
