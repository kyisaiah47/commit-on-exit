[← Back to README](../README.md)

# 2. Only your own work

*A path counts only if this session wrote it, it is not machine-written, and it changed during this session.*

<img src="../assets/rule-2.png" width="100%" alt="The image has three panels at a shared workbench. In panel 1, the robot reaches for a grey box that belongs to someone else, and a red X marks it. In panel 2, the robot packs only its own papers into its green box while the other grey boxes stay put. In panel 3, the robot walks away with the closed green box, and every grey box remains where it was.">

A shared checkout can contain dirty files from several agents, job-written state files, and half-finished changes. The hook therefore checks ownership per path. It does not tell a session to commit work that session did not write. Without ownership checks, a session could commit another agent's edit or bypass the hook.

The hook decides ownership one path at a time. Each path must pass three tests.

## The rule

A dirty path belongs to this session only when all three conditions hold:

1. **This session wrote it.** A write tool call in the session's own transcript targeted the path.
2. **It is not machine-written.** The path does not match the repo's declaration file.
3. **It changed during this session.** The path's mtime is inside the session's window.

An unpushed commit belongs to this session only when this session ran a commit and made the commit inside the window.

```python
for code, path in porcelain_paths(repo):
    clean = path.rstrip("/")
    if clean not in targets and repo not in session.generated:
        continue                   # this session never wrote it
    if pattern and pattern.search(clean):
        continue                   # a daemon's ledger, declared as such
    try:
        if os.path.getmtime(os.path.join(repo, clean)) < start:
            continue               # already dirty before this session opened
    except OSError:
        pass                       # deleted: this session deleted it, so it is this session's
    mine.append(clean)
```

## Written, not mentioned

The first test matters in a shared checkout. Reading a file never assigns ownership to the session. A session that runs `git status` or `git diff` puts every dirty path in the repo into its transcript. The hook therefore cannot treat a path's appearance in the transcript as evidence that this session wrote it.

The hook reads only the targets of write calls:

| Tool call | What it adopts |
|-----------|----------------|
| `Edit`, `Write`, `MultiEdit`, `NotebookEdit` | the `file_path` |
| Codex `apply_patch` | each `*** Add File`, `*** Update File`, `*** Delete File` and `*** Move to` path |
| `echo x > out.txt`, `cmd >> log.md` | the redirect target |
| `tee`, `sed -i`, `perl -i` | the file being written |
| `cp a b`, `mv a b`, `install`, `ln` | the destination (and the source, for `mv`) |
| `touch`, `rm`, `git rm/mv/checkout/restore -- paths` | the named paths |
| `python3 - <<'PY' ... open('x', 'w')`, `writeFileSync('x', ...)` | the path literal opened for writing |
| `git status`, `git diff a.ts`, `cat`, `grep` | nothing |

Relative paths resolve against a `cd` in the same command, the shell's working directory carried from earlier calls, or the Codex call's `workdir`. Only literal paths count. The hook skips a path built in a variable instead of guessing it.

## Machine-written paths

Repos can designate files that jobs change and agents never commit, including a job's ledger, a cache, a log, or a scheduler-refreshed snapshot. Each repo lists those paths in `.machine-written` by default, with one regular expression per line. The `declaration_file` setting changes that filename so another tool can use the same list.

```text
# .machine-written
^state/
^logs/.*\.log$
\.cache/
```

## The session window

The window starts when the session begins. The `SessionStart` hook records the time, and the first timestamp in the transcript provides a fallback. The hook uses the earlier timestamp, minus `slack_seconds` (default 120) for clock skew. A path modified before that time is old dirt, so a repo that was already dirty when the session opened never blocks it.

The window never falls back to "now". Using now as the floor would classify every file as old and let the guard pass every file.

## Readers and judges

A session that wrote nothing and committed nothing is never blocked, regardless of the checkout's state. This covers reviewers, judges, and agents started only to read and answer. Those sessions can run in a busy repo without pushing another session's work.

```python
if not (session.written or session.generated or session.committed):
    return 0   # wrote nothing, committed nothing: a judge or a reader is never blocked
```

## Generators

A build script or code generator can write dozens of files that never appear in a tool call. With `attribute_generators` enabled, a generator command (`npm run x`, `make`, `node script.js`, `python3 gen.py`) adopts every dirty path in its repo that changed during the window. The setting is off by default because a shared checkout can contain files changed by several agents.

---

[← Prev](01-checked-at-exit.md) (1. Checked at exit) | [Next →](03-leave-out-loud.md) (3. Leave out loud)
