"""Checks for a claude.ai project coordinator.

The coordinator has no environment, so devkit's own hooks never reach it; an
account plugin's hooks do. The plugin also syncs into every thread and every
terminal session. Only the coordinator can call `start_thread`, so that call
is checked wherever it comes. The rest runs only in claude.ai projects: replies
are checked in a session that has called `start_thread`, and the language check
only where devkit's own `reply_language.py` hook is absent (devkit's threads
have it).

model  A `start_thread` that names no model or effort, a Fable thread whose
       instructions lack `[fable-plan-only]`, or that marker on a non-Fable
       thread. Moved here from devkit's model_guard, whose hooks run only in
       threads, which cannot start threads. Past failure: 2026-12-14, a stage
       thread ran on Fable for 15 hours of execution.

note   A `start_thread` kickoff that is more than pointers, held every time.
       `instructions` may hold only the lines `[fable-plan-only]`,
       `repo: <owner/name>`, `ref: <path, URL or thread id>`,
       `handoff: <path>` and `runbook: <path>`, each value one word, at most
       six lines; `thread_ack` stays empty and `project_ack` says only that a
       thread has it (ACK_LIMIT). A kickoff must attach the owner's message or
       carry a ref, handoff or runbook line. The thread reads the owner's words
       and finds the sources itself, so no retelling of them reaches it.
       Past failures: 2026-12-13, usage
       strategy thread; 2026-12-17 08:43Z, a kickoff told the thread to start
       from old candidates when the owner asked to start from demand.
relay  A coordinator's `message_thread` or `send_message` held to the same
       pointer lines, with the owner's messages attached or a ref/handoff
       line, held every time: a follow-up is the other path a retelling
       reaches a thread by.
reading What the coordinator hands a thread is somebody else's words: a title, a
       named file, an attached post or a memory note of its own making is held
       every time, and so are its web searches and subagents. See pass_on.py.
       Where such a call goes out with no check before it, the coordinator is
       told once to tell the owner, because a check that stops running is silent.
length Not run on `post_message` today: from 2026-12-25 to 2027-01-02 the log
       has no hold of one by a coordinator, though long ones went out daily,
       and the hook calls counted on 2027-01-02 fit only the PostToolUse one.
       It still holds its edits and cards.
       The coordinator writes no substance. What it writes in chat in one
       turn (post_message and edit_message together, plain-ASCII link targets
       not counted, code counted) is held past 120 characters, every time,
       and so is any card it posts (request_decision, ask_decision,
       post_widget): answers, summaries and questions come from the thread
       that owns the work, which loads pstack and checks its result. A line
       pasted word for word from a thread's report that the coordinator read
       with read_thread this turn does not count, so the report reaches the
       owner whole. Past failure: 2026-12-17 16:06Z, the owner found
       one-sentence answers too thin to act on.
       This hold comes before the language check, so a held reply is not
       first sent back for a rewrite. A session that got an owner message
       inside a `<thread>` is a thread and never held here. Replaces the
       earlier source and price checks, which looked only for a cited source
       and still let a reply leap after reading one. Past failures:
       2026-12-13, Google AI Pro recommended from memory; 2026-12-17, nine
       long replies came 4-12 s after the owner wrote, citing nothing.
english A chat reply to the owner written in English (the owner reads
       Japanese). Same test as devkit's reply_language.py.

pstack Work that changes how something is built or run, looks for a cause or
       decides a design follows a pstack playbook. Each prompt says so until one is
       opened (poteto-mode/playbooks/<name>.md, or the figure-it-out skill), and a
       thread's result after real work is held once per owner message while none
       is. Everything else (mail checks, publishing, questions) needs no pstack.
       Until 2026-12-30 every project session was held until it read poteto-mode;
       68 of 74 did and 6 opened a playbook, so the read showed nothing about
       the work. The owner agreed to narrow it (2026-12-30, 「加えていい」,
       cmsg_01RHjthasK2BtaGaE113TETeUFT88iBYZKFHzdUdHbYfy7). Merges are held by
       devkit's pstack_usage.py. Skipped where pstack is not installed.

opened A post or card is held when nothing was opened since the owner's last
       message: no file, page, record, command or thread. Handing the message to
       a thread counts, a progress post is free, and so is the answer to a mere
       go-ahead (GO_AHEAD, 「加えていい」). The
       owner asked where it is controlled that Claude checks what they say (2026-12-30,
       cmsg_01RHjthasK2BtaGaE113TETe3VaTTPHGWgx5vaNGmGzpP5), and nothing did. It
       sees that something was opened, not that it was the right thing or read
       well: the goal-check's brief looks at that for results.

review In a project thread, a `post_message` or `edit_message` is held until the
       goal-check skill was loaded (Skill or Read) and then an Agent or Task
       subagent ran, both after the owner's last message the hook saw, when it
       - has attached outputs, or
       - hands over a result (`update_type` result or ready, or a pick or
         "done" under another label, once) after WORK_CALLS or more tool calls
         since that message, counted in devkit's log, or
       - is a result, ready or needs_you, or says a change was merged,
         applied, published or finished, while a `git push` or a pull request
         merge, by the session or a subagent of it, has had no check yet.
       A decision card, or a question in chat after as much work, is held once
       on the same test.
       The subagent counts only when its prompt names goal-check's brief.md (told
       in the thread's own words, the check looked only for what was missing and
       not for what Claude had added; the owner, 2026-12-28: 「自走部分に対して
       検証をすること」), has a `Carry-over:` list (what this work taught the next
       one and where that is held now; the owner, 2026-12-25:
       「整備する仕組みにしてほしい」) and quotes an owner message
       that came since the last check (QUOTE characters in a row, or all of a
       shorter one; links, marks and spaces do not count) or names its id.
       The owner's messages are taken from wakes, relays, slash commands and,
       where a thread's start reached no hook, from what it read back. With
       none known, as in a scheduled run, only attached outputs are held and
       any subagent with the list counts. It never reads the verdict, only that a fresh
       check ran. The coordinator and subagents are not held.
       Past failures: 2026-12-17, two business threads sent decision cards
       with no goal-check read; 2026-12-24, a business pick went out in chat,
       with nothing attached and no goal-check read; until that day any
       subagent counted as the check.

plain  A thread's `post_message` or decision card with more than REPLY_LIMIT
       characters of its own words is held once, before the review hold, with
       the text of pstack's `bro` skill to run on the draft. The next send of
       that tool passes, changed or not, and stays free until it is posted, so
       a review hold in between costs no second rewrite. It is kept per tool, so
       of two long messages sent together only the first is held. Lines pasted from a
       thread's report, links and code do not count; edits and widgets are not
       held. Tried 2026-12-24 on three posts the owner could not follow: with
       `bro` a cold reader stopped at far fewer places in two, and the line the
       owner asked about in the third came apart into two clear ones; adding
       `unslop` or a cold reader's notes did no better. Past failure:
       2026-12-24 13:55Z, two unrelated checks written as one line.

owner_words  Every session's posts, cards, thread starts, memory writes and file
       edits are held when a line gives the owner's decision as its source
       without the message's id and a quote that is in it, or uses a wording
       the project listed as unwanted. See owner_words.py.

rules  Project instructions given text are held once: a rule written there has
       no check behind it and is not kept (the owner, 2026-12-17 and 12-24).
       Facts about the project pass when sent again.

menu   Not a check. Each prompt that carries an owner message gets a short
       list of pstack's conversational skills (ketchup, bro, ...; recall and
       teach only in threads) with
       when each fits and its SKILL.md path, so the session picks one without
       the owner typing its name; a name the owner types is pointed out.
       These skills run only when invoked by name, so no session picks them
       otherwise.

The coordinator is the session that called `start_thread` or got a prompt
only a coordinator gets: an owner message outside any `<thread>` element, or a
thread's report (`thread-activity`). The first of these or of an owner message
inside a thread decides; calling `start_thread` always makes it the coordinator.
Past failure: 2026-12-24, a coordinator the owner wrote to inside a thread was
taken for a thread and asked for a goal-check it cannot load. Every check but the
card's holds every time. Each hold adds one line to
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

import carry_over
import owner_words
import pass_on
import work_board

STATE = Path.home() / ".claude" / "coordinator-checks"
SHARED = "/mnt/project-files"
POSTS = re.compile(r"^mcp__hearthbot__(?:post_message|edit_message)$")
CARDS = re.compile(r"^mcp__hearthbot__(?:request_decision|ask_decision|post_widget)$")
RELAYS = re.compile(
    r"^mcp__(?:hearthbot__message_thread|claude-code-remote__send_message)$"
)
REWRITTEN = re.compile(
    r"^mcp__hearthbot__(?:post_message|request_decision|ask_decision)$"
)
START = "mcp__hearthbot__start_thread"
CODE = re.compile(r"```.*?```|`[^`\n]*`", re.S)
HUMAN = re.compile(
    r"<message\b(?=[^>]*\btrigger=\"true\")(?=[^>]*\bfrom=\"human\")[^>]*>(.*?)</message>",
    re.S,
)
# What puts a change in place: a push, or a pull request merge.
SHIPS = re.compile(
    r"(?:^|[;&|(\n]|\bthen\b|\bdo\b)\s*"
    r"(?:\w+=\S*\s+|(?:env|time|nohup|command)\s+|timeout\s+(?:-\S+\s+)*\S+\s+)*"
    r"(?:git(?:\s+-[cC]\s+\S+)*\s+push\b(?![^\n;|&]*--dry-run)"
    r"|gh\s[^\n;|&]*(?:/pulls/[^\s/]+/merge\b|\bpr merge\b)(?![^\n;|&]*--help))"
)
READ = "mcp__hearthbot__read_thread"
READS_BACK = (READ, "mcp__hearthbot__read_messages_by_id")
# A finished change told as progress is still the result.
DONE = re.compile(r"(?:マージ|反映|公開)(?:しました|済み)|完了(?:しました|です)")
MERGES = re.compile(r"^mcp__.*merge_pull_request")
SLASH = re.compile(r"\s*/[\w.-]+(?::[\w.-]+)?\s+(\S.*)", re.S)
MARKS = re.compile(r"[\W_]+")
QUOTE = 20
WORDS_KEPT = 20_000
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
WORK_CALLS = 15
# A message made only of these states and asks nothing. Anything else gets a look,
# since a needless hold costs one look and a missed one an answer from memory.
GO_AHEAD = re.compile(
    r"(?:はい|うん|ええ|ok|okay|オッケー|了解|承知|わかった|分かった|ありがとう|助かる"
    r"|どうぞ|お?願いします?|お願い|頼みます?|頼む|急ぎ|進めて|続けて|やって|直して|消して"
    r"|加えて|足して|マージして|公開して|出して|ください|下さい"
    r"|(?:何|いつ|どちら|どっち)でも|(?:これ|それ|あれ|[こそ]の(?:内容|案|まま))"
    r"|いい|良い|よい|大丈夫|です|ます|でした|した|ました|しました|ござい|よ|ね|で|は|も|て)+",
    re.I,
)
PICKED = re.compile(r'\s*Chose "')
PLAYBOOK = re.compile(
    r"/poteto-mode(?:-auto)?/playbooks/[\w-]+\.md\b|/figure-it-out/SKILL\.md\b"
)
# Talking, bookkeeping and pstack's own files show nothing about what was asked.
OPENS = re.compile(
    r"^(?:Bash|Read|Grep|Glob|WebFetch|WebSearch|Agent|Task|List\w+)$"
    r"|^mcp__(?!hearthbot__)"
    r"|^mcp__hearthbot__(?:read_|list_|start_|message_|remote_control_status)"
)
ACTS = re.compile(
    r"__(?:\w+_)?(?:send|set|create|update|delete|write|append|str_replace|rename"
    r"|archive|trash|label|unlabel|apply|mark)(?:_\w+)?$"
)
PICK = re.compile(
    r"おすすめ|お勧め|推奨|結論|(?:でき|終わり|直し|完了し|反映し|取り込み)ました|完了です"
)
# Every call pass_on.py checks that also reaches this hook afterwards.
HANDS_ON = re.compile(
    r"^mcp__(?:hearthbot__(?:start|message)_thread"
    r"|memory__memory_(?:write|append|str_replace))$"
    r"|^Web(?:Search|Fetch)$"
)
SETTINGS = re.compile(r"__update_project_settings$")
ACK_LIMIT = 20  # 「スレッドで進めます。」, with no room for a reading
REPLY_LIMIT = 120
# Link targets do not count toward the length; they must be plain ASCII, so
# Japanese prose cannot hide in one. Code counts: prose fits in a code span.
LINKS = re.compile(r"\]\([!-(*-~]*\)|https?://[!-~]+")
BODIES = re.compile(r"(<message\b[^>]*>).*?</message>", re.S)
# A wake opens the prompt, after any context blocks the host puts first.
WAKE_START = re.compile(
    r"\s*(?:<(session-context|system-reminder)\b.*?</\1[^>]*>\s*)*<wake\b", re.S
)
COORDINATOR_WAKE = re.compile(r'<wake\b[^>]*\breason="thread-activity"')
RETIRED = ("evidence", "opened", "owner_turn", "prompts")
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


def project_session() -> bool:
    return os.environ.get("CLAUDE_CODE_ENTRYPOINT") == "remote_projects"


def state_path(session: str) -> Path:
    return STATE / (re.sub(r"[^\w.-]", "_", session or "unknown") + ".json")


def load(session: str) -> dict[str, Any]:
    try:
        data = json.loads(state_path(session).read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {}
        for key in RETIRED:  # left by the removed source and price checks
            data.pop(key, None)
        return data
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
    # work_board.py reads this without the lock, so it must never see half a file.
    path = state_path(session)
    part = path.with_suffix(f".{os.getpid()}.part")
    part.write_text(json.dumps(data), "utf-8")
    part.replace(path)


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


def command_context(prompt: str, coordinator: bool) -> str | None:
    """Offer the conversational pstack skills, so the owner need not name one.

    They run only when invoked by name, so a session never picks them alone.
    """
    text = CODE.sub(" ", unicodedata.normalize("NFKC", owner_text(prompt)))
    skills = skills_dir() if text.strip() else None
    if not skills:
        return None
    # Both look into the work with subagents, which pass_on.py leaves to threads.
    held = ("recall", "teach") if coordinator else ()
    offered = {name: when for name, when in MENU.items() if name not in held}
    first = re.match(r"\s*/?([\w-]+)", text)
    named = (
        [first.group(1).lower()] if first and first.group(1).lower() in offered else []
    )
    head = (
        f"The owner named {', '.join(f'`{n}`' for n in named)}: Read its SKILL.md "
        "and follow it for this reply.\n"
        if named
        else ""
    )
    menu = [f"- `{n}`: {when}" for n, when in offered.items()]
    return (
        head + "pstack conversation skills. When the owner's message plainly fits "
        f"one, Read {skills}/<name>/SKILL.md and follow it without being asked; "
        "otherwise ignore this list:\n" + "\n".join(menu)
    )


def add_context(text: str, event: str) -> None:
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": event,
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


def opens_playbook(tool: str, tool_input: dict[str, Any]) -> bool:
    if tool == "Skill":
        return str(tool_input.get("skill", "")).split(":")[-1] == "figure-it-out"
    given = {"Read": "file_path", "Bash": "command"}.get(tool, "")
    return bool(PLAYBOOK.search(str(tool_input.get(given) or "")))


def opens_source(tool: str, tool_input: dict[str, Any]) -> bool:
    """Whether a call that ran could show what the owner's words are about."""
    if RELAYS.match(tool):
        return True  # the thread that got the words looks
    if not OPENS.match(tool) or ACTS.search(tool):
        return False
    return "/pstack/" not in str(tool_input.get("file_path", ""))


