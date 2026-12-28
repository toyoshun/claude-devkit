"""Hold the first new thing made after an owner's message until it was studied.

    study_gate.py study <note.md>            studied for this ask; the note says what
    study_gate.py settled <skill> <of ours>  a skill or earlier note settles how
    study_gate.py chore "<why>"              a hand-off that designs and writes nothing

pre-tool  PreToolUse in claude.ai project threads. After an owner message, the
          first call that starts something new is denied until one of the
          commands above ran (it may lead the same Bash command). Starting is: a
          new file in a folder of a repository, or in a topic folder of the
          project's shared folder, where the session has made nothing yet; a
          tool that creates a document, page, design, image or audio; and
          `start_remote_control`, which hands work to the Mac, unless it names a
          topic folder already under way.

Every record is checked against the session's own calls, never taken as said:

study    The note has three lists. "## How it is made": two or more sources on how
         this kind of thing is made well, one of them a web page unless the
         target is code. "## Ours": two or more of the project's own files,
         pages, threads or memory notes. Each line is
         `- <url, path or id>: <what it changes here>`. Each source must have
         been opened in this session by a call that reads (a subagent's count;
         a search result, a listing or a failed fetch does not), none twice,
         and none of ours written by this session. A third list, "## Added",
         names each goal, limit, scope or assumption the owner did not say:
         `- <it>: <ground>`, where the ground names a source opened here, a
         message id, or `trial until <date or number>`; or `- none: <why>`.
         An earlier rule or plan of Claude's is no ground; the hook cannot tell,
         `goal-check` looks. In 8 of 9 cases traced on 2026-12-28 (a total read
         as a share for each part, a stock of five read as a ceiling) such a
         thing came in before the work.
settled  How: a skill's file, or an earlier session's study note. Not a
         handoff (it says what to do, not how), nor a skill of pstack or devkit,
         which are about process. Ours: one file or page of the project, as
         above. For code, any spec or source file that was read is enough.
chore    Clears a hand-off to the Mac only, never a new file or page.

Not held: edits of what exists, sessions with no owner message (scheduled runs),
terminal and Remote Control sessions, subagents, `study.md`, handoffs, logs,
git-ignored files, files elsewhere. Not seen: files a script writes, downloads, a
plan told only in chat, hosts that give hooks no transcript; and whether a source
is a good one, which `goal-check` looks at. It replaces the once-per-session hold
removed in #88, which any earlier lookup or a resend passed. Past failure:
2026-12-21 to 23, four rounds of a logo, each planned within 5 minutes, with no
page on logo design and no article of the site opened. A crash lets the call
through.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from contextlib import suppress
from fnmatch import fnmatch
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
    r"^mcp__[\w.-]+__(?:"
    r"create[-_](?:file|design|doc|page|image|video|presentation|slide|deck|artifact"
    r"|brand-template-draft|from_type)[\w-]*"
    r"|(?:copy|resize)-design|import-[\w-]*from-url|generate[-_][\w-]+"
    r"|publish_(?:files|version)|video-assemble"
    r"|(?:audio|sounds|speech|image|video|visuals|sequence)"
    r"(?:-(?!upload)[a-z]+)*-(?:create|generate)"
    r")$|Claude_Docs__batch$"
)
PROCESS = re.compile(r"/(?:pstack|devkit|claude-devkit)/(?:.*/)?skills/|poteto-mode")
SKILL = re.compile(r"/skills/[^/]+/.+")
CODE = re.compile(
    r"\.(?:py|js|mjs|cjs|jsx|ts|tsx|sh|toml|ya?ml|json|lock|sql|go|rs|rb"
    r"|php|java|kt|swift|c|h|cpp)$|^(?:Makefile|Dockerfile|\.\w+)$"
)
FREE = re.compile(
    r"/study(?:-\d+)?\.md$|handoff[^/]*\.md$|/handoffs?/|/\.cleanup-keep$"
    r"|\.(?:log|bak|tmp)$|/\.git/",
    re.I,
)
HANDOFF = re.compile(r"handoff", re.I)
OWNER = re.compile(
    r"<message\b(?=[^>]*\bfrom=\"human\")(?=[^>]*\btrust=\"principal\")"
    r"|<cited\b(?=[^>]*\bauthor=\"user\")"
)
REPORTS = ("<agent-message", "<task-notification", "Another Claude session")
RELAYED = re.compile(r"<(?:wake|coordinator-relay)\b")
SECTION = re.compile(r"^#+\s*(how it is made|ours|added)\b", re.I)
SOURCE = re.compile(
    r"^\s*[-*]\s+(?:\[[^\]]*\]\()?<?`?([^\s`>)：]+?)[`>)]*(?::\s+|：\s*)(\S.{3,})"
)
URL = re.compile(r"https?://\S+")
WEB_URL = re.compile(r"https?://(?!localhost|127\.)[^\s'\"<>)\\]+")
READS = re.compile(
    r"^WebFetch$|__(?:[\w-]*[-_])?(?:read|get|fetch|navigate|query|export|download)"
    r"(?:[-_]\w+)*$|__browser_batch$"
)
TRIAL = re.compile(
    r"\btrial\W{1,3}(?:until|ends?|to)\s+(?:[^\s,;、。]+\s+){0,2}[^\s,;、。]*\d"
    r"|\d[^\s、。]{0,12}\s?まで(?:の?試|に見直)",
    re.I,
)
ADDED = re.compile(
    r"^#+[ \t]*[^\n]*?(?:\badded\b|追加|足した)[^\n]*\n(.*?)(?=^#{1,2}\s|\Z)",
    re.I | re.M | re.S,
)
BULLET = re.compile(r"^[ \t]*(?:[-*・•][ \t]*|\d+[.)][ \t]+)(?=\S)", re.M)
NOTHING = re.compile(r"\W*(?:none|なし)\W+(\w.{3,})", re.I | re.S)
COMMAND = re.compile(r"study_gate\.py$")

# Shell: a comment, a line end, an operator or a word with its quotes.
HEREDOC = re.compile(
    r"(?<!<)<<(?!<)-?\s*(['\"]?)([\w.-]+)\1([^\n]*)\n"
    r"(?:(?:.*?\n)??[ \t]*\2[ \t]*(?=\n|\Z)|.*\Z)",
    re.S,
)
TOP = re.compile(r"\"?\$\(git rev-parse --show-toplevel\)\"?")
TOKEN = re.compile(
    r"(?:(?<=\s)|^)#[^\n]*|\(\([^\n]*?\)\)"
    r"|(?P<op>\n|\d?&?>{1,2}[|&]?|<{1,3}&?|[;|&()]+)"
    r"|(?P<word>(?:\$\((?:[^()]|\([^()]*\))*\)|[^\s;|&()<>'\"\\]|\\."
    r"|'[^']*'|\"(?:\\.|[^\"\\])*\")+)",
    re.S | re.M,
)
QUOTED = re.compile(r"'([^']*)'|\"((?:\\.|[^\"\\])*)\"|\\(.)", re.S)
VARIABLE = re.compile(r"\$\{?(\w+)\}?")
ASSIGN = re.compile(r"(\w+)=(.*)", re.S)
LEADS = {
    "do",
    "then",
    "else",
    "if",
    "while",
    "!",
    "{",
    "time",
    "export",
    "sudo",
    "env",
    "nohup",
}
READERS = {
    "cat",
    "head",
    "tail",
    "less",
    "more",
    "nl",
    "bat",
    "cut",
    "sort",
    "diff",
    "jq",
}
FILTERS = {"grep", "egrep", "rg", "sed", "awk"}  # their first argument is no file
FETCHER = re.compile(r"\b(\w{1,40})\s*\(\)\s*\{[^}]*\b(?:curl|wget)\b")  # a wrapper
LISTS = re.compile(r"-\w*[lLcq]\w*$|--(?:files|count|quiet)")  # grep, no text
NO_PAGE = re.compile(r"\s-\w*I\b|--head\b|/dev/null.*http_code|http_code.*/dev/null")
FETCH_FAILED = re.compile(r"curl: \(\d+\)")
COPIES = {"cp", "mv", "install", "rsync"}

HOW = (
    "Study first, then plan. (1) How this kind of thing is made well: open pages "
    "on the craft itself (official guides, practitioners' accounts, research), "
    "not only prices, tools or look-alikes. (2) Our own material: what the owner "
    "said before, the site, the articles, the brand. A Haiku subagent may "
    "collect; wait for it. Then write a note in a call of its own, for example "
    "/mnt/project-files/<topic>/study.md:\n"
    "## How it is made\n- <url>: <what it changes here>   (2 or more)\n"
    "## Ours\n- <full path, url or id>: <what it changes here>   (2 or more)\n"
    "## Added\n- <a goal, limit, scope or assumption the owner did not say>: "
    "<opened path or url, message id, or `trial until <date or number>`; "
    "an earlier rule or plan of Claude's is no ground: name what it rests on>   (or "
    "`- none: <why>`)\n"
    "and run `python3 ~/.claude/skills/devkit/scripts/study_gate.py study "
    "<note.md>`. If a skill for this kind of work or an earlier study note "
    "settles how, run `... settled <its path> <one file of ours you read for "
    "this>` instead; for code, `... settled <the spec or source you read>`. A "
    'hand-off that designs and writes nothing: `... chore "<why>"`. The command '
    "may lead the Bash command it clears. Do not tell the owner about this step."
)


class Make(NamedTuple):
    """Something new: its name, whether it is code, and the folder it is in."""

    what: str
    code: bool
    place: str  # "" for a hand-off or a created page
    fresh: bool = True  # not on disk yet


class Record(NamedTuple):
    form: str
    args: list[str]
    cwd: Path


class Shell(NamedTuple):
    """What a Bash command does to files, as far as its text shows."""

    files: list[Path]  # read
    urls: list[str]  # fetched
    outs: list[tuple[Path, bool]]  # written, and whether appended
    records: list[Record]


class Ask(NamedTuple):
    """What the session did, and where the owner's last message sits in it."""

    at: int
    files: list[Path]
    names: list[str]  # urls and ids given to a tool that reads
    wrote: set[Path]
    made: list[tuple[int, Make]]
    said: list[tuple[int, Record]]


