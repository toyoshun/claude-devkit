"""Refuse the few calls a rule says never to make, and tabs left open at the end.

pre-tool  PreToolUse. Each entry of NEVER is one rule that used to be a sentence
          in `rules/`; a call that breaks it is refused every time, with what to
          do instead:
          - a page outside this machine opened in the Claude app's built-in
            browser (the owner uses their own Chrome; said "many times");
          - a repeating schedule that wakes an existing thread;
          - a shell command or a Read that would print a secret.
          A project thread's `no_reply_needed` while its checklist still shows a
          step in progress is refused once: it ends the turn, and a thread that
          expected to go on sat idle for up to six hours (2026-12-27, four
          times). It passes while an agent or command started in the background
          is still running, since its end wakes the thread, and when sent again
          right after the refusal, for any other real wait (a resumed agent, a
          command its timeout moved to the background).
stop      Stop. A turn that opened tabs in the owner's Chrome and closed fewer is
          sent back once to close them. A close that fails counts, because the
          group may be gone; a later turn is not asked again, because no turn can
          reach an earlier one's group.

It is a guard against a slip, not a sandbox: a secret can be printed in ways the
patterns do not know, and tabs opened by a subagent are not counted. Standard
library only and 3.9-safe; an error of its own lets the call through.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any, Callable, NamedTuple
from urllib.parse import urlparse

import deny_log
from call_log import transcript_path
from pstack_usage import tool_uses

Input = dict[str, Any]

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0", ""}  # noqa: S104
SECRET_NAME = (
    r"\w*(?:API_?KEY|ACCESS_KEY|PRIVATE_KEY|SECRET|SECRET_KEY|TOKEN|PASSWORD|PASSWD)"  # noqa: S105
)
SECRET_VALUE = rf"\$(?:{SECRET_NAME}\b|\{{{SECRET_NAME}(?::\d[^}}]*)?\}})"
PRINTS_SECRET = re.compile(
    rf"(?:echo|printf)\b.*{SECRET_VALUE}"
    rf"|printenv\s+{SECRET_NAME}\b"
    r"|(?:printenv|env|set)$"
    r"|gh\s+auth\s+(?:token\b|status\b.*(?:--show-token|\s-t\b))",
    re.S,
)
ENV_FILE = (
    r"\.env(?!\.(?:\w+\.)*(?:example|sample|template|dist|test|schema|defaults|md)\b)"
    r"(?:\.\w+)*"
)
PRINTS_ENV_FILE = re.compile(
    r"(?:cat|head|tail|less|more|bat|grep|egrep|rg|sed|awk|base64|xxd)\s(?:.*[\s/'\"])?"
    rf"{ENV_FILE}['\"]?(?:\s|$)",
    re.S,
)
ENV_PATH = re.compile(rf"(?:^|/){ENV_FILE}$")
SECRET_WORD = re.compile(r"key|token|secret|pass|auth|cred|api|[.*]", re.I)
# Stages of a pipeline that still show what they are given.
SHOWS = re.compile(r"(?:cat|head|tail|less|more|sort|uniq|tee|grep|egrep|rg)\b")
QUIET = re.compile(r"\s-\w*[cqlL]\w*\b|=\.\*")
QUOTED = re.compile(r"'[^']*'|\"[^\"]*\"")
TO_FILE = re.compile(r"(?<![2&])>(?!&)")
# A here-document's body is data for the command, not a command.
HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1.*?\n\s*\2\s*(?:\n|$)", re.S)


def outside_url(tool_input: Input) -> bool:
    items = [tool_input]
    actions = tool_input.get("actions")
    for action in actions if isinstance(actions, list) else []:
        if isinstance(action, dict) and isinstance(action.get("input"), dict):
            items.append(action["input"])
    for item in items:
        url = str(item.get("url") or "").strip()
        if not url or url in ("back", "forward") or url.startswith("about:"):
            continue
        parsed = urlparse(url if "://" in url else f"https://{url}")
        if parsed.scheme in ("http", "https") and (
            (parsed.hostname or "") not in LOCAL_HOSTS
        ):
            return True
    return False


def wakes_a_thread(tool_input: Input) -> bool:
    return bool(tool_input.get("cron_expression")) and not tool_input.get(
        "create_new_session_on_fire"
    )


def pipelines(command: str) -> list[list[str]]:
    """The command's pipelines as lists of stages, split outside quotes."""
    found: list[list[str]] = [[""]]
    quote = ""
    text = HEREDOC.sub("\n", command).replace("\\\n", " ")
    for at, char in enumerate(text):
        if quote:
            quote = "" if char == quote else quote
        elif char in "'\"":
            quote = char
        elif char == "|" and "|" not in (text[at - 1 : at], text[at + 1 : at + 2]):
            found[-1].append("")
            continue
        elif (
            char in ";\n|()"
            and text[at - 1 : at] != "$"
            or (
                char == "&"
                and text[at - 1 : at] != ">"
                and text[at + 1 : at + 2] != ">"
            )
        ):
            found.append([""])
            continue
        found[-1][-1] += char
    return [[stage.strip() for stage in stages] for stages in found]


