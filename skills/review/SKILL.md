---
name: review
description: Review one GitHub PR once — one round against the repository's own rules (REVIEW.md, CLAUDE.md, AGENTS.md and every other AI instruction file, plus the docs they point to), the repo's learnings and the reviewer's criteria — post one review with inline comments (or approve when nothing is open and CI is green), save the state, and end. It never waits for the author and never starts the listener. A PR already reviewed gets a re-review of what changed instead of a second first review. Following the PR afterwards is a separate, optional command, /agentic-reviewer:follow. Runs only when invoked explicitly, because it posts reviews on the user's behalf.
disable-model-invocation: true
argument-hint: "<PR URL or number> [slack=<channel>:<ts>] [mode=review|deploy] [reviewer=<folder>] [clone=<path>]"
---

# One-shot review

One round on one PR, then the session ends. No background wait, no loop, no listener, no other PR.

Read `${CLAUDE_PLUGIN_ROOT}/reference/review-core.md` first and follow it: it holds the authorization, the shared
arguments, the state file, the rules order, the review method, approval, learning from feedback and deploy mode.
This file only says which parts one round runs.

## Arguments

`$ARGUMENTS`: the shared arguments of the core (PR, `slack=`, `mode=`, `reviewer=`, `clone=`). Anything else that
belongs to `follow` (`close-terminal`, `max-rounds=`, `review-first`) is ignored here.

## Steps

1. **Preconditions** (core). Read the PR, its `headRefOid` and ME.
2. **Where it starts**: `loop-state.py next <owner> <repo> <N> --head <headRefOid>` (core, **Where a flow starts**):
   - `BUSY pid=…` → a follow session already owns this PR. Post nothing; tell the user it is being followed and
     stop.
   - `NEW` → **First round** (core). Before posting, check that ME has no review on the PR already
     (`gh api repos/<o>/<r>/pulls/<N>/reviews`, user = ME, with the AI footer): if one exists, it was posted
     without a state file, so rebuild the state from it (its comments and threads become the findings) and run
     a **Re-review round** instead of a second first review.
   - `MOVED from=<sha>` → **Re-review round** (core) on `<sha>..HEAD`.
   - `CURRENT …` → the head was already reviewed. Check only what happened since `since` (replies in the tracked
     threads, new comments by people or bots): something new → **Re-review round**; nothing new and `approved=yes`
     → post nothing and report the state (`loop-state.py show`); nothing new, `approved=no` and `open=0` → go
     straight to **Approval** (step 3); nothing new with findings open → post nothing and report them.
   Deploy mode replaces the file review with the core's **Deploy mode** checklist.
3. **Approval** (core), once, at the end of the round: approve when nothing is open and every core condition holds.
   With CI still pending, do not wait for it: report that the approval waits for CI and give the follow command.
4. **Learnings**: apply the core's **Learning from feedback** to any answer judged in the round.
5. **Save the state** and clean up the worktree and payloads (core, **Rules**). Keep the state file: it is how
   `follow` and a later `review` continue without reviewing again.
6. **Report**, short: what was posted (review or approval link), each finding and its status, adopted or rejected
   existing comments, learnings proposed, and the next step:
   - open findings or CI pending → `To follow this PR until it is approved: /agentic-reviewer:follow <PR URL>`
     (add the same `slack=`, `reviewer=` and `clone=` this run had);
   - approved → nothing to follow unless new commits are expected.

Then stop. Do not launch `wait-for-author.sh`, `gh pr checks --watch` or anything else in the background.
