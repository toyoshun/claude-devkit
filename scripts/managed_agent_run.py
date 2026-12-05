"""Run one Claude Managed Agents session on a repository and wait for its answer.

    python3 managed_agent_run.py --agent ID --environment ID --repo URL \
        --prompt TEXT [--budget-cents 100] [--timeout 1800] \
        [--report FILE] [--patch FILE]

Needs ANTHROPIC_API_KEY. GITHUB_TOKEN, when set, is passed as the mounted
repository's token so a private repository clones; give it read access only.
The session's final message is the report. A fenced ```patch block in it (a
`git diff` against the checkout) is cut out and written to --patch, so the
caller, not the sandbox, decides whether to push anything.

Exit 0 when the agent finished its turn; 1 when it stopped for another reason
(budget reached, timeout, error); 2 on bad arguments or an API failure. The
report always ends with the session id, its list cost and active time.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from typing import Any, NamedTuple

API = "https://api.anthropic.com/v1"
HEADERS = {
    "anthropic-version": "2026-10-21",
    "anthropic-beta": "managed-agents-2026-04-01",
    "content-type": "application/json",
}
MOUNT = "/workspace/repo"
PATCH_RE = re.compile(r"^```patch\n(.*?)^```[ \t]*$\n?", re.DOTALL | re.MULTILINE)


class ApiError(Exception):
    pass


def call(
    method: str, path: str, key: str, body: dict[str, Any] | None = None
) -> dict[str, Any]:
    data = json.dumps(body).encode() if body is not None else None
    for attempt in range(4):
        req = urllib.request.Request(  # noqa: S310
            API + path, data=data, method=method, headers={**HEADERS, "x-api-key": key}
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310
                result: dict[str, Any] = json.loads(resp.read() or b"{}")
                return result
        except urllib.error.HTTPError as err:
            detail = err.read().decode(errors="replace")[:500]
            # A POST that reached the server may have started a paid session.
            retry = (429,) if method == "POST" else (429, 500, 502, 503, 529)
            if err.code in retry and attempt < 3:
                time.sleep(2**attempt * 5)
                continue
            raise ApiError(f"{method} {path} answered {err.code}: {detail}") from err
        except urllib.error.URLError as err:
            if method == "GET" and attempt < 3:
                time.sleep(2**attempt * 5)
                continue
            raise ApiError(f"{method} {path} failed: {err.reason}") from err
    raise ApiError(f"{method} {path} failed after retries")


def start(args: argparse.Namespace, key: str) -> str:
    repo: dict[str, Any] = {
        "type": "github_repository",
        "url": args.repo,
        "mount_path": MOUNT,
    }
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        repo["authorization_token"] = token
    session = call(
        "POST",
        "/sessions",
        key,
        {
            "agent": args.agent,
            "environment_id": args.environment,
            "resources": [repo],
            "budget": {
                "type": "limit",
                "max_list_cost": {"amount": str(args.budget_cents), "currency": "USD"},
            },
        },
    )
    session_id: str = session["id"]
    message = {"type": "text", "text": args.prompt}
    call(
        "POST",
        f"/sessions/{session_id}/events",
        key,
        {"events": [{"type": "user.message", "content": [message]}]},
    )
    return session_id


def events(session_id: str, key: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    page = ""
    while True:
        query = "?limit=100&order=asc" + (f"&page={page}" if page else "")
        result = call("GET", f"/sessions/{session_id}/events{query}", key)
        found.extend(result.get("data", []))
        page = result.get("next_page") or ""
        if not page:
            return found


def wait_for_stop_reason(session_id: str, key: str, timeout: float, poll: float) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = call("GET", f"/sessions/{session_id}", key).get("status")
        if status == "terminated":
            return "terminated"
        if status == "idle":
            reason = stop_after_message(events(session_id, key))
            if reason is not None:
                return reason
        time.sleep(poll)
    call(
        "POST",
        f"/sessions/{session_id}/events",
        key,
        {"events": [{"type": "user.interrupt"}]},
    )
    return "timeout"


def stop_after_message(all_events: list[dict[str, Any]]) -> str | None:
    since = [e["type"] for e in all_events]
    if "user.message" not in since:
        return None
    all_events = all_events[len(since) - since[::-1].index("user.message") :]
    for event in reversed(all_events):
        if event["type"] == "session.status_idle":
            reason: str = (event.get("stop_reason") or {}).get("type", "idle")
            return reason
    return None


def final_text(all_events: list[dict[str, Any]]) -> str:
    for event in reversed(all_events):
        if event["type"] == "agent.message":
            parts = [c.get("text", "") for c in event.get("content", [])]
            return "".join(p for p in parts if p).strip()
    return ""


class Answer(NamedTuple):
    report: str
    patch: str


def split_patch(text: str) -> Answer:
    blocks = list(PATCH_RE.finditer(text))
    if not blocks:
        return Answer(text, "")
    last = blocks[-1]
    report = (text[: last.start()] + text[last.end() :]).strip()
    return Answer(report, last.group(1))


def footer(session: dict[str, Any], stop: str) -> str:
    usage = session.get("usage") or {}
    cents = float((usage.get("list_cost") or {}).get("amount") or 0)
    seconds = round(float(usage.get("active_seconds") or 0))
    return (
        f"Session `{session.get('id')}`: stopped by {stop}, "
        f"list cost ${cents / 100:.2f}, active {seconds} s."
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--agent", required=True)
    parser.add_argument("--environment", required=True)
    parser.add_argument("--repo", required=True, help="https://github.com/OWNER/REPO")
    parser.add_argument("--prompt", required=True)
    parser.add_argument("--budget-cents", type=int, default=100)
    parser.add_argument("--timeout", type=float, default=1800, help="seconds")
    parser.add_argument("--poll", type=float, default=15, help=argparse.SUPPRESS)
    parser.add_argument("--report")
    parser.add_argument("--patch")
    args = parser.parse_args(argv)
    key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not key:
        print("ANTHROPIC_API_KEY is not set", file=sys.stderr)
        return 2
    try:
        session_id = start(args, key)
        print(f"Started session {session_id}", flush=True)
        stop = wait_for_stop_reason(session_id, key, args.timeout, args.poll)
        report, patch = split_patch(final_text(events(session_id, key)))
        session = call("GET", f"/sessions/{session_id}", key)
    except (ApiError, OSError, ValueError, KeyError) as err:
        print(err, file=sys.stderr)
        return 2
    text = (
        (report or "The agent sent no final message.") + "\n\n" + footer(session, stop)
    )
    print(text)
    if args.report:
        with open(args.report, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    if args.patch and patch:
        with open(args.patch, "w", encoding="utf-8") as fh:
            fh.write(patch)
    return 0 if stop == "end_turn" else 1


if __name__ == "__main__":
    sys.exit(main())