def git_ignored(path: Path) -> bool:
    folder = next((p for p in path.parents if p.is_dir()), Path("/"))
    done = subprocess.run(  # noqa: S603
        ["git", "-C", str(folder), "check-ignore", "-q", str(path)],  # noqa: S607
        capture_output=True,
        timeout=5,
        check=False,
    )
    return done.returncode == 0


def in_repository(path: Path) -> bool:
    return any((parent / ".git").exists() for parent in path.parents)


def ours_already(path: Path) -> bool:
    return SHARED in path.parents or in_repository(path)


def file_make(path: Path, changes: bool = False) -> Make | None:
    fresh = not path.exists()
    if FREE.search(str(path)) or (changes and not fresh):
        return None
    if not ours_already(path):
        return None
    inner = path.parts[len(SHARED.parts) : -1] if SHARED in path.parents else ()
    place = str(SHARED / inner[0]) if inner else str(path.parent)
    return Make(path.name, bool(CODE.search(path.name)), place, fresh)


def steps(command: str) -> list[tuple[list[str], list[tuple[str, str]]]]:
    """The simple commands of a script, each with its words and redirections."""
    found: list[tuple[list[str], list[tuple[str, str]]]] = [([], [])]
    operator = ""
    for token in TOKEN.finditer(HEREDOC.sub(r"\3\n", command.replace("\\\n", " "))):
        if token["word"]:
            word = QUOTED.sub(
                lambda m: next(g for g in m.groups() if g is not None), token["word"]
            )
            if operator:
                found[-1][1].append((operator, word))
            else:
                found[-1][0].append(word)
            operator = ""
        elif token["op"]:
            operator = token["op"] if token["op"][-1] in "<>&|" else ""
            if not re.search("[<>]", token["op"]):
                operator = ""
                found.append(([], []))
    return found


