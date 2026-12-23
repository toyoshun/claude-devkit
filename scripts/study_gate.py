"""Hold the first new thing made after an owner's message until it was studied.

    study_gate.py study <note.md>       studied for this ask; the note says what
    study_gate.py settled <path|skill>  a skill, spec or earlier note settles it
    study_gate.py chore "<why>"         a hand-off that designs and writes nothing

pre-tool  PreToolUse in claude.ai project threads. After an owner message, the
          first call that starts something new is denied until one of the
          commands above ran (it may lead the same Bash command). Starting is: a
          new file in a folder of a repository, or in a topic folder of the
          project's shared folder, where the session has made nothing yet; a
          tool that creates a document, page, design, image or audio; and
          `start_remote_control`, which hands work to the Mac, unless it names a
          topic folder already under way.

Every record is checked against the session's own calls, never taken as said:

study    The note has two lists. "## How it is made": two or more sources on how
         this kind of thing is made well, one of them a web page unless the
         target is code. "## Ours": two or more of the project's own files,
         pages, threads or memory notes. Each line is
         `- <url, path or id>: <what it changes here>`, and each source must
         have been opened in this session (a subagent's finished reads count, a
         search result does not).
settled  The file was read in this session. A handoff does not count (it says
         what to do, not how), nor does a skill about process alone unless the
         target is code, nor a file this session wrote unless it is a valid note.
chore    Clears a hand-off to the Mac only, never a new file or page.

Not held: edits of what exists, sessions with no owner message (scheduled runs),
terminal and Remote Control sessions, subagents, notes (`*study*.md`), handoffs,
files elsewhere. Not seen: files a script writes; whether a source is a good one,
which `goal-check` looks at. It replaces the once-per-session hold removed in
#88, which any earlier lookup or a resend passed. Past failure: 2026-12-21 to 23,
four rounds of a logo, each planned within 5 minutes, with no page on logo design
and no article of the site opened. A crash lets the call through.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
from pathlib import Path
from typing import Any, NamedTuple

import deny_log
from call_log import agent_links, transcript_path
from research_gate import deny, items, strings

SHARED = Path("/mnt/project-files")
EDIT_TOOLS = ("Edit", "Write", "MultiEdit")
HAND_OFF = "work handed to the Mac"
HANDS_OFF = re.compile(r"__start_remote_control$")
CREATES = re.compile(
    r"^mcp__(?!hearthbot|memory|claude-code-remote|Gmail)[\w.-]+?__"
    r"(?:create(?!.?(?:folder|upload|label|draft$))[\w-]*|[\w-]*-create"
    r"|batch|publish_(?:files|version)"
    r"|(?:[\w-]*-)?generate[\w-]*|video-assemble)$"
)
CREATES_NOTHING = re.compile(r"(?:upload|playlists|workspaces)-create$|tabs_create")
PROCESS = re.compile(r"/pstack/|poteto|pstack-route|goal-check")
CODE = re.compile(r"\.(?:py|js|mjs|cjs|jsx|ts|tsx|sh|toml|ya?ml|json|lock|sql|go|rs)$")
FREE = re.compile(
    r"study[^/]*\.md$|handoff[^/]*\.md$|/handoffs?/|/\.cleanup-keep$", re.I
)
HANDOFF = re.compile(r"handoff", re.I)
HEREDOC = re.compile(
    r"<<-?\s*(['\"]?)(\w+)\1([^\n]*)\n.*?(?:\n[ \t]*\2[ \t]*(?=\n|\Z)|\Z)", re.S
)
OWNER = re.compile(
    r"<message\b(?=[^>]*\bfrom=\"human\")(?=[^>]*\btrust=\"principal\")"
    r"|<cited\b(?=[^>]*\bauthor=\"user\")"
)
REPORTS = ("<agent-message", "<task-notification", "Another Claude session")
RELAYED = re.compile(r"<(?:wake|coordinator-relay)\b")
SECTION = re.compile(r"^#+\s*(how it is made|ours)\b", re.I)
SOURCE = re.compile(r"^\s*[-*]\s+(?:\[[^\]]*\]\()?<?`?([^\s`>)]+?)[`>)]*:\s+(\S.{7,})")
URL = re.compile(r"https?://\S+")
WEB_URL = re.compile(r"https?://(?!localhost|127\.)[^\s'\"<>)\\]+")
PASSIVE = re.compile(r"^(?:WebSearch|ToolSearch)$|hearthbot__(?!read_)")
COMMAND = re.compile(r"study_gate\.py$")

HOW = (
    "Study first, then plan. (1) How this kind of thing is made well: open pages "
    "on the craft itself (official guides, practitioners' accounts, research), "
    "not only prices, tools or look-alikes. (2) Our own material: what the owner "
    "said before, the site, the articles, the brand. A Haiku subagent may "
    "collect; wait for it. Then write a note in a call of its own, for example "
    "/mnt/project-files/<topic>/study.md:\n"
    "## How it is made\n- <url>: <what it changes here>   (2 or more)\n"
    "## Ours\n- <path, url or id>: <what it changes here>   (2 or more)\n"
    "and run `python3 ~/.claude/skills/devkit/scripts/study_gate.py study "
    "<note.md>`. If a skill for this kind of work, a merged spec or an earlier "
    "note settles how, run `... settled <its path>` instead. A hand-off that "
    'designs and writes nothing: `... chore "<why>"`. The command may lead the '
    "Bash command it clears. Do not tell the owner about this step."
)


class Make(NamedTuple):
    """Something new: its name, whether it is code, and the folder it is in."""

    what: str
    code: bool
    place: str  # "" for a hand-off or a created page
    fresh: bool = True  # not on disk yet


class Ask(NamedTuple):
    """The session's calls, and where the owner's last message sits in them."""

    calls: list[tuple[int, str, dict[str, Any]]]
    said: list[tuple[int, tuple[str, str]]]  # the records, by place
    at: int


def in_repository(path: Path) -> bool:
    return any((parent / ".git").exists() for parent in path.parents)


def file_make(path: Path, changes: bool = False) -> Make | None:
    fresh = not path.exists()
    if FREE.search(str(path)) or (changes and not fresh):
        return None
    if SHARED not in path.parents and not in_repository(path):
        return None
    inner = path.parts[len(SHARED.parts) : -1] if SHARED in path.parents else ()
    place = str(SHARED / inner[0]) if inner else str(path.parent)
    return Make(path.name, bool(CODE.search(path.name)), place, fresh)


def tokens(command: str) -> list[str]:
    lexer = shlex.shlex(
        HEREDOC.sub(r"\3\n", command).replace("\n", " ; "),
        posix=True,
        punctuation_chars=True,
    )
    lexer.whitespace_split = True
    try:
        return list(lexer)
    except ValueError:
        return []


def records(words: list[str]) -> list[tuple[str, str]]:
    return [
        (words[i + 1], words[i + 2])
        for i, word in enumerate(words[:-2])
        if COMMAND.search(word) and words[i + 1] in ("study", "settled", "chore")
    ]


def bash_makes(command: str, cwd: Path) -> list[Make]:
    words = tokens(command)
    found = []
    for i, word in enumerate(words):
        after = words[i + 1] if i + 1 < len(words) else ""
        if word == "cd" and after:
            cwd = cwd / Path(after).expanduser()
        elif word in (">", ">>") or word == "tee":
            target = words[i + 2] if after == "-a" and i + 2 < len(words) else after
            if target and "$" not in target:
                made = file_make(cwd / Path(target).expanduser(), word == ">>")
                found += [made] if made else []
    return found


def makes(name: str, tool_input: dict[str, Any], cwd: Path) -> list[Make]:
    if name in EDIT_TOOLS:
        made = file_make(Path(str(tool_input.get("file_path") or "/")), name != "Write")
        return [made] if made else []
    if name == "Bash":
        return bash_makes(str(tool_input.get("command") or ""), cwd)
    if HANDS_OFF.search(name):
        return [Make(HAND_OFF, False, "")]
    if CREATES.search(name) and not CREATES_NOTHING.search(name):
        old = tool_input.get("base_version") or (tool_input.get("container") or {}).get(
            "id"
        )
        return [] if old else [Make(name.rsplit("__", 1)[-1], False, "")]
    return []


def owner_wrote(text: str) -> bool:
    """A wake or relay that carries the owner's words, not a report quoting one."""
    return bool(
        not text.lstrip().startswith(REPORTS)
        and RELAYED.search(text)
        and OWNER.search(text)
    )


