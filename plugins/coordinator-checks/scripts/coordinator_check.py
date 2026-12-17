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

note   A `start_thread` kickoff that is more than pointers, held every time.
       `instructions` may hold only the lines `[fable-plan-only]`,
       `repo: <owner/name>`, `ref: <path, URL or thread id>`,
       `handoff: <path>` and `runbook: <path>`, each value one word, at most
       six lines; `thread_ack` stays empty and `project_ack` short. A kickoff
       must attach the owner's messages or carry a ref, handoff or runbook
       line. The thread reads the owner's words and the files itself, so no
       retelling of them reaches it. Past failures: 2026-12-13, usage
       strategy thread; 2026-12-17 08:43Z, a kickoff told the thread to start
       from old candidates when the owner asked to start from demand.
relay  A coordinator's `message_thread` or `send_message` held to the same
       pointer lines, with the owner's messages attached or a ref/handoff
       line, held every time: a follow-up is the other path a retelling
       reaches a thread by.
source A long chat reply (over 120 characters, code and link targets not
       counted) with no source in it (a URL, a thread link `#cmsg_`, a path
       in the shared folder, or an attached output), held every time. On a
       turn the owner's message started, something must also have been
       opened since that message (web, a thread or message, an artifact, a file
       in the shared folder; memory notes and lists do not count).
       Past failure: 2026-12-17, nine long replies
       came 4-12 s after the owner wrote, citing nothing; the coordinator
       admitted four opened nothing.
price  A chat reply that states an amount of money or asks the owner to sign
       up, while nothing was looked up since the last prompt (web, a thread,
       the project chat, memory, a shared file) and no recent prompt holds
       the same number or words (a thread report it relays). Past failure:
       2026-12-13, Google AI Pro recommended from memory.
english A chat reply to the owner written in English (the owner reads
       Japanese). Same test as devkit's reply_language.py.

pstack Every claude.ai project session, the coordinator and threads alike,
       must load pstack's poteto-mode before it talks to the owner: its
       prompts get a note to Read poteto-mode/SKILL.md, and its messages,
       cards and thread starts are held until that file (or the
       poteto-mode-auto copy, by Read or Skill) was read in the session, and
       again after the context is compacted or cleared (not on resume, which
       keeps the transcript). Subagents are not held.
       Skipped where pstack is not installed. Past failure:
       2026-12-17, the owner had to ask for pstack in the chat by name and the
       coordinator answered without it; 2 of 4 business threads that day had
       no poteto-mode read, and /pstack:poteto-mode is no command in threads.

review In a project thread, a `post_message` or `edit_message` with attached
       outputs is held until the goal-check skill was loaded (Skill or Read)
       and then an Agent or Task subagent ran, both after the owner's last
       message the hook saw; a decision card is held once on the same test.
       It never reads the verdict, only that a fresh check ran. The
       coordinator and subagents are not held. Past failure: 2026-12-17, two
       business threads sent decision cards with no goal-check read.

menu   Not a check. Each prompt that carries an owner message gets a short
       list of pstack's conversational skills (ketchup, recall, bro, ...) with
       when each fits and its SKILL.md path, so the session picks one without
       the owner typing its name; a name the owner types is pointed out.
       These skills run only when invoked by name, so no session picks them
       otherwise.

The coordinator is the session that called `start_thread` or got a prompt
only a coordinator gets: an owner message outside any `<thread>` element, or a
thread's report (`thread-activity`, `thread-message`). The model and price
checks deny a distinct call once, so a false hold costs one resend; the note,
source and language checks hold every time. Each hold adds one line to
`denials.jsonl` in the state folder and, where it exists, in
`/mnt/project-files/coordinator-checks/`. Always exits 0; a crash never stops
the session.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import re
import sys
import time
import unicodedata
from collections.abc import Iterator
from pathlib import Path
from typing import Any

