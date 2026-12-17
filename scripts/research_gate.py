"""Hold work that reaches the owner with nothing looked up behind it.

pre-tool  PreToolUse on owner-facing posts
          and on file edits (`post_message`, `edit_message`, `request_decision`,
          `post_widget`).
stop      Stop hook for terminal sessions, where the reply is plain text.

Three cases, checked against the session's own tool calls:

spend  The message asks the owner to pay, subscribe or sign up. Denied until
       something was looked up on the web since the last message and the
       message links its source. A terminal reply is blocked once.
claim  The message names a pick or a fact about an outside tool (price,
       terms, end of service). Denied once when nothing was looked up on the web and
       no thread was read since the last message.
build  The first step that makes a deliverable in a session that has looked
       nothing up: an edit of a file in a repository, a new file in the
       project's shared folder, or a tool that creates a document, a page,
       a design, an image or audio. Denied once per session.

Every post and every instruction to another session that passes these is
then logged by `grounding.py`, and denied every time a kind in
`grounding.BLOCKING` fires (bare, unopened, unattached).
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any, NamedTuple

from call_log import agent_links, log_dir, transcript_path
from grounding import (
    PROJECT_MARKERS,
    gh_links,
    github_tool_links,
    owner_turn,
    runs_gh,
    urls,
    without_status,
)
from grounding import record as log_grounding

POST = re.compile(r"__(?:post_message|edit_message|request_decision|post_widget)$")
RELAY = re.compile(
    r"__(?:message_thread|start_thread|message_coordinator|send_message)$"
)
NOT_TEXT = {"thread_id", "context_message_ids", "attached_outputs", "message_id"}
NOT_EVIDENCE = re.compile(
    r"hearthbot__(?!read_)|memory_(?:write|str_replace|append|delete)"
    r"|^(?:TodoWrite|ToolSearch|TaskCreate|TaskUpdate)$"
)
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
CLAIM = re.compile(
    r"おすすめ|お勧め|推奨|勧めます|料金|価格|月額|無料枠|有料|規約|提供終了"
    r"|サービス終了|非対応|recommend|pricing|terms of",
    re.I,
)
URL = re.compile(r"https?://")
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
THREAD_READ = re.compile(r"__(?:read_thread|read_messages_by_id)$")
AGENT_TOOLS = ("Agent", "Task")
MAKE = re.compile(
    r"^mcp__(?!hearthbot|memory|claude-code-remote)[\w.-]+?__"
    r"(?:create(?!.?(?:folder|upload))[\w-]*|[\w-]*-create|batch|update"
    r"|update_artifact|publish_\w+|edit_version|(?:[\w-]*-)?generate[\w-]*"
    r"|edit-design|audio-edit|video-assemble)$"
)
NOT_MAKE = re.compile(r"(?:upload|playlists|workspaces)-create$|tabs_create")
SHARED = Path("/mnt/project-files")
EDIT_TOOLS = ("Edit", "Write", "MultiEdit")
HOW = (
    "Look it up now, primary sources first: official docs, the vendor's own "
    "pages and terms, standards, papers and research. Only when those lack "
    "practical detail, add practice examples that fit this case; never rest on "
    "a blog or a summary site alone. Check that the exact intended use works "
    "and what would overturn it (a shutdown date, a price or terms change), "
    "and link each source with the date you checked it. Collecting is cheap "
    'work: give it to a Haiku subagent (Agent, model "haiku") or '
    "`gemini_run.py research`, and judge what comes back yourself. A "
    "coordinator hands the question to a thread instead."
)
REASONS = {
    "spend": (
        "This asks the owner to pay, subscribe or sign up ({hit!r}). It is held "
        "until something was looked up on the web since your last message and "
        "the message links its source (https). " + HOW
    ),
    "claim": (
        "This names a pick or a fact about an outside tool ({hit!r}), and "
        "nothing was looked up since your last message, so it rests on memory. "
        + HOW
        + " If it states nothing a search could change, send it again unchanged."
    ),
    "build": (
        "You are starting on a deliverable ({hit}) and this session has looked "
        "nothing up. Every piece of work that produces something (code, a "
        "report, an article, a plan, a design, an image, music) starts with "
        "gathering information, never from intuition. Primary sources first: "
        "official docs, vendor pages and terms, standards, papers and research. "
        "Only when those lack practical detail, add practice examples that fit "
        "this case, and what already exists (registries, how others do it). A "
        "Haiku subagent or `gemini_run.py research` can collect. Note what you "
        "checked with its source. "
        "If a spec, an issue, a runbook, a skill or an earlier thread's "
        "research already settles this step, send the same call again."
    ),
}


FIXES = {
    "bare": (
        "This long post rests on nothing read or run since the owner's last "
        "message. Read or run what it rests on first, or end it with a 根拠: "
        "line naming what was read."
    ),
    "unopened": (
        "This post links pages this session never opened: {links}. Open each "
        "one (WebFetch, gh api) or drop it."
    ),
    "unattached": (
        "This speaks for the owner without their message. Attach it with "
        "context_message_ids, quote it with its id (cmsg_...), or do not "
        "speak for the owner."
    ),
}


class Window(NamedTuple):
    number: int
    web: int
    relayed: int
    total: int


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


def window(transcript: Path, current: str) -> Window:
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
    number = web = relayed = total = 0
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
            number, web, relayed = number + 1, 0, 0
        elif use and (
            is_web(name, item.get("input"))
            or (name in AGENT_TOOLS and delegated(str(item.get("id"))))
        ):
            web, total = web + 1, total + 1
        elif use and THREAD_READ.search(name):
            relayed += 1
    return Window(number, web, relayed, total)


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


def message_case(text: str, card: bool, seen: Window) -> tuple[str, str]:
    spend = spend_hit(text, card)
    if spend:
        ok = seen.web > 0 and bool(URL.search(text))
        return ("", "") if ok else ("spend", spend)
    claim = CLAIM.search(text)
    if not claim:
        return "", ""
    ok = seen.web + seen.relayed > 0 or (seen.total > 0 and bool(URL.search(text)))
    return ("", "") if ok else ("claim", claim.group(0))


def in_repository(path: Path) -> bool:
    return any((parent / ".git").exists() for parent in path.parents)


def build_case(name: str, tool_input: dict[str, Any], seen: Window) -> tuple[str, str]:
    if seen.total:
        return "", ""
    if name not in EDIT_TOOLS:
        return "build", name.rsplit("__", 1)[-1]
    path = Path(str(tool_input.get("file_path") or ""))
    if not path.name:
        return "", ""
    if SHARED in path.parents:
        return ("", "") if path.exists() else ("build", path.name)
    test = path.name.startswith("test_") or any(
        part in ("tests", "test", "__tests__") for part in path.parts
    )
    return ("build", path.name) if in_repository(path) and not test else ("", "")


def makes(name: str) -> bool:
    return name in EDIT_TOOLS or bool(MAKE.search(name) and not NOT_MAKE.search(name))


def held_keys(session: str) -> list[str]:
    marker = log_dir() / "research-gate" / f"{session}.txt"
    try:
        return marker.read_text(encoding="utf-8").split()
    except OSError:
        return []


def first_time(session: str, key: str) -> bool:
    marker = log_dir() / "research-gate" / f"{session}.txt"
    held = held_keys(session)
    if key in held:
        return False
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(" ".join([*held, key]), encoding="utf-8")
    return True


def held_reason(payload: dict[str, Any], name: str, tool_input: Any, text: str) -> str:
    session = re.sub(r"[^A-Za-z0-9_-]", "_", str(payload.get("session_id") or ""))
    if not session:
        return ""
    if makes(name) and "build" in held_keys(session):
        return ""
    current = str(payload.get("tool_use_id") or "-")
    seen = window(transcript_path(payload), current)
    if makes(name):
        case, hit = build_case(name, tool_input, seen)
        key = "build"
    else:
        case, hit = message_case(text, bool(CARD.search(name)), seen)
        key = f"claim:{seen.number}"
    hard = case == "spend" and bool(name)
    if not case or not (hard or first_time(session, key)):
        return ""
    return REASONS[case].format(hit=hit)


def prose(tool_input: dict[str, Any]) -> str:
    return "\n".join(
        s for k, v in tool_input.items() if k not in NOT_TEXT for s in strings(v)
    )


def opened_in(entries: list[dict[str, Any]]) -> set[str]:
    opened: set[str] = set()
    trusted: set[str] = set()
    for _, item in items(entries):
        if item.get("type") == "tool_result":
            if str(item.get("tool_use_id")) in trusted:
                opened.update(urls("\n".join(strings(item.get("content")))))
            continue
        if item.get("type") != "tool_use":
            continue
        name, tool_input = str(item.get("name", "")), item.get("input")
        command = tool_input.get("command") if isinstance(tool_input, dict) else None
        if name == "Bash" and runs_gh(str(command or "")):
            opened |= gh_links(str(command))
            trusted.add(str(item.get("id")))
        elif is_web(name, tool_input):
            opened.update(urls("\n".join(strings(tool_input))))
        elif makes(name):
            trusted.add(str(item.get("id")))
        opened |= github_tool_links(name, tool_input)
    return opened


def grounds(transcript: Path, current: str) -> tuple[int, set[str]]:
    """Tool calls since the owner's last message, and every page opened in
    the session (main loop and subagents)."""
    entries = messages(transcript)
    opened = opened_in(entries)
    for log in agent_links(transcript).values():
        opened |= opened_in(messages(log))
    found = items(entries)
    failed = {
        str(item.get("tool_use_id"))
        for _, item in found
        if item.get("type") == "tool_result" and item.get("is_error")
    }
    evidence = 0
    for message, item in found:
        name = str(item.get("name", ""))
        use = item.get("type") == "tool_use"
        if use and str(item.get("id")) in failed | {current}:
            continue
        text = str(item.get("text", ""))
        if (
            item.get("type") == "text"
            and message.get("role") == "user"
            and (not message["injected"] or any(m in text for m in PROJECT_MARKERS))
            and owner_turn(text)
        ):
            evidence = 0
            opened.update(urls(text))
        elif use and name not in EDIT_TOOLS and not NOT_EVIDENCE.search(name):
            evidence += 1
    return evidence, opened


def log_post(payload: dict[str, Any], name: str, text: str) -> str:
    try:
        transcript = transcript_path(payload)
        evidence, opened = grounds(transcript, str(payload.get("tool_use_id") or "-"))
        tool_input = payload.get("tool_input")
        attached = isinstance(tool_input, dict) and bool(
            tool_input.get("context_message_ids")
        )
        session = str(payload.get("session_id", ""))
        row = log_grounding(text, name, session, evidence, opened, attached)
    except Exception as exc:  # noqa: BLE001
        print(f"research_gate: grounding log: {exc!r}", file=sys.stderr)
        return ""
    links = ", ".join(row["unopened"])
    return " ".join(FIXES[k].format(links=links) for k in row["denied"])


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
    if not isinstance(tool_input, dict):
        return ""
    if RELAY.search(name):
        reason = log_post(payload, name, prose(tool_input))
        return deny(reason) if reason else ""
    if not makes(name) and not POST.search(name):
        return ""
    if POST.search(name):
        tool_input = {
            k: without_status(v) if isinstance(v, str) else v
            for k, v in tool_input.items()
        }
    reason = held_reason(payload, name, tool_input, "\n".join(strings(tool_input)))
    if not reason and POST.search(name):
        reason = log_post(payload, name, prose(tool_input))
    return deny(reason) if reason else ""


def stop(payload: dict[str, Any]) -> str:
    text = payload.get("last_assistant_message")
    if payload.get("stop_hook_active") or not isinstance(text, str):
        return ""
    reason = held_reason(payload, "", {}, text)
    if not reason and payload.get("transcript_path"):
        log_post(payload, "terminal", text)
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
