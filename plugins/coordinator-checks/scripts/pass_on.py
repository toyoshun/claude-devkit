"""What a project's coordinator hands a thread is somebody else's words.

The owner (2027-01-02, cmsg_01RHjthasK2BtaGaE113TETe3ZdU7gHqMmRWhuZvRQasE2):
 the coordinator reports, sums up and manages threads and
has no influence on the work; the session that does the work reads the sources
and interprets, because a second reading on top shifts what was meant. Used by
coordinator_check.py, which knows which session is the coordinator.

title   A thread's title, at its start or renamed by the coordinator, is a run of
        words the owner or a thread wrote. The thread may rename itself once it
        has read the sources.
files   A `handoff:`, `ref:` or shared `runbook:` value is one that the owner or a
        thread named. A file the coordinator wrote or picked itself is its
        reading of the task. Until 2027-01-02 the kickoff check's own advice was
        to put what does not fit in such a file, and that day five were.
posts   A post of the coordinator's own goes to a thread only when the owner
        answered it, or with a line as short as an acknowledgement. Attached to a
        thread start it is a memo by another route (2027-01-02, its own advice).
memory  A memory note by the coordinator is the owner's words in quotes or lines
        of a thread's report, with a label: every thread reads it.
search  Web search, page reading and subagents belong to the thread.

It compares with the messages of the owner and of threads this session was shown,
so an older one has to be read first. Words of the coordinator do not count. It
does not see whether the quoted part is the one that matters, nor what the
coordinator works out with Bash and says in chat.
"""

from __future__ import annotations

import contextlib
import difflib
import html
import json
import re
import unicodedata
from collections.abc import Iterator
from itertools import islice
from typing import Any

KEPT_CHARS = 200_000
SEARCHES = re.compile(r"^(?:WebSearch|WebFetch|Agent|Task)$")
TITLED = re.compile(r"^mcp__hearthbot__(?:start_thread|rename_thread)$")
MEMORY = re.compile(r"^mcp__memory__memory_(?:write|append|str_replace)$")
# Free: a runbook in a repository, which went through review, and an issue or pull
# request, a record open to everyone on the work. A message id is an attachment.
NAMED = re.compile(r"^\s*(ref|handoff|runbook): *(\S+)", re.M)
FREE = re.compile(r"cmsg_|https://github\.com/[\w.-]+/[\w.-]+/(?:issues|pull)/\d+$")
SHARED = re.compile(r"/mnt/|/channel_|.*(?://|/\.\.?/)")  # dots may lead back there
REFERRED = re.compile(r"^\s*ref: *(cmsg_\w+)", re.M)
OPENED = re.compile(r"[「“\"]")
CLOSED = re.compile(r"[」”\"]")
# A label says who, when and where: ids, dates, times, paths and the owner.
LABEL = re.compile(
    r"cmsg_[A-Za-z0-9]+|\b20\d\d-\d\d-\d\d\b|\b\d\d?[-:/]\d\d?Z?\b|[A-Za-z0-9_./~-]+\.md"
    r"|\bowner\b|オーナー",
    re.I,
)
SAID = re.compile(r"<message\b([^>]*)>(.*?)</message>", re.S)
HARNESS = re.compile(r"<(reply-to|system-note)\b[^>]*>.*?</\1>|<!--.*?-->", re.S)
INSIDE = re.compile(r'<thread\b[^>]*\bts="(cmsg_\w+)"[^>]*>(.*?)</thread>', re.S)
OUTSIDE = re.compile(r"<thread\b.*?</thread>", re.S)
QUOTE_LINE = re.compile(r"^\s*(?:&gt;|>)\s*(?:[-*]\s*)?(.+)$", re.M)
LINE = 8  # squashed characters of a line long enough to be known as a thread's
# Room for a label such as "Coordinator note". On 2027-01-02 a cap of 120 let an
# instruction to the threads through in one note, and the owner's words need none.
LABEL_LIMIT = 20
OPENINGS = 200  # a longer note is no quote, and each opening costs a scan
OWN_KEPT = 50

FILE_HELD = (
    "The coordinator writes no file in the shared folder: a thread would take it as "
    "given. Pass the owner's message on and let the thread write what it needs."
)
SEARCH_HELD = (
    "The coordinator does not look into the work: a thread does, at higher "
    "effort, and reads the sources. Pass the owner's message on with "
    "start_thread, or message_thread for a thread that owns the work."
)


