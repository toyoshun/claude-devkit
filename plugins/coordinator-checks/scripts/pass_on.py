"""What a project's coordinator hands a thread is somebody else's words.

The owner (2027-01-02): the coordinator reports, sums up and manages threads and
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
memory  A memory note by the coordinator is the owner's words in quotes or a
        thread's report, with a few words around them: every thread reads it.
search  Web search, page reading and subagents belong to the thread.

It compares with what the session was shown in prompts and read from threads. It
does not see whether the quoted part is the one that matters.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

KEPT_CHARS = 200_000
SEARCHES = re.compile(r"^(?:WebSearch|WebFetch|Agent|Task)$")
TITLED = re.compile(r"^mcp__hearthbot__(?:start_thread|rename_thread)$")
MEMORY = re.compile(r"^mcp__memory__memory_(?:write|append|str_replace)$")
# A runbook in a repository went through review; one in a shared store did not.
NAMED = re.compile(r"(?:ref|handoff): *(\S+)|runbook: *(/(?:mnt|channel_)\S+)")
QUOTED = re.compile(r"[「“\"]([^」”\"]+)[」”\"]")
IDS = re.compile(r"\bcmsg_\w+")
HEADER = re.compile(r"\A---\n.*?\n---\n", re.S)

SEARCH_HELD = (
    "The coordinator does not look into the work: a thread does, at higher "
    "effort, and reads the sources. Pass the owner's message on with "
    "start_thread, or message_thread for a thread that owns the work."
)


def squash(text: str) -> str:
    """Letters and digits only, one width and case, so marks do not matter."""
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", text)).casefold()


def remember(state: dict[str, Any], shown: str) -> None:
    """Keep what the owner and the threads wrote, newest last."""
    kept = [text for text in state.get("shown") or [] if isinstance(text, str)]
    text = squash(shown)[-KEPT_CHARS:]
    if text and text not in kept:
        kept.append(text)
    while sum(map(len, kept)) > KEPT_CHARS:
        kept.pop(0)
    state["shown"] = kept


def was_shown(state: dict[str, Any], words: str) -> bool:
    wanted = squash(words)
    return not wanted or any(wanted in text for text in state.get("shown") or [])


def check_title(tool_input: dict[str, Any], state: dict[str, Any]) -> str | None:
    title = str(tool_input.get("title") or "")
    if was_shown(state, title):
        return None
    return (
        f"The title is the coordinator's reading of the task: {title[:60]}. Cut it "
        "out of the owner's message word for word, or out of the thread's message "
        "that asks for this one. The thread names itself once it has read the "
        "sources. If you have not read that message in this session, read it with "
        "read_messages_by_id or read_thread first."
    )


def check_files(text: str, state: dict[str, Any]) -> str | None:
    for found in NAMED.finditer(text):
        value = found.group(1) or found.group(2)
        if not was_shown(state, value):
            return (
                f"No message of the owner or of a thread names {value[:120]}, so it "
                "is the coordinator's choice or its own note. Leave the line out: "
                "the thread finds its sources itself. To pass on a file that a "
                "thread handed over, read that thread's message first."
            )
    return None


def own_words(text: str, state: dict[str, Any]) -> str:
    """A note without its header, message ids and true quotes."""
    text = IDS.sub("", HEADER.sub("", text))
    return QUOTED.sub(lambda m: "" if was_shown(state, m[1]) else m[0], text)


MEMORY_HELD = (
    "The coordinator saves the owner's words, not its reading of them: every "
    "thread takes a memory note as given. Write the message id and the owner's "
    "words in 「」 as they are, or whole lines of a thread's report, with at most "
    "{limit} characters of your own. What it means for the work is written by the "
    "thread that does it."
)
