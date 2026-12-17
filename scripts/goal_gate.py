"""Goal gate: work cannot be reported done, resolved or merged until each of
the owner's asks has a check planned before the work and run by this tool.

Stdlib only and 3.9-safe, because the hooks run under the system python3.

Hooks capture the owner's asks (`prompt`), gate tool calls (`pre-tool`),
attest the files this CLI writes (`post-tool`) and hold a terminal session's
last reply until it shows the status (`stop`). The CLI (`plan`, `run`,
`status`, and the checker's `brief`, `evidence`, `verdict`) only works through
Bash in a session with these hooks, because the `pre-tool` hook injects the
session, call and agent ids it needs.

Records live in `<pstack_usage.record_dir()>/goal-gate/<session_id>/`. A file
the CLI writes counts only while `attest.jsonl` holds its current sha256.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import html
import itertools
import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple

import pstack_usage
from call_log import transcript_path
from pstack_usage import (
    AGENT_TOOLS,
    BOOKKEEPING,
    BUSY_CALLS,
    CLOUD_DIR,
    DEVKIT,
    EDIT_TOOLS,
    GIT_COMMIT_RE,
    edit_target,
    merges,
    own_review_covers,
    repo_root,
    repo_size,
    timeline,
    tool_uses,
    transcript_files,
    work_calls,
)

SCRIPT = DEVKIT / "scripts" / "goal_gate.py"
FOLDER_NAME = "goal-gate"
SUBCOMMANDS = ("plan", "run", "status", "brief", "evidence", "verdict")
IDENTITY_FLAGS = ("--session", "--call", "--agent")
PYTHON_RE = re.compile(r"^python(?:3(?:\.\d+)?)?$")
SHELL_PUNCTUATION = frozenset("();<>|&")
GIT_VALUE_OPTIONS = frozenset(
    ("-c", "--git-dir", "--work-tree", "--namespace", "--config-env")
)
ENV_ASSIGN_RE = re.compile(r"\w+=")
SHELL_C_RE = re.compile(r"-\w*c$")
HEREDOC_RE = re.compile(r"<<-?\s*['\"]?(\w+)['\"]?")
TAG_RE = re.compile(r"<(message|cited)\b([^>]*)>(.*?)</\1>", re.S)
ATTR_RE = re.compile(r'([\w:-]+)="([^"]*)"')
PROJECT_MARKERS = ("<wake ", "<coordinator-relay", "<relay ")
HOST_TAGS = (
    "<task-notification",
    "<agent-message",
    "<command-name",
    "<local-command",
    "<system-reminder",
    "<command-message",
    "<command-args",
    "<user-prompt-submit-hook",
)
READ_TOOL_RE = re.compile(
    r"^mcp__.+__(read_messages_by_id|read_thread|read_project_chat)$"
)
MEMORY_READ_RE = re.compile(r"^mcp__.+__memory_read$")
WRITE_TOOL_RE = re.compile(
    r"^(Edit|Write|MultiEdit|NotebookEdit)$|memory_(write|append|str_replace|create)"
)
QUOTE_MIN = 4
CHECK_TIMEOUT = 900
TAIL_LINES = 40
QUOTE_CHARS = 40
POST_ASKS = 3
FINGERPRINT_SECONDS = 20.0
BIG_FILE = 5_000_000
EXPECTS = ("exit0", "nonzero")
KINDS = ("cmd", "judge", "eval")
RUN_KINDS = ("cmd", "eval")
CONSTANT_RUNS = ("true", ":", "exit 0", "/bin/true")
CRITERION_FIELDS = ("name", "definition", "why_it_matters", "grounds")
VERDICTS = ("met", "not_met", "could_not_check")
PAGE_BYTES = 5_000_000
BROWSER = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)

HEAD_UNPLANNED = "検証：未計画。オーナーの頼み{n}件のうち{k}件に確かめ方がない"
HEAD_STALE = "検証：結果が古い。最後の確かめの後に変更あり"
HEAD_OPEN = "検証：未完了。頼み{n}件のうち合格{a}、不合格{b}、未実施{c}"
HEAD_MACHINE = "検証：機械の確かめのみ合格（{m}件）、別の目の確認なし"
HEAD_FULL = "検証：頼み{n}件すべて合格（機械の確かめ{m}件、別の目の確認あり）"
HOW = f"確かめ方：python3 {SCRIPT} status"
CHECKER_HOW = (
    f"別の目の確認が要る：python3 {SCRIPT} brief の出力だけを、"
    "新しい general-purpose エージェントのプロンプトにする"
)

UNMEASURABLE = "確かめの状態を計算できない"
POST_TOOLS = ("post_message", "edit_message", "request_decision")
STATUS_ASK_POST = (
    "Owner posts end with the verification status. Add these lines, unchanged,"
    " at the end of the text and send again:"
)
STATUS_ASK_DECISION = (
    "A decision's question ends with the verification status. Add this,"
    " unchanged, at the end of the question and send again:"
)
RECORDS_ONLY = "the goal gate's records are written only by goal_gate.py"
NO_IDENTITY = (
    "goal_gate.py: run it through Bash in a Claude Code session with devkit hooks"
)
CHAINED = "run goal_gate.py as a single command, nothing chained before or after it"
MAIN_LOOP_VERDICT = (
    "a verdict comes only from the fresh checker agent that was given the "
    f"output of `python3 {SCRIPT} brief` as its whole prompt"
)
PLAN_HOW = (
    f"Plan how each ask will be checked before the first change: write a JSON "
    f"file outside any repository and /mnt/project-files (for example in the "
    f"scratchpad) and run `python3 {SCRIPT} plan --file <it>`. Shape: "
    '{"goals": [{"ask": "<ask id>", "quote": "<words copied from the ask>", '
    '"outcome": "...", "checks": [{"kind": "cmd", "run": "<shell>", '
    '"cwd": "<abs dir>", "expect": "exit0"}]}], '
    '"not_requests": [{"ask": "<ask id>", "reason": "..."}], '
    '"grounding": [{"ask": "<ask id>", "context": ["<ids of the messages '
    'before the ask, read this session>"], "sources": ["<files or memory '
    'paths opened this session>"], "readings": [{"reading": "<what the ask '
    'could mean>", "grounds": ["<a context id or source>"]}], "chosen": 0}], '
    '"artifacts": ["<abs path of a deliverable outside any repository>"]}. '
    "Every ask needs a grounding entry: read what came before it and the "
    "sources it rests on, then list each reading and pick one. "
    "Work that evaluates, scores or compares anything takes a check "
    '{"kind": "eval", "criteria": "<abs path of {"criteria": [{"name", '
    '"definition", "why_it_matters", "grounds"}]}>", "results": {"gpt": '
    '"<abs path>", "opus": "<abs path>"}}, planned before any result exists; '
    "`plan` then prints the nonce and the shape each judge's result must have. "
    f"Then do the work and run `python3 {SCRIPT} run`."
)
UNCOMMITTED = (
    "Commit and push what was verified before merging: {repo} has changes "
    "that are not in HEAD."
)


Written = Sequence[Mapping[str, str]]


class Unmeasurable(Exception):
    """The fingerprint could not be computed in time or git failed."""


hook_deadline: float | None = None


def deadline() -> float:
    """When git work for this hook call must end: under the hook's own
    timeout, so a slow repository denies instead of timing out open."""
    return hook_deadline or time.monotonic() + FINGERPRINT_SECONDS


class Gate(NamedTuple):
    """`text` is for the agent (deny reasons, Stop, the CLI): it names ask ids
    and the command. `post` is what an owner-facing message carries."""

    text: str
    post: str
    passed: bool
    unplanned: list[str]


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def safe(value: object) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(value))


def gate_root() -> Path:
    return pstack_usage.record_dir() / FOLDER_NAME


def session_folder(session_id: str) -> Path:
    return gate_root() / safe(session_id)


def read_json(path: Path) -> Any:
    with contextlib.suppress(OSError, ValueError):
        return json.loads(path.read_text(encoding="utf-8"))
    return None


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    rows = []
    for line in lines:
        with contextlib.suppress(ValueError):
            row = json.loads(line)
            if isinstance(row, dict):
                rows.append(row)
    return rows


def append_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def write_json(path: Path, data: Any) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_bytes(raw)
    os.replace(tmp, path)
    return raw


def unescape(text: str) -> str:
    for entity, char in (("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"')):
        text = text.replace(entity, char)
    return text.replace("&amp;", "&")


def normalise(text: str) -> str:
    return " ".join(text.split())


def ask(ask_id: str, at: str, text: str, source: str) -> dict[str, Any]:
    return {
        "id": ask_id,
        "at": at,
        "text": text,
        "sha": sha256(text.encode("utf-8")),
        "source": source,
    }


def parse_asks(prompt: str, at: str) -> list[dict[str, Any]]:
    if any(marker in prompt for marker in PROJECT_MARKERS):
        found = []
        for tag, raw_attrs, body in TAG_RE.findall(prompt):
            attrs = dict(ATTR_RE.findall(raw_attrs))
            owner = (
                attrs.get("from") == "human" and attrs.get("trust") == "principal"
                if tag == "message"
                else attrs.get("author") == "user"
            )
            if owner and attrs.get("id"):
                text = unescape(body.strip())
                found.append(ask(attrs["id"], attrs.get("at", at), text, "project"))
        return found
    text = prompt.strip()
    if not text or text.startswith(HOST_TAGS):
        return []
    return [ask("p" + sha256(text.encode("utf-8"))[:12], at, text, "terminal")]


def transcript_entries(files: list[Path]) -> list[dict[str, Any]]:
    return [row for path in files for row in read_jsonl(path)]


def user_prompts(transcript: Path) -> list[tuple[str, str]]:
    prompts = []
    for entry in transcript_entries([transcript]):
        message = entry.get("message")
        if not isinstance(message, dict) or message.get("role") != "user":
            continue
        if entry.get("isMeta") or entry.get("isCompactSummary"):
            continue
        content = message.get("content")
        if isinstance(content, str):
            texts = [content]
        elif isinstance(content, list):
            texts = [
                str(item.get("text", ""))
                for item in content
                if isinstance(item, dict) and item.get("type") == "text"
            ]
        else:
            texts = []
        text = "\n".join(t for t in texts if t)
        if text:
            prompts.append((text, str(entry.get("timestamp") or now())))
    return prompts


def relay_asks(transcript: Path) -> list[dict[str, Any]]:
    """Owner messages a project host relays as structured rows. The host marks
    such an entry isMeta and may skip UserPromptSubmit for it. A message
    queued while a tool runs carries its rows under `attachment`."""
    found = []
    for entry in transcript_entries([transcript]):
        attachment = entry.get("attachment")
        holder = attachment if isinstance(attachment, dict) else entry
        rows = holder.get("hearthRelayRows")
        for row in rows if isinstance(rows, list) else []:
            if isinstance(row, dict) and row.get("author_kind") == "owner":
                at = str(row.get("written_at") or entry.get("timestamp") or now())
                found.append(ask(str(row.get("id")), at, str(row.get("text")), "relay"))
    return found


class Reads(NamedTuple):
    """What this session has read, from its transcript only. `owner` maps a
    message id to the owner's own text; `ids` holds every message id seen, by
    anyone; `inputs` holds what tool calls opened (each string they were
    given, and the words of a Bash command outside its heredocs); `memory`
    holds the paths read with memory_read."""

    owner: dict[str, str]
    ids: set[str]
    inputs: set[str]
    memory: frozenset[str] = frozenset()


def result_text(content: Any) -> str:
    if isinstance(content, list):
        return "\n".join(
            str(item.get("text", "")) for item in content if isinstance(item, dict)
        )
    return content if isinstance(content, str) else ""


def message_rows(text: str) -> list[dict[str, Any]]:
    """The rows of each `{"messages": [...]}` object in a read tool's result,
    which wraps the JSON in text."""
    rows: list[dict[str, Any]] = []
    decoder = json.JSONDecoder()
    start = text.find('{"')
    while start != -1:
        try:
            data, end = decoder.raw_decode(text, start)
        except ValueError:
            start = text.find('{"', start + 1)
            continue
        found = data.get("messages") if isinstance(data, dict) else None
        if isinstance(found, list):
            rows += [row for row in found if isinstance(row, dict)]
        start = text.find('{"', end)
    return rows


def string_values(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in string_values(v)]
    if isinstance(value, list):
        return [s for v in value for s in string_values(v)]
    return []


def opened(name: str, tool_input: dict[str, Any]) -> set[str]:
    """What a call opened. A call that writes opens nothing: writing a plan
    that names a file does not show the file was read."""
    if WRITE_TOOL_RE.search(name):
        return set()
    found = set(string_values(tool_input))
    if name == "Bash":
        command = without_heredocs(str(tool_input.get("command", "")))
        tokens = raw_tokens(command)
        written = targets(tokens)
        found.update(unquoted(token) for token in tokens)
        found -= written
    return found


REDIRECT_RE = re.compile(r"^(?:\d*|&)>{1,2}[|&]?$")
SEPARATORS = {"|", "||", "&&", ";", "&", "|&", "(", ")"}
PREFIXES = {"sudo", "env", "command", "nohup", "time"}
WRITE_ALL = {"tee", "touch"}
WRITE_LAST = {"cp", "mv", "install", "ln", "rsync"}


def raw_tokens(command: str) -> list[str]:
    """Shell words with their quotes kept, so a quoted ">" or "tee" stays a
    word. Falls back to whitespace when the quotes do not close."""
    lexer = shlex.shlex(command, posix=False, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        return list(lexer)
    except ValueError:
        return command.split()


def unquoted(token: str) -> str:
    with contextlib.suppress(ValueError):
        return "".join(shlex.split(token))
    return token


def targets(tokens: list[str]) -> set[str]:
    """Files a command only writes: redirect targets, the files `tee` and
    `touch` name, and the last file of `cp`, `mv` and the like."""
    written: set[str] = set()
    segment: list[str] = []
    for token, after in zip(tokens, tokens[1:] + [""]):
        if REDIRECT_RE.match(token):
            written.add(unquoted(after))
        if token in SEPARATORS:
            written |= segment_targets(segment)
            segment = []
        else:
            segment.append(token)
    written |= segment_targets(segment)
    written.discard("")
    return written


def segment_targets(segment: list[str]) -> set[str]:
    words = [w for w in segment if not REDIRECT_RE.match(w)]
    while words and (words[0] in PREFIXES or "=" in words[0]):
        words = words[1:]
    if not words:
        return set()
    files = [unquoted(w) for w in words[1:] if not w.startswith("-")]
    if words[0] in WRITE_ALL:
        return set(files)
    if words[0] in WRITE_LAST and files:
        return {files[-1]}
    return set()


def relay_rows(transcript: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for entry in transcript_entries([transcript]):
        attachment = entry.get("attachment")
        holder = attachment if isinstance(attachment, dict) else entry
        found = holder.get("hearthRelayRows")
        if isinstance(found, list):
            rows += [row for row in found if isinstance(row, dict)]
    return rows


def session_reads(transcript: Path) -> Reads:
    """Owner texts come only from the host's own records: the prompts and
    relay rows of the main transcript, and owner rows in the results of the
    host's read tools. Any other tool's output (a `cat` of a file) is ignored."""
    owner: dict[str, str] = {}
    ids: set[str] = set()
    for text, at in user_prompts(transcript):
        for _, raw_attrs, _ in TAG_RE.findall(text):
            ids.update(v for k, v in ATTR_RE.findall(raw_attrs) if k == "id")
        for item in parse_asks(text, at):
            if item["source"] != "terminal":
                owner[item["id"]] = item["text"]
    ids.update(str(row["id"]) for row in relay_rows(transcript) if row.get("id"))
    owner.update((a["id"], a["text"]) for a in relay_asks(transcript))
    names: dict[str, str] = {}
    inputs: set[str] = set()
    memory: set[str] = set()
    results: list[tuple[str, Any]] = []
    for entry in transcript_entries(transcript_files(transcript)):
        message = entry.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        for item in content if isinstance(content, list) else []:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "tool_use" and isinstance(item.get("input"), dict):
                names[str(item.get("id"))] = str(item.get("name"))
                inputs |= opened(str(item.get("name")), item["input"])
                if MEMORY_READ_RE.search(str(item.get("name"))):
                    memory.update(string_values(item["input"].get("path")))
            elif item.get("type") == "tool_result":
                results.append((str(item.get("tool_use_id")), item.get("content")))
    for use_id, content in results:
        if not READ_TOOL_RE.search(names.get(use_id, "")):
            continue
        for row in message_rows(result_text(content)):
            row_id = str(row.get("id") or "")
            ids.add(row_id)
            if row_id and row.get("author") == "user":
                owner[row_id] = str(row.get("body") or "")
    ids |= set(owner)
    ids.discard("")
    return Reads(owner, ids, inputs, frozenset(memory))


def load_asks(folder: Path) -> list[dict[str, Any]]:
    return read_jsonl(folder / "asks.jsonl")


def add_asks(folder: Path, new: list[dict[str, Any]]) -> None:
    known = {a.get("id") for a in load_asks(folder)}
    fresh = []
    for item in new:
        if item["id"] not in known:
            known.add(item["id"])
            fresh.append(item)
    append_jsonl(folder / "asks.jsonl", fresh)


def load_state(folder: Path) -> dict[str, Any]:
    data = read_json(folder / "state.json")
    state: dict[str, Any] = data if isinstance(data, dict) else {}
    state.setdefault("first_change", None)
    state.setdefault("busy_denied", [])
    return state


def save_state(folder: Path, state: dict[str, Any]) -> None:
    write_json(folder / "state.json", state)


def open_session(payload: dict[str, Any]) -> Path:
    """The session's folder, with asks backfilled from the transcript the first
    time, and the transcript and cwd the CLI needs kept in state.json."""
    folder = session_folder(str(payload["session_id"]))
    transcript = transcript_path(payload)
    if not (folder / "asks.jsonl").exists():
        found = [
            a for text, at in user_prompts(transcript) for a in parse_asks(text, at)
        ]
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "asks.jsonl").touch()
        add_asks(folder, found)
    add_asks(folder, relay_asks(transcript))
    state = load_state(folder)
    seen = {"transcript": str(transcript), "cwd": str(payload.get("cwd") or "")}
    main_loop = not payload.get("agent_id")
    if main_loop and any(state.get(k) != v for k, v in seen.items()):
        save_state(folder, {**state, **seen})
    return folder


def attested_shas(folder: Path, own: Written = ()) -> dict[str, set[str]]:
    shas: dict[str, set[str]] = {}
    for row in [*read_jsonl(folder / "attest.jsonl"), *own]:
        shas.setdefault(str(row.get("path")), set()).add(str(row.get("sha256")))
    return shas


def attested(folder: Path, name: str, own: Written = ()) -> Any:
    path = folder / name
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if sha256(raw) not in attested_shas(folder, own).get(str(path), set()):
        return None
    with contextlib.suppress(ValueError):
        return json.loads(raw)
    return None


def git_run(
    repo: Path, *args: str, env: dict[str, str] | None = None, timeout: float = 60
) -> str | None:
    try:
        out = subprocess.run(  # noqa: S603
            ["git", "-C", str(repo), *args],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=env,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def measured_git(repo: Path, end: float, *args: str, **kw: Any) -> str:
    left = end - time.monotonic()
    out = git_run(repo, *args, timeout=left, **kw) if left > 0 else None
    if out is None:
        raise Unmeasurable(f"git {args[0]} in {repo} failed or ran out of time")
    return out


def worktree_tree(repo: Path, end: float) -> tuple[str, dict[str, str]]:
    """Tree id of the working tree with untracked, non-ignored files, built in
    a copy of the index so the repository's own index is untouched. Untracked
    files over BIG_FILE are left out of the tree and named by size and mtime,
    so a large render or download does not eat the time budget."""
    index = measured_git(
        repo, end, "rev-parse", "--path-format=absolute", "--git-path", "index"
    )
    listed = measured_git(repo, end, "ls-files", "--others", "--exclude-standard", "-z")
    big: dict[str, str] = {}
    for rel in filter(None, listed.split("\0")):
        with contextlib.suppress(OSError):
            info = (repo / rel).lstat()
            if info.st_size > BIG_FILE:
                big[f"big:{repo / rel}"] = f"{info.st_size}:{info.st_mtime_ns}"
    skip = [f":(exclude,literal){k[len(f'big:{repo}/') :]}" for k in big]
    with tempfile.TemporaryDirectory() as tmp:
        temp_index = Path(tmp) / "index"
        if Path(index).is_file():
            shutil.copyfile(index, temp_index)
        env = {**os.environ, "GIT_INDEX_FILE": str(temp_index)}
        measured_git(repo, end, "add", "-A", "--", ".", *skip, env=env)
        return measured_git(repo, end, "write-tree", env=env), big


def plan_cwds(plan: dict[str, Any] | None) -> list[str]:
    goals = plan.get("goals", []) if plan else []
    return [
        str(check["cwd"])
        for goal in goals
        for check in goal.get("checks", [])
        if check.get("cwd")
    ]


def session_repos(state: dict[str, Any], plan: dict[str, Any] | None) -> list[Path]:
    cwd = str(state.get("cwd") or os.getcwd())
    places = [cwd, *plan_cwds(plan)]
    transcript = state.get("transcript")
    files = transcript_files(Path(transcript)) if transcript else []
    places += [str(e["cwd"]) for e in transcript_entries(files) if e.get("cwd")]
    repos = [repo_root(Path(p)) for p in places]
    for _, name, tool_input, _ in tool_uses(files):
        found = edit_target(name, tool_input, cwd)
        repos.append(found[1] if found else None)
    repos += recorded_repos(state)
    return sorted({r.absolute() for r in repos if r})


def recorded_repos(state: dict[str, Any]) -> list[Path | None]:
    """Repositories the pre-tool hook saw a call change, subagents included."""
    known = state.get("repos")
    return [repo_root(Path(str(r))) for r in known] if isinstance(known, list) else []


def changed_repos(state: dict[str, Any], plan: dict[str, Any]) -> list[Path]:
    """Repositories the session changed: edited files, `git commit` calls
    and plan check directories. Only these must be committed before a merge."""
    cwd = str(state.get("cwd") or os.getcwd())
    transcript = state.get("transcript")
    files = transcript_files(Path(transcript)) if transcript else []
    repos = [repo_root(Path(p)) for p in plan_cwds(plan)] + recorded_repos(state)
    for entry in transcript_entries(files):
        where = str(entry.get("cwd") or cwd)
        message = entry.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        for item in content if isinstance(content, list) else []:
            if not isinstance(item, dict) or item.get("type") != "tool_use":
                continue
            name = str(item.get("name"))
            tool_input = item.get("input")
            tool_input = tool_input if isinstance(tool_input, dict) else {}
            found = edit_target(name, tool_input, where)
            repos.append(found[1] if found else None)
            command = str(tool_input.get("command", "")) if name == "Bash" else ""
            repos += committed_repos(command, where)
    return sorted({r.absolute() for r in repos if r})


def eval_checks(plan: dict[str, Any] | None) -> list[dict[str, Any]]:
    goals = plan.get("goals", []) if plan else []
    return [
        check
        for goal in goals
        for check in goal.get("checks", [])
        if check.get("kind") == "eval"
    ]


def eval_files(plan: dict[str, Any] | None) -> list[str]:
    return [
        str(path)
        for check in eval_checks(plan)
        for path in [check["criteria"], *check["results"].values()]
    ]


def fingerprint(repos: list[Path], plan: dict[str, Any] | None) -> dict[str, str]:
    end = deadline()
    prints: dict[str, str] = {}
    for repo in repos:
        tree, big = worktree_tree(repo, end)
        prints[f"repo:{repo}"] = tree
        prints.update(big)
    files = [("artifact", a) for a in (plan.get("artifacts", []) if plan else [])]
    files += [("eval", path) for path in eval_files(plan)]
    for prefix, path in files:
        try:
            prints[f"{prefix}:{path}"] = sha256(Path(path).read_bytes())
        except OSError:
            prints[f"{prefix}:{path}"] = "missing"
    return dict(sorted(prints.items()))


def ask_line(item: dict[str, Any], with_id: bool) -> str:
    quote = f"「{normalise(str(item.get('text', '')))[:QUOTE_CHARS]}」"
    return f"・{item.get('id')}{quote}" if with_id else f"・{quote}"


def make_gate(
    head: str,
    pending: list[dict[str, Any]],
    passed: bool = False,
    unplanned: Sequence[str] = (),
    notes: Sequence[str] = (),
    hints: Sequence[str] = (),
) -> Gate:
    lines = [*(f"・別の目の指摘：{n}" for n in notes)]
    text = [head, *(ask_line(a, True) for a in pending), *lines, *hints, HOW]
    shown = [ask_line(a, False) for a in pending[:POST_ASKS]]
    more = [f"・ほか{len(pending) - POST_ASKS}件"] if len(pending) > POST_ASKS else []
    post = [head, *shown, *more, *lines]
    return Gate("\n".join(text), "\n".join(post), passed, list(unplanned))


def checker_required(
    state: dict[str, Any], plan: dict[str, Any], repos: list[Path]
) -> bool:
    if plan.get("not_requests") or eval_checks(plan):
        return True
    if own_review_covers(repos):
        return False
    judged = any(
        check.get("kind") == "judge"
        for goal in plan.get("goals", [])
        for check in goal.get("checks", [])
    )
    if judged or any(repo_size(r).tier != "light" for r in repos):
        return True
    transcript = state.get("transcript")
    if not transcript:
        return False
    return work_calls(timeline(Path(str(transcript)))) >= BUSY_CALLS


def brief_shas(folder: Path, own: Written = ()) -> set[str]:
    shas = set()
    for path in folder.glob("brief-*.json"):
        data = attested(folder, path.name, own)
        if isinstance(data, dict):
            shas.add(str(data.get("sha")))
    return shas


def checker_agents(folder: Path, own: Written = ()) -> set[str]:
    """Agents started from the main loop with a stored brief as their whole
    prompt, and not as a fork that inherits the worker's reading."""
    briefs = brief_shas(folder, own)
    return {
        str(row.get("agent_id"))
        for row in read_jsonl(folder / "agents.jsonl")
        if row.get("prompt_sha") in briefs and row.get("subagent_type") != "fork"
    }


