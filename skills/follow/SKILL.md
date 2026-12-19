---
name: follow
description: Follow one GitHub PR after its review — wait in the background for the author's pushes, replies and reactions, check whether each finding was fixed or validly answered, review the new code, approve once everything is resolved and CI is green, and re-review commits that land after the approval. It reuses the state the review left (~/.agentic-reviewer/loops/), so it never posts the first review again, and refuses to start when another session already follows the PR. Only this PR: it never starts the listener or looks for other PRs. The listener runs it with review-first to review and follow in one session. Runs only when invoked explicitly, because it posts reviews and approves on the user's behalf.
disable-model-invocation: true
argument-hint: "<PR URL or number> [review-first] [slack=<channel>:<ts>] [mode=review|deploy] [reviewer=<folder>] [clone=<path>] [close-terminal] [max-rounds=N]"
---

# Follow one PR

Keep following one PR until it is approved and stays approved, merged or closed, or the author goes quiet. Only
this PR: no listener, no discovery, no queue.

Read `${CLAUDE_PLUGIN_ROOT}/reference/review-core.md` first and follow it: authorization, shared arguments, state,
rules, review method, approval, learning from feedback, deploy mode and rules all come from there.

## Arguments

`$ARGUMENTS`: the shared arguments of the core, plus:

- `review-first`: when there is no review yet, run the core's **First round** here before following. The listener
  passes it. Without it, `follow` only continues a review that exists.
- `close-terminal`: this session runs in an Orca terminal opened only for this PR; when the PR is merged or closed,
  **Finish** ends by closing it.
- `max-rounds=N` (default 5): after N re-review rounds without approval, stop and hand the PR back to the user.

## Start or resume

1. **Preconditions** (core).
2. **Claim the PR** for this session, before anything is posted:
   `python3 -I "${CLAUDE_PLUGIN_ROOT}/skills/review/scripts/loop-state.py" claim <owner> <repo> <N>`.
   `BUSY pid=…` → another session already follows this PR. Say so and stop; never run a second follow. `CLAIMED` →
   go on (claiming again from the same session is a no-op).
3. `loop-state.py next <owner> <repo> <N> --head <headRefOid>`:
   - `NEW` and ME already has a review with the AI footer on the PR → rebuild the state from it (its comments and
     threads become the findings, `posted_at` its `submitted_at`, `reviewed_sha` its `commit_id`), save it, and
     continue as below with the result of `next` run again. Never re-post it.
   - `NEW`, no review by ME, and `review-first` → **First round** (core), then **After a round**.
   - `NEW`, no review by ME, no `review-first` → release the claim (`loop-state.py release`) and stop:
     `Nothing to follow yet. Review it first: /agentic-reviewer:review <PR URL>`.
   - `MOVED from=<sha>` → commits landed since the last review, and the wait would not see them: run a
     **Re-review round** (core) now, then **After a round**.
   - `CURRENT … approved=no open=0` → the review left nothing open (it may have stopped only because CI was
     pending): **Approval** (core), through **Waiting for CI** when checks are still running.
   - `CURRENT since=<iso> approved=no open=<n>` with n > 0 → **Wait** with `since`.
   - `CURRENT since=<iso> approved=yes …` → **Keep the approval honest** with `since` = `approved_at`.
4. Save the arguments this run received (`slack`, `reviewer`, `clone`, `mode`, `max_rounds`, `close_terminal`) in
   the state, so a resumed run keeps them.

When the listener restarts it sends this session a note that the follow may have lost its background wait (a Mac or
Orca restart kills it, and Orca resumes the session idle). Check your background tasks: if no wait for this PR is
running, run **Start or resume** again (it reloads the state); if one is running, do nothing.

## Wait

Launch the wait **in the background** (`run_in_background: true`) so the session wakes up by itself when it exits;
never poll it, never `sleep` in the foreground:

```bash
"${CLAUDE_PLUGIN_ROOT}/skills/review/scripts/wait-for-author.sh" <owner> <repo> <N> <ME> <since>
```

