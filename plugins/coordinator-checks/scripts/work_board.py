"""Hook: the owner's page of asked-for work (頼んだ作業), per project.

Runs each time a claude.ai project thread posts, asks, ticks its checklist,
renames or resolves itself, in every project of the account. It never holds a
call. The owner forgets what they asked for once it is out in threads
(2026-12-24), and a list kept by hand went stale and was wrong (2026-12-20),
so the record is derived from the transcript, not written by a model.

record  Each thread writes only its own file, <board>/threads/<thread id>.json,
        and then rebuilds <board>/board.json, which is all the page loads, from
        the unfinished ones: finished rows were 95% of it (measured 2026-12-29).
        A finished thread's file stays KEEP_DONE, because one that goes on needs
        its asks and what it was told; the thread itself is the history. Two threads
        rebuilding at once can miss each other's newest line until the next
        rebuild. Not seen: work the coordinator does itself, and a thread the
        owner closes in the app.
base    The page's look and code (work-board/page.html) is copied to
        <board>/page.html. A project's own artifact is a small shell that loads
        that copy, so an update here reaches every project's page when a
        thread there next moves, with nothing to republish. A thread that still
        runs an older plugin never writes over a newer copy.
log     Some project threads have no transcript at all (seen 2026-12-24). There
        the hook also runs on each prompt and after each of those calls, and
        keeps them in the transcript's own format, beside coordinator_check.py's state
        for the session.
        Of the messages that start a thread the hook gets only the last, so
        the title and the owner's words are missing. The thread is told once to
        read them with READ; the hook takes them from the server's answer and
        puts them first in the log, in a `start` entry.
turn    A thread that stopped after "I am on it" looked as busy as one at work
        (the owner, 2026-12-24: 3 of 7 rows were false). So the hook also runs
        when a turn begins and ends, and the row says whether the thread is at
        work, has background work or a Mac session out, or set itself a time to
        go on. A container that dies ends no turn, so the page also distrusts a
        row that gave no sign for hours.
page    Only a model can publish an artifact. Where a project has no page, or
        its shell is out of date, one thread at a time is asked to make it, and
        records it with `work_board.py page <url>`.
waits   What waits on someone outside (a review, a reply) or was put on hold is
        in no transcript once its thread ended. A thread notes it with
        `work_board.py wait <id> ...` and drops it with `wait-end <id>`; the
        hook tells every thread so once, early, because the post that speaks
        of a wait is often the last one, too late to act on. Each wait carries
        the day to look next, and the page says when that day has passed, so a
        forgotten line shows itself. They have a file of their own,
        <board>/waits.json, which a thread on an older plugin leaves alone.

Standard library only and 3.9-safe; any error of its own lets the call through.
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import datetime
import fcntl
import hashlib
import html
import json
import re
import sys
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

BOARD = Path("/mnt/project-files/work-board")
PLUGIN = Path(__file__).resolve().parent.parent
BASE = PLUGIN / "work-board"
CLAIM = 3600  # seconds one thread has to make the page before another is asked
LOGGED = ("UserPromptSubmit", "PostToolUse", "PostToolUseFailure")
ENDED = ("Stop", "StopFailure")
TIMER = re.compile(r"fire_at\W+(\d[\d:.TZ+-]+)")
ENDS_TURN = ("no_reply_needed", "set_thread_resolved")
ARTIFACT = re.compile(r"https://claude\.ai/artifact/[\w-]+")
KEEP_DONE = datetime.timedelta(days=14)
MAX_ASKS = 10
SAME_ASK = datetime.timedelta(hours=1)
MAX_TEXT = 600
MAX_TITLE = 40
WAIT_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,60}")
WAIT_NEEDS = {
    "outside": ("title", "who", "since", "next"),
    "paused": ("title", "since", "next", "then"),
}

HUMAN = re.compile(
    r'<message\b(?=[^>]*\bfrom="human")(?=[^>]*\btrust="principal")([^>]*)>'
    r"(.*?)</message>"
    r'|<cited\b(?=[^>]*\bauthor="user")([^>]*)>(.*?)</cited>',
    re.S,
)
COMMAND = re.compile(r"<command-args>(.*?)</command-args>", re.S)
HARNESS = re.compile(r"<(reply-to|system-note)\b[^>]*>.*?</\1>", re.S)
CHOSE = re.compile(
    r'^(?:Chose|Pressed the button) "(.+?)" (?:on the|\(action_id)', re.S
)
CHOSEN_CARD = re.compile(r"decision_id=(cmsg_\w+)")
# A subagent's report may quote anything, the owner's envelope included.
ENVELOPE = re.compile(r"<(agent-message|task-notification|wake|relay|command-)\b")
# A message that wakes an idle thread is a meta entry, and so is a skill's text.
# So is the first turn, which opens with session context that holds LINK.
WAKE = re.compile(r"\s*<(system-note|wake|relay|coordinator-relay)\b")
LINK = re.compile(r"\[project thread\]\(https://[^)]*/(chan_\w+)\?thread=(cmsg_\w+)\)")
# Without a linked GitHub account the harness writes no such link.
PLACE = re.compile(
    r'<project id=\\?"(chan_\w+)\\?"[^>]*>(?:\\n|\s)*<thread ts=\\?"(cmsg_\w+)'
)
NAME = re.compile(r'Project: \\?"(.+?)\\?" \(id: `?chan_')
TITLE = re.compile(r'Thread title: \\?"(.+?)\\?"')
# What people and other Claudes wrote inside a prompt; the rest is the host's.
QUOTED = re.compile(
    r"<(message|cited|note|agent-message|task-notification)\b.*?</\1>", re.S
)
# Only the coordinator is woken by what a thread posts or sends. The wake opens the
# prompt, after any context blocks; one further in is text someone quoted.
COORDINATOR_WAKE = re.compile(
    r"\s*(?:<(session-context|system-reminder)\b.*?</\1[^>]*>\s*)*"
    r'<wake\b[^>]*\breason="thread-(?:activity|message)"',
    re.S,
)
POST = "mcp__hearthbot__"
READ = POST + "read_messages_by_id"
DRAFTS = ("message_compose_v1", "writing_draft_v0")


def clip(text: str) -> str:
    text = text.strip()
    return text if len(text) <= MAX_TEXT else text[: MAX_TEXT - 1] + "…"


def spoken(text: str, at: str) -> dict[str, str]:
    """A post, and its last paragraph, where a report puts what it asks for."""
    last = [p for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]
    return {"at": at, "text": clip(text), "last": clip(last[-1]) if last else ""}


def attr(attrs: str, name: str) -> str:
    found = re.search(rf'(?<![\w-]){name}="([^"]*)"', attrs)
    return found[1] if found else ""


def owner_words(text: str, at: str, whole: bool = False) -> list[dict[str, str]]:
    """The owner's own messages inside one turn's text, oldest first."""
    cut = str.strip if whole else clip
    envelope = ENVELOPE.search(text)
    if envelope and envelope[1] in ("agent-message", "task-notification"):
        return []
    found = []
    for match in HUMAN.finditer(text):
        attrs = match[1] if match[1] is not None else match[3]
        body = match[2] if match[2] is not None else match[4]
        body = html.unescape(HARNESS.sub("", body)).strip()
        if chose := CHOSE.match(body):
            body = f"「{chose[1]}」を選んだ"
        when = attr(attrs, "sent-at") or attr(attrs, "at") or at
        found.append({"id": attr(attrs, "id"), "at": when, "text": cut(body)})
    if not found and (command := COMMAND.search(text)) and command[1].strip():
        found.append({"id": "", "at": at, "text": cut(command[1])})
    return found


def moment(at: str) -> datetime.datetime:
    return datetime.datetime.fromisoformat(at.replace("Z", "+00:00"))


def opening(words: list[dict[str, str]]) -> list[dict[str, str]]:
    """What started the thread; older words the coordinator attached are context."""
    newest = max(moment(w["at"]) for w in words)
    return [w for w in words if newest - moment(w["at"]) <= SAME_ASK]


def key(ask: dict[str, str]) -> str:
    return ask["id"] or f"{ask['at']} {ask['text']}"


def texts(entry: dict[str, Any]) -> list[str]:
    """What was said to the thread in this entry; tool results are left out."""
    if entry.get("type") == "attachment":
        attachment = entry.get("attachment") or {}
        prompt = attachment.get("prompt")
        queued = attachment.get("type") == "queued_command"
        return [prompt] if queued and isinstance(prompt, str) else []
    if entry.get("type") != "user":
        return []
    content = (entry.get("message") or {}).get("content")
    items = content if isinstance(content, list) else []
    said = [str(i.get("text", "")) for i in items if i.get("type") == "text"]
    if isinstance(content, str):
        said = [content]
    if entry.get("isMeta"):
        return [t for t in said if WAKE.match(t) or LINK.search(t)]
    return said


def drop_card(record: dict[str, Any], message_id: str) -> None:
    """Drop an answered, closed or replaced card.

    A card known only from before a restart still has the id of the call that
    posted it, so an id that matches no card means that one.
    """
    if not message_id:
        return
    named = [c for c in record["cards"] if c["id"] == message_id]
    gone = named or [c for c in record["cards"] if not c["id"].startswith("cmsg_")]
    record["cards"] = [c for c in record["cards"] if c not in gone]


def pass_answered(record: dict[str, Any]) -> None:
    """The work moved on after the owner's words, so they answered the card."""
    for card in record["cards"]:
        card["passed"] = card.get("passed", False) or card.get("replied", False)