def counting_verdict(
    folder: Path, current: dict[str, str], own: Written = ()
) -> tuple[dict[str, Any] | None, bool]:
    """The newest verdict that counts, and whether a checker's verdict exists
    that judged an older state of the work."""
    verdicts = folder / "verdicts"
    order = [str(r.get("path")) for r in [*read_jsonl(folder / "attest.jsonl"), *own]]
    paths = [p for p in dict.fromkeys(reversed(order)) if inside(p, verdicts)]
    agents = checker_agents(folder, own)
    stale = False
    for path in paths:
        data = attested(folder, os.path.relpath(path, folder), own)
        if not isinstance(data, dict) or str(data.get("agent")) not in agents:
            continue
        if data.get("fingerprint") == current:
            return data, False
        stale = True
    return None, stale


def evaluate(folder: Path, own: Written = ()) -> Gate:
    """The status. `own` is what the running CLI call wrote, which the
    post-tool hook attests only after the call ends."""
    asks = load_asks(folder)
    if not asks:
        return Gate("", "", True, [])
    state = load_state(folder)
    plan_data = attested(folder, "plan.json", own)
    plan: dict[str, Any] = plan_data if isinstance(plan_data, dict) else {}
    goals = plan.get("goals", [])
    excused = {n.get("ask") for n in plan.get("not_requests", [])}
    covered = {g.get("ask") for g in goals} | excused
    unplanned = [a for a in asks if a["id"] not in covered]
    if unplanned:
        head = HEAD_UNPLANNED.format(n=len(asks), k=len(unplanned))
        return make_gate(head, unplanned, unplanned=[a["id"] for a in unplanned])
    run_data = attested(folder, "run.json", own)
    keys = [goal_key(goal) for goal in goals]
    rows = [
        r
        for r in (run_data.get("results", []) if isinstance(run_data, dict) else [])
        if isinstance(r, dict) and r.get("goal_key") in keys
    ]
    results = {(r.get("goal_key"), r.get("check")): bool(r.get("ok")) for r in rows}
    checks: dict[str, list[tuple[str, int]]] = {a["id"]: [] for a in asks}
    for g, goal in enumerate(goals):
        for c, check in enumerate(goal.get("checks", [])):
            if check.get("kind") in RUN_KINDS:
                checks.setdefault(goal.get("ask"), []).append((keys[g], c))
    with_goals = [a for a in asks if a["id"] in {g.get("ask") for g in goals}]
    repos = session_repos(state, plan)
    current = fingerprint(repos, plan)
    if with_goals and any(r.get("fingerprint") != current for r in rows):
        return make_gate(HEAD_STALE, with_goals)
    verdict, verdict_stale = counting_verdict(folder, current, own)
    required = checker_required(state, plan, repos)
    said = {
        v.get("ask"): v.get("verdict")
        for v in (verdict.get("asks", []) if verdict else [])
        if isinstance(v, dict)
    }
    passed, failed, missing = [], [], []
    for item in asks:
        mine = checks[item["id"]]
        word = said.get(item["id"])
        if any(not results.get(key, True) for key in mine) or word == "not_met":
            failed.append(item)
        elif (
            any(key not in results for key in mine)
            or word == "could_not_check"
            or (word is None and (required or verdict))
        ):
            missing.append(item)
        else:
            passed.append(item)
    notes = [str(n) for n in (verdict.get("contradicted", []) if verdict else [])]
    if failed or missing or notes:
        hints = [CHECKER_HOW] if required and not verdict else []
        if verdict_stale and not verdict and not failed:
            return make_gate(HEAD_STALE, missing, hints=hints)
        head = HEAD_OPEN.format(
            n=len(asks), a=len(passed), b=len(failed), c=len(missing)
        )
        return make_gate(head, failed + missing, notes=notes, hints=hints)
    machine = sum(len(checks[a["id"]]) for a in with_goals)
    if verdict:
        return make_gate(HEAD_FULL.format(n=len(asks), m=machine), [], passed=True)
    return make_gate(HEAD_MACHINE.format(m=machine), [], passed=True)


