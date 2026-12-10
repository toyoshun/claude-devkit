"""Keep a transcript-shaped log of tool calls where the host gives hooks no transcript.

claude.ai project threads (2026-12) run hooks with an empty `transcript_path`, so the
hooks that read the transcript saw nothing. This PostToolUse/PostToolUseFailure hook
writes each call in the transcript's own line format to
~/.claude/devkit-transcripts/<session>.jsonl, with subagents' calls under
<session>/subagents/, and `transcript_path()` points readers there.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any


def log_dir() -> Path:
    return Path.home() / ".claude" / "devkit-transcripts"


def _safe(value: object) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(value))


def transcript_path(payload: dict[str, Any]) -> Path:
    given = str(payload.get("transcript_path") or "")
    if given:
        return Path(given)
    return log_dir() / f"{_safe(payload.get('session_id', ''))}.jsonl"


def record(payload: dict[str, Any], failed: bool) -> None:
    if payload.get("transcript_path") or not payload.get("session_id"):
        return
    name = payload.get("tool_name")
    tool_input = payload.get("tool_input")
    if not isinstance(name, str) or not isinstance(tool_input, dict):
        return
    path = transcript_path(payload)
    agent = payload.get("agent_id")
    if agent:
        path = path.with_suffix("") / "subagents" / f"{_safe(agent)}.jsonl"
    use_id = str(payload.get("tool_use_id") or "")
    use = {"type": "tool_use", "id": use_id, "name": name, "input": tool_input}
    message: dict[str, Any] = {"content": [use]}
    if isinstance(payload.get("model"), str):
        message["model"] = payload["model"]
    lines = [{"message": message}]
    if failed:
        result = {"type": "tool_result", "tool_use_id": use_id, "is_error": True}
        lines.append({"message": {"content": [result]}})
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        for line in lines:
            handle.write(json.dumps(line, ensure_ascii=False) + "\n")


def main(argv: list[str]) -> int:
    try:
        payload = json.loads(sys.stdin.read())
        if isinstance(payload, dict):
            record(payload, failed=argv[1:2] == ["failed"])
    except Exception as exc:  # noqa: BLE001
        print(f"call_log: {exc!r}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
