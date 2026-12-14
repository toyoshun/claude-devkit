"""Keep Fable sessions to planning, and make whoever starts a session name its model.

The owner's rule (rules/thread-budget.md): Fable writes hard plans, overall designs
and skills; building, screen work, relays and merges run on Opus or Sonnet. Prose
alone did not hold (2026-12-14: a stage thread ran on Fable for 15 hours of
execution and passed the week's budget), so this hook enforces it.

A session is plan-only when
- its own model is Fable (read from the transcript's latest main-loop assistant
  entry; where the host gives no transcript, as in claude.ai project threads, the
  model is unknown), or
- a prompt it received carries the marker `[fable-plan-only]`, which whoever starts
  a Fable thread must put in its instructions (checked below).

In a plan-only session PreToolUse allows reading, web lookups, subagents, memory,
chat tools, edits of Markdown and text files and a small number of shell commands
(never a merge). Anything else is denied with the handoff to follow, and after
CALL_CAP calls only chat and memory tools remain.

For every session, a tool that starts another session must name its model:
- `start_thread` with no model is denied once (the same call again within 10
  minutes passes, in case the tool has no such field); with a Fable model it is
  denied unless its instructions carry the marker.
- `start_remote_control` with no model is denied once; with a Fable model always,
  because a Remote Control session does screen and device work.

Modes: `pre-tool` (PreToolUse), `prompt` (UserPromptSubmit), `status` (prints the
state of a session id). A failing hook never stops the session.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

MARKER = "[fable-plan-only]"
FABLE = "fable"
CALL_CAP = 200
BASH_ALLOWANCE = 25
RETRY_WINDOW = 10 * 60

READ_TOOLS = frozenset(
    {
        "Read",
        "Grep",
        "Glob",
        "LS",
        "WebSearch",
        "WebFetch",
        "ToolSearch",
        "Skill",
        "Agent",
        "Task",
        "TodoWrite",
        "TaskCreate",
        "TaskUpdate",
        "TaskList",
        "TaskGet",
        "TaskStop",
        "NotebookRead",
        "ExitPlanMode",
    }
)
EDIT_TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit"})
TEXT_SUFFIXES = frozenset({".md", ".txt"})
CHAT_PREFIXES = ("mcp__hearthbot__", "mcp__memory__")
DOC_PREFIXES = ("mcp__Claude_Docs__",)
STARTERS_DENIED = re.compile(r"(start_remote_control|connect_device)$")
MERGE = re.compile(
    r"\bgh\s+pr\s+merge\b|pulls/\d+/merge\b|pulls/\d+/ccr/auto_merge\b|\bmerge_pull_request\b"
)
START_THREAD = re.compile(r"start_thread$")
START_RC = re.compile(r"start_remote_control$")

HANDOFF = (
    "Fable is for plans, designs and skills only (rules/thread-budget.md); this "
    "step is execution. Put the plan in a file, PR or doc, then hand off: in a "
    "project thread ask the coordinator (message_coordinator) for a new thread on "
    "Opus or Sonnet with the plan, the owner's messages and the next step, and "
    "stop here. In a Remote Control session, stop and tell the thread to restart "
    "it with model claude-opus-5-5 or claude-sonnet-5-5. Still allowed: reading, "
    "web lookups, subagents, memory, chat, Markdown edits and "
    f"{BASH_ALLOWANCE} shell commands without merges."
)


def state_dir() -> Path:
    return Path.home() / ".claude" / "devkit-model-guard"


def _safe(value: object) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(value)) or "unknown"


def load(session: str) -> dict[str, Any]:
    try:
        data = json.loads((state_dir() / f"{_safe(session)}.json").read_text("utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save(session: str, state: dict[str, Any]) -> None:
    path = state_dir() / f"{_safe(session)}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state), encoding="utf-8")


def session_model(transcript: str) -> str:
    """The model of the latest main-loop assistant entry, or "" when unknown."""
    if not transcript:
        return ""
    model = ""
    try:
        with open(transcript, encoding="utf-8") as handle:
            for line in handle:
                if '"assistant"' not in line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if entry.get("type") != "assistant" or entry.get("isSidechain"):
                    continue
                value = (entry.get("message") or {}).get("model")
                if isinstance(value, str) and value and value != "<synthetic>":
                    model = value
    except OSError:
        return ""
    return model


def deny(reason: str) -> str:
    return json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }
    )


def strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for item in value.values() for s in strings(item)]
    if isinstance(value, list):
        return [s for item in value for s in strings(item)]
    return []


def model_of(tool_input: dict[str, Any]) -> str | None:
    """The input's model field: "" when empty, None when absent."""
    for key, value in tool_input.items():
        if "model" in key.lower() and isinstance(value, str):
            return value.strip()
    return None


def once(
    session: str, state: dict[str, Any], tool: str, tool_input: dict[str, Any]
) -> bool:
    """True the first time this exact call is seen within RETRY_WINDOW."""
    key = hashlib.sha256(
        (tool + json.dumps(tool_input, sort_keys=True)).encode()
    ).hexdigest()[:16]
    now = time.time()
    seen = {k: t for k, t in state.get("held", {}).items() if now - t < RETRY_WINDOW}
    first = key not in seen
    seen[key] = now
    state["held"] = seen
    save(session, state)
    return first