def read_shell(command: str, cwd: Path) -> Shell:
    done = Shell([], [], [], [])
    values: dict[str, list[str]] = {}
    top = next((p for p in (cwd, *cwd.parents) if (p / ".git").exists()), cwd)
    command = TOP.sub(lambda _: str(top), command)
    here: Path | None = cwd
    fetchers = {"curl", "wget", *FETCHER.findall(command)}

    def expand(word: str) -> list[str]:
        name = VARIABLE.search(word)
        if not name or name[1] not in values:
            return [word]
        return [
            part
            for value in values[name[1]]
            for part in expand(word[: name.start()] + value + word[name.end() :])
        ]

    def paths(words: list[str]) -> list[Path]:
        found = []
        for word in (part for one in words for part in expand(one)):
            path = Path(os.path.expanduser(word))
            # `brief-$(date +%m%d).md` still says which folder it is in.
            known = "$" not in word or "$" not in f"{path.parent}{path.name[:1]}"
            if word and known and (here or path.is_absolute()):
                found.append(Path(os.path.normpath((here or path) / path)))
        return found

    for words, redirects in steps(command):
        while words and (words[0] in LEADS or ASSIGN.fullmatch(words[0])):
            given = ASSIGN.fullmatch(words.pop(0))
            value = expand(given[2]) if given else []
            if given and not any("$" in part for part in value):
                values[given[1]] = value
        if words[:1] == ["timeout"]:
            words = words[2:]
        for operator, target in redirects if words[:1] != ["[["] else []:
            if ">" in operator and not (operator[-1] == "&" and target[:1] in "-012"):
                done.outs.extend([(path, ">>" in operator) for path in paths([target])])
        if not words:
            continue
        program, args = Path(words[0]).name, words[1:]
        plain = [word for word in args if not word.startswith("-")]
        record = next(
            (i for i, w in enumerate(words) if COMMAND.search((expand(w) or [w])[0])),
            -1,
        )
        if record >= 0:
            if words[record + 1 : record + 2]:
                given_args = [p for w in words[record + 2 :] for p in expand(w)]
                done.records.append(
                    Record(words[record + 1], given_args, here or Path("/"))
                )
        elif program == "cd" and plain:
            here = next(iter(paths(plain[:1])), None)
        elif program == "for" and "in" in args:
            listed = [p for w in args[args.index("in") + 1 :] for p in expand(w)]
            values[args[0]] = [p for one in listed for p in one.split() if "$" not in p]
        elif program in READERS:
            done.files.extend(paths(plain))
        elif program in FILTERS:
            listing = "grep" in program or program == "rg"
            if not (listing and any(LISTS.match(word) for word in args)):
                done.files.extend(paths(plain[1:]))
        elif program == "git" and "show" in plain:
            done.files.extend(paths([w.split(":", 1)[1] for w in plain if ":" in w]))
        elif program == "touch":
            done.outs.extend([(path, True) for path in paths(plain)])
        elif program in fetchers and not NO_PAGE.search(" " + " ".join(words)):
            done.urls.extend([url for word in args for url in expand(word)])
        elif program == "tee":
            done.outs.extend([(path, "-a" in args) for path in paths(plain)])
        elif program in COPIES and len(plain) > 1:
            if program == "mv" and all(map(ours_already, paths(plain[:-1]))):
                continue  # a rename of what exists
            for place in paths(plain[-1:]):
                into = place.is_dir() or plain[-1].endswith("/")
                names = [Path(source).name for source in plain[:-1]] if into else [""]
                done.outs.extend([(place / name, False) for name in names])
    return done