def fold(
    record: dict[str, Any], name: str, given: dict[str, Any], at: str, posted: str
) -> None:
    """Apply one of the thread's own calls; `posted` is the id its card got."""
    text = str(given.get("text") or "")
    kind = given.get("update_type")
    if name == "no_reply_needed" and record["thanked"]:
        record.update(base="done", replying=False, thanked=False)
        return
    if name != "react":
        record["quiet"] = name == "no_reply_needed"
    if name not in ("react", "no_reply_needed"):
        record["thanked"] = False
    if name == "rename_thread":
        record["title"] = str(given.get("title") or "")
        return
    if name == "update_progress_checklist":
        steps = re.findall(r"^\s*([✓✱○])\s*(.+)$", text, re.M)
        now = [step for mark, step in steps if mark == "✱"]
        record["step"] = clip(now[0]) if now else ""
        record["steps"] = [sum(m == "✓" for m, _ in steps), len(steps)]
        if now:
            pass_answered(record)
            record["settled"] = False
        if now and record["base"] == "done":
            record["base"] = "working"
        return
    if name == "request_decision" and given.get("question"):
        options = given.get("options") or []
        record["cards"] = [c for c in record["cards"] if c["id"] != posted]
        drop_card(record, str(given.get("revises_message_id") or ""))
        card = {
            "id": posted,
            "at": at,
            "question": clip(str(given["question"])),
            "options": [
                str(o.get("label", "")) for o in options if isinstance(o, dict)
            ],
            "recommended": given.get("recommended"),
        }
        record["cards"].append(card)
    elif name == "close_decision":
        drop_card(record, str(given.get("message_id") or ""))
    elif name == "post_message" and text:
        record["said"] = spoken(text, at)
        if kind != "progress":
            pass_answered(record)
        # Posts from before update_type existed say it with last_message only.
        if kind in ("needs_you", "ready") or (not kind and given.get("last_message")):
            record["base"] = "owner"
        elif kind == "result":
            record["base"] = "done"
        elif record["base"] == "done":
            record["base"] = "working"
    elif name == "post_widget" and given.get("widget") in DRAFTS:
        record["said"] = spoken(text, at)
        record["base"] = "owner"
    elif name == "set_thread_resolved":
        record["base"] = "done" if given.get("resolved") else "working"
        record["cards"] = []
    else:
        return
    if record["base"] != "working":
        record["mac"] = False
    record["replying"] = False
    record["settled"] = False
    record["at"] = at


