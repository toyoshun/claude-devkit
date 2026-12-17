"""Checks for a claude.ai project coordinator.

The coordinator has no environment, so devkit's own hooks never reach it; an
account plugin's hooks do. The plugin also syncs into every thread and every
terminal session, so this exits at once unless the session is a claude.ai
project session without devkit's settings hooks: the coordinator.

price  A chat reply (`post_message`) that states a price or asks the owner to
       sign up, while nothing was looked up since the last prompt and the
       words are not in that prompt (a thread's report it relays). Past
       failure: 2026-12-13, Google AI Pro recommended from memory.
note   A `start_thread` whose own note is long while it attaches none of the
       owner's messages, so the thread gets a retelling instead of the owner's
       words. Past failure: 2026-12-13, usage strategy thread.

Always exits 0; a crash never stops the session.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

STATE = Path.home() / ".claude" / "coordinator-checks"
EVIDENCE = re.compile(
    r"^(?:WebSearch|WebFetch|Read|mcp__hearthbot__(?:read_thread|read_messages_by_id))$"
)
AMOUNT = re.compile(
    r"(?:US)?[$＄]\s?\d[\d,.]*|\d[\d,.]*\s?(?:万円|円|ドル|USD|dollars?)", re.I
)
SPEND = re.compile(
    r"入る価値|契約|申し?込|加入|購入|課金|サブスク|有料|料金|価格|月額|無料枠"
    r"|subscribe|sign up|pricing",
    re.I,
)
NOTE_LIMIT = 400


def is_coordinator() -> bool:
    if os.environ.get("CLAUDE_CODE_ENTRYPOINT") != "remote_projects":
        return False
    settings = Path.home() / ".claude" / "settings.json"
    try:
        return "DEVKIT_HOOK" not in settings.read_text(encoding="utf-8")
    except OSError:
        return True


def state_path(session: str) -> Path:
    return STATE / (re.sub(r"[^\w.-]", "_", session or "unknown") + ".json")


def load(session: str) -> dict[str, Any]:
    try:
        data = json.loads(state_path(session).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save(session: str, data: dict[str, Any]) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    state_path(session).write_text(json.dumps(data, ensure_ascii=False), "utf-8")


def unbacked(text: str, prompt: str) -> list[str]:
    """Price and sign-up words in `text` that the prompt does not already hold."""
    flat = re.sub(r"\s", "", prompt)
    hits = [m.group(0) for m in AMOUNT.finditer(text)]
    hits += [m.group(0) for m in SPEND.finditer(text)]
    return [h for h in dict.fromkeys(hits) if re.sub(r"\s", "", h) not in flat]


def check_reply(text: str, state: dict[str, Any]) -> str | None:
    if state.get("evidence"):
        return None
    hits = unbacked(text, str(state.get("prompt", "")))
    if not hits:
        return None
    return (
        "This reply states a price or asks the owner to sign up ("
        + ", ".join(hits[:4])
        + "), and nothing was looked up since the last message: it would come "
        "from memory. Start a thread to check it against the vendor's current "
        "pages, or read the thread that already checked it, then reply with "
        "its result and link."
    )


def check_note(tool_input: dict[str, Any]) -> str | None:
    note = str(tool_input.get("instructions") or "")
    if tool_input.get("context_message_ids") or len(note) <= NOTE_LIMIT:
        return None
    return (
        f"This thread note is {len(note)} characters and attaches none of the owner's "
        "messages, so the thread gets your retelling instead of the owner's "
        "words. Pass the owner's messages for this task in context_message_ids "
        "and keep the note to routing (model, repository, sourced facts)."
    )


def deny(reason: str) -> None:
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                }
            }
        )
    )


def handle(payload: dict[str, Any]) -> None:
    if not is_coordinator():
        return
    session = str(payload.get("session_id", ""))
    event = payload.get("hook_event_name")
    if event == "UserPromptSubmit":
        save(session, {"evidence": False, "prompt": str(payload.get("prompt", ""))})
        return
    if event != "PreToolUse":
        return
    tool = str(payload.get("tool_name", ""))
    tool_input = payload.get("tool_input") or {}
    if EVIDENCE.match(tool):
        state = load(session)
        state["evidence"] = True
        save(session, state)
    elif tool.endswith("__post_message"):
        reason = check_reply(str(tool_input.get("text", "")), load(session))
        if reason:
            deny(reason)
    elif tool.endswith("__start_thread"):
        reason = check_note(tool_input)
        if reason:
            deny(reason)


def main() -> None:
    with contextlib.suppress(Exception):
        handle(json.load(sys.stdin))
    sys.exit(0)


if __name__ == "__main__":
    main()