def loads_goal_check(tool: str, tool_input: dict[str, Any]) -> bool:
    if tool == "Skill":
        return str(tool_input.get("skill", "")).split(":")[-1] == "goal-check"
    path = str(tool_input.get("file_path", "")) if tool == "Read" else ""
    return path.endswith("/goal-check/SKILL.md")


def plain(text: str) -> str:
    """Letters and digits only, so a quote may be wrapped, marked or indented."""
    return MARKS.sub("", re.sub(r"https?://[!-~]+", " ", text))


def heard(prompt: str) -> list[dict[str, str]]:
    """The owner's messages in a prompt, with their ids where it gives them."""
    found = work_board.owner_words(prompt, "", whole=True)
    typed = SLASH.fullmatch(prompt)
    if not found and typed:
        found = [{"id": "", "text": typed.group(1)}]
    return found


def read_back(value: object) -> list[dict[str, str]]:
    """The owner's messages in a read_thread or read_messages_by_id result."""
    found: list[dict[str, str]] = []
    if isinstance(value, list):
        for item in value:
            found += read_back(item)
    elif isinstance(value, dict):
        if value.get("author") == "user" and isinstance(value.get("body"), str):
            found.append({"id": str(value.get("id") or ""), "text": value["body"]})
        for key, item in value.items():
            if key != "body":  # what a message quotes is not another message
                found += read_back(item)
    elif isinstance(value, str) and (at := value.find("{")) != -1:
        with contextlib.suppress(ValueError):
            found += read_back(json.JSONDecoder().raw_decode(value, at)[0])
    return found


