"""Checks for a claude.ai project coordinator.

The coordinator has no environment, so devkit's own hooks never reach it; an
account plugin's hooks do. The plugin also syncs into every thread and every
terminal session. Only the coordinator can call `start_thread`, so that call
is checked wherever it comes. The rest runs only in claude.ai projects: replies
are checked in a session that has called `start_thread`, and the language check
only where devkit's own `reply_language.py` hook is absent (devkit's threads
have it).

model  A `start_thread` that names no model (held once), a Fable thread whose
       instructions lack `[fable-plan-only]`, or that marker on a non-Fable
       thread. Moved here from devkit's model_guard, whose hooks run only in
       threads, which cannot start threads. Past failure: 2026-12-14, a stage
       thread ran on Fable for 15 hours of execution.

note   A `start_thread` whose own note is long while it attaches none of the
       owner's messages, so the thread gets a retelling instead of the owner's
       words. Past failure: 2026-12-13, usage strategy thread.
price  A chat reply that states an amount of money or asks the owner to sign
       up, while nothing was looked up since the last prompt (web, a thread,
       the project chat, memory, a shared file) and no recent prompt holds
       the same number or words (a thread report it relays). Past failure:
       2026-12-13, Google AI Pro recommended from memory.
english A chat reply to the owner written in English (the owner reads
       Japanese). Same test as devkit's reply_language.py.

menu   Not a check. Each prompt that carries an owner message gets a short
       list of pstack's conversational skills (ketchup, recall, bro, ...) with
       when each fits and its SKILL.md path, so the session picks one without
       the owner typing its name; a name the owner types is pointed out.
       These skills run only when invoked by name, so no session picks them
       otherwise.

Each distinct call is denied at most once, so a false hold costs one resend.
Always exits 0; a crash never stops the session.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import re
import sys
import unicodedata
from collections.abc import Iterator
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
HUMAN = re.compile(
    r"<message\b(?=[^>]*\btrigger=\"true\")(?=[^>]*\bfrom=\"human\")[^>]*>(.*?)</message>",
    re.S,
)
MENU = {
    "ketchup": "the owner is back after a while, or asks what happened or is pending",
    "recall": "the owner asks what was being worked on or where things were left",
    "bro": "the owner found the last reply hard to follow, or wants plain words",
    "in-your-own-words": "an ask that can be read two ways leading to different work",
    "sharpen": "the owner asks to improve or deepen their own request before it runs",
    "teach": "the owner wants to understand how or why something works",
    "poteto-help": "the owner asks which command, skill or tool to use",
}
NOTE_LIMIT = 150
MARKER = "[fable-plan-only]"
DEVKIT_LANGUAGE = (
    Path.home() / ".claude" / "skills" / "devkit" / "scripts" / "reply_language.py"
)
MIN_LATIN = 40
RATIO = 3
NOISE = re.compile(
    r"```.*?(?:```|\Z)"
    r"|`[^`\n]*`"
    r"|\]\([^)\s]*\)"
    r"|https?://\S+"
    r"|\S*[/\\]\S*"
    r"|\S+\.(?:py|md|json|toml|sh|ts|js|yml|yaml)\b",
    re.DOTALL,
)
LATIN = re.compile(r"[A-Za-z]")
JAPANESE = re.compile(r"[぀-ヿｦ-ﾟ㐀-䶿一-鿿]")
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


@contextlib.contextmanager
def locked(session: str) -> Iterator[None]:
    """Hold the session's lock so parallel hook calls do not overwrite each other."""
    try:
        STATE.mkdir(parents=True, exist_ok=True)
        handle = open(state_path(session).with_suffix(".lock"), "w")  # noqa: SIM115
    except OSError:
        yield
        return
    with handle:
        with contextlib.suppress(OSError):
            fcntl.flock(handle, fcntl.LOCK_EX)
        yield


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


def owner_text(prompt: str) -> str:
    """The owner's message that woke the session (a copied one has no trigger)."""
    return "\n".join(HUMAN.findall(prompt))


def skills_dir() -> Path | None:
    plugins = Path.home() / ".claude" / "plugins"
    for pattern in ("synced/*/pstack/skills", "cache/*/pstack/*/skills"):
        for skills in sorted(plugins.glob(pattern), reverse=True):
            if (skills / "ketchup" / "SKILL.md").is_file():
                return skills
    return None


def command_context(prompt: str) -> str | None:
    """Offer the conversational pstack skills, so the owner need not name one.

    They run only when invoked by name, so a session never picks them alone.
    """
    text = CODE.sub(" ", unicodedata.normalize("NFKC", owner_text(prompt)))
    skills = skills_dir() if text.strip() else None
    if not skills:
        return None
    first = re.match(r"\s*/?([\w-]+)", text)
    named = [first.group(1).lower()] if first and first.group(1).lower() in MENU else []
    head = (
        f"The owner named {', '.join(f'`{n}`' for n in named)}: Read its SKILL.md "
        "and follow it for this reply.\n"
        if named
        else ""
    )
    menu = [f"- `{n}`: {when}" for n, when in MENU.items()]
    return (
        head + "pstack conversation skills. When the owner's message plainly fits "
        f"one, Read {skills}/<name>/SKILL.md and follow it without being asked; "
        "otherwise ignore this list:\n" + "\n".join(menu)
    )


