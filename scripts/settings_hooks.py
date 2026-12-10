"""Register devkit's hooks in ~/.claude/settings.json.

Some Claude Code hosts (claude.ai project threads, 2026-12) load the skills-directory
plugin's skills but never run its hooks, while hooks in settings.json run everywhere.
Usage: settings_hooks.py <devkit root>. Rerunning replaces earlier devkit entries.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

MARKER = "DEVKIT_HOOK=1"
SOURCE = Path("hooks") / "devkit-hooks.json"


SCRIPT = re.compile(r"\$\{CLAUDE_PLUGIN_ROOT\}/scripts/[\w.-]+")


def without_devkit(group: Any) -> Any:
    if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
        return group
    own = [h for h in group["hooks"] if MARKER not in str(h.get("command", ""))]
    return {**group, "hooks": own} if own else None


def devkit_groups(root: Path) -> dict[str, list[dict[str, Any]]]:
    groups: dict[str, list[dict[str, Any]]] = json.loads(
        (root / SOURCE).read_text(encoding="utf-8")
    )["hooks"]
    for entries in groups.values():
        for group in entries:
            for hook in group["hooks"]:
                command = hook["command"]
                script = SCRIPT.search(command)
                guard = f"[ ! -f '{script.group(0)}' ] || " if script else ""
                command = f"{guard}{MARKER} {command}"
                hook["command"] = command.replace("${CLAUDE_PLUGIN_ROOT}", str(root))
    return groups


def merge(settings: dict[str, Any], root: Path) -> dict[str, Any]:
    hooks = settings.get("hooks")
    if not isinstance(hooks, dict):
        hooks = {}
    kept = {
        event: [g for g in map(without_devkit, groups) if g is not None]
        for event, groups in hooks.items()
        if isinstance(groups, list)
    }
    for event, groups in devkit_groups(root).items():
        kept.setdefault(event, []).extend(groups)
    settings["hooks"] = {event: groups for event, groups in kept.items() if groups}
    return settings


def main(argv: list[str]) -> int:
    root = Path(argv[1])
    path = (Path.home() / ".claude" / "settings.json").resolve()
    try:
        settings = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except ValueError:
        return 0
    if not isinstance(settings, dict):
        return 0
    before = json.dumps(settings, sort_keys=True)
    merged = merge(settings, root)
    if json.dumps(merged, sort_keys=True) == before:
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".settings.json.{os.getpid()}")
    tmp.write_text(
        json.dumps(merged, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    os.replace(tmp, path)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
