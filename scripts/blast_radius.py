"""CI check: a claude-devkit PR must say what it changes for every project.

Everything in this repository reaches every project's sessions, so a PR body
needs a `## Blast Radius` section with real text. The report after merging
restates it, so nothing global slips through unnoticed.
"""

from __future__ import annotations

import os
import re
import sys

HEADING = "## Blast Radius"
SECTION_RE = re.compile(
    r"^#{2,3}[ \t]+blast radius[ \t]*\n(.*?)(?=^#{1,3}[ \t]|\Z)", re.M | re.S | re.I
)
COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
PLACEHOLDER_RE = re.compile(r"(tbd|todo|n/?a|none)\.?", re.I)
MIN_LENGTH = 20


def problem(body: str) -> str:
    match = SECTION_RE.search(body.replace("\r\n", "\n"))
    if not match:
        return f"The PR body has no '{HEADING}' section."
    text = COMMENT_RE.sub("", match.group(1)).strip(" \t\n-*")
    if len(text) < MIN_LENGTH or PLACEHOLDER_RE.fullmatch(text):
        return (
            f"'{HEADING}' is empty. Say what changes in every project's "
            "sessions when this merges."
        )
    return ""


def main() -> int:
    message = problem(os.environ.get("PR_BODY", ""))
    if message:
        print(f"blast-radius: {message}", file=sys.stderr)
        return 1
    print("blast-radius: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
