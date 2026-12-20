"""PreToolUse hook: run the checks a repository declares for a tool call.

A repository's own `.claude/settings.json` hooks load only when a session
starts inside that repository. claude.ai project threads start in the folder
that holds every attached repository, so those hooks never ran there (found
2026-12-20: affi-lab's model gate and status gate were silent in threads).
devkit's hooks load everywhere, so this one runs the repository's checks:

    {"tool_checks": [{"tools": "^Bash$", "run": ["python3", "tools/gate.py"]}]}

A check runs when `tools` (a regular expression) matches the tool name, from
the repository root, with the hook event on stdin. Exit 2 holds the call and
shows the check's stderr to Claude; anything else lets it through.

Repositories searched: the session's project folder and the working folder,
each when it is a git root, and their immediate children that are. Stdlib
only and 3.9-safe; any error of its own lets the call through.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

TIMEOUT = 10


def repos(folders: list[Path]) -> list[Path]:
    found: list[Path] = []
    for folder in folders:
        for root in [folder, *sorted(p for p in folder.iterdir() if p.is_dir())]:
            if (root / ".git").exists() and root.resolve() not in found:
                found.append(root.resolve())
    return found


def checks(root: Path, tool: str) -> list[list[str]]:
    path = root / ".claude" / "devkit.json"
    if not path.is_file():
        return []
    config = json.loads(path.read_text("utf-8"))
    return [
        list(c["run"])
        for c in config.get("tool_checks", [])
        if re.search(str(c.get("tools", "")), tool)
    ]


def held(event: dict[str, Any], folders: list[Path]) -> str:
    """The reasons for holding the call, empty when it may go ahead."""
    tool = str(event.get("tool_name", ""))
    reasons = []
    for root in repos(folders):
        for argv in checks(root, tool):
            done = subprocess.run(  # noqa: S603 - the repository's own check
                argv,
                cwd=root,
                input=json.dumps(event),
                capture_output=True,
                text=True,
                timeout=TIMEOUT,
            )
            if done.returncode == 2:
                reasons.append(f"[{root.name}] {done.stderr.strip()}")
    return "\n".join(reasons)


def main() -> int:
    try:
        event = json.load(sys.stdin)
        folders = [Path.cwd()]
        if os.environ.get("CLAUDE_PROJECT_DIR"):
            folders.insert(0, Path(os.environ["CLAUDE_PROJECT_DIR"]))
        reasons = held(event, folders)
    except Exception:  # noqa: BLE001 - a broken hook must not block work
        return 0
    if not reasons:
        return 0
    print(reasons, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
