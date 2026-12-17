"""Hold a request to pay that has nothing looked up behind it.

pre-tool  PreToolUse on owner-facing posts (`post_message`, `edit_message`,
          `request_decision`, `post_widget`).

A post that asks the owner to pay, subscribe or sign up is denied until
something was looked up on the web since the last message, counting the
session's own tool calls and those of the subagents it ran.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

import deny_log
from call_log import agent_links, transcript_path

POST = re.compile(r"__(?:post_message|edit_message|request_decision|post_widget)$")
CARD = re.compile(r"__(?:request_decision|post_widget)$")
PAID = (
    r"(?:契約|加入|購入|申し?込み?|課金|支払い?|サブスク(?:リプション)?(?:を有効に)?"
    r"|有料(?:プラン|版|会員)?|(?<=に)入って)"
)
ASK = (
    r"(?:を|に|へ|が)?(?:して)?(?:おいて)?(?:ください|下さい|もらえ|ほしい"
    r"|いただけ|お願い|必要|すれば|することを|をおすすめ|を推奨|しますか)"
)
SPEND = re.compile(
    PAID + ASK + r"|(?:please|need to|should) (?:subscribe|sign up for|purchase|pay)",
    re.I,
)
SPEND_CARD = re.compile(r"契約|加入|購入|申し?込|課金|有料|subscribe|purchase", re.I)
NEGATED = re.compile(r"ません|不要|ない|なし|\bnot?\b|n't", re.I)
SENTENCE = re.compile(r"[。\n!?！？]")
WEB_TOOL = re.compile(
    r"^(?:WebSearch|WebFetch)$"
    r"|__(?:navigate|get_page_text|read_page|\w*web_?search\w*|\w*fetch\w*)$",
    re.I,
)
WEB_COMMAND = re.compile(
    r"\b(?:curl|wget)\b[^|;&\n]*https?://(?!localhost|127\.)"
    r"|gemini_run\.py\s+(?:research|read|review)\b|\bgh\s+search\b"
    r"|search/(?:code|repositories)|\bnpm\s+(?:view|search|info)\b"
    r"|\bpip\s+index\b|\bcargo\s+search\b|\bbrew\s+(?:info|search)\b"
)
AGENT_TOOLS = ("Agent", "Task")
HOW = (
    "Look it up now, primary sources first: official docs, the vendor's own "
    "pages and terms, standards, papers and research. Only when those lack "
    "practical detail, add practice examples that fit this case; never rest on "
    "a blog or a summary site alone. Check that the exact intended use works "
    "and what would overturn it (a shutdown date, a price or terms change), "
    "and keep each source with the date you checked it in the records. "
    "Collecting is cheap "
    'work: give it to a Haiku subagent (Agent, model "haiku") or '
    "`gemini_run.py research`, and judge what comes back yourself. A "
    "coordinator hands the question to a thread instead."
)
REASON = (
    "This asks the owner to pay, subscribe or sign up ({hit!r}). It is held "
    "until something was looked up on the web since your last message. " + HOW
)


def is_web(name: str, tool_input: Any) -> bool:
    if WEB_TOOL.search(name):
        return True
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    return name == "Bash" and bool(WEB_COMMAND.search(str(command or "")))


def messages(path: Path) -> list[dict[str, Any]]:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    found = []
    for line in lines:
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        message = obj.get("message") if isinstance(obj, dict) else None
        if isinstance(message, dict):
            found.append({**message, "injected": bool(obj.get("isMeta"))})
    return found


def items(entries: list[dict[str, Any]]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    found = []
    for message in entries:
        content = message.get("content")
        if isinstance(content, str):
            content = [{"type": "text", "text": content}]
        for item in content if isinstance(content, list) else []:
            if isinstance(item, dict):
                found.append((message, item))
    return found


def web_since_message(transcript: Path, current: str) -> int:
    links = agent_links(transcript)

    def delegated(use_id: str) -> bool:
        log = links.get(use_id)
        if log is None:
            return False
        return any(
            item.get("type") == "tool_use"
            and is_web(str(item.get("name", "")), item.get("input"))
            for _, item in items(messages(log))
        )

    found = items(messages(transcript))
    failed = {
        str(item.get("tool_use_id"))
        for _, item in found
        if item.get("type") == "tool_result" and item.get("is_error")
    }
    web = 0
    for message, item in found:
        name = str(item.get("name", ""))
        use = item.get("type") == "tool_use"
        if use and str(item.get("id")) in failed | {current}:
            continue
        said = (
            item.get("type") == "text"
            and message.get("role") == "user"
            and not message["injected"]
            and str(item.get("text", "")).strip()
        )
        if said or (use and POST.search(name)):
            web = 0
        elif use and (
            is_web(name, item.get("input"))
            or (name in AGENT_TOOLS and delegated(str(item.get("id"))))
        ):
            web += 1
    return web


def strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        return [text for item in value for text in strings(item)]
    return []


def spend_hit(text: str, card: bool) -> str:
    for sentence in SENTENCE.split(text):
        if NEGATED.search(sentence):
            continue
        hit = SPEND.search(sentence) or (SPEND_CARD.search(sentence) if card else None)
        if hit:
            return hit.group(0)
    return ""


def deny(reason: str) -> str:
    decision = {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": reason,
    }
    return json.dumps({"hookSpecificOutput": decision})


def pre_tool(payload: dict[str, Any]) -> str:
    name = str(payload.get("tool_name", ""))
    tool_input = payload.get("tool_input")
    if not POST.search(name) or not isinstance(tool_input, dict):
        return ""
    hit = spend_hit("\n".join(strings(tool_input)), bool(CARD.search(name)))
    if not hit:
        return ""
    current = str(payload.get("tool_use_id") or "-")
    if web_since_message(transcript_path(payload), current):
        return ""
    return deny(REASON.format(hit=hit))


def main(argv: list[str]) -> int:
    if argv[1:2] == ["stop"]:
        return 0
    if argv[1:2] != ["pre-tool"]:
        print("usage: research_gate.py pre-tool", file=sys.stderr)
        return 2
    try:
        payload = json.loads(sys.stdin.read())
        output = pre_tool(payload)
        if output:
            deny_log.record("research_gate", payload, output)
            print(output)
    except Exception as exc:  # noqa: BLE001
        print(f"research_gate: {exc!r}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
