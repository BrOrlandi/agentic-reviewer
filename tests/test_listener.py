"""The listener after the review/follow split: it opens `/agentic-reviewer:follow … review-first`, still recognizes
sessions opened as `/agentic-reviewer:review` before the split, leaves PRs another session follows alone, and its
`follow` command opens one PR only. Orca, gh, Slack and Claude are stubbed: nothing is opened or sent.

Needs the listener's dependencies: `uv run --with websockets --with pyyaml python -m unittest discover -s tests`.
Without them these tests are skipped."""
from __future__ import annotations

import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from helpers import ROOT, foreign_process

# HOME is read at import: point it at a throwaway folder before loading the module.
_TMP = tempfile.TemporaryDirectory(prefix="agentic-reviewer-test-")
os.environ["AGENTIC_REVIEWER_HOME"] = _TMP.name

try:
    import websockets  # noqa: F401
    import yaml  # noqa: F401
    _spec = importlib.util.spec_from_file_location("listener", ROOT / "listener" / "listener.py")
    L = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(L)
except ImportError:
    L = None


@unittest.skipIf(L is None, "listener dependencies missing: run with uv (see the module docstring)")
class Listener(unittest.TestCase):
    def setUp(self):
        self.home = Path(_TMP.name).resolve()
        self.assertEqual(L.HOME.resolve(), self.home)  # never the real ~/.agentic-reviewer
        (self.home / "loops").mkdir(exist_ok=True)
        cfg = self.home / "reviewer.yaml"
        clones = self.home / "code"
        (clones / "web" / ".git").mkdir(parents=True, exist_ok=True)
        cfg.write_text(json.dumps({"github": {"allowed_orgs": ["acme"], "clones_dir": str(clones)},
                                   "orca": {"worktree": str(self.home)},
                                   "review": {"model": "m", "effort": "low", "max_rounds": 3}}))
        L.CFG = L.Config(cfg)
        self.orca_calls: list[tuple] = []
        self._orca = L.orca
        L.orca = self.fake_orca
        for f in self.home.glob("loops/*"):
            f.unlink()
        (self.home / "state.json").unlink(missing_ok=True)

    def tearDown(self):
        L.orca = self._orca

    def fake_orca(self, *args):
        self.orca_calls.append(args)
        out = {"result": {"terminal": {"handle": "term_1"}}}
        return subprocess.CompletedProcess(args, 0, json.dumps(out), "")

    def test_listener_sessions_review_first_then_follow(self):
        handle = L.launch("https://github.com/acme/web/pull/42", "acme", "web", "42", "review_request", "C1", "1.2")
        self.assertEqual(handle, "term_1")
        create = self.orca_calls[0]
        cmd = create[create.index("--command") + 1]
        self.assertIn("'/agentic-reviewer:follow https://github.com/acme/web/pull/42 review-first mode=review "
                      "close-terminal max-rounds=3 slack=C1:1.2", cmd)
        self.assertIn(f"reviewer={self.home}", cmd)
        self.assertIn(f"clone={self.home / 'code' / 'web'}", cmd)
        self.assertNotIn("/agentic-reviewer:review ", cmd)
        self.assertEqual(create[create.index("--title") + 1], "PR web#42")

    def test_deploy_mode_is_passed_on(self):
        self.assertIn(" mode=deploy ", L.session_command("u", "web", "deploy_approval"))

    def test_sessions_from_before_and_after_the_split_are_recognized(self):
        for skill in ("review", "follow"):
            m = L.REVIEW_CMD.match(f"'/agentic-reviewer:{skill} https://github.com/acme/web/pull/7 close-terminal'")
            self.assertEqual((m[1], m[2], m[3]), ("acme", "web", "7"), skill)
        self.assertIsNone(L.REVIEW_CMD.match("'/agentic-reviewer:start'"))

    def test_first_prompt_of_a_resumed_session(self):
        for skill in ("review", "follow"):
            t = self.home / f"{skill}.jsonl"
            t.write_text(json.dumps({"type": "user", "message": {"content":
                f"<command-name>/agentic-reviewer:{skill}</command-name> <command-args>"
                f"https://github.com/acme/web/pull/9 close-terminal</command-args>"}}) + "\n")
            self.assertTrue(L.REVIEW_CMD.match(L.first_prompt(t)), skill)

    def test_terminal_pr_reads_both_launch_commands(self):
        for skill in ("review", "follow"):  # `review` looped before the split; `follow` is the listener's with review-first
            L.orca = lambda *a, s=skill: subprocess.CompletedProcess(a, 0, json.dumps({"result": {"terminal": {
                "tail": [f"$ claude --model m '/agentic-reviewer:{s} https://github.com/acme/web/pull/5 review-first'"]}}}), "")
            self.assertEqual(L.terminal_pr({"handle": "h", "title": ""}, {}), "acme/web#5", skill)

    def test_standalone_follow_sessions_are_not_adopted_by_the_listener(self):
        def tail(cmd):
            return lambda *a: subprocess.CompletedProcess(a, 0, json.dumps({"result": {"terminal": {
                "tail": [f"$ claude --model m '{cmd}'"]}}}), "")
        L.orca = tail("/agentic-reviewer:follow https://github.com/acme/web/pull/5 mode=review close-terminal")
        self.assertIsNone(L.terminal_pr({"handle": "h", "title": "Follow web#5"}, {}))
        L.orca = tail("/agentic-reviewer:follow https://github.com/acme/web/pull/5 review-first mode=review")
        self.assertEqual(L.terminal_pr({"handle": "h", "title": "PR web#5"}, {}), "acme/web#5")

    def test_a_resumed_standalone_follow_is_not_adopted(self):
        L.orca = lambda *a: subprocess.CompletedProcess(a, 0, json.dumps({"result": {"terminal": {
            "tail": ["$ claude --resume 12345678-1234-1234-1234-123456789abc"]}}}), "")
        project = Path.home() / ".claude" / "projects"
        saved = Path.home
        fake_home = self.home / "userhome"
        t = fake_home / ".claude" / "projects" / "p" / "12345678-1234-1234-1234-123456789abc.jsonl"
        t.parent.mkdir(parents=True, exist_ok=True)
        t.write_text(json.dumps({"type": "user", "message": {"content":
            "/agentic-reviewer:follow https://github.com/acme/web/pull/6 close-terminal"}}) + "\n")
        Path.home = staticmethod(lambda: fake_home)
        try:
            self.assertIsNone(L.terminal_pr({"handle": "h", "title": "Follow web#6"}, {}))
        finally:
            Path.home = saved
        self.assertTrue(project)  # the real folder was never read

    def test_follow_command_keeps_the_org_gate(self):
        for url, why in (("https://github.com/evil/x/pull/1", "not in github.allowed_orgs"),
                         ("https://github.com/acme/sandbox/pull/2", "blocked repository")):
            L.CFG.blocked_repos = {"acme/sandbox"}
            with redirect_stdout(io.StringIO()) as out:
                code = L.follow_command([url], "", dry_run=False)
            self.assertEqual(code, 2)
            self.assertIn(why, out.getvalue())
        self.assertEqual(self.orca_calls, [])

    def test_follow_command_takes_a_suggest_owners_pr_only_once_reviewed(self):
        L.CFG.suggest_owners = {"me"}
        url = "https://github.com/me/side/pull/3"
        with redirect_stdout(io.StringIO()) as out:
            code = L.follow_command([url], "", dry_run=False)
        self.assertEqual(code, 2)
        self.assertIn("has not been reviewed yet", out.getvalue())
        self.assertEqual(self.orca_calls, [])
        (self.home / "loops" / "me-side-3.json").write_text(json.dumps({"reviewed_sha": "a", "mode": "review"}))
        with redirect_stdout(io.StringIO()) as out:
            code = L.follow_command([url], "", dry_run=True)
        self.assertEqual(code, 0)
        self.assertIn(f"/agentic-reviewer:follow {url} mode=review", out.getvalue())

    def test_a_pr_followed_elsewhere_is_not_opened_again(self):
        other = foreign_process()
        calls = []
        saved = L.attach, L._consider
        L.attach = lambda *a, **k: calls.append("attach")
        L._consider = lambda *a, **k: calls.append("consider") or True
        try:
            (self.home / "loops" / "acme-web-42.follow.pid").write_text(f"{other.pid}\n")
            L.consider("https://github.com/acme/web/pull/42", "acme", "web", "42", message="", channel="C", ts="1",
                       explicit=True, origin="Slack DM")
            self.assertEqual(calls, ["attach"])
        finally:
            L.attach, L._consider = saved
            other.kill()
            other.wait()

    def test_a_stale_follow_lock_does_not_block(self):
        dead = foreign_process()
        dead.kill()
        dead.wait()
        (self.home / "loops" / "acme-web-42.follow.pid").write_text(f"{dead.pid}\n")
        self.assertEqual(L.follower_alive("acme", "web", "42"), 0)

    def test_follow_command_opens_only_that_pr_without_review_first(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = L.follow_command(["https://github.com/acme/web/pull/42"], "", dry_run=True)
        self.assertEqual(code, 0)
        line = out.getvalue().strip()
        self.assertIn("'/agentic-reviewer:follow https://github.com/acme/web/pull/42 mode=review close-terminal", line)
        self.assertNotIn("review-first", line)
        self.assertEqual(self.orca_calls, [])  # dry run: nothing opened
        self.assertFalse((self.home / "state.json").exists())  # the listener's state is never written

    def test_follow_command_opens_an_orca_terminal(self):
        with redirect_stdout(io.StringIO()) as out:
            L.follow_command(["https://github.com/acme/web/pull/42"],
                             "https://acme.slack.com/archives/C123/p1700000000123456", dry_run=False)
        self.assertEqual(len(self.orca_calls), 1)
        cmd = self.orca_calls[0][self.orca_calls[0].index("--command") + 1]
        self.assertIn("slack=C123:1700000000.123456", cmd)
        title = self.orca_calls[0][self.orca_calls[0].index("--title") + 1]
        self.assertEqual(title, "Follow web#42")  # not `PR web#42`: the listener never adopts it
        self.assertIn("following https://github.com/acme/web/pull/42 in Orca terminal term_1", out.getvalue())

    def test_follow_command_keeps_the_deploy_mode_of_the_state(self):
        (self.home / "loops" / "acme-web-42.json").write_text(json.dumps({"mode": "deploy", "reviewed_sha": "a"}))
        with redirect_stdout(io.StringIO()) as out:
            L.follow_command(["https://github.com/acme/web/pull/42"], "", dry_run=True)
        self.assertIn(" mode=deploy ", out.getvalue())

    def test_follow_command_refuses_a_pr_already_followed(self):
        other = foreign_process()
        try:
            (self.home / "loops" / "acme-web-42.follow.pid").write_text(f"{other.pid}\n")
            with redirect_stdout(io.StringIO()) as out:
                L.follow_command(["https://github.com/acme/web/pull/42"], "", dry_run=False)
            self.assertIn("already followed", out.getvalue())
            self.assertEqual(self.orca_calls, [])
        finally:
            other.kill()
            other.wait()

    def test_follow_command_refuses_a_pr_the_listener_has_open(self):
        (self.home / "state.json").write_text(json.dumps({"terminals": {"acme/web#42": "term_9"}}))
        with redirect_stdout(io.StringIO()) as out:
            L.follow_command(["https://github.com/acme/web/pull/42"], "", dry_run=False)
        self.assertIn("a listener review session is open", out.getvalue())
        self.assertEqual(self.orca_calls, [])

    def test_inbox_hints_name_both_commands(self):
        hint = L.by_hand("https://github.com/acme/web/pull/1")
        self.assertIn("/agentic-reviewer:review https://github.com/acme/web/pull/1", hint)
        self.assertIn("/agentic-reviewer:follow https://github.com/acme/web/pull/1", hint)


if __name__ == "__main__":
    unittest.main()