def messages(log: Path) -> list[dict[str, Any]]:
    """Messages in order; one that arrived mid-turn is logged as an attachment."""
    found = []
    try:
        lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        queued = row.get("attachment")
        if isinstance(row.get("message"), dict):
            found.append(row["message"])
        elif isinstance(queued, dict) and queued.get("type") == "queued_command":
            prompt = queued.get("prompt")
            text = prompt if isinstance(prompt, str) else "\n".join(strings(prompt))
            found.append({"role": "user", "content": text})
    return found


def held_or_failed(result: dict[str, Any]) -> tuple[bool, bool]:
    """Whether a hook denied the call, and whether it ended in an error."""
    text = "\n".join(strings(result.get("content")))
    error = bool(result.get("is_error"))
    return error and text.startswith("PreToolUse:"), error


def read_session(transcript: Path, current: str) -> Ask:
    links = agent_links(transcript)
    calls: list[tuple[int, str, dict[str, Any]]] = []
    said: list[tuple[int, tuple[str, str]]] = []
    at = -1

    def walk(log: Path, parent: int | None = None) -> None:
        """`parent` is where the main loop started this subagent's log."""
        nonlocal at
        main = parent is None
        found = items(messages(log))
        results = {
            str(item.get("tool_use_id")): held_or_failed(item)
            for _, item in found
            if item.get("type") == "tool_result"
        }
        for here, (message, item) in enumerate(found):
            place = here if parent is None else parent
            if item.get("type") == "text":
                if main and message.get("role") == "user":
                    at = place if owner_wrote(str(item.get("text", ""))) else at
                continue
            use_id, tool_input = str(item.get("id")), item.get("input")
            if item.get("type") != "tool_use" or not isinstance(tool_input, dict):
                continue
            name = str(item.get("name", ""))
            if use_id == current or use_id not in results:
                continue
            held, failed = results[use_id]
            # A shell command that ends in an error may still have read its files.
            if not (held or (failed and name != "Bash")):
                calls.append((place, name, tool_input))
                if main and name == "Bash":
                    words = tokens(str(tool_input.get("command") or ""))
                    said.extend((place, record) for record in records(words))
            if main and use_id in links:
                inner.append((place, links[use_id]))

    inner: list[tuple[int, Path]] = []
    walk(transcript)
    for place, log in inner:
        walk(log, place)
    return Ask(calls, said, at)