def add_context(text: str) -> None:
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "UserPromptSubmit",
                    "additionalContext": text,
                }
            },
            ensure_ascii=False,
        )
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


def field(tool_input: dict[str, Any], name: str) -> str:
    for key, value in tool_input.items():
        if name in key.lower() and isinstance(value, str):
            return value.strip()
    return ""


def check_model(tool_input: dict[str, Any]) -> tuple[str, bool] | None:
    """The reason to hold a start_thread, and whether resending passes it."""
    model = field(tool_input, "model")
    fable = "fable" in model.lower()
    marked = MARKER in json.dumps(tool_input, ensure_ascii=False)
    if not model or not field(tool_input, "effort"):
        return (
            "Name the new thread's model and effort: Sonnet/medium for a routine "
            "runbook, Opus/medium for judgement, Fable only for a hard plan, an "
            "overall design or a skill. Call again with them set.",
            True,
        )
    if fable and not marked:
        return (
            f"A Fable thread is plan-only. Put {MARKER} at the start of its "
            "instructions, scope it to the plan, design or skill text, and say "
            "which Opus or Sonnet thread runs the result. If the work includes "
            "building, screen work, relays or merges, start it on Opus and let it "
            "call a Fable subagent for the plan.",
            False,
        )
    if marked and not fable:
        return (
            f"Only a Fable thread's instructions carry {MARKER}: it would hold this "
            "thread to planning. Remove it, or quote the brief without it.",
            False,
        )
    return None


def is_english(text: str) -> bool:
    prose = NOISE.sub(" ", text)
    latin = len(LATIN.findall(prose))
    return latin >= MIN_LATIN and latin > RATIO * len(JAPANESE.findall(prose))


def check_language(text: str) -> str | None:
    if DEVKIT_LANGUAGE.exists() or not is_english(text):
        return None
    return (
        "This reply to the owner is in English, but the owner reads Japanese. "
        "Rewrite it in Japanese and send it again. Code, commands, paths and "
        "product names stay as they are. If the owner asked for English text, "
        "put that text in a code block and write the rest in Japanese."
    )


def once(
    state: dict[str, Any],
    tool_input: dict[str, Any],
    reason: str | None,
    kind: str = "",
) -> str | None:
    """Deny a given call once per kind of hold; the same call again passes."""
    if not reason:
        return None
    key = hashlib.sha256(
        (kind + json.dumps(tool_input, sort_keys=True, ensure_ascii=False)).encode(
            "utf-8"
        )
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
    event = payload.get("hook_event_name")
    tool = str(payload.get("tool_name", ""))
    tool_input = payload.get("tool_input") or {}
    if not project_session() and not (event == "PreToolUse" and tool == START):
        return
    session = str(payload.get("session_id", ""))
    with locked(session):
        reason, context = decide(payload, event, tool, tool_input, session)
    if reason:
        deny(reason)
    if context:
        add_context(context)


def decide(
    payload: dict[str, Any],
    event: object,
    tool: str,
    tool_input: dict[str, Any],
    session: str,
) -> tuple[str | None, str | None]:
    state = load(session)
    reason = context = None
    always = False
    if event == "UserPromptSubmit":
        prompt = str(payload.get("prompt", ""))
        prompts = list(state.get("prompts", [])) + [prompt]
        state.update(evidence=False, prompts=prompts[-PROMPTS_KEPT:])
        context = command_context(prompt)
    elif event != "PreToolUse":
        return None, None
    elif tool == START:
        state["coordinator"] = True
        held = check_model(tool_input)
        if held and not held[1]:
            reason, always = held[0], True
        else:
            reason = once(state, tool_input, held and held[0], "model") or once(
                state, tool_input, check_note(tool_input), "note"
            )
    elif EVIDENCE.match(tool) or (
        tool == "Read" and str(tool_input.get("file_path", "")).startswith(SHARED)
    ):
        state["evidence"] = True
    elif POSTS.match(tool):
        text = str(tool_input.get("text", ""))
        reason = check_language(text)
        always = bool(reason)
        if not reason and state.get("coordinator") and state.get("prompts"):
            reason = once(state, tool_input, check_reply(text, state), "price")
    try:
        save(session, state)
    except OSError:
        if not always:
            reason = None
    return reason, context


def main() -> None:
    with contextlib.suppress(Exception):
        handle(json.load(sys.stdin))
    sys.exit(0)


if __name__ == "__main__":
    main()