STATE = Path.home() / ".claude" / "coordinator-checks"
EVIDENCE = re.compile(
    r"^(?:WebSearch|WebFetch|mcp__memory__memory_(?:read|list|search)"
    r"|mcp__hearthbot__(?:read_\w+|list_\w+)"
    r"|mcp__claude-artifacts__(?:read_\w+|get_artifact|list_files))$"
)
SHARED = "/mnt/project-files"
POSTS = re.compile(r"^mcp__hearthbot__(?:post_message|edit_message)$")
CARDS = re.compile(r"^mcp__hearthbot__(?:request_decision|post_widget)$")
RELAYS = re.compile(
    r"^mcp__(?:hearthbot__message_thread|claude-code-remote__send_message)$"
)
# Opening a source, not listing or recalling: memory notes and lists do not
# show what the current code, settings or thread say.
OPENS = re.compile(
    r"^(?:WebSearch|WebFetch|mcp__hearthbot__read_\w+"
    r"|mcp__claude-artifacts__(?:read_\w+|get_artifact))$"
)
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
WORD = r"[^\s、。，．,]{1,200}"
POINTER = re.compile(
    r"\[fable-plan-only\]|repo: [\w.-]+/[\w.-]+"
    rf"|ref: (?:/|~/|https?://|cmsg_){WORD}|(?:handoff|runbook): (?:/|~/){WORD}"
)
NOTE_LINES = 6
ACK_LIMIT = 80
REPLY_LIMIT = 120
SOURCE = re.compile(r"https?://|#cmsg_|/mnt/project-files/")
RESULT = re.compile(r"#cmsg_|/mnt/project-files/|github\.com/\S+/pull/")
LINKS = re.compile(
    r"```.*?```|`[^`\n]*`|\]\([^)\s]*\)|https?://[\w.~:/?#@!$&'*+,;=%-]+", re.S
)
BODIES = re.compile(r"(<message\b[^>]*>).*?</message>", re.S)
# A wake opens the prompt, after any context blocks the host puts first.
WAKE_START = re.compile(
    r"\s*(?:<(session-context|system-reminder)\b.*?</\1[^>]*>\s*)*<wake\b", re.S
)
COORDINATOR_WAKE = re.compile(r'<wake\b[^>]*\breason="thread-(?:activity|message)"')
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
    state_path(session).write_text(json.dumps(data), "utf-8")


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


def poteto() -> Path | None:
    plugins = Path.home() / ".claude" / "plugins"
    for pattern in ("synced/*/pstack/skills", "cache/*/pstack/*/skills"):
        for skills in sorted(plugins.glob(pattern), reverse=True):
            if (skills / "poteto-mode" / "SKILL.md").is_file():
                return skills / "poteto-mode" / "SKILL.md"
    return None


def loads_pstack(tool: str, tool_input: dict[str, Any]) -> bool:
    if tool == "Skill":
        return "poteto-mode" in str(tool_input.get("skill", ""))
    path = str(tool_input.get("file_path", "")) if tool == "Read" else ""
    return path.endswith(("/poteto-mode/SKILL.md", "/poteto-mode-auto/SKILL.md"))


def loads_goal_check(tool: str, tool_input: dict[str, Any]) -> bool:
    if tool == "Skill":
        return str(tool_input.get("skill", "")).split(":")[-1] == "goal-check"
    path = str(tool_input.get("file_path", "")) if tool == "Read" else ""
    return path.endswith("/goal-check/SKILL.md")


def check_review(state: dict[str, Any], card: bool) -> str | None:
    """A result goes to the owner only after a fresh subagent checked it."""
    owner_at = int(state.get("owner_at") or 0)
    goal_at = int(state.get("goal_at") or 0)
    if goal_at > owner_at and int(state.get("review_at") or 0) > goal_at:
        return None
    lead = (
        "This card asks the owner to judge a result"
        if card
        else "This message hands the owner a result"
    )
    tail = (
        " If the card asks for a permission or about a blocker, not about a "
        "result, send it again unchanged."
        if card
        else ""
    )
    return (
        f"{lead}, and no fresh subagent has checked it against the owner's own "
        "words since their last message. Load the goal-check skill "
        "(devkit:goal-check), run the subagent it describes, fix what it "
        "proves, put anything still missing first in the report, then send "
        "this again." + tail
    )


def pstack_context(state: dict[str, Any]) -> str | None:
    path = poteto()
    if state.get("pstack") or not path:
        return None
    return (
        f"Before anything else, Read {path} with the Read tool and work by it: "
        "restate the owner's goal, open sources before you answer, and verify "
        "before you report. Your messages, cards and thread starts are held "
        "until it is read in this session."
    )


def check_pstack(state: dict[str, Any]) -> str | None:
    path = poteto()
    if state.get("pstack") or not path:
        return None
    return (
        f"pstack is not loaded in this session. Read {path} with the Read tool "
        "and follow it (restate the owner's goal, open sources, verify), then "
        "send this again."
    )


