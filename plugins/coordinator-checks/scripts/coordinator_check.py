"""Checks for a claude.ai project coordinator.

The coordinator has no environment, so devkit's own hooks never reach it; an
account plugin's hooks do. The plugin also syncs into every thread and every
terminal session. Outside claude.ai projects this exits at once. Inside, only
the coordinator can call `start_thread`, so that call is checked wherever it
comes, and replies are checked only in a session that has called it.

note   A `start_thread` whose own note is long while it attaches none of the
       owner's messages, so the thread gets a retelling instead of the owner's
       words. Past failure: 2026-12-13, usage strategy thread.
price  A chat reply that states an amount of money or asks the owner to sign
       up, while nothing was looked up since the last prompt (web, a thread,
       the project chat, memory, a shared file) and no recent prompt holds
       the same number or words (a thread report it relays). Past failure:
       2026-12-13, Google AI Pro recommended from memory.

Each distinct call is denied at most once, so a false hold costs one resend.
Always exits 0; a crash never stops the session.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any

STATE = Path.home() / ".claude" / "coordinator-checks"
EVIDENCE = re.compile(
    r"^(?:WebSearch|WebFetch|mcp__memory__memory_read"
    r"|mcp__hearthbot__(?:read_thread|read_messages_by_id|read_project_chat|list_threads))$"
)
SHARED = "/mnt/project-files"
POSTS = re.compile(r"^mcp__hearthbot__(?:post_message|edit_message)$")
START = "mcp__hearthbot__start_thread"
AMOUNT = re.compile(
    r"(?:US)?[$¥]\s?\d[\d,.]*|\d[\d,.]*\s?(?:万円|千円|円|ドル|USD|dollars?)", re.I
)
PAY = re.compile(
    r"入る価値|に入る(?:の|と)が?(?:おすすめ|よい|いい)|に入って(?:ください|おく)"
    r"|申し?込(?:んで|むだけ|みましょう)|(?:契約|登録|加入|課金|アップグレード)して(?:ください|おく)"
    r"|(?<![a-z])subscribe to|sign up for",
    re.I,
)
CODE = re.compile(r"```.*?```|`[^`\n]*`", re.S)
NOTE_LIMIT = 150
PROMPTS_KEPT = 3


def flat(text: str) -> str:
    return re.sub(r"[\s,]", "", unicodedata.normalize("NFKC", text))


def project_session() -> bool:
    return os.environ.get("CLAUDE_CODE_ENTRYPOINT") == "remote_projects"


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


def unbacked(text: str, prompts: list[str]) -> list[str]:
    """Amounts and sign-up asks in `text` that no recent prompt already holds."""
    seen = flat(" ".join(prompts))
    text = CODE.sub(" ", text)
    hits = []
    for m in AMOUNT.finditer(text):
        number = re.sub(r"[^\d.]", "", flat(m.group(0))).strip(".")
        if number not in seen:
            hits.append(m.group(0))
    hits += [m.group(0) for m in PAY.finditer(text) if flat(m.group(0)) not in seen]
    return list(dict.fromkeys(hits))


def check_reply(text: str, state: dict[str, Any]) -> str | None:
    if state.get("evidence"):
        return None
    hits = unbacked(text, list(state.get("prompts", [])))
    if not hits:
        return None
    return (
        "This reply states a price or asks the owner to sign up ("
        + ", ".join(hits[:4])
        + "), and nothing was looked up since the last message: it would come "
        "from memory. Start a thread to check it against the vendor's current "
        "pages, or read the thread or note that already checked it, then reply "
        "with that result and its link. If this is not a price or sign-up "
        "claim, send it again unchanged."
    )


def check_note(tool_input: dict[str, Any]) -> str | None:
    note = str(tool_input.get("instructions") or "")
    if tool_input.get("context_message_ids") or len(note) <= NOTE_LIMIT:
        return None
    return (
        f"This thread note is {len(note)} characters and attaches none of the "
        "owner's messages, so the thread gets your retelling instead of the "
        "owner's words. Pass the owner's messages for this task in "
        "context_message_ids and keep the note to routing (model, repository, "
        "sourced facts). If no owner message belongs to this task (a handoff, "
        "a scheduled job), send it again unchanged."
    )


def once(
    state: dict[str, Any], tool_input: dict[str, Any], reason: str | None
) -> str | None:
    """Deny a given call once; the same call again passes."""
    if not reason:
        return None
    key = hashlib.sha256(
        json.dumps(tool_input, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:16]
    denied = list(state.get("denied", []))
    if key in denied:
        return None
    state["denied"] = (denied + [key])[-50:]
    return reason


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
    if not project_session():
        return
    session = str(payload.get("session_id", ""))
    state = load(session)
    event = payload.get("hook_event_name")
    tool = str(payload.get("tool_name", ""))
    tool_input = payload.get("tool_input") or {}
    reason = None
    if event == "UserPromptSubmit":
        prompts = list(state.get("prompts", [])) + [str(payload.get("prompt", ""))]
        state.update(evidence=False, prompts=prompts[-PROMPTS_KEPT:])
    elif event != "PreToolUse":
        return
    elif tool == START:
        state["coordinator"] = True
        reason = once(state, tool_input, check_note(tool_input))
    elif EVIDENCE.match(tool) or (
        tool == "Read" and str(tool_input.get("file_path", "")).startswith(SHARED)
    ):
        state["evidence"] = True
    elif POSTS.match(tool) and state.get("coordinator") and state.get("prompts"):
        text = str(tool_input.get("text", ""))
        reason = once(state, tool_input, check_reply(text, state))
    save(session, state)
    if reason:
        deny(reason)


def main() -> None:
    with contextlib.suppress(Exception):
        handle(json.load(sys.stdin))
    sys.exit(0)


if __name__ == "__main__":
    main()