def gate_call(command: str) -> list[str] | None:
    """The arguments after the script when `command` is one plain call of
    goal_gate.py with a known subcommand, with any identity flags removed."""
    if "\n" in command or "$(" in command or "`" in command:
        return None
    tokens = shell_tokens(command)
    if not tokens or any(set(t) <= SHELL_PUNCTUATION for t in tokens):
        return None
    if tokens[:2] == ["uv", "run"] and len(tokens) > 2 and PYTHON_RE.match(tokens[2]):
        rest = tokens[3:]
    elif PYTHON_RE.match(os.path.basename(tokens[0])):
        rest = tokens[1:]
    else:
        rest = tokens
    if len(rest) < 2 or os.path.basename(rest[0]) != SCRIPT.name:
        return None
    if rest[1] not in SUBCOMMANDS:
        return None
    args: list[str] = []
    skip = False
    for n, word in enumerate(rest[1:], 1):
        if word == "--":
            args += rest[n:]
            break
        if skip:
            skip = False
        elif word in IDENTITY_FLAGS:
            skip = True
        elif not word.startswith(tuple(f"{f}=" for f in IDENTITY_FLAGS)):
            args.append(word)
    return args


def shell_tokens(command: str) -> list[str] | None:
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        return list(lexer)
    except ValueError:
        return None


