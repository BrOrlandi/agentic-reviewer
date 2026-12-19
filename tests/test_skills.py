"""The skills keep the three flows apart and share one core instead of copying it."""
from __future__ import annotations

import re
import unittest

from helpers import ROOT

CORE = ROOT / "reference" / "review-core.md"
SKILLS = ROOT / "skills"


def read(name: str) -> str:
    return (SKILLS / name / "SKILL.md").read_text()


def frontmatter(text: str) -> dict:
    block = text.split("---", 2)[1]
    return dict(line.split(": ", 1) for line in block.strip().splitlines() if ": " in line)


class Skills(unittest.TestCase):
    def test_review_is_one_round_and_ends(self):
        review = read("review")
        for loop_only in ("wait-for-author.sh\" <", "Keep the approval honest", "close-terminal`:", "--watch --interval"):
            self.assertNotIn(loop_only, review)
        self.assertNotRegex(review, r"run_in_background: true")
        self.assertIn("Then stop.", review)
        self.assertIn("/agentic-reviewer:follow <PR URL>", review)  # the optional next step, printed only

    def test_follow_holds_the_loop(self):
        follow = read("follow")
        for part in ("wait-for-author.sh", "Keep the approval honest", "review-first", "close-terminal",
                     "loop-state.py\" claim", "loop-state.py\" release", "Waiting for CI",
                     "always release the PR", "approved=no open=0"):
            self.assertIn(part, follow)

    def test_both_flows_share_the_core_and_do_not_copy_it(self):
        core = CORE.read_text()
        for name in ("review", "follow"):
            text = read(name)
            self.assertIn("${CLAUDE_PLUGIN_ROOT}/reference/review-core.md", text, name)
            # The rules order, categories and learning steps live only in the core.
            for core_only in ("REVIEW.md` first when it exists", "| 🔴 Critical |", "pending-learnings.jsonl",
                              "resolveReviewThread"):
                self.assertIn(core_only, core)
                self.assertNotIn(core_only, text, f"{name} copies the core: {core_only}")

    def test_core_sections_the_skills_point_to_exist(self):
        core = CORE.read_text()
        headings = set(re.findall(r"^#+ (.+)$", core, re.M))
        for name in ("review", "follow"):
            for ref in set(re.findall(r"\*\*([A-Z][\w -]+)\*\* \(core", read(name))) | \
                    set(re.findall(r"core's \*\*([\w -]+)\*\*", read(name))) | \
                    set(re.findall(r"\(core, \*\*([\w -]+)\*\*\)", read(name))):
                self.assertIn(ref, headings, f"{name} points to a missing core section: {ref}")

    def test_posting_skills_run_only_when_invoked(self):
        for name in ("review", "follow", "start", "stop"):
            self.assertEqual(frontmatter(read(name)).get("disable-model-invocation"), "true", name)

    def test_review_and_follow_never_start_the_listener(self):
        for name in ("review", "follow"):
            text = read(name)
            self.assertNotIn("listener.py run", text)
            self.assertNotIn("/agentic-reviewer:start`", text.replace("never starts", ""))

    def test_start_and_stop_still_drive_the_listener(self):
        self.assertIn("listener.py\" run", read("start"))
        self.assertIn("listener.lock", read("stop"))


if __name__ == "__main__":
    unittest.main()
