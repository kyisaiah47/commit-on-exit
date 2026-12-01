#!/usr/bin/env python3
"""Commit on exit: a coding agent may not end its session while its own changes sit
uncommitted or unpushed, and it never touches anyone else's dirty work.

    commit_on_exit.py start       SessionStart hook: records when this session began
    commit_on_exit.py check       Stop hook: blocks the stop while this session's work is not on the remote
    commit_on_exit.py leave --session-id ID <repo> "<reason>"
                                  the escape hatch: records a reason, lets the stop through,
                                  and the agent must say that reason to the human
    commit_on_exit.py land --repo <checkout> -m "<message>" <path> [<path> ...]
                                  commits named paths from a shared checkout onto the remote branch
                                  from a throwaway worktree, merging with anything pushed since
    commit_on_exit.py reconcile   optional Stop hook: keeps configured shared checkouts in step
                                  with the remote without resetting, stashing or force-pushing

Works with Claude Code and Codex. Both send hook JSON on stdin and read the same
{"decision": "block", "reason": ...} answer from a Stop hook. Standard library only, Python 3.8+.

Ownership. A dirty path is this session's work only when all three hold:
  1. a write tool call in this session's transcript targeted that path (an Edit/Write,
     an apply_patch header, a shell redirect, cp/mv/touch/sed -i, or a file an inline
     interpreter opened for writing). Reading a repo, or seeing its `git status`, adopts nothing;
  2. the path is not declared machine-written in the repo's declaration file; and
  3. the path's mtime is inside this session's window.
An unpushed commit counts only when this session ran a commit and the commit was made inside the
window. So a repo that was already dirty when the session opened never blocks it, and a session
that wrote nothing (a judge, a reviewer) is never blocked.
"""
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

DEFAULTS = {
    "roots": [],                      # only repos under these are checked; empty means any repo
    "exclude": [],                    # repos under these are never inspected, read or named
    "declaration_file": ".machine-written",
    "shared_checkouts": [],           # what `reconcile` keeps in step with the remote
    "remote": "origin",
    "leave_ttl_minutes": 120,
    "max_blocks": 3,                  # 0 = block until resolved, however many times
    "slack_seconds": 120,             # clock skew between the transcript and the filesystem
    "attribute_generators": False,    # a generator run (npm run, make, node x.js) adopts its repo
    "backup_dir": "",                 # reconcile backups; default <state>/backups
}

EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
SHELL_TOOLS = {"Bash", "exec_command", "shell", "local_shell", "exec"}
PATH_TOKEN = r"[A-Za-z0-9_./~@+-]+"