def without_heredocs(command: str) -> str:
    kept: list[str] = []
    ends: list[str] = []
    for line in command.split("\n"):
        if ends:
            if line.strip() == ends[0]:
                ends.pop(0)
            continue
        kept.append(line)
        ends += HEREDOC_RE.findall(line)
    return "\n".join(kept)


def committed_repos(command: str, cwd: str) -> list[Path]:
    """The repositories each `git commit` in a Bash command writes to: the
    directory that `cd`, `pushd` and subshells leave it in, moved by that git
    call's own options, as git applies them."""
    text = without_heredocs(command).replace("\\\n", " ").replace("\n", ";")
    tokens = shell_tokens(text) or text.split()
    repos: list[Path] = []
    here, outer = cwd, list[str]()
    segment: list[str] = []
    for token in [*tokens, ";"]:
        if not (token and set(token) <= SHELL_PUNCTUATION):
            segment.append(token)
            continue
        if segment[:1] in (["cd"], ["pushd"]):
            here = moved_dir(segment[1:], here)
        else:
            repos += commit_target(segment, here)
        segment = []
        for char in token:
            if char == "(":
                outer.append(here)
            elif char == ")" and outer:
                here = outer.pop()
    return repos


def moved_dir(args: list[str], here: str) -> str:
    """Where `cd` or `pushd` with these arguments goes. With no literal path
    the place is unknown, so the previous directory stands."""
    paths = [a for a in args if not a.startswith("-")]
    if not paths or "$" in paths[-1] or "`" in paths[-1]:
        return here
    return os.path.normpath(os.path.join(here, os.path.expanduser(paths[-1])))


def commit_target(words: list[str], cwd: str) -> list[Path]:
    words, env = list(words), dict[str, str]()
    while words and ENV_ASSIGN_RE.match(words[0]):
        name, _, value = words.pop(0).partition("=")
        env[name] = os.path.normpath(os.path.join(cwd, os.path.expanduser(value)))
    script = next((n for n, w in enumerate(words) if SHELL_C_RE.match(w)), None)
    if words and os.path.basename(words[0]).endswith("sh") and script is not None:
        return committed_repos(words[script + 1], cwd) if words[script + 1 :] else []
    if not words or os.path.basename(words[0]) != "git":
        return []
    where = cwd
    tree, git_dir = env.get("GIT_WORK_TREE"), env.get("GIT_DIR")
    rest = iter(words[1:])
    for word in rest:
        option, eq, value = word.partition("=")
        if word.startswith("-C"):
            path = word[2:] or next(rest, "")
            where = os.path.join(where, os.path.expanduser(path))
        elif option in ("--work-tree", "--git-dir"):
            path = value if eq else next(rest, "")
            path = os.path.normpath(os.path.join(where, os.path.expanduser(path)))
            if option == "--work-tree":
                tree = path
            else:
                git_dir = path
        elif word in GIT_VALUE_OPTIONS:
            next(rest, None)
        elif not word.startswith("-"):
            target = tree or git_dir or os.path.normpath(where)
            root = repo_root(Path(target)) if word == "commit" else None
            return [root.absolute()] if root else []
    return []


def names_gate(command: str) -> bool:
    """Whether a command that is not one plain call still runs goal_gate.py:
    the script in command position, outside heredoc bodies, followed by one of
    its subcommands."""
    text = without_heredocs(command)
    tokens = shell_tokens(text) or text.split()
    for n, word in enumerate(tokens[:-1]):
        before = tokens[n - 1] if n else ";"
        runs = PYTHON_RE.match(os.path.basename(before)) or set(before) <= (
            SHELL_PUNCTUATION
        )
        if (
            runs
            and os.path.basename(word) == SCRIPT.name
            and tokens[n + 1] in SUBCOMMANDS
        ):
            return True
    return False


def outside_work(path: str, cwd: str) -> bool:
    target = os.path.normpath(os.path.join(cwd, path))
    return not inside(target, CLOUD_DIR) and repo_root(Path(target).parent) is None


def scratch_write(name: str, tool_input: dict[str, Any], cwd: str) -> bool:
    """A write that lands outside every repository and /mnt/project-files,
    such as a plan file in the scratchpad: never research, never a change."""
    path = tool_input.get("file_path") or tool_input.get("notebook_path")
    if name in EDIT_TOOLS:
        return bool(path) and outside_work(str(path), cwd)
    if name != "Bash":
        return False
    first_line = str(tool_input.get("command", "")).split("\n", 1)[0]
    tokens = shell_tokens(first_line) or []
    targets = [b for a, b in zip(tokens, tokens[1:]) if a in (">", ">>", ">|")]
    if tokens[:1] == ["mkdir"]:
        words = itertools.takewhile(lambda t: not set(t) <= SHELL_PUNCTUATION, tokens)
        targets += [t for t in list(words)[1:] if not t.startswith("-")]
    return bool(targets) and all(outside_work(t, cwd) for t in targets)


def deny(reason: str) -> dict[str, Any]:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


def updated(tool_input: dict[str, Any]) -> dict[str, Any]:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "updatedInput": tool_input,
        }
    }


def inside(path: str, folder: Path) -> bool:
    target = Path(os.path.normpath(path))
    return folder in (target, *target.parents)


def short_name(name: str) -> str:
    return name.rpartition("__")[2] if name.startswith("mcp__") else ""


def is_change(name: str, tool_input: dict[str, Any], cwd: str) -> bool:
    if name == "Bash":
        return bool(GIT_COMMIT_RE.search(str(tool_input.get("command", ""))))
    path = tool_input.get("file_path") or tool_input.get("notebook_path")
    if name not in EDIT_TOOLS or not path:
        return False
    target = os.path.normpath(os.path.join(cwd, str(path)))
    return bool(edit_target(name, tool_input, cwd)) or inside(target, CLOUD_DIR)


def uncommitted(repos: list[Path]) -> Path | None:
    end = deadline()
    for repo in repos:
        head = git_run(repo, "rev-parse", "HEAD^{tree}", timeout=FINGERPRINT_SECONDS)
        tree, big = worktree_tree(repo, end)
        if head and (head != tree or big):
            return repo
    return None


def pre_tool(payload: dict[str, Any]) -> dict[str, Any] | None:
    name = str(payload.get("tool_name", ""))
    raw_input = payload.get("tool_input")
    tool_input: dict[str, Any] = raw_input if isinstance(raw_input, dict) else {}
    session_id = str(payload["session_id"])
    folder = open_session(payload)
    cwd = str(payload.get("cwd") or os.getcwd())
    if name == "Bash":
        command = str(tool_input.get("command", ""))
        args = gate_call(command)
        if args is not None:
            agent = payload.get("agent_id")
            identity = ["--session", session_id, "--call", str(payload["tool_use_id"])]
            identity += ["--agent", str(agent)] if agent else []
            line = ["python3", str(SCRIPT), args[0], *identity, *args[1:]]
            return updated({**tool_input, "command": shlex.join(line)})
        if names_gate(command):
            return deny(CHAINED)
        if f"{FOLDER_NAME}/" in command:
            return deny(RECORDS_ONLY)
    path = tool_input.get("file_path") or tool_input.get("notebook_path")
    if (
        name in EDIT_TOOLS
        and path
        and inside(os.path.join(cwd, str(path)), gate_root())
    ):
        return deny(RECORDS_ONLY)
    allowed = gated(payload, folder, name, tool_input, cwd)
    touched = {str(r) for r in changed_repo(name, tool_input, cwd)}
    if allowed is None and touched:
        state = load_state(folder)
        stored = state.get("repos")
        known: list[str] = stored if isinstance(stored, list) else []
        if not touched <= set(known):
            save_state(folder, {**state, "repos": sorted({*known, *touched})})
    return allowed