def squash(text: str) -> str:
    """Letters and digits only, one width and case, so marks do not matter."""
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", text)).casefold()


def remember(state: dict[str, Any], texts: list[str]) -> None:
    """Keep what the owner and the threads wrote, newest last."""
    kept = [text for text in state.get("shown") or [] if isinstance(text, str)]
    for text in (squash(shown)[:KEPT_CHARS] for shown in texts):
        if text and text not in kept:
            kept.append(text)
    while sum(map(len, kept)) > KEPT_CHARS:
        kept.pop(0)
    state["shown"] = kept


def in_prompt(prompt: str) -> list[str]:
    """What a person or a thread says in a wake; what is shown beside it by
    another Claude, the coordinator included, is not."""
    return [
        html.unescape(HARNESS.sub("", body))
        for attrs, body in SAID.findall(prompt)
        if 'from="human"' in attrs
        or ('trigger="true"' in attrs and re.search(r'from="(?:agent|sibling)"', attrs))
    ]


def messages(value: object, thread: str = "") -> Iterator[tuple[str, dict[str, Any]]]:
    """(thread read, message) for each message in a read tool's answer."""
    if isinstance(value, list):
        for item in value:
            yield from messages(item, thread)
    elif isinstance(value, dict):
        thread = str(value.get("thread_id") or thread)
        if isinstance(value.get("body"), str) and "author" in value:
            yield thread, value
            return
        for item in value.values():
            yield from messages(item, thread)
    elif isinstance(value, str) and (at := value.find("{")) != -1:
        with contextlib.suppress(ValueError):
            yield from messages(json.JSONDecoder().raw_decode(value, at)[0], thread)


def read_back(value: object, in_thread: bool, state: dict[str, Any]) -> list[str]:
    """The owner's messages, and in read_thread the thread's own. A post that opens
    a thread is the coordinator's, and only read_thread tells whose the rest are."""
    own = state.get("own") or {}
    return [
        message["body"]
        for thread, message in messages(value)
        if message["author"] == "user"
        or (
            in_thread
            and message["author"] == "agent"
            and message.get("id") not in (thread, *own)
            and not message["body"].lstrip().startswith("{")
        )
    ]


def note_post(state: dict[str, Any], id_: str, text: str, length: int) -> None:
    """Keep a post of the coordinator's own, to know it when it is attached."""
    own = dict(state.get("own") or {})
    own[id_] = {**own.get(id_, {}), "text": squash(text), "length": length}
    state["own"] = dict(list(own.items())[-OWN_KEPT:])


def sent_id(response: object) -> str:
    found = re.search(r"message_id\W+(cmsg_[A-Za-z0-9]+)", json.dumps(response))
    return found[1] if found else ""


def note_answers(state: dict[str, Any], said: list[tuple[str, str]]) -> None:
    """Mark the coordinator's posts that the owner answers, by a quoted line or by
    writing under them. `said` is (thread, text) for each message of the owner."""
    own = dict(state.get("own") or {})
    lines = [squash(line) for _, text in said for line in QUOTE_LINE.findall(text)]
    under = {thread for thread, _ in said}
    for id_, post in own.items():
        if id_ in under or any(line and line in post["text"] for line in lines):
            post["answered"] = True
    state["own"] = own


def note_prompt(state: dict[str, Any], prompt: str, assent: bool) -> None:
    """The owner's answers in a wake; a bare yes answers the newest post."""
    said = []
    for thread, block in [("", OUTSIDE.sub("", prompt)), *INSIDE.findall(prompt)]:
        for attrs, body in SAID.findall(block):
            if 'from="human"' in attrs and 'trigger="true"' in attrs:
                said.append((thread, html.unescape(HARNESS.sub("", body))))
    own = state.get("own") or {}
    if said and assent and own:
        said.append((list(own)[-1], ""))
    note_answers(state, said)


def note_chat(state: dict[str, Any], value: object) -> None:
    """Posts and answers found in what was read: an agent's message that opens a
    thread is the coordinator's."""
    said = []
    own = state.get("own") or {}
    for thread, message in messages(value):
        id_, body = str(message.get("id") or ""), message["body"]
        if message["author"] == "user":
            said.append((thread, body))
        elif id_ and id_ == thread and id_ not in own:
            note_post(state, id_, body, len(body))
    note_answers(state, said)