def check_note(tool_input: dict[str, Any]) -> str | None:
    note = str(tool_input.get("instructions") or "")
    lines = [line.strip() for line in note.splitlines() if line.strip()]
    loose = [line for line in lines if not POINTER.fullmatch(line)]
    ack = str(tool_input.get("project_ack") or "")
    problems = []
    if loose or len(lines) > NOTE_LINES:
        shown = "; ".join(line[:60] for line in loose[:2])
        problems.append(
            "`instructions` may hold only pointer lines (`[fable-plan-only]`, "
            "`repo: <owner/name>`, `ref: <path|URL|thread id>`, `handoff: <path>`, "
            f"`runbook: <path>`), one word each, at most {NOTE_LINES}"
            + (f". Not a pointer: {shown}" if shown else "")
        )
    if str(tool_input.get("thread_ack") or "").strip():
        problems.append(
            "leave `thread_ack` out: the thread writes its own first message "
            "from the owner's words"
        )
    if len(ack) > ACK_LIMIT:
        problems.append(
            f"`project_ack` is {len(ack)} characters; keep it to {ACK_LIMIT}"
        )
    has_ref = any(re.match(r"(?:ref|handoff|runbook):", line) for line in lines)
    if not tool_input.get("context_message_ids") and not has_ref:
        problems.append(
            "attach the owner's messages for this task in `context_message_ids`, "
            "or name a `handoff:`/`runbook:`/`ref:` file the thread reads"
        )
    if not problems:
        return None
    return (
        "This kickoff retells the task: "
        + "; ".join(problems)
        + ". Anything else the thread needs goes into a file in "
        "/mnt/project-files/handoffs/ named by a `handoff:` line, so the thread "
        "reads the owner's words and the files, not your reading of them."
    )


def check_relay(tool_input: dict[str, Any]) -> str | None:
    """A message to a thread passes the owner's words or files, never a retelling."""
    text = str(tool_input.get("text") or tool_input.get("message") or "")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    loose = [line for line in lines if not POINTER.fullmatch(line)]
    has_ref = any(re.match(r"(?:ref|handoff|runbook):", line) for line in lines)
    if (
        not loose
        and len(lines) <= NOTE_LINES
        and (tool_input.get("context_message_ids") or has_ref)
    ):
        return None
    shown = "; ".join(line[:60] for line in loose[:2])
    return (
        "A message to a thread passes the owner's messages "
        "(`context_message_ids`) and pointer lines only (`ref: <path|URL|"
        "thread id>`, `handoff: <path>`, `runbook: <path>`), so the thread reads "
        "the owner's words and the files, not your reading of them"
        + (f". Not a pointer: {shown}" if shown else "")
        + ". Put anything else the thread needs in a file in "
        "/mnt/project-files/handoffs/ and name it with `handoff:`."
    )