def starter_check(
    session: str, state: dict[str, Any], tool: str, tool_input: dict[str, Any]
) -> str:
    model = model_of(tool_input)
    if START_THREAD.search(tool):
        if not model:
            if once(session, state, tool, tool_input):
                return deny(
                    "Name the new thread's model and effort (rules/thread-budget.md): "
                    "Sonnet/medium for routine, Opus/medium for judgement, Fable only "
                    "for a hard plan, design or skill. Call again with them set."
                )
            return ""
        if FABLE in model.lower() and not any(MARKER in s for s in strings(tool_input)):
            return deny(
                f"A Fable thread is plan-only. Put {MARKER} in its instructions, scope "
                "it to the plan, design or skill text, and say which Opus or Sonnet "
                "thread runs the result; the marker makes the thread's hook hold it "
                "to planning. If the work includes building, Mac or screen sittings, "
                "relays or merges, start it on Opus and let it call a Fable subagent "
                "for the plan."
            )
        return ""
    if START_RC.search(tool):
        if model and FABLE in model.lower():
            return deny(
                "A Remote Control session does device and screen work, which never "
                "runs on Fable. Start it with model claude-opus-5-5, or "
                "claude-sonnet-5-5 for a written procedure."
            )
        if not model and once(session, state, tool, tool_input):
            return deny(
                "Name the Remote Control session's model (claude-opus-5-5, or "
                "claude-sonnet-5-5 for a written procedure), so it does not start "
                "on the Mac's default model. Call again with model set."
            )
    return ""


def plan_only_check(
    state: dict[str, Any], tool: str, tool_input: dict[str, Any]
) -> str | None:
    """None when the call is allowed in a plan-only session, else the denial."""
    calls = int(state.get("calls", 0)) + 1
    state["calls"] = calls
    why = state.get("why", "this session is plan-only")
    if tool.startswith(CHAT_PREFIXES) and not STARTERS_DENIED.search(tool):
        return None
    if calls > CALL_CAP:
        return deny(
            f"{why}, and it has made {CALL_CAP} tool calls: the planning allowance is "
            f"used up. Only chat and memory tools remain. {HANDOFF}"
        )
    if tool in READ_TOOLS or tool.startswith(DOC_PREFIXES):
        return None
    if tool in EDIT_TOOLS:
        path = str(tool_input.get("file_path") or tool_input.get("notebook_path") or "")
        if Path(path).suffix.lower() in TEXT_SUFFIXES:
            return None
        return deny(f"{why}: only Markdown and text files are edited here. {HANDOFF}")
    if tool == "Bash":
        command = str(tool_input.get("command", ""))
        if MERGE.search(command):
            return deny(
                f"{why}: merges belong to the thread that runs the work. {HANDOFF}"
            )
        used = int(state.get("bash", 0)) + 1
        state["bash"] = used
        if used <= BASH_ALLOWANCE:
            return None
        return deny(f"{why}: its {BASH_ALLOWANCE} shell commands are used. {HANDOFF}")
    return deny(f"{why}: {tool} is execution. {HANDOFF}")


def pre_tool(payload: dict[str, Any]) -> str:
    tool = str(payload.get("tool_name") or "")
    tool_input = payload.get("tool_input")
    if not tool or not isinstance(tool_input, dict):
        return ""
    session = str(payload.get("session_id") or "")
    state = load(session)
    if not state.get("plan_only"):
        model = session_model(str(payload.get("transcript_path") or ""))
        if FABLE in model.lower():
            state.update(plan_only=True, why=f"This session runs on {model}")
    out = ""
    if state.get("plan_only"):
        out = plan_only_check(state, tool, tool_input) or ""
    if not out:
        out = starter_check(session, state, tool, tool_input)
    if state:
        save(session, state)
    return out


def prompt(payload: dict[str, Any]) -> str:
    text = payload.get("prompt")
    if isinstance(text, str) and MARKER in text:
        session = str(payload.get("session_id") or "")
        state = load(session)
        if not state.get("plan_only"):
            state.update(plan_only=True, why=f"This thread was started with {MARKER}")
            save(session, state)
    return ""


def main(argv: list[str]) -> int:
    mode = argv[1] if len(argv) > 1 else ""
    if mode == "status" and len(argv) > 2:
        print(json.dumps(load(argv[2])))
        return 0
    if mode not in ("pre-tool", "prompt"):
        print(
            "usage: model_guard.py pre-tool | prompt | status <session>",
            file=sys.stderr,
        )
        return 2
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        out = pre_tool(payload) if mode == "pre-tool" else prompt(payload)
        if out:
            print(out)
    except Exception as exc:  # noqa: BLE001
        print(f"model_guard: {exc!r}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    os.umask(0o077)
    sys.exit(main(sys.argv))