def changed_repo(name: str, tool_input: dict[str, Any], cwd: str) -> list[Path]:
    found = edit_target(name, tool_input, cwd)
    if found:
        return [found[1].absolute()]
    command = str(tool_input.get("command", "")) if name == "Bash" else ""
    return committed_repos(command, cwd)


def unmeasurable(exc: Exception) -> str:
    return f"{UNMEASURABLE}: {next(iter(str(exc).splitlines()), '')}"


def status_for_post(folder: Path) -> tuple[str, str]:
    """The post text and first line; a state that cannot be measured says so
    instead of dropping the status."""
    try:
        gate = evaluate(folder)
        first_line = next(iter(gate.text.splitlines()), "")
    except Exception as exc:  # noqa: BLE001
        if not isinstance(exc, Unmeasurable):
            with contextlib.suppress(OSError):
                append_jsonl(
                    folder / "errors.jsonl",
                    [{"at": now(), "mode": "post", "error": repr(exc)}],
                )
        line = unmeasurable(exc)
        return line, line
    return gate.post, first_line


def gated(
    payload: dict[str, Any],
    folder: Path,
    name: str,
    tool_input: dict[str, Any],
    cwd: str,
) -> dict[str, Any] | None:
    asks = load_asks(folder)
    if not asks:
        return None
    short = short_name(name)
    if short in POST_TOOLS:
        return with_status(short, tool_input, *status_for_post(folder))
    if resolving(name, tool_input):
        gate = evaluate(folder)
        if not gate.passed or short == "set_thread_resolved":
            return None if gate.passed else deny(gate.text)
        dirty = uncommitted(changed_repos(load_state(folder), plan_of(folder)))
        return deny(UNCOMMITTED.format(repo=dirty)) if dirty else None
    state = load_state(folder)
    if state["first_change"] is not None:
        return None
    if is_change(name, tool_input, cwd):
        gate = evaluate(folder)
        if gate.unplanned:
            return deny(f"{gate.text}\n{PLAN_HOW}")
        save_state(folder, {**state, "first_change": len(asks)})
        return None
    if payload.get("agent_id"):
        return None
    if name.startswith(BOOKKEEPING) or scratch_write(name, tool_input, cwd):
        return None
    gate = evaluate(folder)
    if set(gate.unplanned) <= set(state["busy_denied"]):
        return None
    if work_calls(timeline(transcript_path(payload))) < BUSY_CALLS:
        return None
    busy = sorted({*state["busy_denied"], *gate.unplanned})
    save_state(folder, {**state, "busy_denied": busy})
    return deny(f"{gate.text}\n{PLAN_HOW}")


def with_status(
    short: str, tool_input: dict[str, Any], post: str, first: str
) -> dict[str, Any] | None:
    """An owner post must carry the status: the full status under a message,
    its first line in a decision's question. Project harnesses refuse a hook
    that rewrites these tools' input, so a post without it is denied with the
    exact lines to add."""
    if short == "request_decision":
        if first in str(tool_input.get("question", "")):
            return None
        return deny(f"{STATUS_ASK_DECISION}\n\n（{first}）")
    if post.strip() in str(tool_input.get("text", "")):
        return None
    return deny(f"{STATUS_ASK_POST}\n\n{post}")


def resolving(name: str, tool_input: dict[str, Any]) -> bool:
    """A thread resolve or a merge: the calls that fail closed."""
    short = short_name(name)
    resolves = short == "set_thread_resolved" and tool_input.get("resolved") is True
    return resolves or merges(name, tool_input)


def record_agent(payload: dict[str, Any], tool_input: dict[str, Any]) -> None:
    response = payload.get("tool_response")
    agent = response.get("agentId") if isinstance(response, dict) else None
    if not agent or payload.get("agent_id"):
        return
    prompt_text = str(tool_input.get("prompt", "")).strip()
    row = {
        "agent_id": str(agent),
        "subagent_type": str(tool_input.get("subagent_type") or ""),
        "prompt_sha": sha256(prompt_text.encode("utf-8")),
        "at": now(),
    }
    append_jsonl(session_folder(str(payload["session_id"])) / "agents.jsonl", [row])


def post_tool(payload: dict[str, Any]) -> dict[str, Any] | None:
    raw_input = payload.get("tool_input")
    tool_input: dict[str, Any] = raw_input if isinstance(raw_input, dict) else {}
    if payload.get("tool_name") in AGENT_TOOLS:
        record_agent(payload, tool_input)
        return None
    command = str(tool_input.get("command", ""))
    if payload.get("tool_name") != "Bash" or gate_call(command) is None:
        return None
    folder = session_folder(str(payload["session_id"]))
    manifest = read_json(folder / "calls" / f"{safe(payload.get('tool_use_id'))}.json")
    rows = []
    for entry in manifest if isinstance(manifest, list) else []:
        path = Path(str(entry.get("path")))
        if not inside(str(path), folder):
            continue
        try:
            current = sha256(path.read_bytes())
        except OSError:
            continue
        if current == entry.get("sha256"):
            rows.append(
                {
                    "call": payload.get("tool_use_id"),
                    "agent_id": payload.get("agent_id"),
                    "path": str(path),
                    "sha256": current,
                    "at": now(),
                }
            )
    append_jsonl(folder / "attest.jsonl", rows)
    return None


def prompt(payload: dict[str, Any]) -> dict[str, Any] | None:
    folder = open_session(payload)
    add_asks(folder, parse_asks(str(payload.get("prompt", "")), now()))
    return None


def last_assistant_text(payload: dict[str, Any]) -> str:
    given = payload.get("last_assistant_message")
    if isinstance(given, str):
        return given
    for entry in reversed(transcript_entries([transcript_path(payload)])):
        message = entry.get("message")
        if not isinstance(message, dict) or message.get("role") != "assistant":
            continue
        content = message.get("content")
        texts = [
            str(item.get("text", ""))
            for item in (content if isinstance(content, list) else [])
            if isinstance(item, dict) and item.get("type") == "text"
        ]
        if isinstance(content, str):
            texts = [content]
        if texts:
            return "\n".join(texts)
    return ""


def stop(payload: dict[str, Any]) -> dict[str, Any] | None:
    folder = open_session(payload)
    asks = load_asks(folder)
    if not asks or any(a.get("source") != "terminal" for a in asks):
        return None
    if payload.get("stop_hook_active"):
        return None
    if load_state(folder)["first_change"] is None and not plan_of(folder):
        return None
    gate = evaluate(folder)
    if gate.passed or gate.text.splitlines()[0] in last_assistant_text(payload):
        return None
    return {
        "decision": "block",
        "reason": f"End your reply with this status:\n{gate.text}",
    }


HOOKS = {"prompt": prompt, "pre-tool": pre_tool, "post-tool": post_tool, "stop": stop}


def run_hook(mode: str, stdin_text: str) -> str:
    global hook_deadline
    hook_deadline = time.monotonic() + FINGERPRINT_SECONDS
    session_id = ""
    try:
        payload = json.loads(stdin_text)
        session_id = str(payload.get("session_id") or "")
        output = HOOKS[mode](payload)
    except Exception as exc:  # noqa: BLE001
        folder = session_folder(session_id) if session_id else gate_root()
        with contextlib.suppress(OSError):
            append_jsonl(
                folder / "errors.jsonl",
                [{"at": now(), "mode": mode, "error": repr(exc)}],
            )
        output = (
            failed_pre_tool(stdin_text, unmeasurable(exc))
            if mode == "pre-tool"
            else None
        )
        return json.dumps(output, ensure_ascii=False) if output else ""
    finally:
        hook_deadline = None
    return json.dumps(output, ensure_ascii=False) if output else ""


def failed_pre_tool(stdin_text: str, line: str) -> dict[str, Any] | None:
    """After an error, a resolve or merge is denied and an owner post still
    carries the status line; every other call goes through."""
    with contextlib.suppress(Exception):
        payload = json.loads(stdin_text)
        name = str(payload.get("tool_name", ""))
        tool_input = payload.get("tool_input")
        tool_input = tool_input if isinstance(tool_input, dict) else {}
        if resolving(name, tool_input):
            return deny(line)
        short = short_name(name)
        return (
            with_status(short, tool_input, line, line) if short in POST_TOOLS else None
        )
    return None


def check_ok(check: dict[str, Any], code: int, stdout: str) -> bool:
    expect = check.get("expect", "exit0")
    if expect == "nonzero":
        return code != 0
    if isinstance(expect, dict):
        return str(expect.get("stdout_contains")) in stdout
    return code == 0


def goal_key(goal: dict[str, Any]) -> str:
    """A goal's identity across plan updates: its ask, quote, outcome and checks."""
    content = {k: goal.get(k) for k in ("ask", "quote", "outcome", "checks")}
    return sha256(json.dumps(content, sort_keys=True).encode("utf-8"))


def quote_long_enough(quote: str, ask_text: str) -> bool:
    shown = "".join(quote.split())
    return len(shown) >= QUOTE_MIN or shown == "".join(ask_text.split())


