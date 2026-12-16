"""Owner words: a new line that says the owner decided, chose, said or wants
something must carry the owner's own words, so Claude's proposal is never
stored or passed on as the owner's decision.

A claim line passes when it starts as Claude's proposal (「Claude 案」,
"Claude proposal" before any owner marker), or when it names an owner message
id (cmsg_...) and quotes words that appear in that message. Owner texts come
only from this session's transcript (`goal_gate.session_reads`): a message must
have been read first. In a terminal session, whose prompts have no ids, a
verbatim quote of an owner prompt is enough. Without a transcript only the
format (an id and a quote) is checked.

The markers name past decisions only: "the owner decided", a line-start
"Owner chose", "owner rule:", 「オーナー判断」, 「オーナーが決めた」. A
process line ("merge after the owner's approval", "if the owner asked",
「オーナーの承認後に」, 「物件のオーナーが」) is not a claim.

A line is not new when its words (ignoring whitespace, punctuation, markdown,
URLs and message ids) match a line it replaces, or, for memory and file
writes, a line this session read with memory_read or Read.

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
    parse_asks,
    relay_rows,
    result_text,
    session_reads,
    transcript_entries,
    user_prompts,
)
from pstack_usage import transcript_files

VERB = (
    r"(?:(?:has|had|have)\s+)?(?:also\s+|already\s+)?(?:decided|chose|chosen|"
    r"picked|selected|told|said|asked|approved|agreed|confirmed|requested|"
    r"instructed|rejected|wanted|preferred|ok'?d|okayed|signed\s+off)\b"
)
LINE_START = r"^[\W\d_]*"
SENTENCE_START = r"(?:^|[.!?;:]\s+)[\W\d_]*"
JA_OWNER = r"(?<!の)オーナー"
JA_WAIT = (
    r"(?!\s*(?:を待|待ち|が要|が必要|を求め|を取|を仰|を得|なし|のない|がない|"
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
        r"\bowner(?:'s)?\s+(?:rule|decision|choice)\s*(?:[:：(（]|\d{4}-)",
    ),
    ("per the owner", r"\bper\s+the\s+owner\b|\bowner-(?:approved|decided)\b"),
    (
        "Owner <date>",
        rf"\bowner\s*\(?\s*\d{{4}}-\d{{2}}-\d{{2}}|{JA_OWNER}\s*[（(]?\s*\d{{4}}-\d{{2}}-\d{{2}}",
    ),
    ("(owner, ...)", r"\(owner\b\s*[,)]"),
    (
        "... by the owner",
        r"\b(?:decided|chosen|approved|requested|agreed|confirmed|ok'?d)\s+by\s+"
        r"the\s+owner\b",
    ),
    (
        "オーナーの判断",
        rf"{JA_OWNER}(?:判断|決定){JA_WAIT}|"
        rf"{JA_OWNER}の\s*(?:判断|決定|指示)\s*(?:で|どおり|通り|により|による|に従|に基づ)|"
        rf"{JA_OWNER}の\s*(?:OK|承認|了承)\s*済",
    ),
    (
        "オーナーが決めた",
        rf"{JA_OWNER}が\s*(?:決め|選ん|指示し|言っ|OK\s*し|承認し|了承し|求め|"
        rf"頼ん|決定し|望ん){JA_PAST}",
    ),
    (
        "オーナーは…決めた",
        rf"{JA_OWNER}(?:は|から)[^。！？!?\n]*?(?:決め|選ん|選び|言われ|言っ|言い|"
        rf"指示され|指示し|頼まれ|承認し|了承し|OK\s*し){JA_PAST}",
    ),
    ("オーナーより", rf"{JA_OWNER}より"),
    ("決めていただいた", r"(?:決めて|選んで|ご指示|指示して)いただ(?:いた|きました)"),
    ("オーナー「...」", rf"{JA_OWNER}(?:は|が|の言葉)?\s*[:：]?\s*「"),
)
MARKER_RES = tuple(
    (name, re.compile(pattern, re.I | re.M)) for name, pattern in MARKERS
)
NOT_A_CLAIM = re.compile(
    r"\b(?:if|when|once|unless|until|before|after|what|whatever|whether|be)\W*$",
    re.I,
)
PROPOSAL_RE = re.compile(r"Claude\s*案|Claude(?:'s)?\s+proposal", re.I)
ID_RE = re.compile(r"cmsg_[A-Za-z0-9]+")
URL_RE = re.compile(r"https?://\S+")
QUOTE_RE = re.compile(r"「([^「」]+)」|\"([^\"]+)\"")
MENTION_RE = re.compile(r"owner|オーナー", re.I)
MEMORY_RE = re.compile(r"^mcp__.*memory_(write|append|str_replace)$")
MEMORY_READ_RE = re.compile(r"^mcp__.*memory_read$")
READ_PREFIX_RE = re.compile(r"^\s*\d+(?:\t|→)")
PROSE_SUFFIXES = {".md", ".markdown", ".txt", ".rst"}
OWNER_QUOTE_MIN = 8
MESSAGE_FIELDS = {
    "message_thread": "text",
    "message_coordinator": "text",
    "send_message": "message",
}
EXCERPT = 80
HOW = (
    "Read the owner's message with read_messages_by_id, then put its id "
    "(cmsg_...) and the owner's words copied verbatim in 「...」 on the same "
    "line (in a terminal session, a verbatim quote of the owner's prompt is "
    "enough). If the line is Claude's own proposal (a card option the owner "
    "picked counts), start it with 「Claude 案」. If the line only describes a "
    "process (such as asking the owner first), write it without saying what "
    "the owner decided; never label a line Claude 案 that is not Claude's "
    "proposal."
)


def claims(line: str) -> list[tuple[int, str]]:
    return [
        (m.start(), name)
        for name, pattern in MARKER_RES
        for m in pattern.finditer(line)
        if not NOT_A_CLAIM.search(line[: m.start()])
    ]


def marker(line: str) -> str | None:
    found = claims(line)
    if not found:
        return None
    proposal = PROPOSAL_RE.search(line)
    if proposal and proposal.start() <= min(pos for pos, _ in found):
        return None
    return found[0][1]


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


def quoted_in(line: str, texts: list[str]) -> bool:
    shown_texts = [normalise(t) for t in texts]
    for q in quotes(line):
        shown = normalise(q)
        long_enough = len("".join(shown.split())) >= OWNER_QUOTE_MIN
        if any(shown in t and (long_enough or shown == t) for t in shown_texts):
            return True
    return False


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
    if quoted_in(line, [reads.owner[i] for i in owned]):
        return None
    return (
        f"no quote on the line of {OWNER_QUOTE_MIN}+ characters (or the whole "
        f"message) appears in owner message {', '.join(owned)}"
    )


def problem(
    line: str, reads: Reads | None, prompts: list[str] | None = None
) -> str | None:
    name = marker(line)
    if name is None:
        return None
    if prompts and quoted_in(line, prompts):
        return None
    lacking = missing(line)
    if lacking:
        return f"states an owner decision ({name}) without {lacking}"
    return unverified(line, reads) if reads is not None else None


def same_text(line: str) -> str:
    """A line's words without whitespace, punctuation, markdown, URLs and
    message ids: two lines with the same value say the same thing."""
    bare = ID_RE.sub("", URL_RE.sub("", line))
    return "".join(c for c in bare if c.isalnum())


def added(
    new: str, old: str, known: set[str] | frozenset[str] = frozenset()
) -> list[tuple[int, str]]:
    """Lines `new` adds beyond `old` and `known` (the `same_text` of lines
    read this session). Fixing punctuation, a URL or an id keeps a line."""
    before = {same_text(line) for line in old.splitlines()} | set(known)
    return [
        (n, line)
        for n, line in enumerate(new.splitlines(), 1)
        if line.strip() and same_text(line) not in before
    ]


def existing(path: str) -> str:
    with contextlib.suppress(OSError):
        return Path(path).read_text(encoding="utf-8", errors="replace")
    return ""


def prose(tool_input: dict[str, Any]) -> bool:
    return Path(str(tool_input.get("file_path", ""))).suffix.lower() in PROSE_SUFFIXES


def message_tool(name: str) -> bool:
    return name.startswith("mcp__") and name.rsplit("__", 1)[-1] in MESSAGE_FIELDS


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
    if name in ("Edit", "Write", "MultiEdit") and not prose(tool_input):
        return []
    if name == "Edit":
        return added(
            str(tool_input.get("new_string", "")),
            str(tool_input.get("old_string", "")),
            known,
        )
    if name == "MultiEdit":
        edits = tool_input.get("edits")
        return [
            line
            for edit in (edits if isinstance(edits, list) else [])
            if isinstance(edit, dict)
            for line in added(
                str(edit.get("new_string", "")), str(edit.get("old_string", "")), known
            )
        ]
    if name == "Write":
        path = str(tool_input.get("file_path", ""))
        return added(str(tool_input.get("content", "")), existing(path), known)
    if message_tool(name):
        return added(str(tool_input.get(MESSAGE_FIELDS[short], "")), "")
    return []


def read_lines(transcript: Path) -> set[str]:
    """The `same_text` of lines this session read with memory_read or Read.
    Writing one again to memory or a file passes on an existing record and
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
                continue
            if item.get("type") != "tool_result":
                continue
            tool = names.get(str(item.get("tool_use_id")), "")
            text = result_text(item.get("content"))
            if tool == "Read":
                text = "\n".join(
                    READ_PREFIX_RE.sub("", line, count=1) for line in text.splitlines()
                )
            elif not MEMORY_READ_RE.match(tool):
                continue
            lines.update(same_text(line) for line in text.splitlines())
    lines.discard("")
    return lines


def terminal_prompts(transcript: Path) -> list[str]:
    """The owner's prompts in a terminal session, which have no message ids.
    Empty in a project session."""
    if relay_rows(transcript):
        return []
    asks = [a for text, at in user_prompts(transcript) for a in parse_asks(text, at)]
    if any(a["source"] != "terminal" for a in asks):
        return []
    return [str(a["text"]) for a in asks]


def excerpt(line: str) -> str:
    text = " ".join(line.split())
    return text if len(text) <= EXCERPT else text[: EXCERPT - 3] + "..."


def pre_tool(payload: dict[str, Any]) -> dict[str, Any] | None:
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return None
    name = str(payload.get("tool_name", ""))
    transcript = transcript_path(payload)
    found = transcript.is_file()
    known = read_lines(transcript) if found and not message_tool(name) else set()
    lines = [
        (n, line) for n, line in new_lines(name, tool_input, known) if marker(line)
    ]
    if not lines:
        return None
    reads = session_reads(transcript) if found else None
    prompts = terminal_prompts(transcript) if found else []
    reasons = []
    for n, line in lines:
        why = problem(line, reads, prompts)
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
