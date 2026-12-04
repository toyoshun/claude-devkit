"""Tell Claude when its context has grown large enough that a fresh thread is cheaper.

Every model call re-reads the whole context from the cache, so a thread that has
grown to 300k tokens pays 300k per tool call. PostToolUse hook: read the latest
context size from the transcript and, the first time it crosses each band
(250k, 350k, ...), add a note asking Claude to finish the step and hand off.

DEVKIT_CONTEXT_NUDGE_TOKENS and DEVKIT_CONTEXT_NUDGE_STEP change the bands.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

THRESHOLD = 250_000
STEP = 100_000
TAIL_BYTES = 1_000_000
RULE = "~/.claude/rules/thread-budget.md"


def env_int(name: str, default: int) -> int:
    try:
        value = int(os.environ.get(name, ""))
    except ValueError:
        return default
    return value if value > 0 else default


def context_tokens(transcript: Path) -> int:
    with transcript.open("rb") as handle:
        handle.seek(0, os.SEEK_END)
        handle.seek(max(0, handle.tell() - TAIL_BYTES))
        lines = handle.read().decode("utf-8", "replace").splitlines()
    for line in reversed(lines):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict) or row.get("type") != "assistant":
            continue
        if row.get("isSidechain"):
            continue
        message = row.get("message")
        usage = message.get("usage") if isinstance(message, dict) else None
        if isinstance(usage, dict):
            keys = (
                "input_tokens",
                "cache_read_input_tokens",
                "cache_creation_input_tokens",
            )
            return sum(int(usage.get(k) or 0) for k in keys)
    return 0


def band(tokens: int, threshold: int, step: int) -> int:
    return 0 if tokens < threshold else 1 + (tokens - threshold) // step


def state_dir() -> Path:
    return Path.home() / ".claude" / "state" / "context-budget"


def message(tokens: int) -> str:
    return (
        f"Context budget: this conversation is about {tokens // 1000}k tokens, and "
        "every model call re-reads all of it. Finish the step in progress (never "
        "leave a PR mid-check), save lasting facts to memory, then hand off: write "
        "at most 15 lines (goal, done, open branch or PR, next step, decisions) and "
        "continue in a fresh thread. In a project thread, send the handoff with "
        "message_coordinator asking for a new thread, then resolve this one. "
        f"Elsewhere, give it to the owner for a new session. See {RULE}."
    )


def run(stdin_text: str, directory: Path, threshold: int, step: int) -> str:
    payload: Any = json.loads(stdin_text)
    if not isinstance(payload, dict) or payload.get("agent_id"):
        return ""
    session = str(payload.get("session_id") or "")
    transcript = Path(str(payload.get("transcript_path") or ""))
    if not session or not transcript.is_file():
        return ""
    tokens = context_tokens(transcript)
    if not tokens:
        return ""
    current = band(tokens, threshold, step)
    path = directory / f"{Path(session).name}.txt"
    try:
        seen = int(path.read_text(encoding="utf-8").strip() or 0)
    except (OSError, ValueError):
        seen = 0
    if current != seen:
        directory.mkdir(parents=True, exist_ok=True)
        path.write_text(str(current), encoding="utf-8")
    if current <= seen:
        return ""
    output = {"hookEventName": "PostToolUse", "additionalContext": message(tokens)}
    return json.dumps({"hookSpecificOutput": output})


def main() -> int:
    try:
        output = run(
            sys.stdin.read(),
            state_dir(),
            env_int("DEVKIT_CONTEXT_NUDGE_TOKENS", THRESHOLD),
            env_int("DEVKIT_CONTEXT_NUDGE_STEP", STEP),
        )
        if output:
            print(output)
    except Exception:  # noqa: BLE001, S110
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