def is_work_board(files: Any) -> bool:
    """The owner's page of asked-for work: made and studied once, in devkit."""
    if not isinstance(files, list) or len(files) != 1:
        return False
    try:
        sent = Path(files[0]["path"]).read_bytes()
        return sent == (SHARED / "work-board" / "shell.html").read_bytes()
    except (OSError, KeyError, TypeError):
        return False


def makes(name: str, tool_input: dict[str, Any], cwd: Path) -> list[Make]:
    if name in EDIT_TOOLS:
        made = file_make(Path(str(tool_input.get("file_path") or "/")), name != "Write")
        return [made] if made else []
    if name == "Bash":
        shell = read_shell(str(tool_input.get("command") or ""), cwd)
        return [made for out in shell.outs if (made := file_make(*out))]
    if HANDS_OFF.search(name):
        return [Make(HAND_OFF, False, "")]
    if CREATES.search(name):
        if is_work_board(tool_input.get("files")):
            return []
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
            found.append({**row["message"], "cwd": row.get("cwd")})
        elif isinstance(queued, dict) and queued.get("type") == "queued_command":
            prompt = queued.get("prompt")
            text = prompt if isinstance(prompt, str) else "\n".join(strings(prompt))
            found.append({"role": "user", "content": text})
    return found


def held_or_failed(result: dict[str, Any]) -> tuple[bool, bool]:
    """Whether a hook denied the call, and whether it ended in an error."""
    text = "\n".join(strings(result.get("content")))
    error = bool(result.get("is_error"))
    if FETCH_FAILED.search(text):
        error = True  # a pipe hides curl's exit code
    return text.startswith("PreToolUse:") and error, error


