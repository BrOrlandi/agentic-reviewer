#!/usr/bin/env python3
"""Where a review flow starts on one PR, from the local state only (no network).

The state file ~/.agentic-reviewer/loops/<owner>-<repo>-<N>.json is shared by /agentic-reviewer:review (one round),
/agentic-reviewer:follow (follow one PR) and the listener's sessions, so none of them posts the first review twice.
A session that follows the PR holds ~/.agentic-reviewer/loops/<owner>-<repo>-<N>.follow.pid (written by
wait-for-author.sh) while it waits.

Usage:
  loop-state.py path <owner> <repo> <N>                   the state file path
  loop-state.py next <owner> <repo> <N> --head <sha>      one line, see below
  loop-state.py show <owner> <repo> <N>                   a JSON summary of the state (or {"exists": false})
  loop-state.py follower <owner> <repo> <N>               the pid following the PR, or nothing (exit 1)
  loop-state.py claim <owner> <repo> <N>                  take the follower lock for this session: CLAIMED, or
                                                          BUSY pid=<pid> (exit 3) when another session holds it
  loop-state.py release <owner> <repo> <N>                drop the lock when this session holds it

This session is $CLAUDE_PID (the Claude Code process), else the parent process. Its own lock never counts as BUSY.

`next` prints:
  BUSY pid=<pid>                            another session follows this PR right now
  NEW                                       no state: nothing reviewed through these flows yet
  CURRENT since=<iso> approved=<yes|no> open=<n>   the head was already reviewed (or approved); n findings open
  MOVED from=<sha>                          the head moved since the last reviewed commit
Override the folder with AGENTIC_REVIEWER_HOME.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def home() -> Path:
    return Path(os.environ.get("AGENTIC_REVIEWER_HOME", Path.home() / ".agentic-reviewer"))


def state_path(owner: str, repo: str, number: str) -> Path:
    return home() / "loops" / f"{owner}-{repo}-{number}.json"


def lock_path(owner: str, repo: str, number: str) -> Path:
    return home() / "loops" / f"{owner}-{repo}-{number}.follow.pid"


def alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def me() -> int:
    """This session: the Claude Code process when running inside one, else the caller."""
    try:
        return int(os.environ.get("CLAUDE_PID") or os.getppid())
    except ValueError:
        return os.getppid()


def holder(owner: str, repo: str, number: str) -> int | None:
    try:
        return int(lock_path(owner, repo, number).read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return None


def follower(owner: str, repo: str, number: str) -> int | None:
    """The pid of another live session following this PR, or None (a stale lock, or our own, counts as none)."""
    pid = holder(owner, repo, number)
    return pid if pid and pid != me() and alive(pid) else None


def claim(owner: str, repo: str, number: str) -> int | None:
    """Take the follower lock for this session; returns the other holder's pid when it is busy."""
    busy = follower(owner, repo, number)
    if busy:
        return busy
    lock = lock_path(owner, repo, number)
    lock.parent.mkdir(parents=True, exist_ok=True)
    if holder(owner, repo, number) == me():
        return None
    lock.unlink(missing_ok=True)
    try:
        with lock.open("x") as fh:  # exclusive create: losing the race means another follower
            fh.write(f"{me()}\n")
    except FileExistsError:
        return holder(owner, repo, number) or -1
    return None


def release(owner: str, repo: str, number: str) -> None:
    if holder(owner, repo, number) == me():
        lock_path(owner, repo, number).unlink(missing_ok=True)


def load(owner: str, repo: str, number: str) -> dict | None:
    try:
        data = json.loads(state_path(owner, repo, number).read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def decide(state: dict | None, head: str, busy: int | None) -> str:
    if busy:
        return f"BUSY pid={busy}"
    if not state or not state.get("reviewed_sha"):
        return "NEW"
    approved = bool(state.get("approved_sha")) and state.get("approved_sha") == head
    if head and head not in (state.get("reviewed_sha"), state.get("approved_sha")):
        return f"MOVED from={state['reviewed_sha']}"
    since = (state.get("approved_at") if approved else None) or state.get("posted_at") or ""
    return f"CURRENT since={since} approved={'yes' if approved else 'no'} open={len(open_findings(state))}"


def open_findings(state: dict) -> list[dict]:
    return [f for f in state.get("findings") or [] if str(f.get("status", "open")).startswith("open")]


def summary(state: dict | None, busy: int | None) -> dict:
    if not state:
        return {"exists": False, "follower": busy}
    findings = state.get("findings") or []
    open_ = open_findings(state)
    return {
        "exists": True, "round": state.get("round", 1), "mode": state.get("mode", "review"),
        "reviewed_sha": state.get("reviewed_sha"), "posted_at": state.get("posted_at"),
        "approved_sha": state.get("approved_sha"), "approved_at": state.get("approved_at"),
        "findings": len(findings), "open": len(open_),
        "open_findings": [{k: f.get(k) for k in ("id", "tag", "path", "line", "summary")} for f in open_],
        "waiting_ci": bool(state.get("ci_comment_id")) and not state.get("approved_sha"),
        "follower": busy,
    }


def main(argv: list[str]) -> int:
    if len(argv) < 4 or argv[0] not in ("path", "next", "show", "follower", "claim", "release"):
        print(__doc__.strip(), file=sys.stderr)
        return 2
    cmd, owner, repo, number = argv[:4]
    if cmd == "path":
        print(state_path(owner, repo, number))
        return 0
    if cmd == "claim":
        busy = claim(owner, repo, number)
        print(f"BUSY pid={busy}" if busy else "CLAIMED")
        return 3 if busy else 0
    if cmd == "release":
        release(owner, repo, number)
        return 0
    busy = follower(owner, repo, number)
    if cmd == "follower":
        if busy:
            print(busy)
            return 0
        return 1
    state = load(owner, repo, number)
    if cmd == "show":
        print(json.dumps(summary(state, busy), indent=2))
        return 0
    head = ""
    if "--head" in argv:
        i = argv.index("--head")
        head = argv[i + 1] if i + 1 < len(argv) else ""
    print(decide(state, head, busy))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
