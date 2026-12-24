"""What a claude.ai project session may not write in the owner's name, or at all.

coordinator_check.py calls this before a post, a card, a thread start, a memory
write or a file edit, in the coordinator, in threads and in subagents alike.

claim  A line that gives the owner's decision as its source (オーナー判断,
       オーナーが...決めた, "owner decided") carries the id of the owner's
       message (cmsg_...) and words quoted from it, and the quote is in that
       message as this session read it. A pick on a decision card is written
       カード cmsg_... 「label」; there only the card's id is looked for. A
       file or note may keep old lines it had, reworded too, but not gain one.
       Past failure: 2026-12-24, nine in ten such lines in one project lacked
       the id or the quote, though its instructions had asked for both since
       2026-12-16. Moved here from that project's own hook, which reached
       neither the coordinator nor any other project.
words  A project's own list of wordings the owner does not want, such as
       internal ids of its articles, in the shared folder's
       `coordinator-checks/held-words.json`:
       [{"pattern": "<regex>", "say": "<what to write instead>"}].
       Link targets, URLs, paths and code are not read.

Not seen: a claim in other words, a file a shell command writes, a file under
/tmp or a tests folder. A list that cannot be read holds nothing.
"""

from __future__ import annotations

import difflib
import json
import re
import unicodedata
from collections.abc import Iterator
from pathlib import Path
from typing import Any

POST = re.compile(
    r"^mcp__hearthbot__(?:post_message|edit_message|request_decision|ask_decision"
    r"|post_widget|start_thread)$"
)
MEMORY = re.compile(r"^mcp__memory__memory_(?:write|append|str_replace)$")
READERS = re.compile(
    r"^mcp__(?:hearthbot__read_(?:thread|messages_by_id|project_chat)"
    r"|memory__memory_read)$"
)
FILES = (".md", ".toml", ".py", ".json", ".yml", ".yaml")
UNCHECKED = re.compile(r"^/tmp/|(?:^|/)tests?/")
# Only a claim's own forms: the word closed by a mark, a date or the line's end.
# オーナーの判断を仰ぐ or オーナーが決めた時刻 is the process, not a claim.
END = r"(?=\s*(?:で(?![はもな])|[、。,.）)（(「:：;]|20\d\d|cmsg_|によ[りっる]|$))"
CLAIM = re.compile(
    rf"オーナーの?(?:判断|決定|指示|承認|指定){END}"
    r"|オーナー[はが][^。、\n]{0,30}?(?:決め|選び|選ん)(?:た|だ|ました)"
    r"(?=\s*(?:[、。,.）)（(「:：;]|20\d\d|cmsg_|ので|ため|とおり|通り|こと|$))"
    rf"|\b[Oo]wner(?:'s)? decision{END}|\b[Oo]wner decided\b"
    r"|\bOWNER (?:STANDING )?(?:RULE|DECISION)\b",
    re.M,
)
# A question or thanks about a decision is talk, not a source.
TALK = re.compile(r"ありがとう|か[。?？]?\s*$|[?？]\s*$")
MESSAGE = re.compile(r"\bcmsg_\w{20,}")
QUOTE = re.compile(r"「([^」]{2,})")
# A quote right after an id is what that message is said to say.
SAID = re.compile(r"\b(cmsg_\w{20,})\W{0,3}?「([^」]{2,})")
CARD = re.compile(r"(?:カード|\bcard)\W{0,3}(cmsg_\w{20,})", re.I)
FILLER = re.compile(r"20\d\d-\d\d-\d\d|\W")
SHORT = 4  # a shorter quote, such as OK, must be the whole message
SAME = 0.6  # how alike a reworded claim is to the one it replaces
WRAPPED = 2  # lines a claim may run on to
# Parts of a call the owner never reads as words.
UNREAD = re.compile(r"_ids?$|^(?:ref|kind|update_type|path|emoji|widget_code)$")
TARGETS = re.compile(
    r"\]\([^)\s]*\)|https?://[!-~]+|```.*?```|`[^`\n]*`"
    r"|(?:[A-Za-z0-9_.~-]*/){2,}[A-Za-z0-9_.-]*"
    r"|[A-Za-z0-9_.-]+/[A-Za-z0-9_-]+\.[a-z]{2,4}\b",
    re.S,
)
KEPT = {"said": 300, "ids": 3000, "notes": 500}
WORDS = 5000
HOW = (
    "These lines say the owner decided something, and do not show it:\n{lines}\n"
    "Put the owner's message id (cmsg_...) and their own words in 「」 on the line; "
    "in a post the id goes in a link, 「their words」（[発言](#cmsg_...)）. A message "
    "this session has not read: read it first with read_messages_by_id. If the "
    "owner did not say it, write Claude 案 instead. In a public repository, state "
    "the rule and its reason without naming the owner."
)


def squash(text: str) -> str:
    return "".join(text.split())


def prose(value: object, key: str = "") -> Iterator[str]:
    """The strings of a tool input that the owner reads."""
    if UNREAD.search(key):
        return
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for name, item in value.items():
            yield from prose(item, str(name))
    elif isinstance(value, list):
        for item in value:
            yield from prose(item, key)


def unsourced(claim: str) -> bool:
    return not (MESSAGE.search(claim) and QUOTE.search(claim))