def plan_problems(plan: Any, asks: list[dict[str, Any]], reads: Reads) -> list[str]:
    if not isinstance(plan, dict):
        return ["the plan must be a JSON object"]
    return plan_shape_problems(plan, asks) + grounding_problems(plan, asks, reads)


def plan_shape_problems(plan: dict[str, Any], asks: list[dict[str, Any]]) -> list[str]:
    texts = {a["id"]: normalise(str(a.get("text", ""))) for a in asks}
    problems = []
    keys: dict[str, int] = {}
    goals = plan.get("goals", [])
    excuses = plan.get("not_requests", [])
    if not isinstance(goals, list) or not isinstance(excuses, list):
        return ["goals and not_requests must be lists"]
    for key in ("artifacts", "urls"):
        values = plan.get(key, [])
        if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
            problems.append(f"{key} must be a list of strings")
    for n, goal in enumerate(goals):
        if not isinstance(goal, dict):
            problems.append(f"goal {n}: not an object")
            continue
        outcome = goal.get("outcome")
        if not isinstance(outcome, str) or not outcome.strip():
            problems.append(f"goal {n}: outcome must be a non-empty string")
        if goal_key(goal) in keys:
            problems.append(f"goal {n}: the same goal as goal {keys[goal_key(goal)]}")
        keys.setdefault(goal_key(goal), n)
        ask_id = goal.get("ask")
        if not isinstance(ask_id, str) or ask_id not in texts:
            problems.append(f"goal {n}: unknown ask id {ask_id!r}")
        elif normalise(str(goal.get("quote", ""))) not in texts[ask_id]:
            problems.append(f"goal {n}: quote not found in ask {ask_id}")
        elif not quote_long_enough(str(goal.get("quote", "")), texts[ask_id]):
            problems.append(
                f"goal {n}: quote needs {QUOTE_MIN} or more characters of the ask"
            )
        checks = goal.get("checks")
        if not isinstance(checks, list) or not checks:
            problems.append(f"goal {n}: no checks")
            continue
        if not any(isinstance(c, dict) and c.get("kind") == "cmd" for c in checks):
            problems.append(
                f"goal {n}: needs a machine check (a cmd), such as a linter "
                "or a test; a judge alone varies from run to run"
            )
        for c, check in enumerate(checks):
            kind = check.get("kind") if isinstance(check, dict) else None
            if kind == "eval":
                problems += [f"goal {n} check {c}: {p}" for p in eval_problems(check)]
            elif kind == "cmd" and not str(check.get("run") or "").strip():
                problems.append(f"goal {n} check {c}: cmd check with no run")
            elif kind == "cmd" and constant(str(check["run"])):
                problems.append(
                    f"goal {n} check {c}: `{str(check['run']).strip()}` always passes; "
                    "run something that can fail, such as a grep for the text "
                    "that will be posted, or the repository's linter or tests"
                )
            elif kind == "cmd" and not (
                check.get("expect", "exit0") in EXPECTS
                or isinstance(check.get("expect"), dict)
            ):
                problems.append(f"goal {n} check {c}: unknown expect")
            elif kind not in KINDS:
                problems.append(f"goal {n} check {c}: kind must be cmd, judge or eval")
    for n, excuse in enumerate(excuses):
        ask_id = excuse.get("ask") if isinstance(excuse, dict) else None
        if not isinstance(ask_id, str) or ask_id not in texts:
            problems.append(f"not_request {n}: unknown ask id {ask_id!r}")
    covered = {
        item.get("ask")
        for item in [*goals, *excuses]
        if isinstance(item, dict) and isinstance(item.get("ask"), str)
    }
    for ask_id in texts:
        if ask_id not in covered:
            problems.append(f"ask {ask_id}: neither a goal nor a not_request")
    return problems


def constant(run: str) -> bool:
    run = run.strip()
    return run in CONSTANT_RUNS or run.startswith(("echo ", "printf "))


def strings(value: Any) -> list[str] | None:
    if isinstance(value, list) and all(isinstance(v, str) and v for v in value):
        return value
    return None


def grounding_problems(
    plan: dict[str, Any], asks: list[dict[str, Any]], reads: Reads
) -> list[str]:
    """Each ask is read against what came before it and the sources it rests
    on, never from its surface words alone."""
    sources = {a["id"]: a.get("source") for a in asks}
    at = {a["id"]: str(a.get("at") or "") for a in asks}
    later = {i: {j for j in at if at[j] > at[i]} for i in at}
    entries = plan.get("grounding", [])
    if not isinstance(entries, list):
        return ["grounding must be a list with one entry per ask"]
    problems = []
    grounded: set[str] = set()
    for n, entry in enumerate(entries):
        ask_id = entry.get("ask") if isinstance(entry, dict) else None
        if not isinstance(ask_id, str) or ask_id not in sources:
            problems.append(f"grounding {n}: unknown ask id {ask_id!r}")
            continue
        if ask_id in grounded:
            problems.append(f"grounding {n}: ask {ask_id} is grounded twice")
        grounded.add(str(ask_id))
        where = f"grounding {n} (ask {ask_id})"
        problems += [
            f"{where}: {p}" for p in entry_problems(entry, sources, reads, later)
        ]
    for ask_id in sources:
        if ask_id not in grounded:
            problems.append(
                f"ask {ask_id}: no grounding entry. Read the messages before it "
                "and the sources it rests on, then add "
                '{"ask", "context", "sources", "readings", "chosen"}'
            )
    return problems


def is_file(path: str) -> bool:
    try:
        return Path(path).expanduser().is_file()
    except (OSError, RuntimeError, ValueError):
        return False


def entry_problems(
    entry: dict[str, Any],
    sources: dict[str, Any],
    reads: Reads,
    later: dict[str, set[str]],
) -> list[str]:
    ask_id = entry["ask"]
    context = strings(entry.get("context", []))
    paths = strings(entry.get("sources"))
    problems = []
    if context is None:
        problems.append("context must be a list of message ids")
        context = []
    elif sources[ask_id] != "terminal" and not set(context) - {ask_id} - later[ask_id]:
        problems.append(
            "context needs the ids of the messages before this ask that you "
            "read (read_thread or read_messages_by_id), not only the ask itself "
            "or asks that came after it"
        )
    for message_id in context:
        if message_id not in reads.ids and message_id not in sources:
            problems.append(
                f"context id {message_id} was not read in this session; read it "
                "with read_messages_by_id first"
            )
    if not paths:
        problems.append(
            "sources must list the files or memory paths the ask rests on, "
            "opened in this session"
        )
        paths = []
    for path in paths:
        if path not in reads.inputs:
            problems.append(
                f"source {path!r} was not opened in this session; open it "
                "(Read, a command that names it, memory_read) before citing it"
            )
        elif path not in reads.memory and not is_file(path):
            problems.append(
                f"source {path!r} is neither a file on disk nor a memory path "
                "read with memory_read; cite the file or memory path itself"
            )
    readings = entry.get("readings")
    if not isinstance(readings, list) or not readings:
        problems.append("readings must list at least one reading of the ask")
        readings = []
    allowed = set(context) | set(paths)
    for k, item in enumerate(readings):
        text = item.get("reading") if isinstance(item, dict) else None
        grounds = strings(item.get("grounds")) if isinstance(item, dict) else None
        if not isinstance(text, str) or not text.strip():
            problems.append(f"reading {k}: reading must be a non-empty string")
        if not grounds:
            problems.append(f"reading {k}: grounds must list context ids or sources")
        for ground in grounds or []:
            if ground not in allowed:
                problems.append(
                    f"reading {k}: ground {ground!r} is not one of this entry's "
                    "context ids or sources"
                )
    chosen = entry.get("chosen")
    if type(chosen) is not int or not 0 <= chosen < len(readings):
        problems.append("chosen must be the index of one of the readings")
    return problems


def eval_problems(check: dict[str, Any]) -> list[str]:
    criteria, results = check.get("criteria"), check.get("results")
    problems = []
    if not isinstance(results, dict) or len(results) < 2:
        problems.append("eval results need 2 or more judges")
    elif not any(str(judge).startswith("gpt") for judge in results):
        problems.append("eval results need a gpt judge (GPT via ChatGPT Plus)")
    elif not all(isinstance(p, str) and os.path.isabs(p) for p in results.values()):
        problems.append("eval results need absolute paths")
    elif len({os.path.normpath(p) for p in results.values()}) < len(results):
        problems.append("eval results need a separate path for each judge")
    if not isinstance(criteria, str) or not os.path.isabs(criteria):
        return [*problems, "eval criteria must be an absolute path"]
    data = read_json(Path(criteria))
    items = data.get("criteria") if isinstance(data, dict) else None
    if not isinstance(items, list) or not items:
        return [*problems, f"{criteria} needs a JSON list of criteria"]
    names = [
        str(item.get("name")).strip()
        for item in items
        if isinstance(item, dict) and str(item.get("name") or "").strip()
    ]
    if len(set(names)) < len(names):
        problems.append("criteria need distinct names")
    for k, item in enumerate(items):
        for field in CRITERION_FIELDS:
            value = item.get(field) if isinstance(item, dict) else None
            if not isinstance(value, str) or not value.strip():
                problems.append(f"criterion {k} needs a non-empty {field}")
    return problems


