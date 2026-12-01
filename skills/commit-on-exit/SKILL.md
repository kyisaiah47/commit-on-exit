---
name: commit-on-exit
description: This explains what to do when the commit-on-exit Stop hook blocks the end of a session because work this session wrote is uncommitted or unpushed. Use it when a stop was blocked with uncommitted or unpushed paths, or before ending a session that edited files in a git repo.
---

# Commit on exit

The `commit_on_exit.py check` Stop hook runs when you try to end the session. It blocks the stop while a path that this session wrote during the session is uncommitted or while a commit this session made is unpushed. It never counts paths another session or a job wrote, paths declared in the repo's `.machine-written` file, or anything dirty before you started.

## When the stop was blocked

1. Read the list. Every path on it is yours.
2. Stage those paths by name: `git add -- <path> ...`. Never `git add -A` or `git add .`.
   Other agents may have work in the same checkout.
3. Commit with a real message. Fetch, reconcile and push. Never reset, stash or force-push,
   and never use `--no-verify`.
4. Land files that you edited in place in a shared checkout in one step:
   The command `python3 <script> land --repo <checkout> -m "<message>" <path> ...` commits from a throwaway worktree on the live remote branch. It merges with anything pushed since and fast-forwards the checkout.
5. If a branch has no upstream, push it with `git push -u origin <branch>`.

## When the work must stay uncommitted

Leave the work uncommitted only for a specific reason: a secret in the diff, a deliberate experiment, or a change the human asked you to hold. Then do both:

    python3 <script> leave --session-id <id> <repo> "<the specific reason>"

Say that same reason to the human in your final message. The hook refuses "Out of scope", "not asked" and "later" as reasons. The hook checks your final message for the reason.

## Never

- Never commit, stash, reset, revert or delete a dirty path that is not on your list.
- Never edit the leave records or the hook to get past it.
- Never force-push to get a push through.