def strings(value: object) -> Iterator[str]:
    """Every string in a tool's answer."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


def note_owner(state: dict[str, Any], said: list[dict[str, str]], step: int) -> None:
    """Keep what the owner said since the last check, for quotes_owner."""
    checked = int(state.get("review_at") or 0) > int(state.get("owner_at") or 0)
    kept = [] if checked else list(state.get("owner_said") or [])
    kept += [{"id": m["id"], "text": plain(m["text"])[:WORDS_KEPT]} for m in said]
    state["owner_said"] = kept[-10:]
    state["owner_at"] = step


def quotes_owner(state: dict[str, Any], tool_input: dict[str, Any]) -> bool:
    """Whether a checker's prompt carries an owner message, or its id."""
    said = state.get("owner_said")
    if not said:
        return True
    prompt = str(tool_input.get("prompt") or "")
    brief = plain(prompt)
    for message in said:
        if message["id"] and message["id"] in prompt:
            return True
        words = message["text"]
        starts = range(max(len(words) - QUOTE, 0) + 1) if words else ()
        if any(words[at : at + QUOTE] in brief for at in starts):
            return True
    return False


def check_review(state: dict[str, Any], card: bool) -> str | None:
    """A result goes to the owner only after a fresh subagent checked it."""
    owner_at = int(state.get("owner_at") or 0)
    goal_at = int(state.get("goal_at") or 0)
    if goal_at > owner_at and int(state.get("review_at") or 0) > goal_at:
        return None
    lead = (
        "This gives the owner a result to rely on or judge"
        if card
        else "This message hands the owner a result"
    )
    tail = (
        " If it only reports a step under way, asks for a permission or is about "
        "a blocker, send it again unchanged."
        if card
        else ""
    )
    if int(state.get("unlisted_at") or 0) > max(goal_at, owner_at):
        return (
            f"{lead}, and the prompt of the subagent that checked it lacked the path "
            "of skills/goal-check/brief.md or a `Carry-over:` list. Send it "
            "(SendMessage does not count) or a fresh one a prompt with the owner's "
            "words, that path and the list: what this work taught the next one, and "
            "the file that holds it now, or `none` and why, in bullets under the "
            "label. Then send this again." + tail
        )
    return (
        f"{lead}, and no fresh subagent has checked it against the owner's own "
        "words since their last message. Load the goal-check skill "
        "(devkit:goal-check), run the subagent it describes with the owner's "
        "message quoted word for word in its prompt, or its cmsg_ id, the path of "
        "skills/goal-check/brief.md and a `Carry-over:` list (what this work "
        "taught the next one, and the file that "
        "holds it now, or `none` and why), fix what it proves, "
        "put anything still missing first in the report, then send this again." + tail
    )