def quiet(stage: str) -> bool:
    """A search that only counts or answers yes, or a sed that drops the value."""
    if re.match(r"sed\s+(?:-\w+\s+)*-i", stage):
        return True
    return bool(re.match(r"(?:e?grep|rg|sed)\b", stage) and QUIET.search(stage))


def without_pattern(stage: str) -> str:
    """A search's first argument is what it looks for, not a file it prints."""
    return re.sub(
        r"^(e?grep|rg)((?:\s+-\S+)*)\s+(?:'[^']*'|\"[^\"]*\"|\S+)", r"\1\2", stage
    )


def looks_for_other(stage: str) -> bool:
    """A search of the environment for something plainly not a secret."""
    search = re.match(r"e?grep\b|rg\b", stage)
    return bool(search) and not SECRET_WORD.search(stage)


def prints_secret(tool_input: Input) -> bool:
    for first, *rest in pipelines(str(tool_input.get("command") or "")):
        source = re.sub(r"\s*2>\S*", "", first).strip()
        if not (
            PRINTS_SECRET.match(source)
            or PRINTS_ENV_FILE.match(without_pattern(source))
        ):
            continue
        if source in ("env", "printenv", "set") and any(map(looks_for_other, rest)):
            continue
        stages = [QUOTED.sub("", stage) for stage in rest]
        if (
            all(SHOWS.match(s) and not quiet(s) for s in stages)
            and not quiet(source)
            and not TO_FILE.search(QUOTED.sub("", " ".join([source, *rest])))
        ):
            return True
    return False


def reads_env_file(tool_input: Input) -> bool:
    return bool(ENV_PATH.search(str(tool_input.get("file_path") or "")))


class Never(NamedTuple):
    tool: re.Pattern[str]
    broken: Callable[[Input], bool]
    reason: str


PRINTS_REASON = (
    "This would print a secret into the conversation, where it stays. Check that it "
    'exists without its value (`[ -n "$NAME" ] && echo set`, `cut -d= -f1`), or '
    "pass it straight to the command that needs it."
)
NEVER = (
    Never(
        re.compile(
            r"^mcp__(?:remote-devices__)?Claude_Browser__"
            r"(?:navigate|preview_start|tabs_create|browser_batch|request_access)$"
        ),
        outside_url,
        "The owner's web pages open in their own Chrome (`mcp__claude-in-chrome__*`), "
        "never in the app's built-in browser; a page on this machine is fine here. "
        "Read a public page with WebFetch or search. If Chrome is not connected, "
        "tell the owner so instead of switching.",
    ),
    Never(
        re.compile(r"__create_trigger$"),
        wakes_a_thread,
        "A repeating schedule starts a fresh session each time "
        "(`create_new_session_on_fire: true`): waking an existing thread re-reads "
        "its whole history on every run. See the `unattended-run` skill.",
    ),
    Never(re.compile(r"^Bash$"), prints_secret, PRINTS_REASON),
    Never(re.compile(r"^Read$"), reads_env_file, PRINTS_REASON),
)


ENDS_TURN = "mcp__hearthbot__no_reply_needed"
CHECKLIST = "mcp__hearthbot__update_progress_checklist"
STALL_REASON = (
    "This call ends the turn, and the checklist still shows a step in progress "
    "(✱). If any of it can be done now, do it instead: nothing wakes the thread to "
    "go on. A CI run that passes does not wake it either: set a reminder with "
    "`send_later` first. If you only wait for something that will wake you (a set "
    "reminder, the owner's answer), send the same call again right away and it "
    "passes. If the step is done, update the checklist first."
)


# As the session log writes them: ids of background work started, and reported.
# A start counts only where a result's text begins, not where a command quotes one.
STARTED = re.compile(
    r'"text":\s*"Async agent launched.{0,300}?agentId: (\w+)'
    r'|"content":\s*"Command running in background with ID: (\w+)'
)
REPORTED = re.compile(r'<agent-message from=\\?"(\w+)|<task-id>(\w+)</task-id>')


