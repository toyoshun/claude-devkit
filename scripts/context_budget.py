"""Tell Claude when its context has grown large enough that a fresh thread is cheaper.

Every model call re-reads the whole context from the cache, so a thread that has
grown to 300k tokens pays 300k per tool call. PostToolUse hook: read the latest
context size from the transcript and, the first time it crosses each band
(500k, 750k, ...), add a note asking Claude to finish the unit of work it is on
in this thread and to take no new work there. It never asks for a split in the
middle of a unit: a fresh thread re-reads ~110k tokens of setup plus the work's
files, so splitting at 200k cost more than it saved and scattered one piece of
work over many threads (affi-lab, 2026-12-17: one article in 17 threads).

Where the host gives hooks no transcript (claude.ai project threads, 2026-12) and
no token count in any payload, the size is estimated instead: BASE_TOKENS for the
system prompt and tools, plus every main-loop tool call's input and result at
BYTES_PER_TOKEN, logged per session. It misses Claude's own prose and thinking and
any compaction, so it keeps growing for the rest of the thread, which is the
direction the note needs. The log lives in the container's home, so it goes with
the container; on the Mac a real transcript exists and nothing is logged.

DEVKIT_CONTEXT_NUDGE_TOKENS and DEVKIT_CONTEXT_NUDGE_STEP change the bands.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

THRESHOLD = 500_000
STEP = 250_000
TAIL_BYTES = 1_000_000
BASE_TOKENS = 50_000
BYTES_PER_TOKEN = 3
EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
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


def estimated_tokens(payload: dict[str, Any], directory: Path, session: str) -> int:
    """Log this call's size and return the session's estimated context."""
    call = [payload.get("tool_input")]
    if payload.get("tool_name") not in EDIT_TOOLS:
        # An edit's response carries the whole file and patch, which the
        # model never sees; it gets a one-line confirmation.
        call.append(payload.get("tool_response"))
    size = len(json.dumps(call, ensure_ascii=False).encode("utf-8"))
    directory.mkdir(parents=True, exist_ok=True)
    log = directory / f"{Path(session).name}.bytes"
    with log.open("a", encoding="utf-8") as handle:
        handle.write(f"{size}\n")
    total = sum(int(n) for n in log.read_text(encoding="utf-8").split() if n.isdigit())
    return BASE_TOKENS + total // BYTES_PER_TOKEN


def band(tokens: int, threshold: int, step: int) -> int:
    return 0 if tokens < threshold else 1 + (tokens - threshold) // step


def state_dir() -> Path:
    return Path.home() / ".claude" / "state" / "context-budget"


def message(tokens: int, estimated: bool = False) -> str:
    how = (
        " (estimated from tool calls; it does not drop after compaction)"
        if estimated
        else ""
    )
    return (
        f"Context budget: this conversation is about {tokens // 1000}k tokens{how}, "
        "and every model call re-reads all of it. Finish the unit of work you are on "
        "in this thread (do not split it); take no new task here. When the unit is "
        "done, give the next one to a fresh thread with a handoff of at most 15 lines "
        "(goal, done, open PR, next step, decisions). In a project thread, send it "
        "with message_coordinator, then resolve this one. "
        f"Elsewhere, give it to the owner for a new session. See {RULE}."
    )


def run(stdin_text: str, directory: Path, threshold: int, step: int) -> str:
    payload: Any = json.loads(stdin_text)
    if not isinstance(payload, dict) or payload.get("agent_id"):
        return ""
    session = str(payload.get("session_id") or "")
    given = str(payload.get("transcript_path") or "")
    if not session:
        return ""
    if given:
        transcript = Path(given)
        tokens = context_tokens(transcript) if transcript.is_file() else 0
    else:
        tokens = estimated_tokens(payload, directory, session)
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
    output = {
        "hookEventName": "PostToolUse",
        "additionalContext": message(tokens, not given),
    }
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
