"""Keep a transcript-shaped log of tool calls where the host gives hooks no transcript.

claude.ai project threads (2026-12) run hooks with an empty `transcript_path`, so the
hooks that read the transcript saw nothing. This PostToolUse/PostToolUseFailure hook
writes each call in the transcript's own line format to
~/.claude/devkit-transcripts/<session>.jsonl, with subagents' calls under
<session>/subagents/, and `transcript_path()` points readers there. An Agent or
Task call keeps the id of the subagent it ran, so `agent_links()` can tie that
call to the subagent's own log (in a real transcript, the tool result's
`toolUseResult.agentId` does the same).
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

READS = re.compile(
    r"^mcp__hearthbot__(read_messages_by_id|read_thread|read_project_chat)$"
)


def message_rows(response: object) -> list[dict[str, str]]:
    """The id, author and body of each message row in a read tool's result."""
    if isinstance(response, dict):
        response = response.get("content")
    if isinstance(response, list):
        response = "\n".join(
            str(item.get("text", "")) for item in response if isinstance(item, dict)
        )
    if not isinstance(response, str):
        return []
    rows: list[dict[str, str]] = []
    decoder = json.JSONDecoder()
    start = response.find('{"')
    while start != -1:
        try:
            data, end = decoder.raw_decode(response, start)
        except ValueError:
            start = response.find('{"', start + 1)
            continue
        found = data.get("messages") if isinstance(data, dict) else None
        for row in found if isinstance(found, list) else []:
            if isinstance(row, dict) and row.get("id"):
                keep = ("id", "author", "body")
                rows.append({k: str(row.get(k) or "") for k in keep})
        start = response.find('{"', end)
    return rows


def log_dir() -> Path:
    return Path.home() / ".claude" / "devkit-transcripts"


def _safe(value: object) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(value))


def transcript_path(payload: dict[str, Any]) -> Path:
    given = str(payload.get("transcript_path") or "")
    if given:
        return Path(given)
    return log_dir() / f"{_safe(payload.get('session_id', ''))}.jsonl"


def subagent_log(transcript: Path, agent: str) -> Path | None:
    folder = transcript.with_suffix("") / "subagents"
    for name in (f"{_safe(agent)}.jsonl", f"agent-{_safe(agent)}.jsonl"):
        if (folder / name).is_file():
            return folder / name
    return None


def agent_links(transcript: Path) -> dict[str, Path]:
    """Each main-loop Agent or Task call's id, mapped to its subagent's log."""
    try:
        lines = transcript.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {}
    links: dict[str, Path] = {}
    for line in lines:
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        message = obj.get("message") if isinstance(obj, dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        result = obj.get("toolUseResult") if isinstance(obj, dict) else None
        for item in content if isinstance(content, list) else []:
            if not isinstance(item, dict):
                continue
            agent = item.get("agent_id") if item.get("type") == "tool_use" else None
            use_id = item.get("id")
            if item.get("type") == "tool_result" and isinstance(result, dict):
                agent, use_id = result.get("agentId"), item.get("tool_use_id")
            log = subagent_log(transcript, str(agent)) if agent else None
            if log and use_id:
                links[str(use_id)] = log
    return links


def record(payload: dict[str, Any], failed: bool) -> None:
    if payload.get("transcript_path") or not payload.get("session_id"):
        return
    name = payload.get("tool_name")
    tool_input = payload.get("tool_input")
    if not isinstance(name, str) or not isinstance(tool_input, dict):
        return
    path = transcript_path(payload)
    agent = payload.get("agent_id")
    if agent:
        path = path.with_suffix("") / "subagents" / f"{_safe(agent)}.jsonl"
    use_id = str(payload.get("tool_use_id") or "")
    use = {"type": "tool_use", "id": use_id, "name": name, "input": tool_input}
    response = payload.get("tool_response")
    if not agent and isinstance(response, dict) and response.get("agentId"):
        use["agent_id"] = str(response["agentId"])
    message: dict[str, Any] = {"content": [use]}
    if isinstance(payload.get("model"), str):
        message["model"] = payload["model"]
    lines = [{"message": message}]
    if failed:
        result = {"type": "tool_result", "tool_use_id": use_id, "is_error": True}
        lines.append({"message": {"content": [result]}})
    elif READS.match(name):
        rows = message_rows(response)
        if rows:
            # goal_gate and owner_words see which owner messages were read here.
            text = json.dumps({"messages": rows}, ensure_ascii=False)
            result = {"type": "tool_result", "tool_use_id": use_id, "content": text}
            lines.append({"message": {"content": [result]}})
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        for line in lines:
            handle.write(json.dumps(line, ensure_ascii=False) + "\n")


def main(argv: list[str]) -> int:
    try:
        payload = json.loads(sys.stdin.read())
        if isinstance(payload, dict):
            record(payload, failed=argv[1:2] == ["failed"])
    except Exception as exc:  # noqa: BLE001
        print(f"call_log: {exc!r}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
