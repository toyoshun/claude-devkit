"""Owner words: a new line that says the owner decided, chose, said or wants
something must carry the owner's own words, so Claude's proposal is never
stored or passed on as the owner's decision.

A claim line passes when it is labelled as Claude's proposal (「Claude 案」,
"Claude proposal"), or when it names an owner message id (cmsg_...) and quotes
words that appear in that message. Owner texts come only from this session's
transcript (`goal_gate.session_reads`): a message must have been read first.

`pre-tool`: PreToolUse hook on memory writes, file edits and messages to other
threads. It checks only the lines a call adds and never stops the session on
its own error.
`audit FILE...`: lists claim lines in existing files that have no id or quote
(format only, no transcript). `--stats` counts lines that mention the owner
and how many match a marker, to measure what the markers miss.

Stdlib only and 3.9-safe, because the hooks run under the system python3.
"""

from __future__ import annotations

import argparse
import contextlib
import difflib
import json
import re
import sys
from pathlib import Path
from typing import Any

from call_log import transcript_path
from goal_gate import (
    QUOTE_MIN,
    Reads,
    deny,
    normalise,
    result_text,
    session_reads,
    transcript_entries,
)
from pstack_usage import transcript_files

MARKERS = (
    (
        "owner + a decision word",
        r"\bowner(?:'s)?\s+(?:rule|decision|decided|chose|chosen|choice|said|"
        r"asked|wants|wanted|approved|ok'?d|okayed|agreed|confirmed|requested|"
        r"instructed|preferred|prefers|approval|decisions)\b",
    ),
    ("per the owner", r"\bper\s+the\s+owner\b|\bowner[- ](?:approved|decided)\b"),
    ("Owner: ...", r"^\W*owner\s*[:：]"),
    (
        "Owner <date>",
        r"\bowner\s*\(?\s*\d{4}-\d{2}-\d{2}|オーナー\s*[（(]?\s*\d{4}-\d{2}-\d{2}",
    ),
    ("(owner, ...)", r"\(owner\b\s*[,)]"),
    (
        "... by the owner",
        r"\b(?:decided|chosen|approved|requested|agreed|confirmed|ok'?d)\s+by\s+"
        r"the\s+owner\b",
    ),
    (
        "オーナーの判断",
        r"オーナーの?\s*(?:判断|決定|指示|選択|方針|OK|了承|承認|希望|要望|意向|"
        r"確認済|指定)(?!\s*(?:を待|待ち|が要|が必要|を求め|を取|を仰|を得|なし|"
        r"のない|がない|まで|の前|が出))",
    ),
    (
        "オーナーが決めた",
        r"オーナーが(?:決め|決定|選|指示|言っ|OK|了承|承認|望ん|求め)",
    ),
    ("オーナーより", r"オーナーより"),
    ("決めていただいた", r"(?:決めて|選んで|ご指示|指示して)いただ"),
    ("オーナー「...」", r"オーナー(?:は|が|の言葉)?\s*[:：]?\s*「"),
)
MARKER_RES = tuple((name, re.compile(pattern, re.I)) for name, pattern in MARKERS)
PROPOSAL_RE = re.compile(r"Claude\s*案|Claude(?:'s)?\s+proposal", re.I)
ID_RE = re.compile(r"cmsg_[A-Za-z0-9]+")
QUOTE_RE = re.compile(r"「([^「」]+)」|\"([^\"]+)\"")
MENTION_RE = re.compile(r"owner|オーナー", re.I)
MEMORY_RE = re.compile(r"^mcp__.*memory_(write|append|str_replace)$")
MEMORY_READ_RE = re.compile(r"^mcp__.*memory_read$")
PROSE_SUFFIXES = {".md", ".markdown", ".txt", ".rst"}
OWNER_QUOTE_MIN = 8
SAME_LINE = 0.9
MESSAGE_FIELDS = {
    "message_thread": "text",
    "message_coordinator": "text",
    "send_message": "message",
}
EXCERPT = 80
HOW = (
    "Read the owner's message with read_messages_by_id, then put its id "
    "(cmsg_...) and the owner's words copied verbatim in 「...」 on the same "
    "line. If the line is Claude's own proposal (a card option the owner "
    "picked counts), label it 「Claude 案」. If the line only describes a "
    "process (such as asking the owner first), write it without saying what "
    "the owner decided; never label a line Claude 案 that is not Claude's "
    "proposal."
)


def marker(line: str) -> str | None:
    if PROPOSAL_RE.search(line):
        return None
    for name, pattern in MARKER_RES:
        if pattern.search(line):
            return name
    return None


def quotes(line: str) -> list[str]:
    found = [a or b for a, b in QUOTE_RE.findall(line)]
    return [q for q in found if len("".join(q.split())) >= QUOTE_MIN]


def missing(line: str) -> str | None:
    parts = [
        "an owner message id" if not ID_RE.search(line) else "",
        f"a quote of {QUOTE_MIN}+ characters" if not quotes(line) else "",
    ]
    shown = [p for p in parts if p]
    return " and ".join(shown) if shown else None


