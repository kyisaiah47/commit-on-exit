"""End-to-end tests. Each test builds throwaway git repos (a bare origin and clones) in a temp
dir, writes a fake transcript in Claude Code or Codex format, and runs the hook as a subprocess
the way the host would."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "coe" / "commit_on_exit.py"


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(os.path.realpath(self.tmp.name))
        gitconfig = self.root / "gitconfig"
        gitconfig.write_text("[user]\n\tname = Test\n\temail = test@example.com\n[init]\n\tdefaultBranch = main\n")
        self.env = dict(os.environ, COMMIT_ON_EXIT_STATE=str(self.root / "state"),
                        COMMIT_ON_EXIT_CONFIG=str(self.root / "config.json"),
                        GIT_CONFIG_GLOBAL=str(gitconfig), GIT_CONFIG_NOSYSTEM="1",
                        HOME=str(self.root / "home"))
        for k in ("COMMIT_ON_EXIT_SKIP", "COMMIT_ON_EXIT_SESSION", "CLAUDE_SESSION_ID", "CODEX_THREAD_ID"):
            self.env.pop(k, None)
        (self.root / "home").mkdir()
        self.config({})
        self.origin = self.root / "origin.git"
        self.git(self.root, "init", "-q", "--bare", str(self.origin))
        self.repo = self.clone("work")
        (self.repo / "app.py").write_text("print('one')\n")
        (self.repo / "notes.txt").write_text("a\nb\nc\nd\ne\n")
        self.git(self.repo, "add", "app.py", "notes.txt")
        self.git(self.repo, "commit", "-q", "-m", "init")
        self.git(self.repo, "push", "-q", "-u", "origin", "main")
        self.started = time.time() - 30
        self.calls = []

    def tearDown(self):
        self.tmp.cleanup()

    def config(self, cfg):
        (self.root / "config.json").write_text(json.dumps(cfg))

    def git(self, cwd, *args):
        r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def clone(self, name):
        dest = self.root / name
        self.git(self.root, "clone", "-q", str(self.origin), str(dest))
        return dest

    def old(self, path):
        t = self.started - 3600
        os.utime(path, (t, t))

    # ---- transcripts
    def edit(self, path):
        self.calls.append({"type": "assistant", "timestamp": iso(time.time()), "cwd": str(self.repo),
                           "message": {"content": [{"type": "tool_use", "name": "Write", "input": {"file_path": str(path)}}]}})

    def bash(self, command, cwd=None):
        self.calls.append({"type": "assistant", "timestamp": iso(time.time()), "cwd": str(cwd or self.repo),
                           "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": command}}]}})

    def say(self, text):
        self.calls.append({"type": "assistant", "timestamp": iso(time.time()),
                           "message": {"content": [{"type": "text", "text": text}]}})

    def transcript(self):
        t = self.root / "transcript.jsonl"
        rows = [{"type": "user", "timestamp": iso(self.started), "cwd": str(self.repo),
                 "message": {"role": "user", "content": "do the thing"}}] + self.calls
        t.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        return t

    def run_cmd(self, *args, event=None):
        return subprocess.run([sys.executable, str(SCRIPT), *args], input=json.dumps(event or {}),
                              text=True, capture_output=True, env=self.env)

    def stop(self, sid="s1", cwd=None, transcript=None, **extra):
        ev = {"session_id": sid, "transcript_path": str(transcript or self.transcript()),
              "cwd": str(cwd or self.repo), "hook_event_name": "Stop", **extra}
        p = self.run_cmd("check", event=ev)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout) if p.stdout.strip() else {}

    def blocked(self, **kw):
        out = self.stop(**kw)
        return out.get("decision") == "block", out.get("reason", "")


class CheckTest(Base):
    def test_own_uncommitted_edit_blocks(self):
        (self.repo / "app.py").write_text("print('two')\n")
        self.edit(self.repo / "app.py")
        b, reason = self.blocked()
        self.assertTrue(b)
        self.assertIn("uncommitted  app.py", reason)
        self.assertIn("leave --session-id s1", reason)

    def test_committed_and_pushed_passes(self):
        (self.repo / "app.py").write_text("print('two')\n")
        self.edit(self.repo / "app.py")
        self.git(self.repo, "commit", "-q", "-am", "two")
        self.git(self.repo, "push", "-q")
        self.bash("git commit -am two && git push")
        self.assertFalse(self.blocked()[0])

    def test_committed_not_pushed_blocks(self):
        (self.repo / "app.py").write_text("print('two')\n")
        self.git(self.repo, "commit", "-q", "-am", "two")
        self.edit(self.repo / "app.py")
        self.bash("git commit -am two")
        b, reason = self.blocked()
        self.assertTrue(b)
        self.assertIn("unpushed", reason)

    def test_no_upstream_blocks(self):
        self.git(self.repo, "checkout", "-q", "-b", "feature")
        (self.repo / "app.py").write_text("print('f')\n")
        self.git(self.repo, "commit", "-q", "-am", "f")
        self.bash("git commit -am f")
        b, reason = self.blocked()
        self.assertTrue(b)
        self.assertIn("no upstream", reason)

    def test_dirty_before_session_never_blocks(self):
        (self.repo / "app.py").write_text("stale edit\n")
        self.old(self.repo / "app.py")
        self.edit(self.repo / "app.py")   # even named in the transcript, the mtime is old
        (self.repo / "mine.txt").write_text("x\n")
        self.edit(self.repo / "mine.txt")
        b, reason = self.blocked()
        self.assertTrue(b)
        self.assertIn("mine.txt", reason)
        self.assertNotIn("app.py", reason)

    def test_other_agents_dirty_work_is_not_mine(self):
        # A concurrent agent in the same checkout wrote other.py during our window.
        (self.repo / "other.py").write_text("theirs\n")
        (self.repo / "notes.txt").write_text("theirs too\n")
        self.bash("git status && git diff notes.txt && cat other.py")   # looking adopts nothing
        self.assertFalse(self.blocked()[0])
        (self.repo / "mine.py").write_text("mine\n")
        self.edit(self.repo / "mine.py")
        b, reason = self.blocked()
        self.assertTrue(b)
        self.assertIn("mine.py", reason)
        self.assertNotIn("other.py", reason)
        self.assertNotIn("notes.txt", reason)

    def test_machine_written_declaration_skips(self):
        (self.repo / ".machine-written").write_text("# daemon output\n^state/\n")
        self.git(self.repo, "add", ".machine-written")
        self.git(self.repo, "commit", "-q", "-m", "declare")
        self.git(self.repo, "push", "-q")
        (self.repo / "state").mkdir()
        (self.repo / "state" / "ledger.json").write_text("{}")
        self.edit(self.repo / "state" / "ledger.json")
        self.assertFalse(self.blocked()[0])

    def test_custom_declaration_file_name(self):
        self.config({"declaration_file": ".generated-paths"})
        (self.repo / ".generated-paths").write_text("\\.lock$\n")
        (self.repo / "deps.lock").write_text("x")
        self.edit(self.repo / "deps.lock")
        self.assertFalse(self.blocked()[0])
        self.config({})                          # under the default name the same path is owned
        self.assertTrue(self.blocked()[0])

    def test_judge_session_never_blocked(self):
        # Others left unpushed commits and dirt in the checkout; a reader with no writes passes.
        (self.repo / "app.py").write_text("someone\n")
        self.git(self.repo, "commit", "-q", "-am", "someone else's commit")
        (self.repo / "notes.txt").write_text("dirt\n")
        self.bash("git log --oneline && git status")
        self.say("Verdict: the layout passes.")
        self.assertFalse(self.blocked()[0])

    def test_skip_env(self):
        (self.repo / "app.py").write_text("x\n")
        self.edit(self.repo / "app.py")
        self.env["COMMIT_ON_EXIT_SKIP"] = "1"
        self.assertFalse(self.blocked()[0])

    def test_shell_write_targets(self):
        cases = {
            "echo hi > out.txt": "out.txt",
            "printf x | tee -a log.md": "log.md",
            "sed -i '' 's/a/b/' notes.txt": "notes.txt",
            "cp app.py copy.py": "copy.py",
            "touch new.txt": "new.txt",
            "python3 - <<'PY'\nopen('gen.json', 'w').write('{}')\nPY": "gen.json",
            "node -e \"require('fs').writeFileSync('n.js', '1')\"": "n.js",
        }
        for i, (cmd, target) in enumerate(cases.items()):
            with self.subTest(cmd=cmd):
                self.calls = []
                p = self.repo / target
                p.write_text(p.read_text() + "edit\n" if p.exists() else "new\n")
                self.bash(cmd)
                b, reason = self.blocked(sid="shell%d" % i)
                self.assertTrue(b, cmd)
                self.assertIn(target, reason)
                self.git(self.repo, "add", target)
                self.git(self.repo, "commit", "-q", "-m", target)
                self.git(self.repo, "push", "-q")

    def test_cd_then_relative_write(self):
        other = self.clone("second")
        (other / "rel.txt").write_text("x\n")
        self.bash("cd %s && echo x > rel.txt" % other, cwd=self.root)
        b, reason = self.blocked(cwd=self.root)
        self.assertTrue(b)
        self.assertIn(str(other), reason)
        self.assertIn("rel.txt", reason)

    def test_roots_and_exclude(self):
        (self.repo / "app.py").write_text("x\n")
        self.edit(self.repo / "app.py")
        self.config({"roots": [str(self.root / "elsewhere")]})
        self.assertFalse(self.blocked()[0])
        self.config({"exclude": [str(self.repo)]})
        self.assertFalse(self.blocked()[0])
        self.config({"roots": [str(self.root)]})
        self.assertTrue(self.blocked()[0])

    def test_max_blocks_lets_through_with_message(self):
        self.config({"max_blocks": 2})
        (self.repo / "app.py").write_text("x\n")
        self.edit(self.repo / "app.py")
        self.assertTrue(self.blocked()[0])
        self.assertTrue(self.blocked()[0])
        out = self.stop()
        self.assertNotIn("decision", out)
        self.assertIn("app.py", out["systemMessage"])

    def test_codex_transcript(self):
        (self.repo / "patched.py").write_text("x\n")
        (self.repo / "redirect.txt").write_text("y\n")
        rows = [
            {"timestamp": iso(self.started), "type": "session_meta", "payload": {"cwd": str(self.repo)}},
            {"timestamp": iso(time.time()), "type": "response_item", "payload": {
                "type": "custom_tool_call", "name": "apply_patch",
                "input": "*** Begin Patch\n*** Add File: patched.py\n+x\n*** End Patch\n"}},
            {"timestamp": iso(time.time()), "type": "response_item", "payload": {
                "type": "function_call", "name": "exec_command",
                "arguments": json.dumps({"cmd": "echo y > redirect.txt", "workdir": str(self.repo)})}},
        ]
        t = self.root / "rollout.jsonl"
        t.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        b, reason = self.blocked(transcript=t)
        self.assertTrue(b)
        self.assertIn("patched.py", reason)
        self.assertIn("redirect.txt", reason)

    def test_session_start_record_widens_window(self):
        # The transcript starts late, but `start` recorded the real beginning.
        p = self.run_cmd("start", event={"session_id": "s1"})
        self.assertEqual(p.returncode, 0)
        (self.repo / "early.txt").write_text("x\n")
        self.edit(self.repo / "early.txt")
        self.started = time.time() + 600
        self.assertTrue(self.blocked()[0])


class LeaveTest(Base):
    def leave(self, *args, sid="s1"):
        return self.run_cmd("leave", "--session-id", sid, *args)

    def dirty(self):
        (self.repo / "app.py").write_text("half done\n")
        self.edit(self.repo / "app.py")

    def test_lazy_and_short_reasons_refused(self):
        self.assertEqual(self.leave(str(self.repo), "out of scope for this task, will do it later").returncode, 3)
        self.assertEqual(self.leave(str(self.repo), "not now").returncode, 3)
        self.assertEqual(self.run_cmd("leave", str(self.repo), "a long enough reason that names no session").returncode, 2)

    def test_leave_lets_stop_through_for_its_session_only(self):
        self.dirty()
        reason = "the diff contains a test API key that must not reach the remote"
        p = self.leave(str(self.repo), reason)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("say that reason", p.stdout)
        self.say("Done. I left app.py uncommitted: " + reason + ".")
        self.assertFalse(self.blocked()[0])
        self.assertTrue(self.blocked(sid="s2")[0])   # another session's work is not excused

    def test_leave_by_repo_name_from_subdir(self):
        self.dirty()
        (self.repo / "sub").mkdir()
        p = self.leave(str(self.repo / "sub"), "half of a two-step migration; the second half lands tomorrow morning")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.say("I left it: half of a two-step migration; the second half lands tomorrow morning")
        self.assertFalse(self.blocked()[0])

    def test_reason_must_be_said_to_the_human(self):
        self.dirty()
        reason = "the diff contains a test API key that must not reach the remote"
        self.leave(str(self.repo), reason)
        self.say("All done!")
        b, msg = self.blocked()
        self.assertTrue(b)
        self.assertIn(reason, msg)
        self.assertFalse(self.blocked()[0])           # one reminder, then it lets the stop through

    def test_last_assistant_message_from_event(self):
        self.dirty()
        reason = "the diff contains a test API key that must not reach the remote"
        self.leave(str(self.repo), reason)
        self.assertFalse(self.blocked(last_assistant_message="Left app.py: " + reason)[0])

    def test_expired_leave_does_not_excuse(self):
        self.dirty()
        self.config({"leave_ttl_minutes": 0})
        self.leave(str(self.repo), "the diff contains a test API key that must not reach the remote")
        time.sleep(1.1)
        self.assertTrue(self.blocked()[0])


class LandTest(Base):
    def land(self, repo, *paths, msg="land"):
        return self.run_cmd("land", "--repo", str(repo), "-m", msg, *paths)

    def test_land_merges_with_newer_remote(self):
        other = self.clone("other")
        (other / "notes.txt").write_text("A\nb\nc\nd\ne\n")
        self.git(other, "commit", "-q", "-am", "remote edit at top")
        self.git(other, "push", "-q")
        (self.repo / "notes.txt").write_text("a\nb\nc\nd\nE\n")   # our edit at the bottom
        (self.repo / "stranger.txt").write_text("not mine\n")       # someone else's dirt stays
        p = self.land(self.repo, "notes.txt")
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout)
        self.assertEqual(out["merged"], ["notes.txt"])
        self.git(other, "pull", "-q")
        self.assertEqual((other / "notes.txt").read_text(), "A\nb\nc\nd\nE\n")
        self.assertEqual((self.repo / "notes.txt").read_text(), "A\nb\nc\nd\nE\n")
        status = self.git(self.repo, "status", "--porcelain")
        self.assertNotIn("notes.txt", status)
        self.assertIn("stranger.txt", status)
        self.assertEqual(self.git(self.repo, "rev-parse", "HEAD"), self.git(self.repo, "rev-parse", "origin/main"))
        self.assertEqual(self.git(self.repo, "worktree", "list").count("\n"), 1)

    def test_land_conflict_lands_nothing(self):
        other = self.clone("other")
        (other / "notes.txt").write_text("a\nb\nTHEIRS\nd\ne\n")
        self.git(other, "commit", "-q", "-am", "theirs")
        self.git(other, "push", "-q")
        before = self.git(other, "rev-parse", "HEAD")
        (self.repo / "notes.txt").write_text("a\nb\nOURS\nd\ne\n")
        p = self.land(self.repo, "notes.txt")
        self.assertEqual(p.returncode, 1)
        self.assertIn("conflicts", p.stderr)
        self.assertEqual(self.git(self.root, "--git-dir", str(self.origin), "rev-parse", "main"), before)
        self.assertEqual((self.repo / "notes.txt").read_text(), "a\nb\nOURS\nd\ne\n")   # local copy untouched

    def test_land_new_file_and_outside_path(self):
        (self.repo / "new.md").write_text("hello\n")
        p = self.land(self.repo, "new.md")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("new.md", self.git(self.root, "--git-dir", str(self.origin), "ls-tree", "--name-only", "main"))
        self.assertEqual(self.land(self.repo, "../escape.txt").returncode, 1)


class ReconcileTest(Base):
    def reconcile(self, transcript=None):
        ev = {"session_id": "s1", "cwd": str(self.repo), "transcript_path": str(transcript or self.transcript())}
        p = self.run_cmd("reconcile", event=ev)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)["systemMessage"] if p.stdout.strip() else ""

    def remote_change(self, name="app.py", text="print('remote')\n"):
        other = self.clone("other-%d" % len(list(self.root.iterdir())))
        (other / name).write_text(text)
        self.git(other, "add", name)
        self.git(other, "commit", "-q", "-m", "remote " + name)
        self.git(other, "push", "-q")

    def test_unconfigured_is_noop(self):
        self.remote_change()
        self.assertEqual(self.reconcile(), "")

    def test_push_when_only_ahead(self):
        self.config({"shared_checkouts": [str(self.repo)]})
        (self.repo / "app.py").write_text("ahead\n")
        self.git(self.repo, "commit", "-q", "-am", "ahead")
        self.assertIn("pushed 1", self.reconcile())

    def test_clears_identical_blocker_with_backup(self):
        self.config({"shared_checkouts": [str(self.repo)], "backup_dir": str(self.root / "bk")})
        self.remote_change("app.py", "print('remote')\n")
        (self.repo / "app.py").write_text("print('remote')\n")   # same bytes as the remote
        msg = self.reconcile()
        self.assertIn("fast-forwarded", msg)
        self.assertEqual(self.git(self.repo, "status", "--porcelain"), "")
        self.assertTrue(list((self.root / "bk").rglob("app.py")))

    def test_leaves_someone_elses_blocker_alone(self):
        self.config({"shared_checkouts": [str(self.repo)]})
        self.remote_change("app.py", "print('remote')\n")
        (self.repo / "app.py").write_text("another agent's edit\n")
        msg = self.reconcile()
        self.assertIn("not this session's", msg)
        self.assertEqual((self.repo / "app.py").read_text(), "another agent's edit\n")

    def test_lands_own_blocker_then_fast_forwards(self):
        self.config({"shared_checkouts": [str(self.repo)]})
        self.remote_change("notes.txt", "A\nb\nc\nd\ne\n")
        (self.repo / "notes.txt").write_text("a\nb\nc\nd\nE\n")
        self.edit(self.repo / "notes.txt")
        msg = self.reconcile()
        self.assertIn("landed 1", msg)
        self.assertIn("fast-forwarded", msg)
        self.assertEqual((self.repo / "notes.txt").read_text(), "A\nb\nc\nd\nE\n")
        self.assertEqual(self.git(self.repo, "status", "--porcelain"), "")


if __name__ == "__main__":
    unittest.main()