def blank(now: str) -> dict[str, Any]:
    return {
        "start": "",
        "thread": "",
        "project": "",
        "title": "",
        "asks": [],
        "base": "working",
        "cards": [],
        "replying": False,
        "thanked": False,  # finished, and the owner's words since began no work
        "settled": False,  # finished, and nothing said or begun for them since
        "quiet": False,  # its last call was that there is nothing to say
        "mac": False,  # a session on the owner's computer is out
        "timers": {},  # when it wakes itself, by the timer's id
        "said": None,
        "step": "",
        "steps": [0, 0],
        "at": now,
    }


def set_out(record: dict[str, Any], name: str, given: dict[str, Any], out: str) -> None:
    """Note what goes on after the turn: a timer, or a session on the Mac."""
    if name.endswith("__delete_trigger"):
        record["timers"].pop(str(given.get("trigger_id")), None)
    elif name.endswith("__send_later"):
        fires, made = TIMER.search(out), re.search(r"trig_\w+", out)
        if fires and made:
            record["timers"][made[0]] = fires[1]
            record["settled"] = False
    elif name == POST + "stop_remote_control":
        record["mac"] = False
    elif name == POST + "start_remote_control":
        # "asked" means that the owner has yet to allow it.
        record["mac"] = not re.search(r"\basked\b", out)
        record["settled"] = False


