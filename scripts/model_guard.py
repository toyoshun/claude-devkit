"""Keep Fable sessions to planning, and make whoever starts a session name its model.

The owner's rule (rules/thread-budget.md): Fable writes hard plans, overall designs
and skills; building, screen work, relays and merges run on Opus or Sonnet. Prose
alone did not hold (2026-12-14: a stage thread ran on Fable for 15 hours of
execution and passed the week's budget), so this hook enforces it.

A session is plan-only when
- its own model is Fable (read from the transcript's latest main-loop assistant
  entry; where the host gives no transcript, as in claude.ai project threads,
  from the main loop's hook payload, whose `model` field the host sends there
  (seen 2026-12-14); a subagent's own model never counts), or
- its first prompt carries the marker `[fable-plan-only]`, which whoever starts
  a Fable thread must put in its instructions (checked below).

In a plan-only session the main loop may not edit a repository's code (Markdown
and text files, and any file outside a git working tree, such as a plan in /tmp,
stay open), merge, or do screen, browser or device work; after CALL_CAP calls
only chat, memory and Markdown edits remain. Each denial names the handoff to
follow. Subagents are never held: their calls neither count nor get denied, so a
Fable session's Opus or Sonnet subagent can run commands and hand back its
report (2026-12-17: such subagents' reports were lost to this hold).

For every session, a tool that starts another session must name its model:
- `start_thread` with no model is denied once (the same call again within 10
  minutes passes, in case the tool has no such field); with a Fable model it is
  denied unless its instructions carry the marker.
- `start_remote_control` with no model is denied once; with a Fable model always,
  because a Remote Control session does screen and device work.

An Opus main loop's mechanical calls (shell, screen, device, browser) are counted;
after ROUTINE_STREAK in a row with no edit, subagent or message between them (a new
prompt starts over), the next one is denied, at most MAX_NUDGES times a session,
asking that routine steps go to a Sonnet or Haiku subagent. The same call again
passes.

Modes: `pre-tool` (PreToolUse), `prompt` (UserPromptSubmit), `status` (prints the
state of a session id), `report [days]` (per model: sessions, Opus routine calls,
nudges). A failing hook never stops the session.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

import deny_log

MARKER = "[fable-plan-only]"
FABLE = "fable"
CALL_CAP = 200
RETRY_WINDOW = 10 * 60

EDIT_TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit"})
TEXT_SUFFIXES = frozenset({".md", ".markdown", ".txt", ".rst"})
CHAT_PREFIXES = ("mcp__hearthbot__", "mcp__memory__")
SCREEN = re.compile(
    r"computer|remote-devices|device_|browser|chrome|playwright"
    r"|(start_remote_control|connect_device)$",
    re.I,
)
MERGE = re.compile(
    r"\bgh\b[^|;&\n]*\bpr\b[^|;&\n]*\bmerge\b|pulls/\d+/merge\b|auto_merge"
    r"|mergePullRequest|\bgit\s+push\b[^|;&\n]*(?:\s|:)(?:main|master)\b"
)
MERGE_TOOLS = re.compile(r"merge_pull_request|auto_merge", re.I)
FILE_TOOLS = re.compile(r"create_or_update_file|push_files|commit_files", re.I)
TAIL_BYTES = 256 * 1024
OPUS = "opus"
ROUTINE_STREAK = 25
MAX_NUDGES = 2
ROUTINE_TOOLS = re.compile(
    r"(^|__)computer(_|$)|device_bash|Claude_Browser__(navigate|browser_batch|form_input)"
    r"|claude-in-chrome__(navigate|browser_batch|form_input)"
)
WRITE_CHAT = re.compile(r"(post_message|request_decision|message_coordinator)$")
START_THREAD = re.compile(r"start_thread$")
START_RC = re.compile(r"start_remote_control$")

HANDOFF = (
    "Fable is for plans, designs and skills only (rules/thread-budget.md); this "
    "step is execution. Put the plan in a file, PR or doc, then hand off: in a "
    "project thread ask the coordinator (message_coordinator) for a new thread on "
    "Opus or Sonnet with the plan, the owner's messages and the next step, and "
    "stop here. In a Remote Control session, stop and tell the thread to restart "
    "it with model claude-opus-5-5 or claude-sonnet-5-5. Still allowed: anything "
    "but editing a repository's code, merging and screen or device work, and "
    "subagents on any model."
)


def state_dir() -> Path:
    return Path.home() / ".claude" / "devkit-model-guard"


def _safe(value: object) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(value))


def load(session: str) -> dict[str, Any]:
    if not session:
        return {}
    try:
        data = json.loads((state_dir() / f"{_safe(session)}.json").read_text("utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save(session: str, state: dict[str, Any]) -> None:
    if not session:
        return
    path = state_dir() / f"{_safe(session)}.json"
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(state), encoding="utf-8")
    os.replace(tmp, path)


class Locked:
    """Serialises one session's hook runs, so parallel tool calls keep its state."""

    def __init__(self, session: str) -> None:
        self.handle: Any = None
        if session:
            state_dir().mkdir(parents=True, exist_ok=True)
            self.handle = open(state_dir() / f"{_safe(session)}.lock", "a")  # noqa: SIM115

    def __enter__(self) -> None:
        if self.handle:
            fcntl.flock(self.handle, fcntl.LOCK_EX)

    def __exit__(self, *exc: object) -> None:
        if self.handle:
            self.handle.close()