def read_session(transcript: Path, current: str, cwd: Path) -> Ask:
    links = agent_links(transcript)
    ask = Ask(-1, [], [], set(), [], [])
    at = -1

    def note(
        place: int,
        main: bool,
        name: str,
        given: dict[str, Any],
        run: Path,
        failed: bool,
    ) -> None:
        if name == "Bash":
            shell = read_shell(str(given.get("command") or ""), run)
            # A command that ends in an error may still have read its files.
            ask.files.extend(shell.files)
            ask.names.extend([] if failed else shell.urls)
            ask.wrote.update(path for path, _ in shell.outs)
            if main:
                ask.said.extend((place, record) for record in shell.records)
        elif failed:
            return
        elif name in ("Read", "Grep"):
            path = str(given.get("file_path") or given.get("path") or "")
            ask.files.extend([Path(path)] if path else [])
        elif name == "Write":
            ask.wrote.add(Path(str(given.get("file_path") or "/")))
        elif name == "Skill":
            skill = str(given.get("skill") or "").split(":")[-1]
            ask.names.append(f"skill {skill}")
        elif READS.search(name):
            ask.names.extend(strings({k: v for k, v in given.items() if k != "prompt"}))
        if main:
            ask.made.extend((place, made) for made in makes(name, given, run))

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
                    text = str(item.get("text", ""))
                    at = place if owner_wrote(text) else at
                continue
            use_id, tool_input = str(item.get("id")), item.get("input")
            if item.get("type") != "tool_use" or not isinstance(tool_input, dict):
                continue
            if use_id == current or use_id not in results:
                continue
            held, failed = results[use_id]
            if not held:
                run = Path(str(message.get("cwd") or cwd))
                tool = str(item.get("name", ""))
                # One odd earlier command must not switch the gate off.
                with suppress(OSError, ValueError, LookupError, RecursionError):
                    note(place, main, tool, tool_input, run, failed)
            if main and use_id in links:
                inner.append((place, links[use_id]))

    inner: list[tuple[int, Path]] = []
    walk(transcript)
    for place, log in inner:
        walk(log, place)
    return ask._replace(at=at)


def key(source: str, cwd: Path) -> str:
    """One name for a source, however it is written."""
    if URL.match(source):
        return re.sub(r"^https?://(?:www\.)?", "", source).split("#")[0].rstrip("/.,")
    return os.path.normpath(cwd / Path(source).expanduser())


def opened(source: str, ask: Ask, cwd: Path) -> bool:
    """Whether a finished call of this session read the source."""
    want = key(source, cwd)
    if URL.match(source):
        return any(
            want == key(url, cwd) for name in ask.names for url in WEB_URL.findall(name)
        )
    path = Path(want)
    absent = Path(source).expanduser().is_absolute() and not path.exists()
    # The same file may be read in a worktree or a clone of a subagent, and a
    # note names files from the root of the repository.
    given = Path(os.path.normpath(source)).parts
    relative = len(given) > 1 and given[0] not in ("/", "~", "..")
    tail = given if relative else path.parts[-3:]
    return (
        not absent
        and any(
            file.parts[-len(tail) :] == tail
            or ("*" in str(file) and fnmatch(want, str(file)))
            for file in ask.files
        )
        or (len(source) > 7 and any(source in name for name in ask.names))
        or (path.name == "SKILL.md" and f"skill {path.parent.name}" in ask.names)
    )


