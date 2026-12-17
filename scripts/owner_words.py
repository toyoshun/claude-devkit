"""Owner words: a line that cites an owner message must carry the owner's own
words, so Claude's proposal or paraphrase is never stored or passed on as
something the owner said.

`pre-tool`: PreToolUse hook on memory writes, edits of prose files and
messages to other threads. It checks only cited lines: new lines that mention
the owner and name a message id (cmsg_...). Owner texts come only from this
session's transcript (`goal_gate.session_reads`). A cited line is denied when

- it quotes something (「...」 or "...") that no cited owner message read in
  this session contains: the id was not read yet, is not the owner's (an agent
  message or a card), or the quote is not in its text. A quote must be 8 or
  more characters long, or the whole message;
- it cites an owner message read in this session but quotes none of its words,
  which attributes a paraphrase to that message.

A cited line with no quote whose ids are not the owner's, or not read, passes:
it only points at a thread or a message. A line without an id is never denied,
because no phrasing tells a claim from a process line. Without a transcript
nothing can be checked, so the call passes. The hook never stops the session
on its own error.

A line is new unless a line in the text it replaces has the same key (its
characters without whitespace, URLs and markdown emphasis). Edits are applied
to the file first, so a change inside a line counts. A memory write may repeat
a line this session read with memory_read.

`audit FILE...`: lists lines in existing files that state an owner decision in
a common phrasing (the markers below) without an id and a quote. It reports;
the weekly count, not a gate. `--stats` counts lines that mention the owner
and how many match a marker, to measure what the markers miss.

Stdlib only and 3.9-safe, because the hooks run under the system python3.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import re
import sys
from pathlib import Path
from typing import Any

from call_log import transcript_path
from goal_gate import (
    Reads,
    deny,
    normalise,
    result_text,
    session_reads,
    transcript_entries,
)
from pstack_usage import transcript_files

SP = r"\s{0,3}"
DATE = r"\d{4}-\d{2}-\d{2}"
VERB = (
    r"(?:(?:has|had|have)\s+)?(?:also\s+|already\s+)?(?:decided|chose|chosen|"
    r"picked|selected|told|said|asked|approved|agreed|confirmed|requested|"
    r"instructed|rejected|wanted|preferred|ok'?d|okayed|signed\s+off|"
    r"decides|chooses|picks|says|asks|approves|agrees|confirms|requests|"
    r"rejects|wants|prefers|requires|insists)\b"
)
LINE_START = r"^[\W\d_]{0,8}"
SENTENCE_START = r"(?:^|[.!?;:]\s{1,4})[\W\d_]{0,8}"
JA_OWNER = r"(?<!の)オーナー"
JA_WAIT = (
    r"(?!\s{0,3}(?:を待|待ち|が要|が必要|を求め|を取|を仰|を得|なし|のない|がない|"
    r"まで|の前|が出|に任せ))"
)
JA_PAST = (
    r"(?:た|だ|ました)(?=$|[。、．.,，）)」』（(]|ので|から|ため|と|形|通り|とおり|"
    r"どおり|方針|内容|ルール|もの)"
)
MARKERS = (
    (
        "owner + a decision word",
        rf"{SENTENCE_START}(?:the\s+)?owner\s+{VERB}",
    ),
    (
        "owner + a decision word",
        rf"{LINE_START}(?:the\s+)?owner(?:'s)?\s+(?:rule|decisions?|choice)\b|"
        r"\bowner(?:'s)?\s+(?:rule|decision|choice)\s{0,3}(?:[:：(（]|\d{4}-)",
    ),
    ("per the owner", r"\bper\s+the\s+owner\b|\bowner-(?:approved|decided)\b"),
    (
        "Owner <date>",
        rf"\bowner{SP}\(?{SP}{DATE}|{JA_OWNER}{SP}[（(]?{SP}{DATE}",
    ),
    ("(owner, ...)", r"\(owner\b\s{0,3}[,)]"),
    (
        "... by the owner",
        r"\b(?:decided|chosen|approved|requested|agreed|confirmed|ok'?d)\s+by\s+"
        r"the\s+owner\b",
    ),
    (
        "オーナーの判断",
        rf"{JA_OWNER}(?:判断|決定){JA_WAIT}|"
        rf"{JA_OWNER}の{SP}(?:判断|決定|指示){SP}"
        r"(?:で|どおり|通り|により|による|に従|に基づ)|"
        rf"{JA_OWNER}の{SP}(?:OK|承認|了承){SP}済",
    ),
    (
        "オーナーが決めた",
        rf"{JA_OWNER}が{SP}(?:決め|選ん|指示し|言っ|OK{SP}し|承認し|了承し|求め|"
        rf"頼ん|決定し|望ん){JA_PAST}",
    ),
    (
        "オーナーは…決めた",
        rf"{JA_OWNER}(?:は|から)[^。、！？!?\n]{{0,40}}?(?:決め|選ん|選び|言われ|言っ|言い|"
        rf"指示され|指示し|頼まれ|承認し|了承し|OK{SP}し){JA_PAST}",
    ),
    ("オーナーより", rf"{JA_OWNER}より"),
    ("決めていただいた", r"(?:決めて|選んで|ご指示|指示して)いただ(?:いた|きました)"),
    ("オーナー「...」", rf"{JA_OWNER}(?:は|が|の言葉)?{SP}[:：]?{SP}「"),
)
MARKER_RES = tuple(
    (name, re.compile(pattern, re.I | re.M)) for name, pattern in MARKERS
)
NOT_A_CLAIM = re.compile(
    r"\b(?:if|when|once|unless|until|before|after|what|whatever|whether|be)\W*$",
    re.I,
)
ID_RE = re.compile(r"cmsg_[A-Za-z0-9]+")
LOOSE_ID_RE = re.compile(r"cmsg(?:\\?_|\s+)(?=[A-Za-z0-9]{6})")
EMPTY_BRACKETS_RE = re.compile(r"[(（]\s*[,;、]?\s*[)）]")
URL_RE = re.compile(r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+")
PAIRS = {"「": "」", "『": "』", "“": "”", "《": "》", "‘": "’"}
SAME_MARKS = '"＂'
MENTION_RE = re.compile(r"\b(?:owners?|users?)\b|オーナー|ユーザー|依頼人", re.I)
SPACE_RE = re.compile(r"\s")
EMPHASIS_RE = re.compile(r"[\s*_`]+")
MEMORY_RE = re.compile(r"^mcp__.*memory_(write|append|str_replace|create)$")
MEMORY_READ_RE = re.compile(r"^mcp__.*memory_read$")
PROSE_SUFFIXES = {".md", ".markdown", ".txt", ".rst"}
OWNER_QUOTE_MIN = 8
MESSAGE_FIELDS = {
    "message_thread": "text",
    "message_coordinator": "text",
    "send_message": "message",
}
EXCERPT = 80
PREFIX = 40
HOW = (
    "Read the owner's message with read_messages_by_id first, then copy the "
    "owner's words verbatim into 「...」 on the same line as its id (8 or more "
    "characters, or the whole message). Quote only what the owner wrote: a card, "
    "its option label or an agent's message is not the owner's. If the line is "
    "your own summary or proposal, say so and drop the owner message id."
)


def ids_fixed(line: str) -> str:
    """An escaped (cmsg\\_) or spaced (cmsg 01...) id written as the id, so
    Markdown escaping or a space cannot hide a citation."""
    return LOOSE_ID_RE.sub("cmsg_", line)


def without_ids(line: str) -> str:
    """The line with its ids and the brackets they leave empty removed, so
    "Owner <id> approved" reads as "Owner approved"."""
    return EMPTY_BRACKETS_RE.sub("", ID_RE.sub("", line))


def marker(line: str) -> str | None:
    for name, pattern in MARKER_RES:
        for m in pattern.finditer(line):
            if not NOT_A_CLAIM.search(line[max(0, m.start() - PREFIX) : m.start()]):
                return name
    return None


def closes(line: str) -> dict[int, int]:
    """Where each opening mark that has a partner closes, in one pass: a pair
    nests (an owner message that holds 「...」 inside a 「...」 quote closes at
    the outer 」), a straight double quote closes at the next one."""
    found: dict[int, int] = {}
    stacks: dict[str, list[int]] = {mark: [] for mark in PAIRS}
    shut = {end: mark for mark, end in PAIRS.items()}
    waiting: dict[str, int] = {}
    for i, char in enumerate(line):
        if char in PAIRS:
            stacks[char].append(i)
        elif char in shut and stacks[shut[char]]:
            found[stacks[shut[char]].pop()] = i
        elif char in SAME_MARKS:
            if char in waiting:
                found[waiting.pop(char)] = i
            else:
                waiting[char] = i
    return found


def spans(line: str) -> list[str]:
    """The text inside each outermost pair of quote marks."""
    pairs = closes(line)
    found: list[str] = []
    i = 0
    while i < len(line):
        end = pairs.get(i, -1)
        if end > i:
            found.append(line[i + 1 : end])
            i = end
        i += 1
    return found


def is_name(text: str) -> bool:
    """ASCII with no space inside: a path, key, setting or skill name, which
    both languages also put in quote marks, not words quoted from a message."""
    text = text.strip()
    return text.isascii() and not SPACE_RE.search(text)


def quotes(line: str) -> list[str]:
    found = (normalise(q) for q in spans(line) if not is_name(q))
    return [q for q in found if q]


def cited(line: str) -> bool:
    return bool(MENTION_RE.search(line) and ID_RE.search(line))


def in_message(quote: str, text: str) -> bool:
    """Whitespace is ignored, so a quote that joins the lines of a message
    across a line break still matches."""
    quote, text = "".join(quote.split()), "".join(text.split())
    return quote == text or (len(quote) >= OWNER_QUOTE_MIN and quote in text)


def problem(line: str, reads: Reads) -> str | None:
    """Why a cited line misstates what the owner wrote, if it does."""
    ids = list(dict.fromkeys(ID_RE.findall(line)))
    owned = [i for i in ids if i in reads.owner]
    texts = [normalise(reads.owner[i]) for i in owned]
    unread = [i for i in ids if i not in reads.ids]
    found = quotes(line)
    if not found:
        if not owned or not marker(without_ids(line)):
            return None
        return (
            f"it cites owner message {', '.join(owned)} but quotes none of its "
            "words, so the line reads as the owner's words when it is a paraphrase"
        )
    for quote in found:
        if any(in_message(quote, text) for text in texts):
            continue
        shown = excerpt(quote)
        if unread:
            return (
                f"「{shown}」 cannot be checked: {unread[0]} was not read in this "
                "session; read it first"
            )
        if not owned:
            return (
                f"「{shown}」 is not the owner's words: {ids[0]} is not the "
                "owner's message (Claude or an agent wrote it, such as a card "
                "or its option label)"
            )
        return (
            f"「{shown}」 does not appear in owner message {', '.join(owned)} "
            f"(a quote needs {OWNER_QUOTE_MIN}+ characters, or the whole message)"
        )
    return None


def key(line: str) -> str:
    """A line without whitespace, URLs and markdown emphasis. Any other change,
    a word, an id or a symbol such as ✗ to ✓, makes a different line."""
    return EMPHASIS_RE.sub("", URL_RE.sub("", line))


def added(
    new: str, old: str, known: set[str] | frozenset[str] = frozenset()
) -> list[tuple[int, str]]:
    """Lines of `new` whose key is in neither `old` nor `known`."""
    before = {key(line) for line in old.splitlines()} | set(known)
    return [
        (n, line)
        for n, line in enumerate(new.splitlines(), 1)
        if line.strip() and key(line) not in before
    ]


def existing(path: str) -> str:
    with contextlib.suppress(OSError):
        return Path(path).read_text(encoding="utf-8", errors="replace")
    return ""


def prose(tool_input: dict[str, Any]) -> bool:
    return Path(str(tool_input.get("file_path", ""))).suffix.lower() in PROSE_SUFFIXES


def message_tool(name: str) -> bool:
    return name.startswith("mcp__") and name.rsplit("__", 1)[-1] in MESSAGE_FIELDS


def edited(path: str, edits: list[Any]) -> list[tuple[int, str]]:
    """Apply the edits to the file and return the lines the result adds. An
    edit whose old text is not in the file is checked on its own."""
    before = existing(path)
    after = before
    loose: list[tuple[int, str]] = []
    for edit in edits:
        if not isinstance(edit, dict):
            continue
        old = str(edit.get("old_string", ""))
        new = str(edit.get("new_string", ""))
        if old and old in after:
            after = after.replace(old, new, -1 if edit.get("replace_all") else 1)
        else:
            loose += added(new, old)
    return added(after, before) + loose


def new_lines(
    name: str, tool_input: dict[str, Any], known: set[str]
) -> list[tuple[int, str]]:
    short = name.rsplit("__", 1)[-1]
    if MEMORY_RE.match(name):
        if short == "memory_str_replace":
            return added(
                str(tool_input.get("new_str", "")),
                str(tool_input.get("old_str", "")),
                known,
            )
        return added(str(tool_input.get("content", "")), "", known)
    if message_tool(name):
        return added(str(tool_input.get(MESSAGE_FIELDS[short], "")), "")
    if name not in ("Edit", "Write", "MultiEdit") or not prose(tool_input):
        return []
    path = str(tool_input.get("file_path", ""))
    if name == "Write":
        return added(str(tool_input.get("content", "")), existing(path))
    edits = tool_input.get("edits") if name == "MultiEdit" else [tool_input]
    return edited(path, edits if isinstance(edits, list) else [])


def memory_lines(transcript: Path) -> set[str]:
    """The keys of lines this session read with memory_read. Writing one back
    to memory restates a stored record; `audit` lists such records."""
    names: dict[str, str] = {}
    lines: set[str] = set()
    for entry in transcript_entries(transcript_files(transcript)):
        message = entry.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        for item in content if isinstance(content, list) else []:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "tool_use":
                names[str(item.get("id"))] = str(item.get("name"))
            elif item.get("type") == "tool_result" and MEMORY_READ_RE.match(
                names.get(str(item.get("tool_use_id")), "")
            ):
                text = result_text(item.get("content"))
                lines.update(key(line) for line in text.splitlines())
    lines.discard("")
    return lines


def excerpt(line: str) -> str:
    text = " ".join(line.split())
    return text if len(text) <= EXCERPT else text[: EXCERPT - 3] + "..."


def pre_tool(payload: dict[str, Any]) -> dict[str, Any] | None:
    tool_input = payload.get("tool_input")
    transcript = transcript_path(payload)
    if not isinstance(tool_input, dict) or not transcript.is_file():
        return None
    name = str(payload.get("tool_name", ""))
    known = memory_lines(transcript) if MEMORY_RE.match(name) else set()
    lines = [
        (n, fixed)
        for n, line in new_lines(name, tool_input, known)
        if cited(fixed := ids_fixed(line))
    ]
    if not lines:
        return None
    reads = session_reads(transcript)
    reasons = []
    for n, line in lines:
        why = problem(line, reads)
        if why:
            reasons.append(f"line {n} 「{excerpt(line)}」: {why}.")
    if not reasons:
        return None
    return deny(
        "A line that cites an owner message must quote the owner's own words "
        "from it.\n" + "\n".join(reasons) + "\n" + HOW
    )


def run_hook(stdin_text: str) -> str:
    try:
        output = pre_tool(json.loads(stdin_text))
    except Exception:  # noqa: BLE001
        return ""
    return json.dumps(output) if output else ""


def missing(line: str) -> str | None:
    parts = [
        "an owner message id" if not ID_RE.search(line) else "",
        "a quote" if not quotes(line) else "",
    ]
    shown = [p for p in parts if p]
    return " and ".join(shown) if shown else None


def audit(files: list[str], strict: bool, stats: bool) -> int:
    found = mentions = matched = 0
    for path in files:
        for n, line in enumerate(existing(path).splitlines(), 1):
            name = marker(line) if MENTION_RE.search(line) else None
            mentions += bool(MENTION_RE.search(line))
            matched += bool(name)
            lacking = missing(line) if name else None
            if lacking:
                found += 1
                print(
                    f"{path}:{n}: states an owner decision ({name}) without {lacking}"
                )
    print(f"{found} owner claim line(s) without an owner message id or quote")
    if stats:
        share = f"{100 * matched / mentions:.0f}%" if mentions else "n/a"
        print(
            f"{mentions} line(s) mention the owner; {matched} match a marker ({share})"
        )
    return 1 if strict and found else 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="owner_words.py")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("pre-tool")
    check = sub.add_parser("audit")
    check.add_argument("--strict", action="store_true")
    check.add_argument("--stats", action="store_true")
    check.add_argument("files", nargs="+")
    args = parser.parse_args(argv[1:])
    if args.command == "pre-tool":
        output = run_hook(sys.stdin.read())
        if output:
            print(output)
        return 0
    return audit(args.files, args.strict, args.stats)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