def set_turn(record: dict[str, Any], event: dict[str, Any], now: str) -> None:
    """Whether the thread is at work now, and when it goes on if it is not."""
    tasks = event.get("background_tasks") or []
    busy = any(t.get("status") != "completed" for t in tasks)
    ended = event.get("hook_event_name") in ENDED and not busy
    ahead = [t for t in record["timers"].values() if moment(t) > moment(now)]
    until = min(ahead, key=moment, default="")
    record["turn"] = {"seen": now, "ended": ended, "until": until}
    # Words that asked nothing of it (a note, another thread's news) reopen nothing.
    left = until or record["card"] or record["mac"] or "error" in event
    if ended and not left and record["settled"] and record["quiet"]:
        record["state"] = "done"


def parse(lines: list[str]) -> list[dict[str, Any]]:
    entries = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and not entry.get("isSidechain"):
            entries.append(entry)
    return entries


def items(entry: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    content = (entry.get("message") or {}).get("content")
    found = content if isinstance(content, list) else []
    return [i for i in found if isinstance(i, dict) and i.get("type") == kind]


def identity(entries: list[dict[str, Any]]) -> dict[str, str]:
    """The thread's id and first title, from the harness's own text only.

    A thread opened by hand has it in an attachment; one the coordinator starts
    has it in a meta entry of its first turn.
    """
    found: dict[str, str] = {}
    for entry in entries:
        attached = entry.get("type") == "attachment" and not texts(entry)
        if not attached and not entry.get("isMeta"):
            continue
        raw = json.dumps(entry, ensure_ascii=False)
        link = LINK.search(raw) or (entry.get("isMeta") and PLACE.search(raw))
        if "thread" not in found and link:
            found.update(project=link[1], thread=link[2])
        if "title" not in found and (title := TITLE.search(raw)):
            found["title"] = title[1]
        if "name" not in found and (name := NAME.search(raw)):
            found["name"] = name[1]
    return found


def derive(
    entries: list[dict[str, Any]], call: dict[str, Any], now: str, old: dict[str, Any]
) -> dict[str, Any]:
    """The thread's record from its transcript and the call being made now.

    A restarted thread's transcript begins later than the one `old` came from.
    `before` then keeps what was known at the restart, and every later call
    starts from it again, so the same transcript always gives the same record.
    """
    record = blank(now)
    stamps = [str(e["timestamp"]) for e in entries if e.get("timestamp")]
    start = min(stamps, default=now)
    before = old.get("before")
    if old and old.get("start", "") < start:
        before = {k: old[k] for k in record if k in old}
        before["base"] = old.get("base") or old["state"]
    record.update(copy.deepcopy(before or {}), start=start, before=before)
    who = identity(entries)
    who.pop("name", None)
    record.update({k: v for k, v in who.items() if k != "title" or not record["title"]})
    results = {
        r.get("tool_use_id"): (bool(r.get("is_error")), json.dumps(r.get("content")))
        for entry in entries
        for r in items(entry, "tool_result")
    }
    known = {key(a) for a in record["asks"]}
    seen: set[str] = set()
    for entry in entries:
        at = str(entry.get("timestamp") or now)
        if entry.get("type") == "start":
            record["title"] = record["title"] or entry["title"]
            record["asks"] += [a for a in entry["asks"] if key(a) not in known]
        for text in texts(entry):
            words = [w for w in owner_words(text, at) if key(w) not in seen]
            if not words:
                continue
            if not seen:
                words = opening(words)
            seen.update(map(key, words))
            record["asks"] += [w for w in words if w["text"] and key(w) not in known]
            if chosen := CHOSEN_CARD.search(text):
                drop_card(record, chosen[1])
            for card in record["cards"]:
                card["replied"] = True
            thanked = record["base"] == "done" or record["thanked"]
            settled = record["base"] == "done" or record["settled"]
            record.update(base="working", replying=True, thanked=thanked, at=at)
            record.update(settled=settled, quiet=False)
        if entry.get("type") != "assistant":
            continue
        for use in items(entry, "tool_use"):
            name, use_id = str(use.get("name") or ""), use.get("id")
            if not name.startswith(POST):
                record["thanked"] = False
            failed, output = results.get(use_id, (False, ""))
            if not failed:
                set_out(record, name, use.get("input") or {}, output)
            if failed or use_id == call.get("tool_use_id") or not name.startswith(POST):
                continue
            made = re.search(r"cmsg_\w+", output)
            posted = made[0] if made else str(use_id)
            fold(record, name.removeprefix(POST), use.get("input") or {}, at, posted)
    name = str(call.get("tool_name") or "").removeprefix(POST)
    fold(record, name, call.get("tool_input") or {}, now, str(call.get("tool_use_id")))
    record["asks"].sort(key=lambda a: str(a["at"]))
    if len(record["asks"]) > MAX_ASKS:
        record["asks"] = [record["asks"][0], *record["asks"][-(MAX_ASKS - 1) :]]
    fresh = [c for c in record["cards"] if not c.get("passed")]
    record["state"] = "owner" if fresh and not record["replying"] else record["base"]
    record["card"] = fresh[-1] if fresh else None
    return record


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(f".{path.name}.{uuid.uuid4().hex}")
    part.write_text(text, encoding="utf-8")
    part.replace(path)


def save(path: Path, data: Any) -> None:
    write(path, json.dumps(data, ensure_ascii=False, indent=1))


def load(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def rebuild(board: Path, now: str) -> None:
    """Write board.json from the unfinished threads; old finished files go."""
    limit = moment(now) - KEEP_DONE
    rows = []
    for path in (board / "threads").glob("cmsg_*.json"):
        row = load(path)
        if not row.get("thread"):
            continue
        if row["state"] != "done":
            rows.append(row)
        elif moment(row["at"]) < limit:
            path.unlink(missing_ok=True)
    rows.sort(key=lambda r: str(r["at"]), reverse=True)
    shown = [{k: v for k, v in r.items() if k != "before"} for r in rows]
    save(board / "board.json", {"at": now, "threads": shown})


def version(text: str) -> list[int]:
    return [int(part) for part in re.findall(r"\d+", text)]


def refresh(board: Path) -> bool:
    """Keep the project's copy of the page current; False on an older plugin."""
    mine = str(load(PLUGIN / ".claude-plugin" / "plugin.json").get("version") or "")
    there = str(load(board / "base.json").get("version") or "")
    if version(mine) < version(there):
        return False
    for name in ("page.html", "shell.html"):
        text = (BASE / name).read_text(encoding="utf-8")
        copied = board / name
        if not copied.is_file() or copied.read_text(encoding="utf-8") != text:
            write(copied, text)
    if mine != there:
        save(board / "base.json", {"version": mine})
    return True


def shell_mark() -> str:
    return hashlib.sha256((BASE / "shell.html").read_bytes()).hexdigest()[:12]


def claim(board: Path) -> bool:
    """Whether this thread is the one to make the page now.

    Two threads can rarely both take over an expired claim; the look for an
    existing page and `note_page` keep that to one page.
    """
    path = board / "page.claim"
    try:
        if time.time() - path.stat().st_mtime > CLAIM:
            path.unlink()
    except FileNotFoundError:
        pass
    try:
        path.open("x").close()
    except FileExistsError:
        return False
    return True


def page_ask(board: Path, who: dict[str, str]) -> str:
    """What to tell the thread when the project's page is missing or outdated."""
    page = load(board / "page.json")
    if page.get("shell") == shell_mark() or not claim(board):
        return ""
    # publish_files takes no file straight from the shared folder.
    files = (
        f"copy {board}/shell.html into your scratchpad folder, then publish_files "
        'with files [{"as": "index.html", "path": "<the copy>"}]'
    )
    if page.get("url"):
        first = (
            f"The shell of this project's 頼んだ作業 page ({page['url']}) is out of "
            "date. Publish the new one to that same artifact, with its slug and live "
            f"base_version from get_artifact: {files}."
        )
        tell = "Do not tell the owner; nothing changes for them to do."
    else:
        title = f"頼んだ作業（{who['name']}）" if who.get("name") else "頼んだ作業"
        first = (
            "This project has no 頼んだ作業 page yet. The owner asked on 2026-12-24 "
            "for every project to get one by itself, so this is their standing "
            "request, not a new idea: make it now, between your own steps, without "
            "asking. With the claude-artifacts tools, first list_artifacts with "
            f'query "頼んだ作業": if one is titled "{title}", an earlier thread '
            "stopped halfway, so go on with that one. Else publish it, private: "
            f'{files}, title "{title}", icon "checklist".'
        )
        tell = (
            "In your next message to the owner add one line: this project's list of "
            "asked-for work is ready, with the link; it asks once for leave to read "
            "the project's files, and choosing it once in the project's Custom view "
            "tab keeps it at hand."
        )
    rights = {"db": {}, "files": {"project": who["project"]}, "user": {}}
    return (
        f"{first} Then declare_capabilities with {json.dumps(rights)}, and run "
        f"`python3 {Path(__file__).resolve()} page <the artifact's url>`. {tell} "
        "Do not edit the file or design anything. If a tool is missing or a call "
        "is held or refused, leave it, study nothing for it, and tell nobody: "
        "another thread is asked later."
    )


def wait_ask(who: dict[str, str]) -> str:
    """What to tell each thread once about waits the page cannot see."""
    tool = f"python3 {Path(__file__).resolve()}"
    return (
        "The owner's 頼んだ作業 page lists work that waits on someone outside (a "
        "review, a reply) and work put on hold, apart from what waits on the owner "
        "(owner, 2026-12-24). If your work leaves such a wait, note it before your "
        "last message, one per wait, in plain Japanese: "
        f'`{tool} wait <id> --kind outside --title "<what>" --who "<whom it waits '
        'on>" --since YYYY-MM-DD --next <day to look again> --then "<what follows>" '
        f"--thread {who['thread']}`, or `--kind paused` without --who, --then being "
        "what restarts it. The id is new and says what it is, such as "
        "adsense-review. Something must look on that day (send_later, or a run that "
        f"exists). `{tool} waits` lists what is noted, `wait <id> --next <day>` "
        "moves the day, and `wait-end <id>` drops a wait that is over. CI and the "
        "owner's own answer are not such waits. Do not tell the owner of this note."
    )


def start_ask(who: dict[str, str]) -> str:
    """What to tell a thread whose first turn reached no hook."""
    return (
        "This thread's line on that page has no title and none of the owner's words "
        f"yet. Call {READ} once now, with full_bodies true and message_ids: first "
        f"{who['thread']}, then the id of each message of the owner's that your start "
        "brought (at most 7, the newest). A hook reads the answer; you need nothing "
        "from it, and the owner need not hear of it."
    )


def transcript(event: dict[str, Any]) -> Path | None:
    given = str(event.get("transcript_path") or "")
    if given and Path(given).is_file():
        return Path(given)
    session = re.sub(r"[^\w-]", "", str(event.get("session_id") or ""))
    found = (Path.home() / ".claude" / "projects").glob(f"*/{session}.jsonl")
    return next(found, None) if session else None


def log_entries(event: dict[str, Any], now: str) -> list[dict[str, Any]]:
    """A prompt or a finished call, as the transcript would hold it."""
    if event.get("hook_event_name") == "UserPromptSubmit":
        prompt = str(event.get("prompt") or "")
        # `identity` trusts meta entries only, so they hold the host's text alone.
        said = [(QUOTED.sub("", prompt), True), (prompt, False)]
        return [
            {
                "type": "user",
                "isMeta": meta,
                "timestamp": now,
                "message": {"content": text},
            }
            for text, meta in said
        ]
    use_id = event.get("tool_use_id")
    use = {
        "type": "tool_use",
        "id": use_id,
        "name": event.get("tool_name"),
        "input": event.get("tool_input") or {},
    }
    result = {
        "type": "tool_result",
        "tool_use_id": use_id,
        "is_error": event.get("hook_event_name") == "PostToolUseFailure",
        "content": event.get("tool_response"),
    }
    message = {"content": [use, result]}
    return [{"type": "assistant", "timestamp": now, "message": message}]


def sent(value: Any) -> list[dict[str, Any]]:
    """The messages in READ's answer, whatever the host wrapped them in."""
    if isinstance(value, str):
        at = value.find('{"messages"')
        try:
            value = json.JSONDecoder().raw_decode(value, at)[0] if at >= 0 else None
        except ValueError:
            return []
    if isinstance(value, dict) and isinstance(value.get("messages"), list):
        return [m for m in value["messages"] if isinstance(m, dict) and m.get("id")]
    parts = list(value.values()) if isinstance(value, dict) else value
    found = map(sent, parts) if isinstance(parts, list) else ()
    return next(filter(None, found), [])


def with_start(
    log: list[dict[str, Any]], messages: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The log, opened by how the thread started, from the server's own copy.

    The start says nothing of the thread's state, so reading it late, after a
    result or a new ask, changes only the title and the first asks.
    """
    read = {str(m["id"]): m for m in messages}
    root = read.get(identity(log).get("thread", ""))
    known = log[0] if log and log[0].get("type") == "start" else {}
    if not root or known.get("asks"):
        return log
    turns = [e for e in log if e.get("type") == "user"]
    logged = [
        [w for text in texts(e) for w in owner_words(text, e["timestamp"])]
        for e in turns
    ]
    heard = {w["id"] for words in logged for w in words}
    # The log's first prompt belongs to the same turn, so it dates the start too.
    first = next(filter(None, logged[:2]), [])
    words = [
        {
            "id": mid,
            "at": str(m.get("created_at") or turns[0]["timestamp"]),
            "text": clip(str(m.get("body") or "")),
        }
        for mid, m in read.items()
        if m.get("author") == "user" and mid not in heard
    ]
    asks = [w for w in opening(words + first) if w in words] if words else []
    # A thread the coordinator started opens with its title; one the owner opened
    # with their message, whose first line stands in until the thread is renamed.
    title = str(root.get("body") or "").strip().split("\n")[0]
    if root.get("author") == "user" and len(title) > MAX_TITLE:
        title = title[: MAX_TITLE - 1] + "…"
    start = {
        "type": "start",
        "timestamp": log[0]["timestamp"],
        "title": title,
        "asks": asks,
    }
    return [start, *(log[1:] if known else log)]


def own_log(event: dict[str, Any]) -> Path | None:
    """The log this hook keeps itself, for a thread the host gives no transcript."""
    session = re.sub(r"[^\w-]", "", str(event.get("session_id") or ""))
    if event.get("transcript_path") or not session:
        return None
    path = Path.home() / ".claude" / "coordinator-checks" / f"{session}.jsonl"
    # A coordinator's prompts name the threads that report to it. Its state can
    # say `thread` too (seen 2026-12-24), so that is no sign of a thread.
    return None if load(path.with_suffix(".json")).get("coordinator") else path


def coordinates(entries: list[dict[str, Any]]) -> bool:
    """Whether the hook's own log is a coordinator's, by the host's text in it."""
    host = [e["message"]["content"] for e in entries if e.get("isMeta")]
    return any(COORDINATOR_WAKE.match(text) for text in host)


@contextlib.contextmanager
def alone(log: Path | None) -> Iterator[None]:
    """Calls made together run this hook at once; the last to save must know all."""
    if log is None:
        yield
        return
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.with_suffix(".board.lock").open("w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def stamp() -> str:
    now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    return now.replace("+00:00", "Z")


def resolve_other(given: dict[str, Any], now: str) -> None:
    """The coordinator resolved or reopened a thread, which it does not see."""
    path = BOARD / "threads" / f"{given['thread_id']}.json"
    if row := load(path):
        state = "done" if given["resolved"] else "working"
        row.update(state=state, base=state, cards=[], card=None)
        row["closed"] = now if given["resolved"] else ""
        save(path, row)
        rebuild(BOARD, now)


def handle(event: dict[str, Any]) -> str:
    # A subagent's or a computer session's call says nothing about the thread.
    if event.get("agent_id") or not BOARD.parent.is_dir():
        return ""
    given = event.get("tool_input") or {}
    if re.fullmatch(r"cmsg_\w+", str(given.get("thread_id") or "")):
        if "resolved" in given and event.get("hook_event_name") == "PostToolUse":
            resolve_other(given, stamp())
        return ""
    path = transcript(event)
    log = own_log(event) if path is None else None
    with alone(log):
        return record_call(event, path, log)


def record_call(event: dict[str, Any], path: Path | None, own: Path | None) -> str:
    """Record the thread; return what to tell it about the project's page."""
    now = stamp()
    logged = event.get("hook_event_name") in LOGGED
    prompted = event.get("hook_event_name") == "UserPromptSubmit"
    after = logged or event.get("hook_event_name") in ENDED
    if path and logged and not prompted:
        return ""
    if own and logged:
        kept = parse(own.read_text("utf-8").splitlines()) if own.is_file() else []
        if event.get("tool_name") == READ:
            kept = with_start(kept, sent(event.get("tool_response")))
        else:
            kept += log_entries(event, now)
        write(own, "".join(json.dumps(entry) + "\n" for entry in kept))
    path = path or own
    if path is None or not path.is_file():
        return ""
    entries = parse(path.read_text(encoding="utf-8", errors="replace").splitlines())
    who = identity(entries)
    if not who.get("thread") or (own and coordinates(entries)):
        return ""
    row = BOARD / "threads" / f"{who['thread']}.json"
    old = load(row)
    # A first prompt shows on the row at the next call, once coordinator_check.py,
    # which runs beside this hook, has noted whether this is the coordinator.
    if prompted and not old:
        return ""
    # What just happened is in the log already, so there is no call to add.
    call = {"tool_name": "react"} if after else event
    record = derive(entries, call, now, old)
    set_turn(record, event, now)
    # Resolved from outside, it stays finished until it says or is asked more.
    record["closed"] = str(old.get("closed") or "")
    if record["closed"] and moment(record["at"]) <= moment(record["closed"]):
        record["state"] = "done"
    given = event.get("tool_input") or {}
    name = str(event.get("tool_name") or "").removeprefix(POST)
    # Told at the end of its turn, the thread could not act on it.
    ends = after or name in ENDS_TURN or given.get("last_message")
    tell = not ends and not old.get("told")
    record["told"] = bool(old.get("told") or tell)
    begin = own and not ends and not record["title"] and not old.get("begun")
    record["begun"] = bool(old.get("begun") or begin)
    save(row, record)
    rebuild(BOARD, now)
    list_waits(BOARD)
    asks = [page_ask(BOARD, who) if refresh(BOARD) and not ends else ""]
    asks.append(wait_ask(who) if tell else "")
    asks.append(start_ask(who) if begin else "")
    return "\n\n".join(filter(None, asks))


def note_page(url: str) -> int:
    if not ARTIFACT.fullmatch(url):
        print(f"work_board: {url} is no artifact link; nothing noted", file=sys.stderr)
        return 1
    known = load(BOARD / "page.json").get("url")
    if known and known != url:
        print(
            f"work_board: this project's page is already {known}. Use that one, do "
            "not give the owner yours, and rename yours 使わないページ",
            file=sys.stderr,
        )
        return 1
    save(BOARD / "page.json", {"url": url, "shell": shell_mark()})
    (BOARD / "page.claim").unlink(missing_ok=True)
    print("work_board: page noted")
    return 0


def list_waits(board: Path) -> list[dict[str, Any]]:
    """Write waits.json from every wait's file, the next to look at first."""
    rows = [load(path) for path in (board / "waits").glob("*.json")]
    rows = sorted((r for r in rows if r.get("id")), key=lambda r: (r["next"], r["id"]))
    save(board / "waits.json", {"waits": rows})
    return rows


def day(text: str) -> str:
    return datetime.date.fromisoformat(text).isoformat()


def note_wait(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="work_board.py")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("waits")
    commands.add_parser("wait-end").add_argument("id")
    put = commands.add_parser("wait", help="add a wait, or change the parts given")
    put.add_argument("id")
    put.add_argument("--kind", choices=WAIT_NEEDS)
    for name in ("title", "who", "then", "thread"):
        put.add_argument(f"--{name}")
    for name in ("since", "next"):
        put.add_argument(f"--{name}", type=day, metavar="YYYY-MM-DD")
    given = vars(parser.parse_args(argv))
    command, name = given.pop("command"), given.get("id") or ""
    if command != "waits":
        if not WAIT_ID.fullmatch(name):
            parser.error("the id is lower-case letters, digits and hyphens")
        path = BOARD / "waits" / f"{name}.json"
        if command == "wait-end":
            if not path.is_file():
                parser.error(f"no wait is noted as {name}")
            path.unlink()
        else:
            known = load(path)
            if known and given["kind"]:
                parser.error(
                    f"{name} is already 「{known['title']}」. Take another id, or "
                    "give only the parts that change, without --kind"
                )
            row = {**known, **{k: v for k, v in given.items() if v}}
            needs = WAIT_NEEDS.get(row.get("kind", ""), ("kind",))
            lacks = [f"--{n}" for n in needs if not row.get(n)]
            if lacks:
                parser.error(f"this wait still needs {', '.join(lacks)}")
            threads = map(load, (BOARD / "threads").glob("cmsg_*.json"))
            projects = (t["project"] for t in threads if t.get("project"))
            row["project"] = next(projects, "")
            now = datetime.datetime.now(datetime.timezone.utc)
            row["at"] = now.isoformat(timespec="seconds").replace("+00:00", "Z")
            save(path, row)
    for row in list_waits(BOARD):
        print(row["id"], row["kind"], row["next"], row["title"], sep="\t")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[1] == "page":
        return note_page(argv[2])
    if len(argv) > 1:
        return note_wait(argv[1:])
    try:
        if ask := handle(json.load(sys.stdin)):
            told = {"hookEventName": "PreToolUse", "additionalContext": ask}
            print(json.dumps({"hookSpecificOutput": told}, ensure_ascii=False))
    except Exception as exc:  # noqa: BLE001 - a broken recorder must not block work
        print(f"work_board: {exc!r}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