def eval_failures(check: dict[str, Any]) -> list[str]:
    path = check["criteria"]
    try:
        raw = Path(path).read_bytes()
    except OSError:
        return [f"cannot read the criteria file {path}"]
    if sha256(raw) != check.get("criteria_sha"):
        return [f"the criteria in {path} changed after they were fixed"]
    names = [item["name"] for item in json.loads(raw)["criteria"]]
    reasons = []
    for judge, result in sorted(check["results"].items()):
        data = read_json(Path(result))
        if not isinstance(data, dict):
            reasons.append(f"judge {judge} has no JSON object at {result}")
        elif data.get("nonce") != check.get("nonce"):
            reasons.append(
                f"judge {judge}'s result {result} lacks the nonce "
                f"{check.get('nonce')}, so it was not written after the plan"
            )
        elif data.get("criteria_sha") != check.get("criteria_sha"):
            reasons.append(f"judge {judge}'s result {result} has another criteria_sha")
        elif not isinstance(data.get("scores"), dict):
            reasons.append(f"judge {judge}'s result {result} has no scores object")
        else:
            missing = [name for name in names if name not in data["scores"]]
            if missing:
                reasons.append(
                    f"judge {judge}'s result {result} has no score for "
                    + ", ".join(missing)
                )
    return reasons


def eval_key(check: dict[str, Any]) -> str:
    content = [check.get(k) for k in ("criteria", "results", "criteria_sha")]
    return json.dumps(content, sort_keys=True)


def eval_record(goal: dict[str, Any], check: dict[str, Any]) -> dict[str, Any]:
    return {
        "ask": goal.get("ask"),
        "criteria_sha": check.get("criteria_sha"),
        "results": sorted(check["results"].values()),
    }


def fix_criteria(plan: dict[str, Any], old: Any) -> list[str]:
    """Pin each eval check's criteria by hash and a nonce its results must
    carry, keeping both for an unchanged check. Criteria first fixed after a
    result exists, or changed for an ask whose earlier results exist, are
    refused."""
    old = old if isinstance(old, dict) else {}
    history = [
        *old.get("eval_history", []),
        *(
            eval_record(goal, check)
            for goal in old.get("goals", [])
            for check in goal.get("checks", [])
            if check.get("kind") == "eval"
        ),
    ]
    plan["eval_history"] = list(
        {json.dumps(h, sort_keys=True): h for h in history}.values()
    )
    earlier = {eval_key(c): c for c in eval_checks(old)}
    problems = []
    for n, goal in enumerate(plan["goals"]):
        for c, check in enumerate(goal["checks"]):
            if check.get("kind") != "eval":
                continue
            check["criteria_sha"] = sha256(Path(check["criteria"]).read_bytes())
            judged = [
                h
                for h in plan["eval_history"]
                if h["ask"] == goal.get("ask")
                and h["criteria_sha"] != check["criteria_sha"]
                and any(os.path.exists(p) for p in h["results"])
            ]
            if judged:
                problems.append(
                    f"goal {n} check {c}: ask {goal.get('ask')} already has results "
                    f"under other criteria ({judged[0]['results'][0]}), so its "
                    "criteria are fixed; changing them needs a new owner message"
                )
                continue
            prior = earlier.get(eval_key(check))
            if prior:
                check["fixed_at"] = prior.get("fixed_at")
                check["nonce"] = prior.get("nonce")
                continue
            found = [p for p in check["results"].values() if os.path.exists(p)]
            if found:
                problems.append(
                    f"goal {n} check {c}: the criteria must be fixed before any "
                    f"result exists, and {found[0]} is already there"
                )
            check["fixed_at"] = now()
            check["nonce"] = secrets.token_hex(8)
    return problems


class Writer:
    """Writes the CLI's records and the manifest the post-tool hook attests."""

    def __init__(self, folder: Path, call: str) -> None:
        self.folder = folder
        self.call = call
        self.written: list[dict[str, str]] = []

    def write(self, name: str, data: Any) -> None:
        path = self.folder / name
        raw = write_json(path, data)
        self.written.append({"path": str(path), "sha256": sha256(raw)})
        write_json(self.folder / "calls" / f"{safe(self.call)}.json", self.written)


def cli_plan(folder: Path, writer: Writer, file: str) -> int:
    try:
        plan = json.loads(Path(file).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"cannot read the plan file: {exc}")
        return 1
    state = load_state(folder)
    transcript = state.get("transcript")
    reads = session_reads(Path(transcript)) if transcript else Reads({}, set(), set())
    problems = plan_problems(plan, load_asks(folder), reads)
    if problems:
        print("\n".join(problems))
        return 1
    old = attested(folder, "plan.json")
    earlier = {
        (g.get("ask"), g.get("outcome")): g.get("added_after_change", False)
        for g in (old.get("goals", []) if isinstance(old, dict) else [])
    }
    late = state["first_change"] is not None
    problems = fix_criteria(plan, old)
    if problems:
        print("\n".join(problems))
        return 1
    for goal in plan["goals"]:
        goal["added_after_change"] = earlier.get(
            (goal.get("ask"), goal.get("outcome")), late
        )
        for check in goal["checks"]:
            if check.get("kind") == "cmd":
                check["cwd"] = os.path.abspath(str(check.get("cwd") or os.getcwd()))
    writer.write("plan.json", plan)
    for n, goal in enumerate(plan["goals"]):
        for c, check in enumerate(goal["checks"]):
            if check.get("kind") == "eval":
                shape = {
                    "nonce": check["nonce"],
                    "criteria_sha": check["criteria_sha"],
                    "scores": {"<criterion name>": "..."},
                }
                print(f"goal {n} check {c}: each judge's result is {json.dumps(shape)}")
    return 0


