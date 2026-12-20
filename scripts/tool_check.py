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

Repositories searched: the session's project folder and the working folder
when it is a git root. In a cloud session (CLAUDE_CODE_REMOTE=true), where
the environment clones only the attached repositories, a folder that is not a
git root gives its immediate children that are; on a Mac it gives none, so a
folder of downloaded clones never runs their commands. A check that cannot
run, times out or has a broken config is skipped; the others still count.
Stdlib only and 3.9-safe; any other error of its own lets the call through.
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


def is_repo(folder: Path) -> bool:
    try:
        return (folder / ".git").exists()
    except OSError:  # an unreadable folder is skipped, not fatal
        return False


def repos(folders: list[Path], remote: bool) -> list[Path]:
    """Each folder that is a git root; in a cloud session, also the child roots
    of one that is not, since there the environment cloned only the attached
    repositories. Elsewhere, such as a Mac folder of clones, children are not
    trusted and not searched."""
    found: list[Path] = []
    for folder in folders:
        if is_repo(folder):
            roots = [folder]
        elif not remote:
            roots = []
        else:
            try:
                roots = sorted(p for p in folder.iterdir() if is_repo(p))
            except OSError:
                roots = []
        found += [r.resolve() for r in roots if r.resolve() not in found]
    return found


def checks(root: Path, tool: str) -> list[list[str]]:
    """The repository's checks for this tool; a broken entry is skipped alone."""
    try:
        config = json.loads((root / ".claude" / "devkit.json").read_text("utf-8"))
        entries = config.get("tool_checks", [])
    except (OSError, ValueError, AttributeError):
        return []
    found = []
    for entry in entries if isinstance(entries, list) else []:
        try:
            argv = entry["run"]
            ok = argv and all(isinstance(a, str) for a in argv)
            if ok and re.search(str(entry.get("tools", "")), tool):
                found.append(list(argv))
        except (KeyError, TypeError, AttributeError, re.error):
            continue
    return found


def held(event: dict[str, Any], folders: list[Path], remote: bool) -> str:
    """The reasons for holding the call, empty when it may go ahead."""
    tool = str(event.get("tool_name", ""))
    reasons = []
    for root in repos(folders, remote):
        for argv in checks(root, tool):
            try:
                done = subprocess.run(  # noqa: S603 - the repository's own check
                    argv,
                    cwd=root,
                    input=json.dumps(event),
                    capture_output=True,
                    text=True,
                    errors="replace",
                    timeout=TIMEOUT,
                )
            except (OSError, ValueError, subprocess.SubprocessError):
                continue  # a check that cannot run does not cancel the others
            if done.returncode == 2:
                reasons.append(f"[{root.name}] {done.stderr.strip()}")
    return "\n".join(reasons)


def main() -> int:
    try:
        event = json.load(sys.stdin)
        folders = [Path.cwd()]
        if os.environ.get("CLAUDE_PROJECT_DIR"):
            folders.insert(0, Path(os.environ["CLAUDE_PROJECT_DIR"]))
        remote = os.environ.get("CLAUDE_CODE_REMOTE") == "true"
        reasons = held(event, folders, remote)
    except Exception:  # noqa: BLE001 - a broken hook must not block work
        return 0
    if not reasons:
        return 0
    print(reasons, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