def same_page(url: str) -> str:
    return re.sub(r"^https?://(?:www\.)?", "", url).split("#")[0].rstrip("/.,")


def wrote(ask: Ask, path: Path, cwd: Path) -> bool:
    for _, name, tool_input in ask.calls:
        if name == "Bash":
            words = tokens(str(tool_input.get("command") or ""))
            if any(
                word in (">", ">>", "tee") and Path(words[i + 1]).name == path.name
                for i, word in enumerate(words[:-1])
            ):
                return True
        elif name in ("Write", "Edit", "MultiEdit"):
            if Path(str(tool_input.get("file_path") or "")) == path:
                return True
    return False


def opened(source: str, ask: Ask) -> bool:
    """Whether a finished call of this session opened the source."""
    if URL.match(source):
        want = same_page(source)
        return any(
            want == same_page(url)
            for _, name, tool_input in ask.calls
            if not PASSIVE.search(name) and name not in EDIT_TOOLS
            for text in strings(without_writes(name, tool_input))
            for url in WEB_URL.findall(text)
        )
    tail = source if len(Path(source).parts) < 2 else "/".join(Path(source).parts[-2:])
    name_only = Path(source).name
    return any(
        tail in text
        or (
            len(name_only) > 5
            and re.search(rf"(?<![\w.-]){re.escape(name_only)}(?![\w-])", text)
        )
        for _, name, tool_input in ask.calls
        if not PASSIVE.search(name) and name not in EDIT_TOOLS
        for text in strings(without_writes(name, tool_input))
    )


def without_writes(name: str, tool_input: dict[str, Any]) -> dict[str, Any]:
    """A Bash command without its heredoc bodies, write targets and records."""
    if name != "Bash":
        return {
            k: v for k, v in tool_input.items() if k not in ("prompt", "description")
        }
    kept: list[str] = []
    words = tokens(str(tool_input.get("command") or ""))
    skip = 0
    for word in words:
        if skip:
            skip -= 1
        elif word in (">", ">>", "tee"):
            skip = 1
        elif COMMAND.search(word):
            skip = 2
        elif word != "echo":
            kept.append(word)
    return {"command": " ".join(kept)}


