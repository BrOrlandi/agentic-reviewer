"""loop-state.py: where review and follow start, and the follower lock that keeps one session per PR."""
from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

from helpers import LOOP_STATE, clean_env, foreign_process, tmp_home


def run(home: Path, *args: str, **env: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-I", str(LOOP_STATE), *args], capture_output=True, text=True,
                          env=clean_env(home, **env))


class LoopState(unittest.TestCase):
    def setUp(self):
        self._tmp = tmp_home()
        self.home = Path(self._tmp.name)
        (self.home / "loops").mkdir()
        self.state = self.home / "loops" / "acme-web-app-42.json"
        self.lock = self.home / "loops" / "acme-web-app-42.follow.pid"

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, **state):
        self.state.write_text(json.dumps(state))

    def next(self, head: str, **env) -> str:
        return run(self.home, "next", "acme", "web-app", "42", "--head", head, **env).stdout.strip()

    def test_path_keeps_dashes_of_owner_and_repo(self):
        self.assertEqual(run(self.home, "path", "acme", "web-app", "42").stdout.strip(), str(self.state))

    def test_no_state_is_new(self):
        self.assertEqual(self.next("abc"), "NEW")

    def test_state_without_reviewed_sha_is_new(self):
        self.write(round=1)
        self.assertEqual(self.next("abc"), "NEW")

    def test_same_head_is_current_with_last_post(self):
        self.write(round=2, reviewed_sha="abc", posted_at="2026-12-01T10:00:00Z")
        self.assertEqual(self.next("abc"), "CURRENT since=2026-12-01T10:00:00Z approved=no open=0")

    def test_approved_head_waits_from_the_approval(self):
        self.write(round=2, reviewed_sha="abc", posted_at="2026-12-01T10:00:00Z", approved_sha="abc",
                   approved_at="2026-12-01T11:00:00Z")
        self.assertEqual(self.next("abc"), "CURRENT since=2026-12-01T11:00:00Z approved=yes open=0")

    def test_current_counts_open_findings(self):
        self.write(round=1, reviewed_sha="abc", posted_at="t",
                   findings=[{"status": "open"}, {"status": "fixed"}, {"status": "answered_valid"}, {}])
        self.assertEqual(self.next("abc"), "CURRENT since=t approved=no open=2")

    def test_moved_head_is_a_rereview_from_the_last_reviewed_commit(self):
        self.write(round=1, reviewed_sha="abc", posted_at="2026-12-01T10:00:00Z")
        self.assertEqual(self.next("def"), "MOVED from=abc")

    def test_moved_after_approval_is_a_delta_from_the_approved_commit(self):
        self.write(round=3, reviewed_sha="bcd", approved_sha="bcd", approved_at="x", posted_at="y")
        self.assertEqual(self.next("cde"), "MOVED from=bcd")

    def test_moved_after_a_delta_round_starts_from_the_newest_review(self):
        self.write(round=4, reviewed_sha="cde", approved_sha="bcd", approved_at="x", posted_at="y")
        self.assertEqual(self.next("def"), "MOVED from=cde")

    def test_existing_listener_state_files_still_read(self):
        # The shape the review loop wrote before the split (see ~/.agentic-reviewer/loops/*.json).
        self.write(round=4, reviewed_sha="4dad", posted_at="2026-11-19T19:32:53Z", mode="review", max_rounds=5,
                   close_terminal=True, slack={"channel": "C1", "ts": "1.1"}, ci_comment_id=7,
                   approved_sha="4dad", approved_at="2026-11-19T21:20:52Z",
                   findings=[{"id": "F1", "status": "fixed"}, {"id": "F2", "status": "open", "tag": "bug"}])
        self.assertEqual(self.next("4dad"), "CURRENT since=2026-11-19T21:20:52Z approved=yes open=1")
        show = json.loads(run(self.home, "show", "acme", "web-app", "42").stdout)
        self.assertEqual((show["round"], show["findings"], show["open"], show["waiting_ci"]), (4, 2, 1, False))

    def test_show_without_state(self):
        self.assertEqual(json.loads(run(self.home, "show", "acme", "web-app", "42").stdout)["exists"], False)

    def test_another_live_session_is_busy(self):
        other = foreign_process()
        try:
            self.write(round=1, reviewed_sha="abc", posted_at="t")
            self.lock.write_text(f"{other.pid}\n")
            self.assertEqual(self.next("abc", CLAUDE_PID="1"), f"BUSY pid={other.pid}")
            claim = run(self.home, "claim", "acme", "web-app", "42", CLAUDE_PID="1")
            self.assertEqual((claim.returncode, claim.stdout.strip()), (3, f"BUSY pid={other.pid}"))
            self.assertEqual(self.lock.read_text().strip(), str(other.pid))  # untouched
        finally:
            other.kill()
            other.wait()

    def test_own_claim_is_not_busy(self):
        me = foreign_process()  # a live pid standing for this session
        try:
            env = {"CLAUDE_PID": str(me.pid)}
            self.assertEqual(run(self.home, "claim", "acme", "web-app", "42", **env).stdout.strip(), "CLAIMED")
            self.assertEqual(run(self.home, "claim", "acme", "web-app", "42", **env).stdout.strip(), "CLAIMED")
            self.assertEqual(self.next("abc", **env), "NEW")
            run(self.home, "release", "acme", "web-app", "42", **env)
            self.assertFalse(self.lock.exists())
        finally:
            me.kill()
            me.wait()

    def test_stale_lock_is_taken_over(self):
        dead = foreign_process()
        dead.kill()
        dead.wait()
        self.lock.write_text(f"{dead.pid}\n")
        self.assertEqual(run(self.home, "claim", "acme", "web-app", "42", CLAUDE_PID="4242").stdout.strip(),
                         "CLAIMED")
        self.assertEqual(self.lock.read_text().strip(), "4242")

    def test_release_leaves_another_sessions_lock(self):
        self.lock.write_text("4242\n")
        run(self.home, "release", "acme", "web-app", "42", CLAUDE_PID="1")
        self.assertTrue(self.lock.exists())


if __name__ == "__main__":
    unittest.main()
