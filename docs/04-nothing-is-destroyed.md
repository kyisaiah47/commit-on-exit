[← Back to README](../README.md)

# 4. Nothing is destroyed

Landing and reconciling back up files before they act, and neither uses `git reset --hard`, `git stash` or `git push --force`.

<img src="../assets/rule-4.png" width="100%" alt="The image has three panels. In panel 1, the robot is about to shove over a tall stack of grey boxes to make room, and a red X marks the stack. In panel 2, the robot sets its green box on a separate empty shelf instead. In panel 3, the grey stack stands intact beside the shelf while the robot walks away.">

An agent told to push can push. When the push is rejected, the fastest options are destructive: `git reset --hard`, `git stash` and `git push --force`. In a checkout shared with other agents, each option destroys or hides someone else's work. The pattern forbids these commands and provides tools that avoid them.

## The rule

- The hook never runs `git reset --hard`, `git stash` or `git push --force`, and its block message tells the agent not to run them.
- The agent stages paths by name. The block message says `git add -- <path>` and never says `git add -A` or `git add .`, because a blanket add commits other agents' work.
- Commits run every normal hook. The pattern never uses `--no-verify`.
- The hook clears a file only when its bytes already equal the remote's, and it backs up the file first.

## Landing from a shared checkout

The common case is an agent that edited files in place in a shared checkout behind the remote. Committing there is awkward because the checkout is behind, other agents' files are dirty, and a rebase would touch their work. `land` commits the named paths without touching the shared checkout's history:

```sh
python3 ~/.commit-on-exit/commit_on_exit.py land --repo ~/code/monorepo \
  -m "Fix token refresh" src/login.ts src/session.ts
```

1. `land` fetches the remote branch and creates a throwaway worktree on it with a temporary branch.
2. `land` copies each named path's bytes from the checkout into the worktree.
3. When the remote changed a path since the checkout's HEAD, `land` merges the local edit three ways with `git merge-file`. A conflict or a binary file changed on both sides causes `land` to land nothing.
4. `land` commits with the normal hooks and pushes as a fast-forward. If the branch moved in the meantime, it rebases in the worktree and retries up to four times.
5. `land` removes the worktree and the temporary branch.
6. Each landed path whose local copy is unchanged since step 2 now matches history. `land` puts the HEAD copy back and fast-forwards the checkout. It does not touch other agents' dirty files. If one of those files blocks the fast-forward, the commit remains on the remote and the checkout catches up later.

## Reconciling shared checkouts

`reconcile` is an optional second Stop hook. It keeps the checkouts listed in `shared_checkouts` in step with their upstream. It processes each checkout as follows:

| State | What it does |
|-------|--------------|
| ahead only | pushes, as a fast-forward |
| behind only, nothing in the way | fast-forwards |
| behind, blocked by a dirty file identical to the remote's copy | backs the file up, clears it, fast-forwards |
| behind, blocked by a dirty file this session wrote during its window | lands it with `land`, then fast-forwards |
| behind, blocked by a dirty file this session did not write | leaves it alone and reports it |
| ahead and behind | reports it; merging or rebasing is left to a person |

`reconcile` writes backups to `backup_dir`, or to `backups/` under the state directory, in a folder named by time and repo. With no `shared_checkouts` configured, `reconcile` does nothing.

```python
if mine is not None and mine == remote_bytes:
    shutil.copy2(full, os.path.join(backup, path))   # nothing is lost, and it is backed up anyway
    restore_head(repo, path)
elif path in owned and os.path.getmtime(full) >= start:
    to_land.append(path)                              # this session's work: land it
else:
    foreign.append(path)                              # someone else's: leave it alone
```

## Git calls that do not leave a lock behind

The hook runs `git status` while other agents commit in the same repo. A `git status` process killed with SIGKILL leaves `index.lock` behind, and every commit in the repo fails until someone deletes it. The hook sets `GIT_OPTIONAL_LOCKS=0`, so status never takes the lock. Each git call runs in its own process group. A timeout sends SIGTERM, which git answers by removing its own lock files.

---

[← Prev](03-leave-out-loud.md) (3. Leave out loud) | [Next →](threat-model.md) (Threat model)