# The thing a shell command actually writes: never every path-shaped token in it. A command
# that only mentions a path (`git diff a.ts`, a heredoc quoting one) must not adopt it.
SHELL_WRITE = [
    re.compile(r"(?<![0-9&<])>>?\s*(" + PATH_TOKEN + ")"),
    re.compile(r"\btee\s+(?:-a\s+)?(" + PATH_TOKEN + ")"),
    re.compile(r"\b(?:sed|perl)\s+-[a-zA-Z]*i[^\s]*\s+(?:-e\s+)?(?:(?:'[^']*'|\"[^\"]*\")\s+)+(" + PATH_TOKEN + ")"),
    re.compile(r"\b(?:cp|mv|install|ln)\s+(?:-[A-Za-z]+\s+)*" + PATH_TOKEN + r"\s+(" + PATH_TOKEN + ")"),
    re.compile(r"\bmv\s+(?:-[A-Za-z]+\s+)*(" + PATH_TOKEN + r")\s+" + PATH_TOKEN),
    re.compile(r"\b(?:touch|rm)\s+(?:-[A-Za-z]+\s+)*((?:" + PATH_TOKEN + r"\s*)+)"),
    re.compile(r"\bgit\s+(?:-C\s+\S+\s+)?(?:checkout|restore|rm|mv)\b[^\n;|&]*?\s--\s+([^\n;|&]+)"),
]
# A file written by an interpreter inside a heredoc or -c string is still a file this session
# wrote. A literal only: a variable is not a path, and guessing at one over-adopts.
INTERP_WRITE = [
    re.compile(r"""(?:io\.)?open\(\s*['"]([^'"]+)['"]\s*,\s*['"][wax]b?\+?['"]"""),
    re.compile(r"""Path\(\s*['"]([^'"]+)['"]\s*\)\s*\.\s*write_(?:text|bytes)\("""),
    re.compile(r"""(?:writeFileSync|appendFileSync|createWriteStream|writeFile|appendFile)\(\s*['"]([^'"]+)['"]"""),
    re.compile(r"""File\.(?:write|open)\(\s*['"]([^'"]+)['"]"""),
]
PATCH_HEADER = re.compile(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$", re.M)
CD = re.compile(r"(?:^|[;&|]\s*|\n\s*)cd\s+(" + PATH_TOKEN + ")")
COMMIT = re.compile(r"\bgit\b[^\n;|&]*\bcommit\b|\bcommit_on_exit\.py\s+land\b")
GENERATOR = re.compile(r"\b(?:node|python3?|ruby|perl|bash|sh)\s+[^\s;&|-][^;&|\n]*"
                       r"|\b(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?[A-Za-z0-9:_-]+|\bmake(?:\s|$)")
LAZY_REASONS = ("out of scope", "not asked", "wasn't asked", "was not asked", "didn't ask",
                "later", "follow-up", "follow up", "not my task", "not requested")


# ---------------------------------------------------------------- config and state

def state_dir():
    d = Path(os.environ.get("COMMIT_ON_EXIT_STATE") or Path.home() / ".local" / "state" / "commit-on-exit")
    d.mkdir(parents=True, exist_ok=True)
    return d


def expand(p):
    return os.path.realpath(os.path.expanduser(str(p)))


def load_config(cwd=None):
    """COMMIT_ON_EXIT_CONFIG, then .commit-on-exit.json in the session's cwd, then
    ~/.config/commit-on-exit/config.json. No file means the defaults: any repo, no exclusions."""
    cfg = dict(DEFAULTS)
    candidates = [os.environ.get("COMMIT_ON_EXIT_CONFIG")]
    if cwd:
        candidates.append(os.path.join(cwd, ".commit-on-exit.json"))
    candidates.append(str(Path.home() / ".config" / "commit-on-exit" / "config.json"))
    for c in candidates:
        if c and os.path.isfile(c):
            with open(c) as fh:
                cfg.update(json.load(fh))
            break
    cfg["roots"] = [expand(r) for r in cfg.get("roots") or []]
    cfg["exclude"] = [expand(r) for r in cfg.get("exclude") or []]
    cfg["shared_checkouts"] = [expand(r) for r in cfg.get("shared_checkouts") or []]
    return cfg


def under(path, roots):
    return any(path == r or path.startswith(r.rstrip("/") + "/") for r in roots)


def safe_id(sid):
    return bool(sid) and sid != "nosession" and re.fullmatch(r"[A-Za-z0-9._-]+", sid) is not None


# ---------------------------------------------------------------- git

READ_ENV = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")


def git(repo, *args, timeout=60, env=None, input=None, binary=False):
    """Run git. On timeout send SIGTERM, never SIGKILL: git removes its own lock files on
    SIGTERM, and a SIGKILLed `git status` strands index.lock for every later commit."""
    try:
        p = subprocess.Popen(["git", "-C", str(repo), *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,
                             env=env or READ_ENV, start_new_session=True)
    except OSError as e:
        return subprocess.CompletedProcess(args, 1, b"" if binary else "", str(e))
    try:
        out, err = p.communicate(input=input, timeout=timeout)
    except subprocess.TimeoutExpired:
        p.send_signal(signal.SIGTERM)
        try:
            out, err = p.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            out, err = b"", b"timed out"
        p.returncode = 124
    if not binary:
        out = out.decode("utf-8", "replace")
    return subprocess.CompletedProcess(args, p.returncode, out, err.decode("utf-8", "replace"))


WRITE_ENV = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_EDITOR="true")


def gitw(repo, *args, timeout=300, **kw):
    return git(repo, *args, timeout=timeout, env=WRITE_ENV, **kw)


def repo_for(path, cfg):
    """The work tree containing path, or None when it is outside the roots or excluded."""
    p = expand(path)
    while True:
        if os.path.exists(os.path.join(p, ".git")):
            break
        parent = os.path.dirname(p)
        if parent == p:
            return None
        p = parent
    if cfg["exclude"] and under(p, cfg["exclude"]):
        return None
    if cfg["roots"] and not under(p, cfg["roots"]):
        return None
    return p


def porcelain_paths(repo):
    r = git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=all", timeout=30)
    out, items = r.stdout.split("\0"), []
    i = 0
    while i < len(out):
        entry = out[i]
        i += 1
        if len(entry) < 4:
            continue
        code, path = entry[:2], entry[3:]
        if code[0] in "RC":
            i += 1  # -z puts the rename source in the next field; the target is this one
        items.append((code, path))
    return items


def machine_written(repo, cfg):
    f = os.path.join(repo, cfg["declaration_file"])
    try:
        pats = [l.strip() for l in open(f) if l.strip() and not l.strip().startswith("#")]
    except OSError:
        return None
    if not pats:
        return None
    try:
        return re.compile("(?:" + "|".join(pats) + ")")
    except re.error:
        return None


# ---------------------------------------------------------------- the transcript

def parse_ts(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


class Session:
    """What a transcript says this session did: when it started, which paths it wrote,
    which repos it ran generators in, whether it committed, and its last reply."""

    def __init__(self, cfg, cwd):
        self.cfg, self.cwd = cfg, cwd
        self.started = None
        self.written = {}          # repo -> set of repo-relative paths
        self.generated = set()     # repos a generator ran in
        self.committed = set()     # repos (or "*") this session ran a commit in
        self.last_reply = ""

    def note(self, token, base):
        token = token.strip().strip("'\"`,()[]{}").rstrip(":;")
        if not token or token.startswith("-") or token in ("/dev/null", "&1", "&2") or "$" in token:
            return
        p = os.path.expanduser(token)
        if not os.path.isabs(p):
            p = os.path.join(base or self.cwd or os.getcwd(), p)
        p = os.path.normpath(p)
        repo = repo_for(os.path.dirname(p) if not os.path.isdir(p) else p, self.cfg)
        if not repo:
            return
        real = os.path.join(expand(os.path.dirname(p)), os.path.basename(p))
        rel = os.path.relpath(real, repo)
        if not rel.startswith(".."):
            self.written.setdefault(repo, set()).add(rel.replace(os.sep, "/"))

    def shell(self, cmd, base):
        cds = CD.findall(cmd)
        if cds:
            first = os.path.expanduser(cds[0])
            base = first if os.path.isabs(first) else os.path.join(base or self.cwd, first)
        for rx in SHELL_WRITE:
            for m in rx.finditer(cmd):
                for t in m.group(1).split():
                    self.note(t, base)
        for rx in INTERP_WRITE:
            for m in rx.finditer(cmd):
                self.note(m.group(1), base)
        for m in PATCH_HEADER.finditer(cmd):
            self.note(m.group(1), base)
        if COMMIT.search(cmd):
            target = re.findall(r"\bgit\s+-C\s+(" + PATH_TOKEN + ")", cmd)
            repo = repo_for(os.path.join(base or self.cwd, os.path.expanduser(target[0])) if target else (base or self.cwd), self.cfg)
            self.committed.add(repo or "*")
        if self.cfg.get("attribute_generators") and GENERATOR.search(cmd):
            repo = repo_for(base or self.cwd, self.cfg)
            if repo:
                self.generated.add(repo)
        return base

    def read(self, path):
        if not path or not os.path.isfile(path):
            return self
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            if size > 50_000_000:
                fh.seek(size - 50_000_000)
                fh.readline()
            lines = fh.read().decode("utf-8", "replace").splitlines()
        shell_cwd = self.cwd   # Claude Code's shell keeps its cwd from call to call
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict):
                continue
            if self.started is None and row.get("timestamp"):
                self.started = parse_ts(row["timestamp"])
            if isinstance(row.get("cwd"), str) and row.get("type") in ("user", "assistant"):
                shell_cwd = row["cwd"]
            # Claude Code: {"type": "assistant", "message": {"content": [{"type": "tool_use", ...}]}}
            msg = row.get("message") if isinstance(row.get("message"), dict) else None
            if msg and isinstance(msg.get("content"), list):
                for b in msg["content"]:
                    if not isinstance(b, dict):
                        continue
                    if b.get("type") == "tool_use":
                        name, inp = b.get("name") or "", b.get("input") or {}
                        if name in EDIT_TOOLS:
                            fp = inp.get("file_path") or inp.get("notebook_path")
                            if isinstance(fp, str):
                                self.note(fp, shell_cwd)
                        elif name in SHELL_TOOLS and isinstance(inp.get("command"), str):
                            self.shell(inp["command"], shell_cwd)
                            cds = CD.findall(inp["command"])
                            if cds and len(cds) == 1 and inp["command"].strip().startswith("cd "):
                                c = os.path.expanduser(cds[0])
                                shell_cwd = c if os.path.isabs(c) else os.path.join(shell_cwd or "", c)
                    elif b.get("type") == "text" and row.get("type") == "assistant":
                        self.last_reply = b.get("text") or self.last_reply
            # Codex: {"type": "response_item", "payload": {"type": "function_call" | "custom_tool_call", ...}}
            payload = row.get("payload") if row.get("type") == "response_item" else None
            if isinstance(payload, dict):
                kind = payload.get("type")
                if kind in ("function_call", "custom_tool_call", "local_shell_call"):
                    self.codex_call(payload)
                elif kind == "message" and payload.get("role") == "assistant":
                    text = " ".join(c.get("text", "") for c in payload.get("content") or [] if isinstance(c, dict))
                    if text.strip():
                        self.last_reply = text
        if self.started is None:
            try:
                self.started = os.path.getctime(path)
            except OSError:
                pass
        return self

    def codex_call(self, payload):
        raw = payload.get("arguments") or payload.get("input") or payload.get("action") or ""
        args = raw
        if isinstance(raw, str):
            try:
                args = json.loads(raw)
            except ValueError:
                args = raw
        base = self.cwd
        if isinstance(args, dict):
            base = args.get("workdir") or args.get("cwd") or base
            cmd = args.get("cmd") or args.get("command") or args.get("input") or ""
            if isinstance(cmd, list):
                cmd = " ".join(str(c) for c in cmd)
        else:
            cmd = str(args)
            # the exec wrapper embeds a JSON-ish call: tools.exec_command({cmd: "...", workdir: "..."})
            wd = re.findall(r'workdir\\?"?\s*:\s*\\?"([^"\\]+)', cmd)
            if wd:
                base = wd[-1]
            cmd = cmd.replace('\\"', '"').replace("\\n", "\n")
        self.shell(cmd, base)


def window_start(event, session, cfg):
    """When this session began, minus slack. Never "now": a floor of now would make every
    path look old and the guard would fail open."""
    sid = event.get("session_id") or ""
    starts = []
    if safe_id(sid):
        f = state_dir() / "sessions" / (sid + ".start")
        try:
            starts.append(float(f.read_text().strip()))
        except (OSError, ValueError):
            pass
    if session.started:
        starts.append(session.started)
    if not starts:
        return None
    return min(starts) - float(cfg.get("slack_seconds", 120))


# ---------------------------------------------------------------- leaves (the escape hatch)

def leaves_file():
    return state_dir() / "leaves.tsv"


def active_leaves(sid, cfg):
    """repo -> reason, for leaves this session recorded inside the TTL. A leave belongs to
    the session that wrote it: it never excuses another session's work."""
    found = {}
    if not safe_id(sid):
        return found
    ttl = float(cfg.get("leave_ttl_minutes", 120)) * 60
    try:
        rows = leaves_file().read_text().splitlines()
    except OSError:
        return found
    for row in rows:
        parts = row.split("\t", 3)
        if len(parts) != 4 or parts[2] != sid or not parts[3].strip():
            continue
        try:
            age = time.time() - float(parts[0])
        except ValueError:
            continue
        if 0 <= age <= ttl:
            found[parts[1]] = parts[3].strip()
    return found


def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


# ---------------------------------------------------------------- findings

def findings_for(session, start, cfg, event):
    repos = set(session.written) | session.generated
    cwd_repo = repo_for(event.get("cwd") or "", cfg) if event.get("cwd") else None
    if cwd_repo:
        repos.add(cwd_repo)
    out = []
    for repo in sorted(repos):
        targets = session.written.get(repo, set())
        pattern = machine_written(repo, cfg)
        mine = []
        if targets or repo in session.generated:
            for code, path in porcelain_paths(repo):
                clean = path.rstrip("/")
                if clean not in targets and repo not in session.generated:
                    if not any(t.startswith(clean + "/") for t in targets):
                        continue   # an untracked directory: owned only if we wrote inside it
                if pattern and pattern.search(clean):
                    continue       # a daemon's ledger, declared as such
                try:
                    if os.path.getmtime(os.path.join(repo, clean)) < start:
                        continue   # already dirty before this session opened
                except OSError:
                    pass           # deleted: this session deleted it, so it is this session's
                mine.append(clean)
        unpushed = []
        if repo in session.committed or "*" in session.committed:
            up = git(repo, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}").stdout.strip()
            if up:
                for l in git(repo, "log", "@{u}..HEAD", "--format=%ct%x09%h%x09%s").stdout.splitlines():
                    parts = l.split("\t", 2)
                    if len(parts) == 3 and float(parts[0]) >= start:
                        unpushed.append((parts[1], parts[2]))
            elif git(repo, "remote").stdout.strip():
                stamp = git(repo, "log", "-1", "--format=%ct").stdout.strip()
                if stamp and float(stamp) >= start:
                    branch = git(repo, "symbolic-ref", "--short", "HEAD").stdout.strip() or "HEAD"
                    unpushed.append(("-", "no upstream: branch %s tracks nothing, so these commits "
                                          "cannot leave this machine" % branch))
        if mine or unpushed:
            out.append((repo, mine, unpushed))
    return out


def block(reason):
    print(json.dumps({"decision": "block", "reason": reason}))
    return 0


def cmd_check(event):
    if os.environ.get("COMMIT_ON_EXIT_SKIP"):
        return 0
    cwd = event.get("cwd") or os.getcwd()
    cfg = load_config(cwd)
    sid = event.get("session_id") or "nosession"
    session = Session(cfg, cwd).read(event.get("transcript_path"))
    if not (session.written or session.generated or session.committed):
        return 0   # wrote nothing, committed nothing: a judge or a reader is never blocked
    start = window_start(event, session, cfg)
    if start is None:
        return 0
    findings = findings_for(session, start, cfg, event)
    me = Path(__file__).resolve()
    leaves = active_leaves(sid, cfg)
    def left(repo):
        return leaves.get(repo) or leaves.get(os.path.basename(repo))
    open_f = [f for f in findings if not left(f[0])]

    if not open_f:
        owed = [(f[0], left(f[0])) for f in findings if left(f[0])]
        if owed and safe_id(sid):
            reply = event.get("last_assistant_message") or session.last_reply or ""
            missing = [(r, why) for r, why in owed if norm(why) not in norm(reply)]
            mark = state_dir() / "sessions" / (sid + ".reminded")
            if reply and missing and not mark.exists():
                mark.parent.mkdir(parents=True, exist_ok=True)
                mark.write_text("1")
                return block("You left work uncommitted on purpose. The human has to hear why in your "
                             "final message. Say each reason below in your final reply, in these words:\n\n"
                             + "\n".join("  %s: %s" % (r, why) for r, why in missing))
        return 0

    counter = state_dir() / "sessions" / (sid + ".blocks")
    counter.parent.mkdir(parents=True, exist_ok=True)
    try:
        n = int(counter.read_text().strip() or 0)
    except (OSError, ValueError):
        n = 0
    lines = []
    for repo, mine, unpushed in open_f:
        lines.append("  " + repo)
        lines += ["      uncommitted  " + p for p in mine[:15]]
        if len(mine) > 15:
            lines.append("      uncommitted  ... and %d more" % (len(mine) - 15))
        lines += ["      unpushed     %s %s" % (h, s[:90]) for h, s in unpushed[:8]]
    limit = int(cfg.get("max_blocks", 3))
    if limit and n >= limit:
        print(json.dumps({"systemMessage": "commit-on-exit: this session ended with its own work "
                          "uncommitted or unpushed after %d reminders:\n%s" % (n, "\n".join(lines))}))
        return 0
    counter.write_text(str(n + 1))
    return block(
        "You are ending this session with work you did that is uncommitted or unpushed. Each path "
        "below was written by this session, during this session, and is not declared machine-written "
        "in the repo's %s:\n\n%s\n\n"
        "Finish it before you reply:\n"
        "  1. Stage your paths by name. Never `git add -A` or `git add .`: other sessions may have "
        "work in the same checkout, and a blanket add commits it.\n"
        "  2. Commit with a real message, fetch, reconcile with the remote and push. Never reset, stash "
        "or force-push. To land files you edited in place in a shared checkout in one step:\n"
        "       python3 %s land --repo <checkout> -m \"<message>\" <path> [<path> ...]\n"
        "  3. If a branch has no upstream, push it with `git push -u %s <branch>`.\n\n"
        "If a repo must genuinely stay uncommitted (a secret in the diff, a deliberate experiment, a "
        "change the human asked you to hold), do both:\n"
        "       python3 %s leave --session-id %s <repo> \"<the specific reason>\"\n"
        "and say that same reason to the human in your final message."
        % (cfg["declaration_file"], "\n".join(lines), me, cfg["remote"], me, sid))


def cmd_start(event):
    sid = event.get("session_id") or ""
    if not safe_id(sid):
        return 0
    f = state_dir() / "sessions" / (sid + ".start")
    f.parent.mkdir(parents=True, exist_ok=True)
    if not f.exists():
        f.write_text(str(time.time()))
    return 0


def cmd_leave(argv):
    sid = os.environ.get("COMMIT_ON_EXIT_SESSION") or os.environ.get("CLAUDE_SESSION_ID") or os.environ.get("CODEX_THREAD_ID") or ""
    if argv[:1] == ["--session-id"]:
        if len(argv) < 2:
            print("--session-id needs a value", file=sys.stderr)
            return 2
        sid, argv = argv[1], argv[2:]
    if not safe_id(sid):
        print("REFUSED: a leave must name its session. Pass --session-id <id> as the Stop hook printed it.", file=sys.stderr)
        return 2
    if len(argv) < 2:
        print('usage: commit_on_exit.py leave --session-id <id> <repo> "<why this must not be committed>"', file=sys.stderr)
        return 2
    repo, reason = argv[0], " ".join(argv[1:]).strip()
    if any(c in repo + reason for c in "\t\n\r"):
        print("REFUSED: repo and reason must each fit on one line.", file=sys.stderr)
        return 2
    low = reason.lower()
    if any(w in low for w in LAZY_REASONS):
        print('REFUSED: "%s" is not a reason. Commit the work, or say what specifically breaks or '
              "ships wrong if this diff is committed now." % reason, file=sys.stderr)
        return 3
    if len(reason) < 25:
        print("REFUSED: say what is in the diff and what goes wrong if it is committed (25 characters or more).", file=sys.stderr)
        return 3
    key = expand(repo) if os.path.exists(os.path.expanduser(repo)) else repo
    if os.path.exists(os.path.expanduser(repo)):
        top = git(key, "rev-parse", "--show-toplevel").stdout.strip()
        key = expand(top) if top else key
    with open(leaves_file(), "a") as fh:
        fh.write("%d\t%s\t%s\t%s\n" % (time.time(), key, sid, reason))
    print("recorded for session %s: %s left uncommitted: %s" % (sid, key, reason))
    print("Now say that reason to the human in your final message. The record is not the telling.")
    return 0


# ---------------------------------------------------------------- land

def merge3(base, ours, theirs):
    d = tempfile.mkdtemp(prefix="coe-merge-")
    try:
        paths = []
        for name, data in (("ours", ours), ("base", base), ("theirs", theirs)):
            p = os.path.join(d, name)
            with open(p, "wb") as fh:
                fh.write(data or b"")
            paths.append(p)
        r = subprocess.run(["git", "merge-file", "-p", *paths], capture_output=True)
        return r.stdout if r.returncode == 0 else None
    finally:
        shutil.rmtree(d, ignore_errors=True)


def blob_id(repo, rev, path):
    r = git(repo, "rev-parse", "--verify", "--quiet", "%s:%s" % (rev, path))
    return r.stdout.strip() if r.returncode == 0 else None


def blob_bytes(repo, oid):
    return git(repo, "cat-file", "blob", oid, binary=True).stdout if oid else None


def is_binary(b):
    return b is not None and b"\0" in b[:8000]


def restore_head(repo, path):
    """Put the checkout's HEAD copy of path back (or remove it when HEAD has none). Only
    called when the local bytes already equal the remote's, so nothing is lost."""
    gitw(repo, "restore", "--staged", "--", path)
    if blob_id(repo, "HEAD", path):
        gitw(repo, "checkout", "HEAD", "--", path)
    elif os.path.lexists(os.path.join(repo, path)):
        os.remove(os.path.join(repo, path))


def land(repo, paths, message, remote="origin", branch=None, log=None):
    """Commit the named paths onto <remote>/<branch> from a throwaway worktree. A path the
    remote changed since the checkout's HEAD is merged three ways; a conflict lands nothing.
    Normal commit hooks run. The push is a fast-forward; a race is rebased and retried. Then
    the checkout is fast-forwarded when nothing else blocks it. Never stashes, resets or
    force-pushes, and never commits in the shared checkout itself."""
    log = log or (lambda m: print(m, file=sys.stderr))
    if not message.strip():
        raise ValueError("a commit message is required (-m)")
    top = git(repo, "rev-parse", "--show-toplevel")
    if top.returncode:
        raise ValueError("%s is not a git checkout" % repo)
    repo = top.stdout.strip()
    branch = branch or git(repo, "symbolic-ref", "--short", "HEAD").stdout.strip() or "main"
    rel = []
    for p in paths:
        r = os.path.relpath(os.path.abspath(os.path.join(repo, p)), repo)
        if r.startswith("..") or r == ".":
            raise ValueError("%s is outside %s" % (p, repo))
        rel.append(r.replace(os.sep, "/"))
    rel = sorted(set(rel))
    if not rel:
        raise ValueError("name at least one path")
    ref = "refs/remotes/%s/%s" % (remote, branch)
    f = gitw(repo, "fetch", "--quiet", remote, "+refs/heads/%s:%s" % (branch, ref))
    if f.returncode:
        raise RuntimeError("fetch failed: " + f.stderr.strip())
    local = {}
    for p in rel:
        full = os.path.join(repo, p)
        if os.path.lexists(full) and not os.path.isfile(full):
            raise ValueError("%s is not a regular file" % p)
        local[p] = open(full, "rb").read() if os.path.isfile(full) else None

    work = tempfile.mkdtemp(prefix="coe-land-")
    os.rmdir(work)
    temp = "land/%d-%d" % (os.getpid(), int(time.time() * 1000))
    r = gitw(repo, "worktree", "add", "--quiet", "-b", temp, work, ref)
    if r.returncode:
        raise RuntimeError("worktree add failed: " + r.stderr.strip())
    changed, merged, already, commit = [], [], [], None
    try:
        for p in rel:
            mine = local[p]
            theirs_id, base_id = blob_id(work, "HEAD", p), blob_id(repo, "HEAD", p)
            theirs = blob_bytes(work, theirs_id)
            if mine == theirs:
                already.append(p)
                continue
            out = mine
            if theirs_id != base_id:
                base = blob_bytes(repo, base_id)
                if mine == base:
                    already.append(p)    # only the remote changed it
                    continue
                if mine is None or theirs is None or is_binary(mine) or is_binary(theirs) or is_binary(base):
                    raise RuntimeError("%s changed on the remote and here (deleted or binary); reconcile it by hand" % p)
                out = merge3(base, mine, theirs)
                if out is None:
                    raise RuntimeError("%s: the local edit conflicts with the remote's newer version; nothing landed" % p)
                merged.append(p)
            dest = os.path.join(work, p)
            if out is None:
                gitw(work, "rm", "--quiet", "--", p)
            else:
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with open(dest, "wb") as fh:
                    fh.write(out)
                src = os.path.join(repo, p)
                if os.path.exists(src):
                    os.chmod(dest, os.stat(src).st_mode & 0o777)
                a = gitw(work, "add", *(["-f"] if theirs_id else []), "--", p)
                if a.returncode:
                    raise RuntimeError("git add %s: %s" % (p, a.stderr.strip()))
            changed.append(p)
        if not changed:
            log("land: nothing to land; %d path(s) already match %s/%s" % (len(rel), remote, branch))
        else:
            c = gitw(work, "commit", "--quiet", "-m", message, "--", *changed)
            if c.returncode:
                raise RuntimeError("commit failed: " + (c.stderr or c.stdout).strip())
            for attempt in range(1, 5):
                pushed = gitw(work, "push", "--quiet", remote, "HEAD:refs/heads/" + branch)
                if pushed.returncode == 0:
                    break
                if attempt == 4:
                    raise RuntimeError("push failed: " + pushed.stderr.strip())
                gitw(work, "fetch", "--quiet", remote, "+refs/heads/%s:%s" % (branch, ref))
                if gitw(work, "rebase", "--quiet", ref).returncode:
                    gitw(work, "rebase", "--abort")
                    raise RuntimeError("%s moved and the landed paths conflict with it; nothing pushed" % branch)
            commit = git(work, "rev-parse", "HEAD").stdout.strip()
            log("land: landed %d path(s) on %s/%s as %s%s" % (len(changed), remote, branch, commit[:10],
                " (merged with the remote: %s)" % ", ".join(merged) if merged else ""))
    finally:
        gitw(repo, "worktree", "remove", "--force", work)
        shutil.rmtree(work, ignore_errors=True)
        gitw(repo, "worktree", "prune")
        gitw(repo, "branch", "--quiet", "-D", temp)

    # Bring the checkout up to date. Each landed path whose local copy is unchanged since it was
    # read is now in history: put the HEAD copy back so the fast-forward can replace it.
    gitw(repo, "fetch", "--quiet", remote, "+refs/heads/%s:%s" % (branch, ref))
    current = git(repo, "symbolic-ref", "--short", "HEAD").stdout.strip()
    if commit and current == branch:
        for p in changed:
            full = os.path.join(repo, p)
            now = open(full, "rb").read() if os.path.isfile(full) else None
            if now == local[p]:
                restore_head(repo, p)
        ff = gitw(repo, "merge", "--ff-only", "--quiet", ref)
        if ff.returncode:
            log("land: the commit is on the remote, but the checkout could not fast-forward: " + ff.stderr.strip()[-300:])
    return {"commit": commit, "landed": changed, "already": already, "merged": merged}


def cmd_land(argv):
    repo, message, remote, branch, paths = os.getcwd(), "", "origin", None, []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--repo":
            repo, i = argv[i + 1], i + 2
        elif a in ("-m", "--message"):
            message, i = argv[i + 1], i + 2
        elif a == "--remote":
            remote, i = argv[i + 1], i + 2
        elif a == "--branch":
            branch, i = argv[i + 1], i + 2
        elif a == "--":
            paths += argv[i + 1:]
            break
        else:
            paths.append(a)
            i += 1
    try:
        print(json.dumps(land(repo, paths, message, remote, branch)))
        return 0
    except (ValueError, RuntimeError) as e:
        print("land: %s" % e, file=sys.stderr)
        return 1


# ---------------------------------------------------------------- reconcile

def reconcile(repo, cfg, session=None, start=None, log=None):
    """Keep one shared checkout in step with its upstream. Pushes local commits that fast-forward
    the remote. Fast-forwards when behind. When dirty files block the fast-forward, a file whose
    bytes already equal the remote's is backed up and cleared (nothing is lost); a file this
    session owns is landed first; anything else is someone else's work and is left alone."""
    log = log if log is not None else []
    name = os.path.basename(repo)
    branch = git(repo, "symbolic-ref", "--short", "HEAD").stdout.strip()
    if not branch or git(repo, "rev-parse", "--abbrev-ref", "@{u}").returncode:
        return log
    if gitw(repo, "fetch", "--quiet", timeout=120).returncode:
        log.append("%s: fetch failed" % name)
        return log
    counts = git(repo, "rev-list", "--left-right", "--count", "HEAD...@{u}").stdout.split()
    if len(counts) != 2:
        return log
    ahead, behind = int(counts[0]), int(counts[1])
    if ahead and not behind:
        upstream = git(repo, "rev-parse", "--abbrev-ref", "@{u}").stdout.strip()
        rem, _, rbranch = upstream.partition("/")
        r = gitw(repo, "push", "--quiet", rem, "HEAD:refs/heads/" + rbranch)
        log.append("%s: pushed %d commit(s)" % (name, ahead) if r.returncode == 0 else "%s: push failed: %s" % (name, r.stderr.strip()[:200]))
        return log
    if not behind:
        return log
    if ahead:
        log.append("%s: %d local commit(s) and %d behind; rebase or merge them by hand (never force-push)" % (name, ahead, behind))
        return log
    if gitw(repo, "merge", "--ff-only", "--quiet", "@{u}").returncode == 0:
        log.append("%s: fast-forwarded %d commit(s)" % (name, behind))
        return log
    incoming = set(git(repo, "diff", "--name-only", "HEAD", "@{u}").stdout.splitlines())
    owned = (session.written.get(repo, set()) if session else set())
    backup = os.path.join(cfg.get("backup_dir") or str(state_dir() / "backups"), time.strftime("%Y%m%d-%H%M%S"), name)
    cleared, to_land, foreign = [], [], []
    for code, path in porcelain_paths(repo):
        if path not in incoming:
            continue
        full = os.path.join(repo, path)
        remote_bytes = blob_bytes(repo, blob_id(repo, "@{u}", path))
        mine = open(full, "rb").read() if os.path.isfile(full) else None
        if mine is not None and mine == remote_bytes:
            os.makedirs(os.path.dirname(os.path.join(backup, path)), exist_ok=True)
            shutil.copy2(full, os.path.join(backup, path))
            restore_head(repo, path)
            cleared.append(path)
        elif path in owned and (start is None or not os.path.exists(full) or os.path.getmtime(full) >= start):
            to_land.append(path)
        else:
            foreign.append(path)
    if to_land:
        try:
            land(repo, to_land, "Land this session's work that blocked syncing with the remote", log=lambda m: None)
            log.append("%s: landed %d file(s) of this session's" % (name, len(to_land)))
        except (ValueError, RuntimeError) as e:
            log.append("%s: land failed: %s" % (name, e))
    r = gitw(repo, "merge", "--ff-only", "--quiet", "@{u}")
    if r.returncode == 0:
        log.append("%s: fast-forwarded %d commit(s)%s" % (name, behind, "; cleared %d file(s) identical to the remote, backup %s" % (len(cleared), backup) if cleared else ""))
    else:
        log.append("%s: still %d behind%s" % (name, behind, "; blocked by %d uncommitted file(s) that are not this session's: %s" % (len(foreign), ", ".join(foreign[:5])) if foreign else ""))
    return log


def cmd_reconcile(event):
    if os.environ.get("COMMIT_ON_EXIT_SKIP"):
        return 0
    cwd = event.get("cwd") or os.getcwd()
    cfg = load_config(cwd)
    session = Session(cfg, cwd).read(event.get("transcript_path"))
    start = window_start(event, session, cfg)
    log = []
    for repo in sorted(set(cfg["shared_checkouts"])):
        if os.path.isdir(repo) and not under(repo, cfg["exclude"]):
            try:
                reconcile(repo, cfg, session, start, log)
            except Exception as e:  # a reconcile error must never wedge the stop
                log.append("%s: reconcile error %s" % (os.path.basename(repo), e))
    if log:
        print(json.dumps({"systemMessage": "commit-on-exit reconcile: " + " | ".join(log)}))
    return 0


# ---------------------------------------------------------------- main

def read_event():
    try:
        data = sys.stdin.read()
        return json.loads(data) if data.strip() else {}
    except ValueError:
        return {}


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    cmd, rest = argv[0], argv[1:]
    if cmd == "check":
        return cmd_check(read_event())
    if cmd == "start":
        return cmd_start(read_event())
    if cmd == "reconcile":
        return cmd_reconcile(read_event())
    if cmd == "leave":
        return cmd_leave(rest)
    if cmd == "land":
        return cmd_land(rest)
    print(__doc__)
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception as e:
        # A crash in a Stop hook must not trap the session; say what broke instead.
        print(json.dumps({"systemMessage": "commit-on-exit error: %s" % e}))
        sys.exit(0)