def unverified(line: str, reads: Reads) -> str | None:
    """Why the claim's quote is not shown to be the owner's words, if not."""
    ids = list(dict.fromkeys(ID_RE.findall(line)))
    owned = [i for i in ids if i in reads.owner]
    if not owned:
        unread = [i for i in ids if i not in reads.ids]
        if unread:
            return (
                f"{unread[0]} was not read in this session, so its words cannot "
                "be checked"
            )
        return (
            f"{ids[0]} is not the owner's message (Claude or an agent wrote it, "
            "such as a card or its option label)"
        )
    texts = [normalise(reads.owner[i]) for i in owned]
    for q in quotes(line):
        shown = normalise(q)
        long_enough = len("".join(shown.split())) >= OWNER_QUOTE_MIN
        if any(shown in t and (long_enough or shown == t) for t in texts):
            return None
    return (
        f"no quote on the line of {OWNER_QUOTE_MIN}+ characters (or the whole "
        f"message) appears in owner message {', '.join(owned)}"
    )


def problem(line: str, reads: Reads | None) -> str | None:
    name = marker(line)
    if name is None:
        return None
    lacking = missing(line)
    if lacking:
        return f"states an owner decision ({name}) without {lacking}"
    return unverified(line, reads) if reads is not None else None


def added(new: str, old: str) -> list[tuple[int, str]]:
    """Lines `new` adds to `old`. A line close to an old claim line (a typo
    fix, a reworded link) keeps that line's attribution and is not new."""
    before = {line.strip() for line in old.splitlines()}
    old_claims = [line for line in before if marker(line)]
    return [
        (n, line)
        for n, line in enumerate(new.splitlines(), 1)
        if line.strip()
        and line.strip() not in before
        and not any(
            difflib.SequenceMatcher(None, line.strip(), o).ratio() >= SAME_LINE
            for o in old_claims
        )
    ]


def existing(path: str) -> str:
    with contextlib.suppress(OSError):
        return Path(path).read_text(encoding="utf-8", errors="replace")
    return ""


def prose(tool_input: dict[str, Any]) -> bool:
    return Path(str(tool_input.get("file_path", ""))).suffix.lower() in PROSE_SUFFIXES


def in_repo(path: str) -> bool:
    folder = Path(path).resolve().parent
    return any((p / ".git").exists() for p in (folder, *folder.parents))


def copies_records(name: str, tool_input: dict[str, Any]) -> bool:
    """Tools where a line read from memory may be written again: memory itself,
    and files outside any repository (an export). Not repository files or
    messages to other threads, where an old claim would spread."""
    if MEMORY_RE.match(name):
        return True
    path = str(tool_input.get("file_path", ""))
    return name in ("Write", "Edit", "MultiEdit") and bool(path) and not in_repo(path)


def new_lines(name: str, tool_input: dict[str, Any]) -> list[tuple[int, str]]:
    short = name.rsplit("__", 1)[-1]
    if MEMORY_RE.match(name):
        if short == "memory_str_replace":
            return added(
                str(tool_input.get("new_str", "")), str(tool_input.get("old_str", ""))
            )
        return added(str(tool_input.get("content", "")), "")
    if name in ("Edit", "Write", "MultiEdit") and not prose(tool_input):
        return []
    if name == "Edit":
        return added(
            str(tool_input.get("new_string", "")), str(tool_input.get("old_string", ""))
        )
    if name == "MultiEdit":
        edits = tool_input.get("edits")
        return [
            line
            for edit in (edits if isinstance(edits, list) else [])
            if isinstance(edit, dict)
            for line in added(
                str(edit.get("new_string", "")), str(edit.get("old_string", ""))
            )
        ]
    if name == "Write":
        path = str(tool_input.get("file_path", ""))
        return added(str(tool_input.get("content", "")), existing(path))
    if name.startswith("mcp__") and short in MESSAGE_FIELDS:
        return added(str(tool_input.get(MESSAGE_FIELDS[short], "")), "")
    return []


def stored_lines(transcript: Path) -> set[str]:
    """Lines this session read from project memory. Writing one again (a
    rewrite, a move between documents, an export) passes on an old record and
    makes no new claim; `audit` lists such records."""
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
                lines.update(line.strip() for line in text.splitlines())
    lines.discard("")
    return lines


def excerpt(line: str) -> str:
    text = " ".join(line.split())
    return text if len(text) <= EXCERPT else text[: EXCERPT - 3] + "..."


def pre_tool(payload: dict[str, Any]) -> dict[str, Any] | None:
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return None
    claims = [
        (n, line)
        for n, line in new_lines(str(payload.get("tool_name", "")), tool_input)
        if marker(line)
    ]
    if not claims:
        return None
    transcript = transcript_path(payload)
    if not transcript.is_file():
        return None
    if copies_records(str(payload.get("tool_name", "")), tool_input):
        stored = stored_lines(transcript)
        claims = [(n, line) for n, line in claims if line.strip() not in stored]
    if not claims:
        return None
    reads = session_reads(transcript)
    reasons = []
    for n, line in claims:
        why = problem(line, reads)
        if why:
            reasons.append(f"line {n} 「{excerpt(line)}」: {why}.")
    if not reasons:
        return None
    return deny(
        "A line that says the owner decided something must show the owner's "
        "own words.\n" + "\n".join(reasons) + "\n" + HOW
    )


def run_hook(stdin_text: str) -> str:
    try:
        output = pre_tool(json.loads(stdin_text))
    except Exception:  # noqa: BLE001
        return ""
    return json.dumps(output, ensure_ascii=False) if output else ""


def audit(files: list[str], strict: bool, stats: bool) -> int:
    found = mentions = matched = 0
    for path in files:
        for n, line in enumerate(existing(path).splitlines(), 1):
            mentions += bool(MENTION_RE.search(line))
            matched += bool(MENTION_RE.search(line) and marker(line))
            why = problem(line, None)
            if why:
                found += 1
                print(f"{path}:{n}: {why}")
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