def background_running(path: Path) -> bool:
    def ids(pattern: re.Pattern[str]) -> set[str]:
        return {a or b for a, b in pattern.findall(log)}

    log = path.read_text(encoding="utf-8", errors="replace")
    return bool(ids(STARTED) - ids(REPORTED))


def stalls(payload: dict[str, Any]) -> bool:
    """The turn would end with a step in progress, and this was not said yet."""
    path = transcript_path(payload)
    before = [use for use in tool_uses([path]) if use[0] != payload.get("tool_use_id")]
    if before and before[-1][1] == ENDS_TURN and not before[-1][3]:
        return False  # the same call, right after this refusal
    lists = [
        str(given.get("text") or "")
        for _, name, given, ok, _ in before
        if name == CHECKLIST and ok
    ]
    return bool(lists) and "✱" in lists[-1] and not background_running(path)


def refusal(reason: str) -> str:
    decision = {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": reason,
    }
    return json.dumps({"hookSpecificOutput": decision})


def pre_tool(payload: dict[str, Any]) -> str:
    tool = str(payload.get("tool_name") or "")
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return ""
    if tool == ENDS_TURN:
        return refusal(STALL_REASON) if stalls(payload) else ""
    for rule in NEVER:
        if rule.tool.search(tool) and rule.broken(tool_input):
            return refusal(rule.reason)
    return ""


CHROME = "mcp__claude-in-chrome__"


def chrome_calls(name: str, tool_input: Input, ok: bool) -> list[tuple[str, Input]]:
    if not name.startswith(CHROME):
        return []
    short = name[len(CHROME) :]
    if short != "browser_batch":
        return [(short, tool_input)] if ok or short == "tabs_close_mcp" else []
    actions = tool_input.get("actions")
    return [
        (str(a.get("name", "")).split("__")[-1], a.get("input") or {})
        for a in (actions if isinstance(actions, list) else [])
        if isinstance(a, dict)
    ]


def open_tabs(uses: list[tuple[str, str, Input, bool, str]]) -> int:
    """Tabs the session opened in the owner's Chrome and has not closed."""
    count = 0
    for _, name, tool_input, ok, _ in uses:
        for short, given in chrome_calls(name, tool_input, ok):
            if short == "tabs_create_mcp":
                count += 1
            elif short == "tabs_close_mcp":
                count = max(0, count - 1)
            elif count == 0 and (
                (short == "tabs_context_mcp" and given.get("createIfEmpty"))
                or (short == "navigate" and given.get("tabId") is None)
            ):
                count = 1
    return count


def new_since_last_stop(payload: dict[str, Any], total: int) -> int:
    """Where this turn's calls start; notes where the next turn's will."""
    folder = Path.home() / ".claude" / "devkit-never-gate"
    path = folder / re.sub(r"[^\w-]", "_", str(payload.get("session_id") or "unknown"))
    try:
        seen = int(path.read_text())
    except (OSError, ValueError):
        seen = 0
    folder.mkdir(parents=True, exist_ok=True)
    path.write_text(str(total))
    return seen if seen <= total else 0


def stop(payload: dict[str, Any]) -> str:
    uses = tool_uses([transcript_path(payload)])
    start = new_since_last_stop(payload, len(uses))
    count = 0 if payload.get("stop_hook_active") else open_tabs(uses[start:])
    if not count:
        return ""
    reason = (
        f"This session left {count} tab(s) open in the owner's Chrome. Close them now "
        "with `tabs_close_mcp` (ids from `tabs_context_mcp`), because no later "
        "session can. If the owner must act in one, end the turn again: your reply "
        "has to say which tab stays and that they close it."
    )
    return json.dumps({"decision": "block", "reason": reason})


def main(argv: list[str]) -> int:
    modes: dict[str, Callable[[dict[str, Any]], str]] = {
        "pre-tool": pre_tool,
        "stop": stop,
    }
    mode = modes.get(argv[1] if len(argv) > 1 else "")
    if mode is None:
        print("usage: never_gate.py pre-tool|stop", file=sys.stderr)
        return 2
    try:
        payload = json.loads(sys.stdin.read())
        output = mode(payload)
        if output:
            deny_log.record("never_gate", payload, output)
            print(output)
    except Exception as exc:  # noqa: BLE001
        print(f"never_gate: {exc!r}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
