"""What a claude.ai project session may not write in the owner's name, or at all.

coordinator_check.py calls this before a post, a card, a thread start, a memory
write or a file edit, in the coordinator, in threads and in subagents alike.

claim  A line that gives the owner's decision as its source (オーナー判断,
       オーナーが...決めた, "owner decided") carries the id of the owner's
       message (cmsg_...) and words quoted from it, and the quote is in that
       message as this session read it. A pick on a decision card is written
       カード cmsg_... 「label」; there only the card's id is looked for. A
       file or note may keep old lines it had, reworded or moved from another
       file of its repository, but not gain one.
       Past failure: 2026-12-24, nine in ten such lines in one project lacked
       the id or the quote, though its instructions had asked for both since
       2026-12-16. Moved here from that project's own hook, which reached
       neither the coordinator nor any other project.
words  A project's own list of wordings the owner does not want, such as
       internal ids of its articles, in the shared folder's
       `coordinator-checks/held-words.json`:
       [{"pattern": "<regex>", "say": "<what to write instead>"}].
       Link targets, URLs, paths and code are not read, but one plain word in
       backticks is.

Not seen: a claim in other words, a file a shell command writes, a file under
/tmp or a tests folder. A list that cannot be read holds nothing.
"""

from __future__ import annotations

import contextlib
import difflib
import json
import re
import subprocess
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
# Only the forms that give the decision as a source. What waits for the owner
# (オーナーの承認です, needs an owner decision) or how it works is no claim.
DATED = r"\W{0,4}(?:20\d\d|cmsg_|「)"
CLAIM = re.compile(
    r"オーナー(?:判断|決定|指示|承認|指定)(?:済み)?(?:\*\*)?"
    r"(?=\s*(?:で(?![はもな])|なので|[、。,.）)（(「:：;]|20\d\d|cmsg_|どおり|通り"
    r"|に(?:よ|従|基)|$))"
    r"|[（(]オーナーの(?:判断|決定|指示|承認|指定)(?=\s*[、,）)]|\s*20\d\d)"
    rf"|オーナーの(?:判断|決定|指示|承認|指定)(?={DATED})"
    r"|オーナーの(?:判断|決定|指示|指定)(?=どおり|通り|に(?:従[いっ]|基づ)|により)"
    r"|オーナーの(?:決定(?:事項)?|指示)(?:です|でした|だ)"
    r"|オーナー[はが][^。、\n]{0,30}?(?:決め|選び|選ん|承認し)(?:た|だ|ました)"
    r"(?=\s*(?:[、。,.）)（(「:：;]|20\d\d|cmsg_|ので|ため|とおり|通り|こと|$))"
    r"|オーナー[はが][^。、\n]{0,30}?決めてい(?:ます|る)(?=\s*(?:[、。）)（(]|$))"
    r"|\(\s*[Oo]wner(?:'s)? decision\b"
    r"|\b[Oo]wner(?:'s)? decision[,:]?\s*\(?(?:20\d\d|cmsg_)"
    r"|(?<![Ss]ay the )(?<![Ss]ays the )(?<![Ss]aying the )(?<!\")"
    r"\b[Oo]wner (?:has )?decided\b(?!\"|\s+(?:if|whether|when|yet))"
    r"|\bOWNER (?:STANDING )?(?:RULE|DECISION)\b",
    re.M,
)
# A question or thanks about a decision is talk, not a source.
TALK = re.compile(r"ありがとう|か[。?？]?\s*$|[?？]\s*$")
# Japanese may touch an id, so \b and \w do not end one.
MESSAGE = re.compile(r"(?<![A-Za-z0-9_])cmsg_[A-Za-z0-9_]{20,}")
QUOTE = re.compile(r"「([^」]+)")
CARD = re.compile(r"(?:カード|\bcard)\W{0,3}(cmsg_[A-Za-z0-9_]{20,})", re.I)
FILLER = re.compile(r"20\d\d-\d\d-\d\d|\W")
SHORT = 4  # a shorter quote, such as OK, must be the whole message
DATE = re.compile(r"\W{0,4}20\d\d-\d\d-\d\d")
SAME = 0.6  # how alike a reworded claim is to the one it replaces
WRAPPED = 2  # lines a claim may run on to
# Parts of a call the owner never reads as words.
UNREAD = re.compile(r"_ids?$|^(?:ref|kind|update_type|path|emoji|widget_code)$")
TARGETS = re.compile(
    r"\]\([^)\s]*\)|https?://[!-~]+|```.*?```|`(?![A-Za-z0-9-]{1,12}`)[^`\n]*`"
    r"|(?:[A-Za-z0-9_.~-]*/){2,}[A-Za-z0-9_.-]*"
    r"|[A-Za-z0-9_.-]+/[A-Za-z0-9_-]+\.[a-z]{2,4}\b",
    re.S,
)
KEPT = {"said": 300, "ids": 3000, "notes": 500}
WORDS = 20_000
HOW = (
    "These lines say the owner decided something, and do not show it:\n{lines}\n"
    "Put the owner's message id (cmsg_...) and their own words in 「」 on the line; "
    "in a post the id goes in a link, 「their words」（[発言](#cmsg_...)）. A message "
    "this session has not read: read it first with read_messages_by_id. For a pick "
    "on a decision card, write カード cmsg_... 「label」. A memory note that "
    "already had the line: memory_read the note first. If the "
    "owner did not say it, write Claude 案 instead. Where their message cannot be "
    "found, or in a public repository, state the rule without saying who decided."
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


def sentences(line: str) -> list[str]:
    """The line cut after each 。 or ？ that is in no quote or brackets."""
    cut, start, depth = [], 0, 0
    for at, sign in enumerate(line):
        if sign in "「『（(":
            depth += 1
        elif sign in "」』）)":
            depth = max(depth - 1, 0)
        elif sign in "。？?" and not depth:
            cut.append(line[start : at + 1])
            start = at + 1
    return [part for part in [*cut, line[start:]] if part.strip()]


def claims(text: str) -> list[str]:
    """Each sentence that claims. With it comes the text its source may stand in:
    its line, and the next lines it may wrap to, as far as the claims around it."""
    lines = text.splitlines()
    found = []
    for at, line in enumerate(lines):
        parts = sentences(line) if CLAIM.search(line) else []
        spots = [n for n, part in enumerate(parts) if CLAIM.search(part)]
        for spot, n in enumerate(spots):
            if TALK.search(parts[n]):
                continue
            last = spot + 1 == len(spots)
            before = spots[spot - 1] + 1 if spot else 0
            after = len(parts) if last else spots[spot + 1]
            whole = "".join(parts[before:after])
            for more in lines[at + 1 : at + 1 + WRAPPED] if last else []:
                if not unsourced(whole) or not more.strip() or CLAIM.search(more):
                    break
                whole += "\n" + more
            found.append(parts[n] if unsourced(whole) else whole)
    return found


def dated(claim: str) -> str:
    """The claim's own mark with its date, such as オーナー判断、2026-12-24."""
    found = CLAIM.search(claim)
    date = DATE.match(claim, found.end()) if found else None
    return claim[found.start() : date.end()] if found and date else ""


def alike(one: str, other: str) -> bool:
    if dated(one) and dated(one) == dated(other):
        return True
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
    quotes = [squash(quote) for quote in QUOTE.findall(claim)]
    if any(
        q in b and (len(q) >= SHORT or q == b or f"「{q}」" in b)
        for b in read
        for q in quotes
    ):
        return None
    return "no quote on it is in the message it names"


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


def whole_file(tool: str, given: dict[str, Any], file: Path) -> tuple[str, str]:
    """The file before and after, since an edit may touch half a sentence."""
    text = file.read_text("utf-8", "replace") if file.is_file() else ""
    if tool == "Write":
        return text, str(given.get("content") or "")
    old, new = (str(given.get(f"{name}_string") or "") for name in ("old", "new"))
    if not old or old not in text:
        return old, new
    return text, text.replace(old, new, -1 if given.get("replace_all") else 1)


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
    if tool not in ("Edit", "Write"):
        return [], []
    old_text, new_text = whole_file(tool, given, Path(path))
    if not CLAIM.search(str(given.get("new_string") or new_text)):
        return [], []
    return claims(old_text), claims(new_text)
    return [], []


def first_line(claim: str) -> str:
    return claim.strip().splitlines()[0]


def committed(claims_: list[str], path: str) -> set[str]:
    """Those the file's repository already has somewhere, so were only moved."""
    wanted = [first_line(claim) for claim in claims_]
    call = ["git", "-C", str(Path(path).parent), "grep", "-hF"]
    for line in wanted:
        call += ["-e", line]
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        done = subprocess.run(  # noqa: S603
            [*call, "HEAD", "--", ":/"], capture_output=True, timeout=5
        )
        had = done.stdout.decode("utf-8", "replace")
        return {line for line in wanted if line in had}
    return set()


def check_claims(tool: str, given: dict[str, Any], state: dict[str, Any]) -> str | None:
    old, new = change(tool, given, state)
    said, ids = dict(state.get("said") or {}), set(state.get("ids") or [])
    wrong = {
        claim: why for claim in gained(old, new) if (why := problem(claim, said, ids))
    }
    path = str(given.get("file_path") or "")
    moved = committed(list(wrong), path) if path and wrong else set()
    lines = [
        f"- {claim.strip()[:120]}\n  {why}"
        for claim, why in wrong.items()
        if first_line(claim) not in moved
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
