"""Whether a subagent's prompt makes it the goal check.

It names the brief to follow, so the checker reads the tested words and not a
retelling, and lists what the work taught the next one.

coordinator_check.py (before a result is posted) and devkit's pstack_usage.py
(before a merge) both ask, so there is one reader of the list.

Accepted: a line that starts with `Carry-over`, then the lesson after its colon,
as a sentence on the next line, or in bullets below it. `none` needs a reason.
"""

from __future__ import annotations

import re

BRIEF = "goal-check/brief.md"
LABEL = re.compile(r"[\W\d_]*carry-over\b([^:：]*)[:：]?(.*)", re.I)
BULLET = re.compile(r"\s*(?:[-*+•]\s|[・|]|1[.)]\s)")
# The next part of the brief: a heading, a numbered item, a line in bold.
NEXT_PART = re.compile(r"\s*(?:#|\*\*|\d+[.)]\s)")


def says_something(text: str) -> bool:
    words = re.sub(r"[\W_]+", " ", text).strip().lower()
    return words not in ("", "none")


def has_lessons(prompt: str) -> bool:
    lines = prompt.splitlines()
    for at, line in enumerate(lines):
        label = LABEL.match(line)
        if not label:
            continue
        if says_something(label[2]):
            return True
        for below, text in enumerate(lines[at + 1 :]):
            if not BULLET.match(text) and NEXT_PART.match(text):
                break
            if (BULLET.match(text) or below == 0) and says_something(text):
                return True
    return False


def is_goal_check(prompt: str) -> bool:
    return BRIEF in prompt and has_lessons(prompt)
