"""wait-for-author.sh with a fake `gh` on PATH: the follower lock and the exit lines. No GitHub call is made."""
from __future__ import annotations

import os
import stat
import subprocess
import unittest
from pathlib import Path

from helpers import WAIT, clean_env, foreign_process, tmp_home

FAKE_GH = """#!/bin/bash
# Fake gh: `pr view` answers with $FAKE_STATE, every `api` call counts nothing.
if [ "$1" = pr ] && [ "$2" = view ]; then
  echo "{\\"state\\":\\"${FAKE_STATE:-OPEN}\\",\\"headRefOid\\":\\"abc\\",\\"reviewRequests\\":[]}"
  exit 0
fi
echo 0
"""


class WaitForAuthor(unittest.TestCase):
    def setUp(self):
        self._tmp = tmp_home()
        self.home = Path(self._tmp.name)
        bin_dir = self.home / "bin"
        bin_dir.mkdir()
        gh = bin_dir / "gh"
        gh.write_text(FAKE_GH)
        gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
        self.path = f"{bin_dir}:{os.environ['PATH']}"
        self.lock = self.home / "loops" / "acme-web-42.follow.pid"

    def tearDown(self):
        self._tmp.cleanup()

    def wait(self, **env) -> subprocess.CompletedProcess:
        e = clean_env(self.home, PATH=self.path, INTERVAL="1", QUIET="0", MAX_WAIT="2", **env)
        return subprocess.run(["bash", str(WAIT), "acme", "web", "42", "me", "2026-12-01T00:00:00Z"],
                              capture_output=True, text=True, env=e, timeout=30)

    def test_closed_pr_ends_the_wait(self):
        out = self.wait(FAKE_STATE="MERGED")
        self.assertEqual(out.stdout.strip().splitlines()[-1], "CLOSED:MERGED")

    def test_without_claude_session_the_lock_goes_with_the_script(self):
        self.wait(FAKE_STATE="MERGED")
        self.assertFalse(self.lock.exists())

    def test_inside_a_claude_session_the_lock_stays_between_rounds(self):
        self.wait(FAKE_STATE="MERGED", CLAUDE_PID="4242")
        self.assertEqual(self.lock.read_text().strip(), "4242")

    def test_another_follower_makes_it_busy(self):
        other = foreign_process()
        try:
            self.lock.parent.mkdir(parents=True)
            self.lock.write_text(f"{other.pid}\n")
            out = self.wait(FAKE_STATE="MERGED", CLAUDE_PID="4242")
            self.assertEqual((out.returncode, out.stdout.strip()), (3, f"BUSY:{other.pid}"))
            self.assertEqual(self.lock.read_text().strip(), str(other.pid))
        finally:
            other.kill()
            other.wait()

    def test_own_lock_is_reused(self):
        me = foreign_process()
        try:
            self.lock.parent.mkdir(parents=True)
            self.lock.write_text(f"{me.pid}\n")
            out = self.wait(FAKE_STATE="CLOSED", CLAUDE_PID=str(me.pid))
            self.assertEqual(out.stdout.strip().splitlines()[-1], "CLOSED:CLOSED")
        finally:
            me.kill()
            me.wait()

    def test_quiet_open_pr_times_out(self):
        out = self.wait(FAKE_STATE="OPEN")
        self.assertEqual((out.returncode, out.stdout.strip().splitlines()[-1]), (1, "TIMEOUT"))


if __name__ == "__main__":
    unittest.main()