It checks the follower lock (this session's claim) and exits once there is activity and things have settled for 3 minutes,
so a burst of pushes and replies is answered once. Last line:

| Output | Meaning | Next |
| --- | --- | --- |
| `ACTIVITY:push,comment,reaction,rerequest` | the author did something | **Re-review round** (core), then **After a round** |
| `CLOSED:MERGED` / `CLOSED:CLOSED` | the PR left OPEN | **Finish** |
| `TIMEOUT` (24h) | nothing happened | **Finish** with the open findings; the state stays for a later run |
| `BUSY:<pid>` | another session follows this PR | stop (the lock is theirs) |

Say in one line that the session is waiting and on what. A reaction alone (👍 on a comment) only means "seen":
re-check the threads, but a reaction never resolves a finding.

### After a round

Everything resolved and nothing new → **Approval** (core), through **Waiting for CI** when checks are still running.
Resolved but the PR is a draft → **Finish** (tell the user to re-run `/agentic-reviewer:follow <PR URL>` once it is
ready). Otherwise, if `round > max-rounds`, hand back (**Finish**); else **Wait** again with `since` = `posted_at`.

### Waiting for CI

When the review is done but checks are still running, say so on the PR so the author knows the approval is coming:

1. Post one PR comment and save its id as `ci_comment_id` (if the state already has one, **edit it** instead: one CI
   comment per PR):
   ```bash
   gh api repos/<o>/<r>/issues/<N>/comments --method POST -f body="⏳ Review done on <short sha>: <one line —
   what the findings became>. Waiting for CI (<pending checks>) to approve.

   ---
   _[Generated by AI]_" --jq .id
   ```
2. Wait in the background: `gh pr checks <N> --repo <o>/<r> --watch --interval 30`, then read the checks and
   `headRefOid` again.
3. Edit the same comment with the outcome:
   - green, head unchanged → approve, then `✅ CI passed on <short sha> — approved: <approval URL>`;
   - a check failed → `❌ CI failed on <short sha>: <check> — <why>`; caused by the PR → a finding (the round
     continues); unrelated → approve with it noted;
   - head moved → `🔄 New commits (<short sha>) — reviewing them before approving`, and run a round on the new head.

After approving, tell the user in one line and go on to **Keep the approval honest**: following does not end at the
approval.

## Keep the approval honest

New commits after an approval usually dismiss it, and even when they do not, the approval was for code that changed.
**Wait** again with `since` = `approved_at`:

- `CLOSED:*` → **Finish**.
- `ACTIVITY` with only `comment`/`reaction` → read it; answer a question addressed to the reviewer, otherwise keep
  waiting.
- `ACTIVITY` with `push` → ⏳, then a **delta review** of `approved_sha..<new head>`:
  1. every fixed finding is **still** fixed (a refactor that moves code is how fixes get lost);
  2. the delta does not change what was approved in a big way (design, public behavior, permissions, a migration, a
     large rewrite); a big change gets a full **Re-review round**;
  3. nothing new is broken (First round method, on the delta only);
  4. CI green on the new head.
  All clear → approve again (`Re-approved after <sha>: <what changed>`), ✅, update `approved_sha`, keep waiting.
  Anything wrong → `Review round N`, 🔄, back to **Wait**; no approval until it is fixed.
- `TIMEOUT` (24h of silence after an approval) → **Finish**; the approval stands.

## Finish

Report to the user, short:
- the outcome: approved (link), handed back after N rounds, merged or closed by someone else, or timed out;
- each finding and what it became;
- anything to look at personally (a finding accepted after the author insisted, an unrelated CI failure, an
  ambiguous reply);
- the learnings reinforced and proposed.

Clean up the worktree and payloads, and **always release the PR**, whatever the outcome (approved and closed,
timed out, handed back, draft, stopped by the user), so `review`, another `follow` and the listener can take it:
`python3 -I "${CLAUDE_PLUGIN_ROOT}/skills/review/scripts/loop-state.py" release <owner> <repo> <N>` (a session that
closes or dies releases it too). Delete the state file when the PR is merged or closed; keep it otherwise, so
`/agentic-reviewer:follow <PR URL>` resumes later.

**Close the terminal** when the run has `close-terminal` and the PR is MERGED or CLOSED, not on TIMEOUT or hand-back,
when the user may still want the session. As the very last action:
`orca terminal close --terminal "$ORCA_TERMINAL_HANDLE"`. No `ORCA_TERMINAL_HANDLE` → skip it and say so.

If the user interrupts or asks to stop, stop the background wait, release the PR (`loop-state.py release`) and report
where the follow was.