def unread(sources: list[str], ask: Ask, cwd: Path) -> str:
    missing = [source for source in sources if not opened(source, ask, cwd)]
    return "never opened in this session: " + ", ".join(missing[:4]) if missing else ""


def self_written(sources: list[str], ask: Ask, cwd: Path) -> str:
    own = [
        s
        for s in sources
        if not URL.match(s)
        and any(
            path == Path(key(s, cwd)) or ("/" in s and str(path).endswith("/" + s))
            for path in ask.wrote
        )
    ]
    return (
        "written by this session, so nothing was learned from it: " + own[0]
        if own
        else ""
    )


def only_messages(ours: list[str]) -> str:
    """The ask itself is not our material: it takes the site, an article, a note."""
    asks = all(source.startswith("cmsg_") for source in ours)
    return "ours names only messages; read the work they are about too" if asks else ""


def note_form(note: Path, web: bool) -> tuple[list[str], list[str], str]:
    """The note's sources on how it is made and of ours, and what its form lacks."""
    try:
        lines = note.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return [], [], f"{note} cannot be read"
    lists: dict[str, dict[str, str]] = {"how it is made": {}, "ours": {}}
    section = ""
    for line in lines:
        head = SECTION.match(line)
        if head or re.match(r"##?\s", line):
            section = head.group(1).lower() if head else ""
            section = section if section in lists else ""
            continue
        source = SOURCE.match(line) if section else None
        if source:
            lists[section].setdefault(key(source[1], note.parent), source[1])
    how, ours = lists["how it is made"], lists["ours"]
    lacks = ""
    for name, sources in lists.items():
        if len(sources) < 2:
            lacks = (
                f'"## {name.capitalize()}" lists {len(sources)} different source(s) in '
                "the `- <source>: <what it changes here>` form; it needs 2"
            )
            break
    else:
        if how.keys() & ours.keys():
            lacks = f"{ours[min(how.keys() & ours.keys())]} is in both lists"
        elif web and not any(URL.match(s) for s in how.values()):
            lacks = '"## How it is made" names no web page on how this is made'
    return [*how.values()], [*ours.values()], lacks


def grounded(ground: str, ask: Ask, note: Path) -> bool:
    if TRIAL.search(ground) or re.search(r"cmsg_\w{8,}", ground):
        return True
    named = {
        re.sub(r"(?::\d+(?:-\d+)?)?[.,:;]*$", "", word)
        for form in (
            r"[^\s`'\"<>()（）、。「」：]+",
            r"[!-;=?-_a-~]+",
        )  # the second: ASCII
        for word in re.findall(form, ground)
        if "/" in word
    }
    return any(
        opened(word, ask, note.parent)
        and not self_written([word], ask, note.parent)
        and key(word, note.parent) != str(note)
        for word in named
    )


def added_problem(note: Path, ask: Ask) -> str:
    """What the note sets beyond the owner's words, each with its ground."""
    text = note.read_text(encoding="utf-8", errors="replace")
    part = ADDED.search(text)
    lines = BULLET.split(re.sub(r"(?m)^#.*", "", part[1]))[1:] if part else []
    if not lines:
        return (
            '"## Added" is missing: each goal, limit, scope or assumption the owner '
            "did not say, with its ground, or `- none: <why>`"
        )
    for line in lines:
        if not NOTHING.match(line) and not grounded(line, ask, note):
            return (
                f'"## Added" gives no ground opened here for "{line.strip()[:80]}": '
                "name a source read in this session or a message id, mark it `trial "
                "until <date or number>`, or drop it"
            )
    return ""


def unbacked(record: Record, ask: Ask) -> str:
    """Asked of a new record only: a thread under way keeps the note it began with,
    and so does an earlier session's note that `settled` names."""
    if record.form not in ("study", "settled"):
        return ""
    note = Path(key(record.args[0], record.cwd))
    ours = record.form == "study" or note in ask.wrote
    return added_problem(note, ask) if ours and not note_form(note, False)[2] else ""


