"""Hold work that reaches the owner with nothing looked up behind it.

pre-tool  PreToolUse on owner-facing posts (`post_message`, `request_decision`)
          and on file edits.
stop      Stop hook for terminal sessions, where the reply is plain text.

Three cases, checked against the session's own tool calls:

spend  The message asks the owner to pay, subscribe or sign up. Denied until
       something was looked up since the last message and the message links
       its source.
claim  The message names a pick or a fact about an outside tool (price, plan,
       terms, support). Denied once when nothing was looked up since the last
       message.
build  The first edit of a code file in a repository, or a new file in the
       project's shared folder, in a session that has looked nothing up.
       Denied once per session.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, NamedTuple

from call_log import log_dir, transcript_path
from reply_language import transcript_entries

POST = re.compile(r"__(?:post_message|request_decision)$")
CARD = re.compile(r"__request_decision$")
ASK = (
    r"(?:してください|して下さい|をお願い|が必要|すれば|することを|をおすすめ"
    r"|を推奨|しますか|するか)"
)
SPEND = re.compile(
    r"(?:契約|登録|加入|購入|申し?込み?|課金|アップグレード)"
    + ASK
    + r"|(?:please|need to|should) (?:subscribe|sign up|purchase|upgrade)",
    re.I,
)
SPEND_CARD = re.compile(
    r"契約|加入|購入|申し?込|課金|アップグレード|有料|月額|subscribe|sign up|purchase",
    re.I,
)
CLAIM = re.compile(
    r"おすすめ|お勧め|推奨|勧めます|提案|料金|価格|月額|無料枠|有料|規約|プラン"
    r"|提供終了|サービス終了|非対応|対応してい|recommend|pricing|terms of",
    re.I,
)
URL = re.compile(r"https?://")
SOURCE = re.compile(r"https?://|\]\(#")
LOOKUP_TOOL = re.compile(
    r"^(?:WebSearch|WebFetch|Agent|Task)$"
    r"|__(?:navigate|get_page_text|read_page|read_thread|read_messages_by_id"
    r"|read_project_chat|\w*search\w*|\w*fetch\w*)$",
    re.I,
)
LOOKUP_COMMAND = re.compile(
    r"\b(?:curl|wget)\s|gemini_run\.py|\bgh\s+search\b|search/(?:code|repositories)"
    r"|\bnpm\s+(?:view|search|info)\b|\bpip\s+index\b|\bcargo\s+search\b"
    r"|\bbrew\s+(?:info|search)\b"
)
CODE_SUFFIXES = (".py", ".ts", ".tsx", ".js", ".jsx", ".sh", ".rs", ".go", ".gs")
SHARED = Path("/mnt/project-files")
EDIT_TOOLS = ("Edit", "Write", "MultiEdit")
HOW = (
    "Look it up now (official docs, the vendor's own pages, a registry), check "
    "that the exact intended use works and what would overturn it (a shutdown "
    "date, a price or terms change), and link each source with the date you "
    "checked it. Collecting is cheap work: give it to a Haiku subagent (Agent, "
    'model "haiku") or `gemini_run.py research`, and judge what comes back '
    "yourself. A coordinator hands the question to a thread instead."
)
REASONS = {
    "spend": (
        "This asks the owner to pay, subscribe or sign up ({hit!r}). It is held "
        "until something was looked up since your last message and the message "
        "links its source (https). " + HOW
    ),
    "claim": (
        "This names a pick or a fact about an outside tool ({hit!r}), and "
        "nothing was looked up since your last message, so it rests on memory. "
        + HOW
        + " If it states nothing a search could change, send it again unchanged."
    ),
    "build": (
        "You are starting on {hit} and this session has looked nothing up. Work "
        "starts with gathering information, never from intuition: look for what "
        "already exists and how others solved it (web search, official docs, "
        "package registries; a Haiku subagent or `gemini_run.py research` can "
        "collect), and note in one or two lines what you checked and why it "
        "does not fit. If a spec, an issue, a runbook or an earlier thread's "
        "research already settles what to build, send the same call again."
    ),
}


class Window(NamedTuple):
    number: int
    fresh: int
    total: int


def is_lookup(name: str, tool_input: Any) -> bool:
    if LOOKUP_TOOL.search(name):
        return True
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    return name == "Bash" and bool(LOOKUP_COMMAND.search(str(command or "")))


def window(entries: list[dict[str, Any]]) -> Window:
    number = fresh = total = 0
    for message in entries:
        content = message.get("content")
        from_user = message.get("role") == "user"
        if isinstance(content, str):
            content = [{"type": "text"}] if content.strip() else []
        for item in content if isinstance(content, list) else []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name", ""))
            said = item.get("type") == "text" and from_user
            posted = item.get("type") == "tool_use" and bool(POST.search(name))
            if said or posted:
                number, fresh = number + 1, 0
            elif item.get("type") == "tool_use" and is_lookup(name, item.get("input")):
                fresh, total = fresh + 1, total + 1
    return Window(number, fresh, total)


def strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        return [text for item in value for text in strings(item)]
    return []


def message_case(text: str, card: bool, seen: Window) -> tuple[str, str]:
    spend = SPEND.search(text) or (SPEND_CARD.search(text) if card else None)
    if spend:
        ok = seen.fresh > 0 and bool(URL.search(text))
        return ("", "") if ok else ("spend", spend.group(0))
    claim = CLAIM.search(text)
    if not claim:
        return "", ""
    ok = seen.fresh > 0 or (seen.total > 0 and bool(SOURCE.search(text)))
    return ("", "") if ok else ("claim", claim.group(0))


def in_repository(path: Path) -> bool:
    return any((parent / ".git").exists() for parent in path.parents)


def build_case(tool_input: dict[str, Any], seen: Window) -> tuple[str, str]:
    path = Path(str(tool_input.get("file_path") or ""))
    if seen.total or not path.name:
        return "", ""
    if SHARED in path.parents:
        return ("", "") if path.exists() else ("build", path.name)
    test = path.name.startswith("test_") or any(
        part in ("tests", "test", "__tests__") for part in path.parts
    )
    if path.suffix in CODE_SUFFIXES and not test and in_repository(path):
        return "build", path.name
    return "", ""


def first_time(payload: dict[str, Any], key: str) -> bool:
    session = re.sub(r"[^A-Za-z0-9_-]", "_", str(payload.get("session_id", "")))
    marker = log_dir() / "research-gate" / f"{session}.txt"
    try:
        held = marker.read_text(encoding="utf-8").split()
    except OSError:
        held = []
    if key in held:
        return False
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(" ".join([*held, key]), encoding="utf-8")
    return True


def held_reason(payload: dict[str, Any], name: str, tool_input: Any, text: str) -> str:
    seen = window(transcript_entries(transcript_path(payload)))
    if name in EDIT_TOOLS:
        case, hit = build_case(tool_input, seen)
        key = "build"
    else:
        case, hit = message_case(text, bool(CARD.search(name)), seen)
        key = f"claim:{seen.number}"
    if not case or (case != "spend" and not first_time(payload, key)):
        return ""
    return REASONS[case].format(hit=hit)


def pre_tool(payload: dict[str, Any]) -> str:
    name = str(payload.get("tool_name", ""))
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return ""
    reason = held_reason(payload, name, tool_input, "\n".join(strings(tool_input)))
    if not reason:
        return ""
    decision = {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": reason,
    }
    return json.dumps({"hookSpecificOutput": decision})


def stop(payload: dict[str, Any]) -> str:
    text = payload.get("last_assistant_message")
    if payload.get("stop_hook_active") or not isinstance(text, str):
        return ""
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    if not first_time(payload, f"stop:{digest}"):
        return ""
    reason = held_reason(payload, "", {}, text)
    return json.dumps({"decision": "block", "reason": reason}) if reason else ""


def main(argv: list[str]) -> int:
    modes = {"pre-tool": pre_tool, "stop": stop}
    mode = modes.get(argv[1] if len(argv) > 1 else "")
    if mode is None:
        print("usage: research_gate.py pre-tool|stop", file=sys.stderr)
        return 2
    try:
        output = mode(json.loads(sys.stdin.read()))
        if output:
            print(output)
    except Exception as exc:  # noqa: BLE001
        print(f"research_gate: {exc!r}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
