"""Shared helpers for the local tests. Nothing here reaches GitHub, Slack, Orca or Claude: every test runs against a
temporary AGENTIC_REVIEWER_HOME and, where a CLI is called, a fake one on PATH."""
from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOOP_STATE = ROOT / "skills" / "review" / "scripts" / "loop-state.py"
WAIT = ROOT / "skills" / "review" / "scripts" / "wait-for-author.sh"


def clean_env(home: Path, **extra: str) -> dict:
    """The environment of a test process: a throwaway reviewer home, and no Claude Code session id."""
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PID"}
    env["AGENTIC_REVIEWER_HOME"] = str(home)
    env.update(extra)
    return env


def foreign_process() -> subprocess.Popen:
    """A live process that is not the test: stands for another Claude Code session holding a PR."""
    return subprocess.Popen(["sleep", "60"])


def tmp_home() -> tempfile.TemporaryDirectory:
    return tempfile.TemporaryDirectory(prefix="agentic-reviewer-test-")