def check_source(
    text: str, tool_input: dict[str, Any], state: dict[str, Any]
) -> str | None:
    if len(" ".join(LINKS.sub(" ", text).split())) <= REPLY_LIMIT:
        return None
    # A turn a thread's report started cites that thread or what it made.
    source = SOURCE if state.get("owner_turn") else RESULT
    sourced = bool(source.search(text) or tool_input.get("attached_outputs"))
    opened = state.get("opened") or not state.get("owner_turn")
    if sourced and opened:
        return None
    return (
        f"This reply is over {REPLY_LIMIT} characters and "
        + (
            "nothing was opened since the owner's message"
            if not opened
            else "names no source (a URL, a thread link `#cmsg_...`, a path in "
            "/mnt/project-files/, or an attached output)"
        )
        + ", so it would be your own reading. Either pass the owner's message "
        "to the thread that owns the work (message_thread with "
        "context_message_ids) and reply in one line, or open the source now "
        "and write the reply with that source in it."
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
            f"A Fable thread is plan-only. Put a bare {MARKER} line in its "
            "instructions; scope and which Opus or Sonnet thread runs the result "
            "go in the file a `handoff:` line names. If the work includes "
            "building, screen work, relays or merges, start it on Opus and let it "
            "call a Fable subagent for the plan.",
            False,
        )
    if marked and not fable:
        return (
            f"Only a Fable thread's instructions carry {MARKER}: it would hold this "
            "thread to planning. Remove that line.",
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
        (kind + json.dumps(tool_input, sort_keys=True)).encode("utf-8")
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


def record_denial(
    session: str, tool: str, reason: str, tool_input: dict[str, Any]
) -> None:
    body = str(tool_input.get("text") or tool_input.get("instructions") or "")
    line = json.dumps(
        {
            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "session": session,
            "tool": tool,
            "check": reason.split(".")[0][:100],
            "head": " ".join(body.split())[:80],
            "starts": load(session).get("starts", []),
        },
        ensure_ascii=False,
    )
    shared = Path(os.environ.get("COORDINATOR_CHECKS_SHARED") or SHARED)
    for folder in (STATE, shared / "coordinator-checks"):
        if folder == STATE or shared.is_dir():
            with contextlib.suppress(OSError):
                folder.mkdir(parents=True, exist_ok=True)
                with open(folder / "denials.jsonl", "a", encoding="utf-8") as log:
                    log.write(line + "\n")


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
        record_denial(session, tool, reason, tool_input)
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
    step = int(state.get("step") or 0) + 1
    state["step"] = step
    main_loop = not payload.get("agent_id")
    if event == "UserPromptSubmit":
        prompt = str(payload.get("prompt", ""))
        prompts = list(state.get("prompts", [])) + [prompt]
        # Only a real wake counts: a report or file quoting one is text.
        wake = bool(WAKE_START.match(prompt))
        owner = wake and bool(owner_text(prompt).strip())
        state.update(
            evidence=False,
            opened=False,
            prompts=prompts[-PROMPTS_KEPT:],
            owner_turn=owner,
        )
        if owner:
            state["owner_at"] = step
        frame = BODIES.sub(r"\1</message>", prompt)
        start = WAKE_START.match(frame)
        opening = frame[start.end() - len("<wake") :] if start else ""
        if COORDINATOR_WAKE.match(opening) or (
            owner and not re.search(r"<thread\s+ts=", frame)
        ):
            state["coordinator"] = True
        context = "\n".join(
            part for part in (pstack_context(state), command_context(prompt)) if part
        )
    elif event == "SessionStart":
        source = str(payload.get("source"))
        # A resumed session keeps its transcript, the read included.
        if source in ("compact", "clear"):
            state["pstack"] = False
        starts = state.get("starts")
        state["starts"] = ((starts if isinstance(starts, list) else []) + [source])[-5:]
    elif event != "PreToolUse":
        return None, None
    elif loads_pstack(tool, tool_input) and main_loop:
        state["pstack"] = True
    elif loads_goal_check(tool, tool_input) and main_loop:
        state["goal_at"] = step
    elif tool in ("Agent", "Task") and main_loop:
        if int(state.get("goal_at") or 0) > int(state.get("owner_at") or 0):
            state["review_at"] = step
    elif (
        (tool == START or POSTS.match(tool) or CARDS.match(tool))
        and project_session()
        and not payload.get("agent_id")
        and (unloaded := check_pstack(state))
    ):
        # Not `always`: if the state cannot be saved, the Read that clears
        # this hold is lost too, so the hold must fail open.
        reason = unloaded
    elif tool == START:
        state["coordinator"] = True
        held = check_model(tool_input)
        if held and not held[1]:
            reason, always = held[0], True
        else:
            reason = once(state, tool_input, held and held[0], "model")
        if not reason:
            reason = check_note(tool_input)
            always = bool(reason)
    elif EVIDENCE.match(tool) or (
        tool == "Read" and str(tool_input.get("file_path", "")).startswith(SHARED + "/")
    ):
        state["evidence"] = True
        state["opened"] = (
            state.get("opened") or tool == "Read" or bool(OPENS.match(tool))
        )
    elif CARDS.match(tool) and main_loop and not state.get("coordinator"):
        # Held once per owner message, however the card is reworded.
        held_at = int(state.get("owner_at") or 0)
        if state.get("card_held_at") != held_at:
            reason = check_review(state, card=True)
            if reason:
                state["card_held_at"] = held_at
    elif RELAYS.match(tool):
        if state.get("coordinator"):
            reason = check_relay(tool_input)
            always = bool(reason)
    elif POSTS.match(tool):
        text = str(tool_input.get("text", ""))
        reason = check_language(text)
        always = bool(reason)
        if not reason and state.get("coordinator"):
            reason = check_source(text, tool_input, state)
            always = bool(reason)
        if (
            not reason
            and main_loop
            and not state.get("coordinator")
            and tool_input.get("attached_outputs")
        ):
            reason = check_review(state, card=False)
        if not reason and state.get("coordinator") and state.get("prompts"):
            reason = once(state, tool_input, check_reply(text, state), "price")
    try:
        save(session, state)
    except (OSError, ValueError):
        if not always:
            reason = None
    return reason, context


def main() -> None:
    with contextlib.suppress(Exception):
        handle(json.load(sys.stdin))
    sys.exit(0)


if __name__ == "__main__":
    main()