def note_problem(note: Path, ask: Ask, web: bool) -> str:
    try:
        lines = note.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return f"{note} cannot be read"
    lists: dict[str, set[str]] = {"how it is made": set(), "ours": set()}
    section = ""
    for line in lines:
        head = SECTION.match(line)
        if head or line.startswith("#"):
            section = head.group(1).lower() if head else ""
            continue
        source = SOURCE.match(line) if section else None
        if source:
            lists[section].add(source.group(1))
    for name, sources in lists.items():
        if len(sources) < 2:
            return (
                f'"## {name.capitalize()}" lists {len(sources)} source(s) in the '
                "`- <source>: <what it changes here>` form; it needs 2"
            )
    unread = [
        s for group in lists.values() for s in sorted(group) if not opened(s, ask)
    ]
    if unread:
        return "never opened in this session: " + ", ".join(unread[:4])
    if web and not any(URL.match(s) for s in lists["how it is made"]):
        return '"## How it is made" names no web page on how this is made'
    return ""


def settled_problem(target: str, ask: Ask, cwd: Path) -> str:
    path = cwd / Path(target).expanduser()
    if HANDOFF.search(target):
        return (
            f"{target} is a handoff: it says what to do, not how. Name the note "
            "or skill it rests on"
        )
    if not opened(target, ask):
        return f"{target} was not read in this session"
    if path.is_file() and wrote(ask, path, cwd) and note_problem(path, ask, False):
        return f"{target} was written by this session and is no study note"
    return ""


def under_way(made: Make, tool_input: dict[str, Any], ask: Ask, cwd: Path) -> bool:
    """Whether this carries on in a folder made in since the session's first record.

    An owner's "OK" or a correction then needs no second record. A hand-off has
    no folder of its own, so it must name one.
    """
    studied = min(
        (place for place, (form, _) in ask.said if form != "chore"),
        default=sys.maxsize,
    )
    before = {
        done.place
        for place, name, given in ask.calls
        if place >= studied
        for done in makes(name, given, cwd)
        if done.place
    }
    if made.what != HAND_OFF:
        return made.place in before
    text = "\n".join(strings(tool_input))
    topics = {Path(place).name for place in before if SHARED in Path(place).parents}
    return any(len(topic) > 4 and topic in text for topic in topics)


def problem(made: Make, form: str, target: str, ask: Ask, cwd: Path) -> str:
    if form == "chore":
        chore = made.what == HAND_OFF
        return "" if chore else "`chore` clears a hand-off to the Mac, not a new thing"
    if form == "settled":
        if PROCESS.search(target) and not made.code:
            return f"{target} is about process, not about how this is made"
        return settled_problem(target, ask, cwd)
    return note_problem(cwd / Path(target).expanduser(), ask, not made.code)


def pre_tool(payload: dict[str, Any]) -> str:
    if os.environ.get("CLAUDE_CODE_ENTRYPOINT") != "remote_projects":
        return ""
    name = str(payload.get("tool_name", ""))
    tool_input = payload.get("tool_input")
    if payload.get("agent_id") or not isinstance(tool_input, dict):
        return ""
    cwd = Path(str(payload.get("cwd") or "."))
    made = [one for one in makes(name, tool_input, cwd) if one.fresh]
    if not made:
        return ""
    ask = read_session(transcript_path(payload), str(payload.get("tool_use_id") or "-"))
    if ask.at < 0:
        return ""
    said = [record for place, record in ask.said if place > ask.at]
    if name == "Bash":
        said += records(tokens(str(tool_input.get("command") or "")))
    for one in made:
        problems = [problem(one, form, target, ask, cwd) for form, target in said]
        if "" in problems or under_way(one, tool_input, ask, cwd):
            continue
        why = (
            f"the study record does not hold: {problems[-1]}"
            if problems
            else "nothing was studied for the owner's last message"
        )
        return deny(f"This starts making ({one.what}), and {why}. {HOW}")
    return ""


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[1] in ("study", "settled", "chore"):
        print(f"study_gate: {argv[1]} noted; checked when you start making")
        return 0
    if argv[1:] != ["pre-tool"]:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        payload = json.loads(sys.stdin.read())
        output = pre_tool(payload)
        if output:
            deny_log.record("study_gate", payload, output)
            print(output)
    except Exception as exc:  # noqa: BLE001
        print(f"study_gate: {exc!r}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