def ask_held_once(state: dict[str, Any]) -> str | None:
    """Held once per owner message, however the card or question is reworded."""
    held_at = int(state.get("owner_at") or 0)
    if state.get("card_held_at") == held_at:
        return None
    reason = check_review(state, card=True)
    if reason:
        state["card_held_at"] = held_at
    return reason


def calls_logged(session: str) -> int:
    """Tool calls the main loop made, from the log devkit's call_log.py keeps."""
    name = re.sub(r"[^A-Za-z0-9_-]", "_", session) + ".jsonl"
    try:
        with open(Path.home() / ".claude" / "devkit-transcripts" / name) as log:
            return sum('"tool_use"' in line for line in log)
    except OSError:
        return 0


def unchecked_ship(state: dict[str, Any]) -> bool:
    shipped = int(state.get("shipped_at") or 0) > int(state.get("review_at") or 0)
    return shipped and bool(state.get("owner_said"))


def hands_over(tool_input: dict[str, Any], state: dict[str, Any], session: str) -> str:
    """ "result", "ask" or "": what a thread's post gives the owner to rely on."""
    if tool_input.get("attached_outputs"):
        return "result"
    kind = tool_input.get("update_type")
    labeled = kind in ("result", "ready", "needs_you")
    done = DONE.search(str(tool_input.get("text") or ""))
    if unchecked_ship(state) and (labeled or done):
        return "result"
    picks = PICK.search(str(tool_input.get("text", "")))
    if not labeled and not picks:
        return ""
    # With no owner message, such as a scheduled run, there are no words of
    # theirs to check against: its runbook says what it checks.
    if (
        not state.get("owner_at")
        or calls_logged(session) - int(state.get("calls_at") or 0) < WORK_CALLS
    ):
        return ""
    # The words alone may only report a step, so they hold once, like a question.
    return "result" if kind in ("result", "ready") else "ask"