def session_model(transcript: str) -> str:
    """The model of the latest main-loop assistant entry, or "" when unknown.

    Reads only the transcript's last TAIL_BYTES, so a long session stays cheap."""
    if not transcript:
        return ""
    try:
        with open(transcript, "rb") as raw:
            raw.seek(0, os.SEEK_END)
            raw.seek(max(0, raw.tell() - TAIL_BYTES))
            text = raw.read().decode("utf-8", "replace")
    except OSError:
        return ""
    model = ""
    for line in text.splitlines():
        if '"assistant"' not in line and '"api-request"' not in line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        value = entry_model(entry) if isinstance(entry, dict) else ""
        if value:
            model = value
    return model


def entry_model(entry: dict[str, Any]) -> str:
    """The main loop's model named by one transcript entry, or "".

    The assistant entry is written only after its tool calls ran, so on a session's
    first tool call the model is known only from the `api-request` entry the CLI
    writes before each request (seen 2026-12-14, Claude Code 2.1.323). Requests a
    subagent or a side query (titles, summaries on Haiku) made are skipped."""
    if entry.get("isSidechain"):
        return ""
    value: Any = ""
    if entry.get("type") == "assistant":
        value = (entry.get("message") or {}).get("model")
    elif entry.get("type") == "api-request":
        params = entry.get("params")
        source = str(entry.get("querySource") or "")
        if isinstance(params, dict) and not source.startswith(("agent", "side")):
            value = params.get("model")
            if isinstance(value, str) and "haiku" in value.lower():
                value = ""
    if isinstance(value, str) and value != "<synthetic>":
        return value
    return ""


def deny(reason: str) -> str:
    return json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }
    )


def strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for item in value.values() for s in strings(item)]
    if isinstance(value, list):
        return [s for item in value for s in strings(item)]
    return []


def model_of(tool_input: dict[str, Any]) -> str | None:
    """The input's model field: "" when empty, None when absent."""
    for key, value in tool_input.items():
        if "model" in key.lower() and isinstance(value, str):
            return value.strip()
    return None


def once(state: dict[str, Any], tool: str, tool_input: dict[str, Any]) -> bool:
    """True the first time this exact call is seen within RETRY_WINDOW."""
    key = hashlib.sha256(
        (tool + json.dumps(tool_input, sort_keys=True)).encode()
    ).hexdigest()[:16]
    now = time.time()
    seen = {k: t for k, t in state.get("held", {}).items() if now - t < RETRY_WINDOW}
    first = key not in seen
    seen[key] = now
    state["held"] = seen
    return first


