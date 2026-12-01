<div align="center">

<img src="assets/banner.png" width="100%" alt="Commit on Exit: a white robot carries its own green box of changes through an exit door and leaves a pile of grey clutter alone">

[![Works with Claude Code · Codex](https://img.shields.io/badge/works%20with-Claude%20Code%20%C2%B7%20Codex-111111)](#quickstart)
[![License: source-available](https://img.shields.io/badge/license-source--available-lightgrey)](LICENSE)

</div>

> **commit on exit** *noun*
> A coding agent may not end its session while changes it made are uncommitted or unpushed. It never touches anyone else's uncommitted work. A Stop hook outside the model checks this when the session tries to end.
>
> Only the session that made a change knows what the change was for.

The idea comes from "leave the campsite cleaner than you found it", the habit of committing before you close the laptop, and the fact that an agent forgets. Commit on exit is a sibling of [permission-slips](https://github.com/kyisaiah47/permission-slips). Permission-slips guards what an agent may start. Commit on exit guards how a session finishes.

## The problem

Coding agents edit files and end sessions without committing them. The agent forgets or treats committing as someone else's job.

Leftover work accumulates. A shared checkout collects dozens of modified files from many sessions. Nobody knows which edit belongs to which task, which edits are finished, or which edits were abandoned halfway.

A cleanup job that runs later cannot fix this. The session that made each change is gone when the cleanup job runs. The job sees a diff with no author or intent. It either commits someone's half-finished edit or leaves the edit alone. Only the session that made a change knows what it was for, and it knows this only while it is running.

The prompt instruction "always commit and push" does not hold. The model weighs that instruction as context, and a long task can outweigh it.

**How can an agent finish its own work before it leaves without touching anyone else's work?**

## How it works

<img src="assets/how-it-works.png" width="100%" alt="The image has three panels. In panel 1, two robots work at one shared desk, and each robot has its own grey papers. In panel 2, the first robot heads for the exit with loose papers while a red X stops it, and the second robot keeps working. In panel 3, the first robot walks out with its closed green box, and the second robot's papers remain untouched.">

A Stop hook runs when the agent tries to end the session. It reads the session's transcript to find every path the session wrote. It checks each repository containing those paths. It blocks the stop while any of that work is uncommitted or unpushed. The block message lists the paths and the commands that finish them. A path another session wrote, a path a job writes, and anything dirty before the session started do not count.

```mermaid
sequenceDiagram
    actor Human
    participant Agent
    participant Start as commit_on_exit.py start<br/>(SessionStart)
    participant Check as commit_on_exit.py check<br/>(Stop)
    participant Repo as Shared checkout

    Agent->>Start: session opens
    Start->>Start: record start time
    Agent->>Repo: Edit src/login.ts
    Note over Repo: another agent edits src/billing.ts
    Agent->>Check: try to stop
    Check->>Repo: git status, mtimes, unpushed commits
    Check-->>Agent: block: src/login.ts is yours and uncommitted
    Agent->>Repo: git add -- src/login.ts, commit, push
    Agent->>Check: try to stop
    Check-->>Agent: allow (src/billing.ts is not yours)
    Agent->>Human: final message
```

## The four rules

The pattern has four rules. Each rule has a page with its reasoning and the code that enforces it.

| # | Rule | One line |
|---|------|----------|
| 1 | [Checked at exit](docs/01-checked-at-exit.md) | The session that made a change checks it before it ends, not a job that runs later. |
| 2 | [Only your own work](docs/02-only-your-own-work.md) | A path counts only if this session wrote it, it is not machine-written, and it changed during this session. |
| 3 | [Leave out loud](docs/03-leave-out-loud.md) | Work can stay uncommitted only with a recorded reason that the agent says to the human. |
| 4 | [Nothing is destroyed](docs/04-nothing-is-destroyed.md) | No reset, no stash, no force-push. Landing and reconciling back up before they act. |

## Quickstart

Install the plugin in Claude Code. For Codex, see the Codex setup guide. ([Claude Code](docs/claude-code.md), [Codex](docs/codex.md))

```text
/plugin marketplace add kyisaiah47/commit-on-exit
/plugin install commit-on-exit@commit-on-exit
```

The plugin works with no config. It checks every git repository that a session writes to. Add a config to limit checks to your code folders and identify paths written by your jobs:

```jsonc
// ~/.config/commit-on-exit/config.json  (or .commit-on-exit.json in a project)
{
  "roots": ["~/code"],                    // only repos under these are checked
  "exclude": ["~/code/vendor"],           // never inspected
  "declaration_file": ".machine-written", // per-repo list of machine-written paths
  "shared_checkouts": ["~/code/monorepo"] // kept in step with the remote by `reconcile`
}
```

In each repository where jobs or daemons write files, list those paths in `.machine-written`. Use one regular expression per line:

```text
^state/
^logs/.*\.log$
```

Edit a file in a session and try to end it without committing. The Stop hook blocks the stop:

```text
You are ending this session with work you did that is uncommitted or unpushed.

  /home/you/code/api
      uncommitted  src/login.ts
      unpushed     3f2a91c Fix token refresh
```

## Commands

| Command | Where it runs | What it does |
|---------|---------------|--------------|
| `commit_on_exit.py start` | `SessionStart` hook | Records when the session began. |
| `commit_on_exit.py check` | `Stop` hook | Blocks the stop while this session's work is uncommitted or unpushed. |
| `commit_on_exit.py leave --session-id ID <repo> "<reason>"` | the agent | Records a reason to leave work uncommitted and lets the stop through. |
| `commit_on_exit.py land --repo <checkout> -m "<msg>" <path>...` | the agent | Commits named paths onto the remote branch from a throwaway worktree. |
| `commit_on_exit.py reconcile` | `Stop` hook, optional | Keeps configured shared checkouts in step with the remote. |

## Many agents, one checkout

The pattern supports several agents working in the same checkout at the same time. It assigns ownership per path, not per repository. An agent that edits `src/login.ts` is asked to commit `src/login.ts` and nothing else, even when another agent has ten modified files in the same tree. The block message tells the agent to stage by name and never run `git add -A`. `land` commits the named paths from a separate worktree. It never commits in the shared checkout and does not require that checkout to be up to date.

## What it isn't

- **A janitor job.** A janitor job runs after the session ends and has to guess. This check runs while the session that made the change can still explain it.
- **An auto-commit hook.** The hook never stages, commits, or pushes for the agent. It blocks the stop and states what remains. The agent writes the commit message because it knows what the change was.
- **A clean-tree check.** A clean-tree check fails on any dirty file. This check ignores work that is not the session's own, so it can run in a checkout that is never clean.

## Limits

This guards against an agent forgetting work, not against an agent trying to hide work. The full threat model is in its own page. ([threat model](docs/threat-model.md))

- Ownership comes from the transcript. A write that the hook cannot see in a tool call, such as a file generated by a build script, is not attributed unless you turn on `attribute_generators`.
- The mtime window is a heuristic. A tool that preserves old mtimes on files it writes can hide those files from the check.
- `max_blocks` (default 3) lets the stop through after that many blocks and prints what remains. Set it to 0 to block until the work is finished.

## Testing

The tests build throwaway git repositories with a bare origin in a temp directory. They run each hook the way the host does. They need only Python 3.8+ and git.

```sh
python3 -m unittest discover -s tests
```

## Also by the author

- [permission-slips](https://github.com/kyisaiah47/permission-slips): Scoped, expiring grants for risky agent actions, issued only by a prompt you type.

## License

Copyright 2026 Isaiah Kim. The skills license in LICENSE permits installation, use, and private adaptation. [LICENSE](LICENSE) · [PRIVACY.md](PRIVACY.md)