def claims(text: str) -> list[str]:
    """Each line that claims, with the lines it wraps to when its source is there."""
    lines = text.splitlines()
    found = []
    for at, line in enumerate(lines):
        if not CLAIM.search(line) or TALK.search(line):
            continue
        whole = line
        for more in lines[at + 1 : at + 1 + WRAPPED]:
            if not unsourced(whole) or not more.strip() or CLAIM.search(more):
                break
            whole += "\n" + more
        found.append(line if unsourced(whole) else whole)
    return found


def alike(one: str, other: str) -> bool:
    bare = [FILLER.sub("", CLAIM.sub("", text)) for text in (one, other)]
    matcher = difflib.SequenceMatcher(None, bare[0], bare[1], autojunk=False)
    return matcher.ratio() >= SAME


def gained(old: list[str], new: list[str]) -> list[str]:
    """Claims in new that are neither in old nor a rewording of one that is gone."""
    has = {squash(claim) for claim in new}
    known = {squash(claim) for claim in old}
    gone = [claim for claim in old if squash(claim) not in has]
    fresh = []
    for claim in new:
        if squash(claim) in known:
            continue
        before = next((g for g in gone if alike(g, claim)), None)
        if before is None:
            fresh.append(claim)
        else:
            gone.remove(before)
    return fresh


def problem(claim: str, said: dict[str, str], ids: set[str]) -> str | None:
    """Why a claim does not hold against what this session read, or None."""
    if unsourced(claim):
        return "no message id with the owner's words"
    # A card is Claude's own message, so an owner message called one is not one.
    cards = [card for card in CARD.findall(claim) if card not in said]
    if missing := [card for card in cards if card not in ids]:
        return f"the card {missing[0]} was not read in this session"
    named_ids = [found for found in MESSAGE.findall(claim) if found not in cards]
    if not named_ids:
        return None
    read = [said[i] for i in named_ids if i in said]
    if not read:
        return f"{named_ids[0]} is not an owner message this session read"
    named = [squash(q) for at, q in SAID.findall(claim) if at not in cards]
    quotes = named or [squash(quote) for quote in QUOTE.findall(claim)]
    held = [any(q in b and (len(q) >= SHORT or q == b) for b in read) for q in quotes]
    if all(held) if named else any(held):
        return None
    return "the quote is not in the message it names"


def note(state: dict[str, Any], messages: list[dict[str, str]], shown: str) -> None:
    """Keep what the session was shown, to compare a later claim with."""
    said = dict(state.get("said") or {})
    for message in messages:
        if message["id"]:
            said[message["id"]] = squash(message["text"])[:WORDS]
    state["said"] = dict(list(said.items())[-KEPT["said"] :])
    ids = dict.fromkeys([*(state.get("ids") or []), *MESSAGE.findall(shown)])
    state["ids"] = list(ids)[-KEPT["ids"] :]


def note_memory(state: dict[str, Any], shown: str) -> None:
    """The claims a memory note already had, which a rewrite of it may keep."""
    had = [*(state.get("notes") or []), *claims(shown)]
    state["notes"] = list(dict.fromkeys(had))[-KEPT["notes"] :]


def change(tool: str, given: dict[str, Any], state: dict[str, Any]) -> tuple[Any, Any]:
    """The claims before and after what this call writes."""
    if POST.match(tool):
        return [], claims("\n\n".join(prose(given)))
    if MEMORY.match(tool):
        old = [*(state.get("notes") or []), *claims(str(given.get("old_str") or ""))]
        return old, claims(str(given.get("new_str") or given.get("content") or ""))
    path = str(given.get("file_path") or "")
    if not path.endswith(FILES) or UNCHECKED.search(path):
        return [], []
    if tool == "Edit":
        new = claims(str(given.get("new_string") or ""))
        return claims(str(given.get("old_string") or "")), new
    if tool == "Write":
        new = claims(str(given.get("content") or ""))
        file = Path(path)
        old_text = file.read_text("utf-8") if new and file.is_file() else ""
        return claims(old_text), new
    return [], []


def check_claims(tool: str, given: dict[str, Any], state: dict[str, Any]) -> str | None:
    old, new = change(tool, given, state)
    said, ids = dict(state.get("said") or {}), set(state.get("ids") or [])
    lines = [
        f"- {claim.strip()[:120]}\n  {why}"
        for claim in gained(old, new)
        if (why := problem(claim, said, ids))
    ]
    return HOW.format(lines="\n".join(lines)) if lines else None


def check_words(tool: str, given: dict[str, Any], shared: Path) -> str | None:
    """Hold a wording the project listed as one the owner does not want."""
    if not POST.match(tool):
        return None
    try:
        path = shared / "coordinator-checks" / "held-words.json"
        listed = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None
    read = {k: v for k, v in given.items() if k != "instructions"}
    text = unicodedata.normalize("NFKC", TARGETS.sub(" ", "\n".join(prose(read))))
    found = []
    for entry in listed if isinstance(listed, list) else []:
        try:
            match = re.search(entry["pattern"], text)
            say = str(entry["say"])
        except (re.error, KeyError, TypeError):
            continue
        if match:
            found.append(f"- {match.group(0)}: {say}")
    if not found:
        return None
    return (
        "This project lists wordings its owner does not want "
        "(coordinator-checks/held-words.json). Reword and send again:\n"
        + "\n".join(found)
    )