def starter_check(state: dict[str, Any], tool: str, tool_input: dict[str, Any]) -> str:
    model = model_of(tool_input)
    fable = bool(model) and FABLE in str(model).lower()
    if START_THREAD.search(tool):
        marked = any(MARKER in s for s in strings(tool_input))
        if not model:
            if once(state, tool, tool_input):
                return deny(
                    "Name the new thread's model and effort (rules/thread-budget.md): "
                    "Sonnet/medium for routine, Opus/medium for judgement, Fable only "
                    "for a hard plan, design or skill. Call again with them set."
                )
            return ""
        if marked and not fable:
            return deny(
                f"Only a Fable thread's instructions carry {MARKER}: it would hold "
                "this thread to planning. Remove it, or quote the brief without it."
            )
        if fable and not marked:
            return deny(
                f"A Fable thread is plan-only. Put {MARKER} at the start of its "
                "instructions, scope it to the plan, design or skill text, and say "
                "which Opus or Sonnet thread runs the result; the marker makes the "
                "thread's hook hold it to planning. If the work includes building, "
                "Mac or screen sittings, relays or merges, start it on Opus and let "
                "it call a Fable subagent for the plan."
            )
        return ""
    if START_RC.search(tool):
        if fable:
            return deny(
                "A Remote Control session does device and screen work, which never "
                "runs on Fable. Start it with model claude-opus-5-5, or "
                "claude-sonnet-5-5 for a written procedure."
            )
        if not model and once(state, tool, tool_input):
            return deny(
                "Name the Remote Control session's model (claude-opus-5-5, or "
                "claude-sonnet-5-5 for a written procedure), so it does not start "
                "on the Mac's default model. Call again with model set."
            )
    return ""


def in_repository(path: str) -> bool:
    """Whether `path` lies inside a git working tree."""
    try:
        target = Path(path).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        return False
    return any((folder / ".git").exists() for folder in target.parents)


def plan_only_check(
    state: dict[str, Any], tool: str, tool_input: dict[str, Any]
) -> str:
    """ "" when a plan-only main loop may make the call, else the denial.

    Four limits: no edits of a repository's code, no merges, no screen or device
    work, and after CALL_CAP calls only chat, memory and Markdown edits."""
    calls = int(state.get("calls", 0)) + 1
    state["calls"] = calls
    why = state.get("why") or "This session is plan-only"
    if tool.startswith(CHAT_PREFIXES) and not SCREEN.search(tool):
        return ""
    if FILE_TOOLS.search(tool) and calls <= CALL_CAP:
        files = tool_input.get("files")
        paths = [str(tool_input.get("path") or tool_input.get("file_path") or "")]
        if isinstance(files, list):
            paths += [str(f.get("path", "")) for f in files if isinstance(f, dict)]
        if any(Path(x).suffix.lower() not in TEXT_SUFFIXES for x in paths if x):
            return deny(
                f"{why}: a repository's code is not written here, only its Markdown "
                f"and text files. {HANDOFF}"
            )
    if tool in EDIT_TOOLS:
        path = str(tool_input.get("file_path") or tool_input.get("notebook_path") or "")
        if Path(path).suffix.lower() in TEXT_SUFFIXES:
            return ""
        if in_repository(path) and calls <= CALL_CAP:
            return deny(
                f"{why}: a repository's code is not edited here, only its Markdown "
                f"and text files. {HANDOFF}"
            )
    if calls > CALL_CAP:
        return deny(
            f"{why}, and it has made {CALL_CAP} tool calls: the planning allowance is "
            f"used up. Only chat, memory and Markdown edits remain. {HANDOFF}"
        )
    command = str(tool_input.get("command", "")) if tool == "Bash" else ""
    if MERGE.search(command) or MERGE_TOOLS.search(tool):
        return deny(f"{why}: merges belong to the thread that runs the work. {HANDOFF}")
    if SCREEN.search(tool):
        return deny(
            f"{why}: screen, browser and device work never runs on Fable. {HANDOFF}"
        )
    return ""


def pre_tool(payload: dict[str, Any]) -> str:
    tool = str(payload.get("tool_name") or "")
    tool_input = payload.get("tool_input")
    if not tool or not isinstance(tool_input, dict):
        return ""
    session = str(payload.get("session_id") or "")
    with Locked(session):
        state = load(session)
        # The main loop's model is read on every call, so a session moved off
        # Fable is released; only the marker is sticky. A subagent's payload
        # names the subagent's own model, which never holds anything: a Fable
        # subagent (pstack's arena and interrogate seats) works in any session.
        subagent = bool(payload.get("agent_id"))
        model = session_model(str(payload.get("transcript_path") or ""))
        if not model:
            given = "" if subagent else str(payload.get("model") or "")
            model = given or str(state.get("model") or "")
        held = bool(state.get("marked"))
        why = str(state.get("why") or "")
        if FABLE in model.lower():
            held, why = True, f"This session runs on {model}"
        state["why"] = why
        out = starter_check(state, tool, tool_input)
        if model and model != state.get("model"):
            state["model"], state["streak"] = model, 0
        if not out and held and not subagent:
            out = plan_only_check(state, tool, tool_input)
        if not out and not subagent and OPUS in model.lower():
            out = routine_check(state, tool)
        save(session, state)
    return out