RULES_HELD = (
    "Project instructions do not hold a rule: nothing checks them, and they fade as "
    "a session grows. If this is something Claude must do or never do, leave it out "
    "and build the check instead (a hook, CI or a script in claude-devkit or the "
    "repository). If it is only facts about this project, send it again unchanged."
)


def pstack_context(state: dict[str, Any]) -> str | None:
    path = poteto()
    if state.get("playbook") or not path:
        return None
    return (
        "If this work changes how something is built or run, looks for a cause or "
        f"decides a design, Read {path} first, pick a playbook and read it. Other "
        "work, such as a runbook's run, publishing or a question, needs neither."
    )


OPEN_FIRST = (
    "Nothing was opened since the owner's last message. Where it states or asks "
    "about a fact or how things stand, open what shows it (the file, the record, the "
    "page, the thread), and if they had it wrong, say first how it is. Then send this. "
    "A note on work under way goes with update_type progress."
)


def needs_look(said: str) -> bool:
    words = MARKS.sub("", said)
    return bool(words) and not PICKED.match(said) and not GO_AHEAD.fullmatch(words)


def check_opened(state: dict[str, Any], tool_input: dict[str, Any]) -> str | None:
    """An answer to the owner's words comes after a look at what they are about."""
    asked_at = int(state.get("look_at") or 0)  # a later go-ahead does not clear it
    if tool_input.get("update_type") == "progress":
        return None
    return OPEN_FIRST if asked_at > int(state.get("opened_at") or 0) else None