def was_shown(state: dict[str, Any], words: str) -> bool:
    wanted = squash(words)
    return not wanted or any(wanted in text for text in state.get("shown") or [])


def check_title(tool_input: dict[str, Any], state: dict[str, Any]) -> str | None:
    title = str(tool_input.get("title") or "")
    # A pointer line is checked on its own, so its name is nobody's reading.
    pointers = squash(str(tool_input.get("instructions") or ""))
    if was_shown(state, title) or squash(title) in pointers:
        return None
    return (
        f"The title is the coordinator's reading of the task: {title[:60]}. Cut it "
        "out of the owner's message word for word, or out of the thread's message "
        "that asks for this one, or from your own pointer line. The "
        "thread names itself once it has read the sources. If "
        "this session was not shown that message, read the owner's with "
        "read_messages_by_id and a thread's with read_thread first."
    )


def check_files(text: str, state: dict[str, Any]) -> str | None:
    for found in NAMED.finditer(text):
        kind, value = found.groups()
        if FREE.match(value) or (kind == "runbook" and not SHARED.match(value)):
            continue
        if not was_shown(state, value):
            return (
                f"No message of the owner or of a thread names {value[:120]}, so it "
                "is the coordinator's choice or its own note. Leave the line out: "
                "the thread finds its sources itself. To pass on a file that a "
                "thread handed over, read that thread with read_thread first."
            )
    return None


def check_attached(
    tool_input: dict[str, Any], state: dict[str, Any], limit: int
) -> str | None:
    own = state.get("own") or {}
    given = [tool_input.get(key) for key in ("message_id", "project_post_id")]
    for key in ("instructions", "text", "message"):
        given += REFERRED.findall(str(tool_input.get(key) or ""))
    for id_ in [*given, *(tool_input.get("context_message_ids") or [])]:
        post = own.get(id_) if isinstance(id_, str) else None
        if post and not post.get("answered") and post["length"] > limit:
            return (
                f"{id_} is the coordinator's own post, which the owner has not "
                "answered: attached, it reaches the thread as a reading of the task. "
                "Attach the owner's messages only. Where the call needs a post of "
                f"yours, send one of at most {limit} characters that says a thread "
                "has it."
            )
    return None


def without_quotes(text: str, state: dict[str, Any]) -> str:
    """Cut each quote the session was shown, the longest from each opening mark."""
    at = tried = 0
    while (opened := OPENED.search(text, at)) and (tried := tried + 1) < OPENINGS:
        at = opened.end()
        for closed in reversed(list(islice(CLOSED.finditer(text, at), 30))):
            inner = text[at : closed.start()]
            if squash(inner) and was_shown(state, inner):
                text = text[: opened.start()] + text[closed.end() :]
                at = opened.start()
                break
    return text


def own_words(text: str, state: dict[str, Any]) -> str:
    """The letters in a note beyond quotes, whole lines of a report and labels."""
    rest = without_quotes(text, state)
    lines = [
        line
        for line in rest.splitlines()
        if len(squash(line)) < LINE or not was_shown(state, line)
    ]
    return squash(LABEL.sub(" ", "\n".join(lines)))


def check_memory(tool_input: dict[str, Any], state: dict[str, Any]) -> str | None:
    new = own_words(
        str(tool_input.get("new_str") or tool_input.get("content") or ""), state
    )
    old = own_words(str(tool_input.get("old_str") or ""), state)
    same = difflib.SequenceMatcher(None, old, new, autojunk=False)
    kept = sum(b.size for b in same.get_matching_blocks() if b.size >= LINE)
    if len(new) - kept <= LABEL_LIMIT:
        return None
    return (
        "The coordinator saves the owner's words, not its reading of them: every "
        "thread takes a memory note as given. Write the message id and the owner's "
        "words in 「」 as they are, or whole lines of a thread's report, with at most "
        f"{LABEL_LIMIT} letters of your own. Read the message with "
        "read_messages_by_id, or the report with read_thread, if this session has "
        "not. What it means for the work is saved by the thread that does it."
    )