def is_routine(tool: str) -> bool | None:
    """True: mechanical call. False: writes or delegates. None: neither."""
    if tool == "Bash" or ROUTINE_TOOLS.search(tool):
        return True
    if (
        tool in EDIT_TOOLS
        or tool in ("Agent", "Task", "Skill")
        or WRITE_CHAT.search(tool)
    ):
        return False
    return None


def routine_check(state: dict[str, Any], tool: str) -> str:
    """Count an Opus main loop's routine calls; nudge after ROUTINE_STREAK in a row."""
    kind = is_routine(tool)
    if kind is None:
        return ""
    if not kind:
        state["streak"] = 0
        return ""
    state["routine"] = int(state.get("routine", 0)) + 1
    streak = int(state.get("streak", 0)) + 1
    state["streak"] = streak
    if streak < ROUTINE_STREAK or int(state.get("nudges", 0)) >= MAX_NUDGES:
        return ""
    state["streak"] = 0
    state["nudges"] = int(state.get("nudges", 0)) + 1
    return deny(
        f"Opus has made {ROUTINE_STREAK} mechanical calls in a row (shell, screen, "
        "device, browser). Routine steps (running scripts, renders and checks, "
        "waiting on CI, merging green PRs, replaying a click file, moving files) go "
        'to a subagent on a cheaper model: Agent tool with model "sonnet", or '
        '"haiku" for a plain command list, which returns only the result. Opus '
        "judges and writes. If this run is judgement (debugging, reading results), "
        "repeat the call and it goes through."
    )


def report(days: float) -> str:
    """One line per model: sessions, Opus routine calls and nudges in the last days."""
    cutoff = time.time() - days * 86400
    rows: dict[str, list[int]] = {}
    for path in state_dir().glob("*.json"):
        try:
            if path.stat().st_mtime < cutoff:
                continue
            data = json.loads(path.read_text("utf-8"))
            if not isinstance(data, dict):
                continue
            counts = [1, int(data.get("routine", 0)), int(data.get("nudges", 0))]
        except (OSError, ValueError, TypeError):
            continue
        row = rows.setdefault(str(data.get("model") or "unknown"), [0, 0, 0])
        for i, n in enumerate(counts):
            row[i] += n
    lines = [f"model_guard, last {days:g} days: model sessions routine_calls nudges"]
    lines += [f"{m} {r[0]} {r[1]} {r[2]}" for m, r in sorted(rows.items())]
    return "\n".join(lines)


def prompt(payload: dict[str, Any]) -> str:
    """Only a session's first prompt can carry the marker, so a later message that
    quotes a Fable thread's brief never holds an Opus or Sonnet session."""
    session = str(payload.get("session_id") or "")
    text = payload.get("prompt")
    if not session or not isinstance(text, str):
        return ""
    with Locked(session):
        state = load(session)
        state["streak"] = 0
        if state.get("prompted"):
            save(session, state)
            return ""
        state["prompted"] = True
        if MARKER in text:
            state.update(marked=True, why=f"This thread was started with {MARKER}")
        save(session, state)
    return ""


def main(argv: list[str]) -> int:
    mode = argv[1] if len(argv) > 1 else ""
    if mode == "report":
        try:
            days = float(argv[2]) if len(argv) > 2 else 7.0
        except ValueError:
            days = 7.0
        print(report(days))
        return 0
    if mode == "status" and len(argv) > 2:
        print(json.dumps(load(argv[2])))
        return 0
    if mode not in ("pre-tool", "prompt"):
        print(
            "usage: model_guard.py pre-tool | prompt | status <session>",
            file=sys.stderr,
        )
        return 2
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        out = pre_tool(payload) if mode == "pre-tool" else prompt(payload)
        if out:
            deny_log.record("model_guard", payload, out)
            print(out)
    except Exception as exc:  # noqa: BLE001
        print(f"model_guard: {exc!r}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    os.umask(0o077)
    sys.exit(main(sys.argv))
