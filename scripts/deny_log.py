"""One log line for every call or stop a devkit hook holds.

Each gating hook (model_guard, merge_gate, research_gate, study_gate,
pstack_usage, reply_language, install_gate) passes its output here before
printing it. When the output denies a tool call or blocks a stop, one JSON line
goes to `<pstack_usage.record_dir()>/denials.jsonl`: the time, session, script,
check, tool and whether a subagent made the call. `check` is the reason's first
line with numbers, ids and model names masked, so the same check groups
together; it is how unused checks and checks that only cost a resend are found.

Standard library only; a failure to log never changes the hook's output.
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from typing import Any

FILE_NAME = "denials.jsonl"
CHECK_CHARS = 100
MASKS = (
    (re.compile(r"claude-[a-z]+-[\w.-]+"), "MODEL"),
    (re.compile(r"\b(cmsg|toolu)_\w+"), "ID"),
    (re.compile(r"/[^\s:]+"), "PATH"),
    (re.compile(r"\d+"), "N"),
)


def log_path() -> Path:
    import pstack_usage  # noqa: PLC0415 - pstack_usage imports this module

    return pstack_usage.record_dir() / FILE_NAME


def held(output: str) -> tuple[str, str] | None:
    """("deny" or "block", reason) when the hook output holds the call."""
    try:
        data = json.loads(output)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    if data.get("decision") == "block":
        return "block", str(data.get("reason") or "")
    hook = data.get("hookSpecificOutput")
    if isinstance(hook, dict) and hook.get("permissionDecision") == "deny":
        return "deny", str(hook.get("permissionDecisionReason") or "")
    return None


def check_name(reason: str) -> str:
    line = next((s.strip() for s in reason.splitlines() if s.strip()), "")
    for pattern, mask in MASKS:
        line = pattern.sub(mask, line)
    return line[:CHECK_CHARS]


def record(script: str, payload: Any, output: str) -> None:
    """Append one line when `output` denies or blocks. `payload` is the hook's
    stdin, as text or parsed."""
    if not output:
        return
    try:
        found = held(output)
        if not found:
            return
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except ValueError:
                payload = {}
        payload = payload if isinstance(payload, dict) else {}
        row = {
            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "session": str(payload.get("session_id") or ""),
            "script": script,
            "decision": found[0],
            "check": check_name(found[1]),
            "tool": str(
                payload.get("tool_name") or payload.get("hook_event_name") or ""
            ),
            "subagent": bool(payload.get("agent_id")),
        }
        path = log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception as exc:  # noqa: BLE001
        print(f"deny_log: {exc!r}", file=sys.stderr)