def run_cmd(check: dict[str, Any]) -> tuple[int, str, str]:
    try:
        done = subprocess.run(  # noqa: S602
            str(check["run"]),
            shell=True,
            cwd=check["cwd"],
            capture_output=True,
            text=True,
            timeout=CHECK_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return -1, "", f"timed out after {CHECK_TIMEOUT} s"
    except OSError as exc:
        return -1, "", repr(exc)
    return done.returncode, done.stdout, done.stdout + done.stderr


def cli_run(folder: Path, writer: Writer, only: int | None) -> int:
    """Run the plan's cmd and eval checks, or only goal `only`'s, keeping the other
    goals' results from the last run while the work is unchanged since."""
    plan = attested(folder, "plan.json")
    if not isinstance(plan, dict):
        print(f"no plan yet: run python3 {SCRIPT} plan --file <it> first")
        return 1
    if only is not None and not 0 <= only < len(plan["goals"]):
        print(f"no goal {only}: the plan has goals 0 to {len(plan['goals']) - 1}")
        return 1
    results = []
    for g, goal in enumerate(plan["goals"]):
        if only is not None and g != only:
            continue
        for c, check in enumerate(goal["checks"]):
            kind = check.get("kind")
            if kind == "cmd":
                code, stdout, output = run_cmd(check)
                ok = check_ok(check, code, stdout)
            elif kind == "eval":
                reasons = eval_failures(check)
                ok, code = not reasons, 1 if reasons else 0
                output = "\n".join(reasons)
            else:
                continue
            tail = "\n".join(output.splitlines()[-TAIL_LINES:])
            print(f"goal {g} check {c}: {'ok' if ok else 'FAILED'} (exit {code})")
            if not ok:
                print(tail)
            results.append(
                {
                    "goal": g,
                    "goal_key": goal_key(goal),
                    "check": c,
                    "exit": code,
                    "ok": ok,
                    "tail": tail,
                    "out_sha": sha256(output.encode("utf-8")),
                }
            )
    current = fingerprint(session_repos(load_state(folder), plan), plan)
    for row in results:
        row["fingerprint"] = current
    fresh = {row["goal_key"] for row in results}
    wanted = {goal_key(goal) for goal in plan["goals"]}
    old = attested(folder, "run.json")
    kept = [
        row
        for row in (old.get("results", []) if isinstance(old, dict) else [])
        if row.get("goal_key") in wanted - fresh and row.get("fingerprint") == current
    ]
    writer.write(
        "run.json",
        {"results": kept + results, "fingerprint": current, "at": now()},
    )
    return 0


BRIEF_HEAD = """Check finished work against the owner's own words. You did not do \
this work, and nobody tells you what was done: find out from the real outputs. \
Do not edit anything. PR descriptions, commit messages, summaries and code \
comments are claims, not evidence."""

BRIEF_STEPS = """## What to do

1. For each ask, write the goals a reader could check, one line each. State \
outcomes, not steps. Include the purpose behind the ask when the ask states or \
plainly implies it, because that is what usually goes missing.
2. If the work evaluates, scores or compares anything (old against new, \
options, drafts, titles), that evaluation must be listed under Evaluations \
fixed before results. Read its criteria file and check that each criterion is \
explicit, says why it is worth measuring and gives grounds a reader can check. \
Read every judge's result, GPT included; each must carry the nonce listed, so \
every judge ran after the plan. Confirm that the gpt result was produced by GPT \
from a log or the output of the GPT call that you can find; if you find none, \
the ask is could_not_check. An ask served by a comparison that is not listed, \
or whose criteria fail that test, is not_met.
3. For each goal, look at the real thing: read the diff, run the command, open \
the page, read the value. Try it the way the owner will use it. Run every \
command as `python3 {script} evidence --cwd <dir> -- <command> <args>`, one \
command with no pipes or chaining; it records the output and prints an evidence \
id. When a repository has a verification skill listed above, follow it to drive \
the real product. A met verdict may cite only commands that exited 0, so write \
a check that something is absent so that it passes with exit 0, for example \
`sh -c '! grep -q X file'`.
4. Give every ask one verdict: met, not_met or could_not_check. A met verdict \
needs evidence you gathered yourself, each item one of \
{{"file": "<absolute path>", "line": <n>, "quote": "<text copied from the file>"}}, \
{{"evidence": "<evidence id>"}} or {{"url": "<url>", "quote": "<text on the page>"}}. \
Under contradicted, list each claim in the work that the evidence contradicts.
5. Write the JSON below to a file outside every repository (for example under \
/tmp) and run `python3 {script} verdict --file <it>`. If it lists problems, fix \
the file and run it again. Then reply with the file's content and nothing else.

{{"asks": [{{"ask": "<ask id>", "goals": ["<goal>"], "verdict": "met", \
"evidence": [{{"evidence": "<evidence id>"}}]}}], "contradicted": []}}"""


def plan_of(folder: Path) -> dict[str, Any]:
    plan = attested(folder, "plan.json")
    return plan if isinstance(plan, dict) else {}


def brief_text(folder: Path) -> str:
    plan = plan_of(folder)
    asks = [f"### {a['id']}\n{a.get('text', '')}" for a in load_asks(folder)]
    outputs = []
    for repo in session_repos(load_state(folder), plan):
        branch = git_run(repo, "rev-parse", "--abbrev-ref", "HEAD") or "?"
        head = git_run(repo, "rev-parse", "HEAD") or "?"
        outputs.append(f"- repository {repo}, branch {branch}, HEAD {head}")
        outputs += [
            f"- this repository's verification skill: drive the real product "
            f"with it: {skill}"
            for skill in sorted(repo.glob(".claude/skills/verify-*/SKILL.md"))
        ]
    outputs += [f"- file {path}" for path in plan.get("artifacts", [])]
    outputs += [f"- URL {url}" for url in plan.get("urls", [])]
    evaluations = []
    for check in eval_checks(plan):
        evaluations.append(
            f"- criteria {check['criteria']} (sha256 {check.get('criteria_sha')}, "
            f"fixed at {check.get('fixed_at')}, nonce {check.get('nonce')}; "
            "each judge's result must carry this nonce)"
        )
        evaluations += [
            f"  - judge {judge}: {path}"
            for judge, path in sorted(check["results"].items())
        ]
    return "\n\n".join(
        [
            BRIEF_HEAD,
            "## The owner's asks, word for word",
            *asks,
            "## Where the outputs are",
            "\n".join(outputs) or "- (none recorded)",
            "## Evaluations fixed before results",
            "\n".join(evaluations) or "- (none in the plan)",
            BRIEF_STEPS.format(script=SCRIPT),
        ]
    )


def cli_brief(folder: Path, writer: Writer) -> int:
    text = brief_text(folder)
    plan = plan_of(folder)
    count = len(list(folder.glob("brief-*.json")))
    writer.write(
        f"brief-{count + 1}.json",
        {
            "sha": sha256(text.encode("utf-8")),
            "text": text,
            "fingerprint": fingerprint(session_repos(load_state(folder), plan), plan),
            "at": now(),
        },
    )
    print(text)
    return 0


def cli_evidence(
    writer: Writer, agent: str | None, argv: list[str], cwd: str | None
) -> int:
    argv = argv[1:] if argv[:1] == ["--"] else argv
    if not argv:
        print(f"usage: python3 {SCRIPT} evidence -- <command> <args>")
        return 1
    try:
        done = subprocess.run(  # noqa: S603
            argv,
            capture_output=True,
            text=True,
            errors="replace",
            cwd=cwd,
            timeout=CHECK_TIMEOUT,
            check=False,
        )
        code, output = done.returncode, done.stdout + done.stderr
    except subprocess.TimeoutExpired:
        code, output = -1, f"timed out after {CHECK_TIMEOUT} s"
    except OSError as exc:
        code, output = -1, repr(exc)
    print(output.rstrip("\n"))
    print(f"exit: {code}")
    print(f"evidence id: {writer.call}")
    writer.write(
        f"evidence/{safe(writer.call)}.json",
        {
            "id": writer.call,
            "agent": agent,
            "argv": argv,
            "cwd": os.path.abspath(cwd or os.getcwd()),
            "exit": code,
            "out_sha": sha256(output.encode("utf-8")),
            "tail": "\n".join(output.splitlines()[-TAIL_LINES:]),
            "at": now(),
        },
    )
    return 0


def file_has(path: str, quote: str) -> bool:
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return normalise(quote) in normalise(text)


def page_has(url: str, quote: str) -> bool:
    if not url.startswith(("https://", "http://")):
        return False
    try:
        request = urllib.request.Request(url, headers={"User-Agent": BROWSER})  # noqa: S310
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
            raw = response.read(PAGE_BYTES).decode("utf-8", "replace")
    except (OSError, ValueError):
        return False
    text = html.unescape(re.sub(r"<[^>]+>", " ", raw))
    return normalise(quote) in normalise(text)


def evidence_problem(folder: Path, agent: str, ask_id: str, item: Any) -> str | None:
    if not isinstance(item, dict):
        return f"ask {ask_id}: evidence must be objects"
    quote = str(item.get("quote") or "")
    if "file" in item:
        if not quote.strip() or not file_has(str(item["file"]), quote):
            return f"ask {ask_id}: quote not found in {item['file']}"
    elif "evidence" in item:
        record = attested(folder, f"evidence/{safe(item['evidence'])}.json")
        if not isinstance(record, dict) or record.get("agent") != agent:
            return (
                f"ask {ask_id}: evidence id {item['evidence']} was not recorded "
                "by this agent's evidence command"
            )
    elif "url" in item:
        if not quote.strip():
            return f"ask {ask_id}: a url needs a quote"
    else:
        return f"ask {ask_id}: evidence needs file, evidence or url"
    return None


def failed_evidence(folder: Path, item: Any) -> bool:
    if not isinstance(item, dict) or "evidence" not in item:
        return False
    record = attested(folder, f"evidence/{safe(item['evidence'])}.json")
    return isinstance(record, dict) and record.get("exit") != 0


def verdict_problems(
    data: Any, asks: list[dict[str, Any]], folder: Path, agent: str
) -> list[str]:
    if not isinstance(data, dict) or not isinstance(data.get("asks"), list):
        return ["the verdict must be a JSON object with an asks list"]
    contradicted = data.get("contradicted", [])
    problems = []
    if not isinstance(contradicted, list) or not all(
        isinstance(c, str) for c in contradicted
    ):
        problems.append("contradicted must be a list of strings")
    known = {a["id"] for a in asks}
    seen = set()
    for n, entry in enumerate(data["asks"]):
        ask_id = entry.get("ask") if isinstance(entry, dict) else None
        if ask_id not in known:
            problems.append(f"entry {n}: unknown ask id {ask_id!r}")
            continue
        seen.add(ask_id)
        evidence = entry.get("evidence", [])
        if entry.get("verdict") not in VERDICTS:
            problems.append(f"ask {ask_id}: verdict must be one of {VERDICTS}")
        if not isinstance(evidence, list):
            problems.append(f"ask {ask_id}: evidence must be a list")
            continue
        if entry.get("verdict") == "met" and not evidence:
            problems.append(f"ask {ask_id}: met with no evidence")
        for item in evidence:
            problem = evidence_problem(folder, agent, str(ask_id), item)
            if problem:
                problems.append(problem)
        failed = [i["evidence"] for i in evidence if failed_evidence(folder, i)]
        if entry.get("verdict") == "met" and failed:
            problems.append(
                f"ask {ask_id}: met cites a command that exited non-zero "
                f"({', '.join(map(str, failed))}); write a negative check so "
                "that it exits 0, for example sh -c '! grep -q X file'"
            )
    problems += [f"ask {a}: no verdict" for a in sorted(known - seen)]
    return problems


def cli_verdict(folder: Path, writer: Writer, agent: str | None, file: str) -> int:
    if not agent:
        print(MAIN_LOOP_VERDICT)
        return 1
    try:
        data = json.loads(Path(file).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"cannot read the verdict file: {exc}")
        return 1
    problems = verdict_problems(data, load_asks(folder), folder, agent)
    if problems:
        print("\n".join(problems))
        return 1
    for entry in data["asks"]:
        urls = [i for i in entry.get("evidence", []) if "url" in i]
        if entry["verdict"] == "met" and not all(
            page_has(str(i["url"]), str(i["quote"])) for i in urls
        ):
            print(f"ask {entry['ask']}: a quoted page did not show its quote")
            entry["verdict"] = "could_not_check"
    plan = plan_of(folder)
    current = fingerprint(session_repos(load_state(folder), plan), plan)
    writer.write(
        f"verdicts/{safe(writer.call)}.json",
        {**data, "agent": agent, "fingerprint": current, "at": now()},
    )
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="goal_gate.py")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in (*SUBCOMMANDS, *HOOKS):
        command = sub.add_parser(name)
        if name in SUBCOMMANDS:
            command.add_argument("--session")
            command.add_argument("--call")
            command.add_argument("--agent")
        if name == "run":
            command.add_argument("--goal", type=int)
        if name in ("plan", "verdict"):
            command.add_argument("--file", required=True)
        if name == "evidence":
            command.add_argument("--cwd")
            command.add_argument("argv", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv[1:])
    if args.command in HOOKS:
        output = run_hook(args.command, sys.stdin.read())
        if output:
            print(output)
        return 0
    if not args.session or not args.call:
        print(NO_IDENTITY, file=sys.stderr)
        return 2
    try:
        return cli(args)
    except Unmeasurable as exc:
        print(f"{UNMEASURABLE}: {exc}")
        return 1


def cli(args: argparse.Namespace) -> int:
    folder = session_folder(args.session)
    writer = Writer(folder, args.call)
    if args.command == "brief":
        return cli_brief(folder, writer)
    if args.command == "evidence":
        return cli_evidence(writer, args.agent, args.argv, args.cwd)
    code = 0
    if args.command == "plan":
        code = cli_plan(folder, writer, args.file)
    elif args.command == "run":
        code = cli_run(folder, writer, args.goal)
    elif args.command == "verdict":
        code = cli_verdict(folder, writer, args.agent, args.file)
    if code == 0:
        print(evaluate(folder, writer.written).text or "検証：オーナーの頼みなし")
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv))