def check_playbook(state: dict[str, Any]) -> str | None:
    path = poteto()
    at = int(state.get("owner_at") or 0)
    if state.get("playbook") or not path or not at:
        return None
    if state.get("playbook_held_at") == at:
        return None
    state["playbook_held_at"] = at
    return (
        "No pstack playbook was opened in this session. If this work changed how "
        f"something is built or run, looked for a cause or decided a design, Read "
        f"{path}, pick the playbook and do the steps of it that were left out. If it "
        "followed a runbook or answered a question, send this again unchanged."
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
            f"`project_ack` is {len(ack)} characters; keep it to {ACK_LIMIT}: say "
            "that a thread has it, not how you read the message"
        )
    has_ref = any(re.match(r"(?:ref|handoff|runbook):", line) for line in lines)
    owner = tool_input.get("message_id") or tool_input.get("context_message_ids")
    if not owner and not has_ref:
        problems.append(
            "attach the owner's message in `message_id` or `context_message_ids`, "
            "or name the `handoff:`/`runbook:` file a thread handed over"
        )
    if not problems:
        return None
    return (
        "This kickoff retells the task: "
        + "; ".join(problems)
        + ". Add nothing else, in a file either: the thread reads the owner's "
        "words, finds the sources and interprets them itself."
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
        + ". Add nothing else, in a file either."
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


def is_coordinator(state: dict[str, Any]) -> bool:
    return bool(state.get("coordinator")) and not state.get("thread")


def check_reading(
    tool: str, tool_input: dict[str, Any], state: dict[str, Any]
) -> str | None:
    """Hold a call by which the coordinator's own reading reaches the work."""
    if pass_on.SEARCHES.match(tool):
        return pass_on.SEARCH_HELD
    if tool in ("Edit", "Write"):
        shared = os.path.realpath(shared_folder())
        path = os.path.realpath(str(tool_input.get("file_path") or ""))
        return pass_on.FILE_HELD if path.startswith(f"{shared}/") else None
    if pass_on.MEMORY.match(tool):
        return pass_on.check_memory(tool_input, state)
    if pass_on.TITLED.match(tool) and (held := pass_on.check_title(tool_input, state)):
        return held
    if tool == START or RELAYS.match(tool):
        text = tool_input.get("instructions") or tool_input.get("text")
        return pass_on.check_attached(tool_input, state, ACK_LIMIT) or (
            pass_on.check_files(str(text or tool_input.get("message") or ""), state)
        )
    return None


def check_ran(state: dict[str, Any], call: str, tool: str) -> str | None:
    """Say once per tool that a call went out with no check before it."""
    if call in (state.get("checked") or []) or tool in (state.get("unchecked") or []):
        return None
    state["unchecked"] = [*(state.get("unchecked") or []), tool]
    return (
        f"{tool} went out without the coordinator check running before it, so "
        "nothing holds the coordinator's own reading back from the threads. Tell "
        "the owner so in this turn, in one plain sentence."
    )


def words_shown(value: object) -> str:
    """The words the owner sees in a post or card: no ids, files or drawings."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(words_shown(item) for item in value)
    if isinstance(value, dict):
        return "\n".join(
            words_shown(item)
            for key, item in value.items()
            if key not in ("attached_outputs", "picture", "update_type", "widget_code")
            and not key.endswith(("_id", "_ids"))
        )
    return ""


def own_length(text: str, state: dict[str, Any]) -> int:
    """Characters the session wrote itself: no links, no pasted report lines."""
    copied = set(state.get("copied") or [])
    authored = [line for line in text.splitlines() if squash(line) not in copied]
    return len(" ".join(LINKS.sub(" ", "\n".join(authored)).split()))


def is_long(tool_input: dict[str, Any], state: dict[str, Any]) -> bool:
    text = CODE.sub(" ", words_shown(tool_input))
    return own_length(text, state) > REPLY_LIMIT


def check_plain(
    tool: str, tool_input: dict[str, Any], state: dict[str, Any]
) -> str | None:
    """Hold a draft for the owner once, for a rewrite with pstack's `bro`."""
    held = list(state.get("plain_held") or [])
    if tool in held:
        return None
    skills = skills_dir()
    if not skills or not is_long(tool_input, state):
        return None
    try:
        skill = (skills / "bro" / "SKILL.md").read_text(encoding="utf-8")
    except (OSError, ValueError):
        return None
    bro = " ".join(skill.split("---", 2)[-1].split())
    state["plain_held"] = [*held, tool]
    return (
        "Before the owner reads this, run pstack's `bro` skill on it, with this "
        f'draft as the last message: "{bro}" The owner has seen only their own '
        "messages and what was posted to them. Say what each thing is and what it "
        "means for them, and never join two separate things in one line. Open the "
        "source of a line you could not explain instead of guessing. Keep every "
        "condition, risk, number and link they need, and add no fact. Leave as they "
        "are a format a runbook fixes, quotes, tool output, and wording the owner "
        "is asked to approve. Then send it: the next send is not held for this."
    )


def check_length(text: str, state: dict[str, Any]) -> str | None:
    """Hold what the coordinator writes in one turn past REPLY_LIMIT in all.

    A whole line equal to a line of a thread's own report that the coordinator
    read this turn (read_thread) is the thread's writing, not the
    coordinator's, so it does not count. A cut or spliced line does.
    """
    total = int(state.get("posted", 0)) + own_length(text, state)
    if total <= REPLY_LIMIT:
        state["posted"] = total
        return None
    return (
        "The coordinator writes no substance, and this message brings what it "
        f"wrote this turn over {REPLY_LIMIT} characters. Pass the owner's "
        "message to the thread that owns the work (start_thread, or "
        "message_thread with context_message_ids). To bring a thread's report "
        "to the owner, read it with read_thread this turn and paste whole "
        "lines of it unchanged: those do not count. A question no one thread "
        "owns, such as what is waiting across threads, goes to a thread that "
        "writes the answer; paste its reply when it reports back."
    )


def squash(text: str) -> str:
    return "".join(text.split())


def report_lines(value: object, found: set[str]) -> None:
    """Collect the lines of thread reports in a read_thread result.

    Only plain-text bodies by `agent` count: owner messages and the JSON
    activity bodies (relays, status lists) are not a thread's report.
    """
    if isinstance(value, list):
        for item in value:
            report_lines(item, found)
    elif isinstance(value, dict):
        messages = value.get("messages")
        if isinstance(messages, list):
            for message in messages:
                body = message.get("body") if isinstance(message, dict) else None
                if (
                    message.get("author") == "agent"
                    and isinstance(body, str)
                    and not body.lstrip().startswith("{")
                ):
                    found.update(k for k in map(squash, body.splitlines()) if k)
        for item in value.values():
            if item is not messages:
                report_lines(item, found)
    elif isinstance(value, str):
        decoder = json.JSONDecoder()
        at = value.find("{")
        while at != -1:
            try:
                parsed, end = decoder.raw_decode(value, at)
            except ValueError:
                at = value.find("{", at + 1)
                continue
            report_lines(parsed, found)
            at = value.find("{", end)


CARD_HELD = (
    "The coordinator posts no cards: the thread that owns the work asks the "
    "owner itself. Pass the owner's message to that thread (start_thread, or "
    "message_thread with context_message_ids)."
)


def field(tool_input: dict[str, Any], name: str) -> str:
    for key, value in tool_input.items():
        if name in key.lower() and isinstance(value, str):
            return value.strip()
    return ""


def check_model(tool_input: dict[str, Any]) -> str | None:
    model = field(tool_input, "model")
    fable = "fable" in model.lower()
    marked = MARKER in json.dumps(tool_input, ensure_ascii=False)
    if not model or not field(tool_input, "effort"):
        return (
            "Name the new thread's model and effort: Sonnet/medium for a routine "
            "runbook, Opus/medium for judgement, Fable only for a hard plan, an "
            "overall design or a skill. Call again with them set."
        )
    if fable and not marked:
        return (
            f"A Fable thread is plan-only. Put a bare {MARKER} line in its "
            "instructions and nothing about scope: the thread takes that from the "
            "owner's words. If the work includes "
            "building, screen work, relays or merges, start it on Opus and let it "
            "call a Fable subagent for the plan."
        )
    if marked and not fable:
        return (
            f"Only a Fable thread's instructions carry {MARKER}: it would hold this "
            "thread to planning. Remove that line."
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


def shared_folder() -> Path:
    return Path(os.environ.get("COORDINATOR_CHECKS_SHARED") or SHARED)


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
    shared = shared_folder()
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
        add_context(context, str(event))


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
    if event == "PreToolUse" and tool == START:
        # Only the coordinator has this tool.
        state["coordinator"], state["thread"] = True, False
    # A command that failed still showed something.
    ran = event == "PostToolUse" or (event == "PostToolUseFailure" and tool == "Bash")
    call = str(payload.get("tool_use_id") or "")
    if event == "PreToolUse" and call:
        state["checked"] = [*(state.get("checked") or []), call][-50:]
    if ran and main_loop:
        if is_coordinator(state) and tool.endswith("__post_message"):
            text = str(tool_input.get("text") or "")
            length = own_length(text, state)
            if id_ := pass_on.sent_id(payload.get("tool_response")):
                pass_on.note_post(state, id_, text, length)
        if is_coordinator(state) and call and HANDS_ON.search(tool):
            context = check_ran(state, call, tool)
        if opens_source(tool, tool_input):
            state["opened_at"] = step
        if opens_playbook(tool, tool_input):
            state["playbook"] = True
    if event == "UserPromptSubmit":
        prompt = str(payload.get("prompt", ""))
        # Only a real wake counts: a report or file quoting one is text.
        wake = bool(WAKE_START.match(prompt))
        owner = wake and bool(owner_text(prompt).strip())
        state["posted"] = 0
        state["copied"] = []
        said = heard(prompt)
        owner_words.note(state, said, prompt)
        if wake or said:
            told = [message["text"] for message in said]
            pass_on.remember(state, told + pass_on.in_prompt(prompt))
            assent = any(not needs_look(message["text"]) for message in said)
            pass_on.note_prompt(state, prompt, assent)
        if owner or said:
            state["plain_held"] = []  # an answer to new words is a new draft
            note_owner(state, said, step)
            if any(needs_look(m["text"]) for m in said):
                state["look_at"] = step
            state["calls_at"] = calls_logged(session)
        frame = BODIES.sub(r"\1</message>", prompt)
        start = WAKE_START.match(frame)
        opening = frame[start.end() - len("<wake") :] if start else ""
        if owner and re.search(r"<thread\s+ts=", frame):
            # The owner may write inside a thread to a known coordinator too.
            state["thread"] = state.get("thread") or not state.get("coordinator")
        elif COORDINATOR_WAKE.match(opening) or owner:
            state["coordinator"] = True
        context = "\n".join(
            part
            for part in (
                pstack_context(state),
                command_context(prompt, is_coordinator(state)),
            )
            if part
        )
    elif event == "SessionStart":
        source = str(payload.get("source"))
        starts = state.get("starts")
        state["starts"] = ((starts if isinstance(starts, list) else []) + [source])[-5:]
    elif event == "PostToolUse" and owner_words.READERS.match(tool):
        # Claude.ai project hooks get no transcript, so keep what was read.
        response = payload.get("tool_response")
        shown = "\n".join(strings(response))
        if tool.endswith("memory_read"):
            owner_words.note_memory(state, shown)
        else:
            owner_words.note(state, read_back(response), shown)
        if not tool.endswith("memory_read"):
            heard_now = pass_on.read_back(response, tool == READ, state)
            pass_on.remember(state, heard_now)
            pass_on.note_chat(state, response)
        if tool not in READS_BACK or not main_loop:
            with contextlib.suppress(OSError, ValueError):
                save(session, state)
            return None, None
        if tool == READ:
            found = set(state.get("copied") or [])
            report_lines(response, found)
            state["copied"] = sorted(found)
        if not state.get("owner_said") and (said := read_back(response)):
            note_owner(state, said, step)
    elif event == "PostToolUse" and REWRITTEN.match(tool) and main_loop:
        # A short line sent meanwhile is not the draft that was held.
        if is_long(tool_input, state):
            held = state.get("plain_held") or []
            state["plain_held"] = [name for name in held if name != tool]
    elif event == "PostToolUse" and (tool == "Bash" or MERGES.search(tool)):
        if tool != "Bash" or SHIPS.search(str(tool_input.get("command") or "")):
            state["shipped_at"] = step
    elif ran:
        pass  # noted above
    elif event != "PreToolUse":
        return None, None
    elif loads_goal_check(tool, tool_input) and main_loop:
        state["goal_at"] = step
    elif (
        main_loop
        and is_coordinator(state)
        and tool != START
        and not RELAYS.match(tool)
        and (held := check_reading(tool, tool_input, state))
    ):
        reason = held
    elif tool in ("Agent", "Task") and main_loop:
        read = int(state.get("goal_at") or 0) > int(state.get("owner_at") or 0)
        if read and quotes_owner(state, tool_input):
            listed = carry_over.is_goal_check(str(tool_input.get("prompt") or ""))
            state["review_at" if listed else "unlisted_at"] = step
    elif worded := (
        owner_words.check_claims(tool, tool_input, state)
        or owner_words.check_words(tool, tool_input, shared_folder())
    ):
        # Not `always`: what the session read must be saved to clear a claim.
        reason = worded
    elif tool == START:
        reason = check_model(tool_input) or check_note(tool_input)
        always = bool(reason)
        if not reason and project_session():
            # Not `always`: what was shown must be saved to clear it.
            reason = check_reading(tool, tool_input, state)
    elif CARDS.match(tool) and is_coordinator(state):
        reason, always = CARD_HELD, True
    elif CARDS.match(tool) and main_loop:
        reason = check_opened(state, tool_input)
        if not reason and REWRITTEN.match(tool):
            reason = check_plain(tool, tool_input, state)
        reason = reason or ask_held_once(state)
    elif SETTINGS.search(tool):
        if field(tool_input, "instruction"):
            reason = once(state, tool_input, RULES_HELD, "rules")
    elif RELAYS.match(tool):
        if state.get("coordinator"):
            reason = check_relay(tool_input)
            always = bool(reason)
            if not reason and is_coordinator(state):
                reason = check_reading(tool, tool_input, state)
    elif POSTS.match(tool):
        text = str(tool_input.get("text", ""))
        coordinator = is_coordinator(state)
        posted = state.get("posted", 0)
        if coordinator and tool.endswith("__edit_message"):
            id_ = str(tool_input.get("message_id") or "")
            pass_on.note_post(state, id_, text, own_length(text, state))
        reason = (check_length(text, state) if coordinator else None) or (
            check_language(text)
        )
        always = bool(reason)
        if not reason and main_loop and tool.endswith("__post_message"):
            # Not `always`: if the state cannot be saved, no look can clear this.
            reason = check_opened(state, tool_input)
            if reason:
                state["posted"] = posted  # not sent, so not counted
        if not reason and main_loop and not coordinator and REWRITTEN.match(tool):
            reason = check_plain(tool, tool_input, state)
        if not reason and main_loop and not coordinator:
            given = hands_over(tool_input, state, session)
            if given == "result":
                reason = check_playbook(state) or check_review(state, card=False)
            elif given == "ask":
                reason = ask_held_once(state)
    try:
        save(session, state)
    except (OSError, ValueError):
        if not always:
            reason = None
        if ran:
            context = None  # said once only where that can be remembered
    return reason, context


def main() -> None:
    with contextlib.suppress(Exception):
        handle(json.load(sys.stdin))
    sys.exit(0)


if __name__ == "__main__":
    main()
