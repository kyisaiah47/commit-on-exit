[← Back to README](../README.md)

# Threat model

Commit on exit blocks an agent from leaving its own work uncommitted and from changing work that belongs to another session. It does not defend against an agent that tries to hide changes. Read this before relying on it for anything stronger.

## What it protects against

- An agent ends a session with files it edited still uncommitted.
- An agent commits changes but never pushes them, or commits on a branch with no upstream.
- An agent in a shared checkout commits, stashes or resets another agent's work while finishing its own.
- A cleanup job runs later and guesses which session changed a file.
- A reviewer or judge session is blocked by work it never did.
- A guard error traps a session in an endless stop loop.

## What it cannot see

Ownership comes from the transcript. The hook sees writes made through tool calls whose targets it can parse.

- A script can write a file without naming it on the command line, unless `attribute_generators` is on.
- The hook misses a path built in a shell variable, read from a file, or assembled in code.
- The hook misses writes from processes the agent started in the background that outlive the call.
- The hook misses files written by a tool that keeps their old mtime, so they fall outside the session window.

Each of these cases lets uncommitted work through. None makes the hook block on work that is not the session's.

## The leave record

Leaves are stored in `leaves.tsv` under the state directory, `~/.local/state/commit-on-exit/` or `COMMIT_ON_EXIT_STATE`. An agent with a shell can write that file directly and skip the reason checks. The final-message check still asks the agent to say the reason once. For a stronger guarantee, keep the state directory where the agent's sandbox cannot write and keep the hooks outside that sandbox.

## The block limit

`max_blocks` defaults to 3. It lets the stop through after that many blocks and prints what was left. An agent that ignores the block three times gets out, and the human sees the list. Set `max_blocks` to 0 to block until the work is finished, at the cost of a session that cannot end while it is wedged.

## What runs against your remotes

The `check` hook only reads `git status`, `git log` and `git rev-parse`. It does not fetch. `land` and `reconcile` fetch and push to the remotes your repos already use, with your git credentials and your commit hooks. Neither ever force-pushes.

---

[← Prev](04-nothing-is-destroyed.md) (4. Nothing is destroyed) | [Next →](claude-code.md) (Claude Code setup)