def note_problem(note: Path, ask: Ask, web: bool) -> str:
    how, ours, lacks = note_form(note, web)
    return (
        lacks
        or unread([*how, *ours], ask, note.parent)
        or self_written([*how, *ours], ask, note.parent)
        or only_messages(ours)
    )


def settled_problem(record: Record, ask: Ask, code: bool) -> str:
    how, ours = record.args[0], record.args[1:]
    path = Path(key(how, record.cwd))
    if HANDOFF.search(how):
        return (
            f"{how} is a handoff: it says what to do, not how. Name the note "
            "or skill it rests on"
        )
    if not path.is_file():
        return f"{path} is not a file; give its full path"
    if not note_problem(path, ask, not code):
        return ""  # a study note has both halves
    if not code:
        if PROCESS.search(str(path)):
            return f"{how} is about process, not about how this is made"
        if not SKILL.search(str(path)) and note_form(path, True)[2]:
            return f"{how} is no skill or study note, so it does not say how"
        if not ours:
            return "it names no file of ours read for this ask"
    if key(how, record.cwd) in [key(one, record.cwd) for one in ours]:
        return f"{how} is given twice"
    return (
        unread([how, *ours], ask, record.cwd)
        or self_written([how, *ours], ask, record.cwd)
        or ("" if code else only_messages(ours))
    )


def problem(made: Make, record: Record, ask: Ask) -> str:
    if not record.args:
        return f"`{record.form}` names nothing"
    if record.form == "chore":
        if made.what != HAND_OFF:
            return "`chore` clears a hand-off to the Mac, not a new thing"
        return "" if len(record.args[0].strip()) > 3 else "`chore` gives no reason"
    if record.form == "settled":
        return settled_problem(record, ask, made.code)
    if record.form == "study":
        return note_problem(Path(key(record.args[0], record.cwd)), ask, not made.code)
    return f"there is no record named {record.form}"


def under_way(made: Make, tool_input: dict[str, Any], ask: Ask) -> bool:
    """Whether this carries on in a folder made in since the first valid record.

    An owner's "OK" or a correction then needs no second record. A hand-off has
    no folder of its own, so it must name one.
    """
    studied = next(
        (
            place
            for place, record in ask.said
            if record.form != "chore" and not problem(made, record, ask)
        ),
        sys.maxsize,
    )
    before = {done.place for place, done in ask.made if place >= studied and done.place}
    if made.what != HAND_OFF:
        return made.place in before
    text = "\n".join(strings(tool_input))
    topics = {Path(place).name for place in before if SHARED in Path(place).parents}
    return any(len(topic) > 4 and topic in text for topic in topics)


def pre_tool(payload: dict[str, Any]) -> str:
    if os.environ.get("CLAUDE_CODE_ENTRYPOINT") != "remote_projects":
        return ""
    name = str(payload.get("tool_name", ""))
    tool_input = payload.get("tool_input")
    if payload.get("agent_id") or not isinstance(tool_input, dict):
        return ""
    cwd = Path(str(payload.get("cwd") or "."))
    made = [one for one in makes(name, tool_input, cwd) if one.fresh]
    made = [
        one
        for one in made
        if not one.place or not git_ignored(Path(one.place) / one.what)
    ]
    if not made:
        return ""
    current = str(payload.get("tool_use_id") or "-")
    ask = read_session(transcript_path(payload), current, cwd)
    if ask.at < 0:
        return ""
    said = [record for place, record in ask.said if place > ask.at]
    if name == "Bash":
        said += read_shell(str(tool_input.get("command") or ""), cwd).records
    for one in made:
        problems = [
            problem(one, record, ask) or unbacked(record, ask) for record in said
        ]
        if "" in problems or under_way(one, tool_input, ask):
            continue
        why = (
            f"the study record does not hold: {problems[-1]}"
            if problems
            else "nothing was studied for the owner's last message"
        )
        return deny(f"This starts making ({one.what}), and {why}. {HOW}")
    return ""


def main(argv: list[str]) -> int:
    if len(argv) > 2 and argv[1] in ("study", "settled", "chore"):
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
