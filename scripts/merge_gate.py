"""Merge gate: a pull request merges only when CI on its head commit is green.

PreToolUse hook on Bash and on MCP merge tools. It reads the check runs and
commit statuses GitHub reports for the PR's head commit and denies the merge
while any of them is pending or failed. Turning on auto-merge counts as a
merge. A PR with no checks at all passes: the repository has no CI to wait on.
When GitHub cannot be asked, the merge passes and the hook says so; the merge
call needs the same API and fails on its own.
"""

from __future__ import annotations

import json
import re
import shlex
import subprocess
import sys
from typing import Any, Callable

Runner = Callable[[list[str], str], str]

PASSING = {"success", "neutral", "skipped"}
API_PATH_RE = re.compile(
    r"repos/([\w.{}-]+)/([\w.{}-]+)/pulls/(\d+)/(merge|ccr/auto_merge)(?![\w/])"
)
PR_URL_RE = re.compile(r"github\.com/([\w.-]+)/([\w.-]+)/pull/(\d+)")
REMOTE_RE = re.compile(r"[:/]([\w.-]+)/([\w.-]+?)(?:\.git)?/?$")
MCP_MERGE_RE = re.compile(r"merge_pull_request|auto_merge")


def run_gh(args: list[str], cwd: str) -> str:
    done = subprocess.run(  # noqa: S603
        ["gh", *args],  # noqa: S607
        cwd=cwd or None,
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    )
    return done.stdout


def run_git(args: list[str], cwd: str) -> str:
    done = subprocess.run(  # noqa: S603
        ["git", *args],  # noqa: S607
        cwd=cwd or None,
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    return done.stdout.strip()


def segments(command: str) -> list[list[str]]:
    text = command.replace("\\\n", " ")
    try:
        lexer = shlex.shlex(text, posix=True, punctuation_chars=";&|")
        lexer.whitespace_split = True
        words = list(lexer)
    except ValueError:
        words = text.split()
    parts: list[list[str]] = [[]]
    for word in words:
        if word and set(word) <= set(";&|"):
            parts.append([])
        else:
            parts[-1].append(word)
    return [p for p in parts if p]


def api_method(words: list[str]) -> str:
    method = ""
    for i, word in enumerate(words):
        if word in ("-X", "--method") and i + 1 < len(words):
            method = words[i + 1].upper()
        elif word.startswith("--method="):
            method = word.split("=", 1)[1].upper()
        elif word.startswith("-X") and len(word) > 2:
            method = word[2:].upper()
    return method


def bash_targets(command: str) -> list[tuple[str, str, str]]:
    """(owner, repo, number) for each merge in a shell command. Owner and repo
    are "" when the command means the current repository, number is "" when
    it means the current branch's PR."""
    found = []
    for words in segments(command):
        if len(words) < 3 or words[0] != "gh":
            continue
        if words[1] == "api" and api_method(words) == "PUT":
            for word in words[2:]:
                match = API_PATH_RE.search(word)
                if match:
                    owner, repo, number, _ = match.groups()
                    if "{" in owner or "{" in repo:
                        owner = repo = ""
                    found.append((owner, repo, number))
        elif words[1:3] == ["pr", "merge"]:
            refs = [w for w in words[3:] if not w.startswith("-")]
            ref = refs[0].lstrip("#") if refs else ""
            url = PR_URL_RE.search(ref)
            if url:
                found.append((url.group(1), url.group(2), url.group(3)))
            else:
                found.append(("", "", ref if ref.isdigit() else ""))
    return found


def mcp_target(tool_input: dict[str, Any]) -> tuple[str, str, str]:
    number = tool_input.get("pullNumber") or tool_input.get("pull_number") or ""
    return (
        str(tool_input.get("owner", "")),
        str(tool_input.get("repo", "")),
        str(number),
    )


def resolve(
    target: tuple[str, str, str], cwd: str, run: Runner, git: Runner
) -> tuple[str, str, str]:
    owner, repo, number = target
    if not owner:
        url = git(["remote", "get-url", "origin"], cwd)
        match = REMOTE_RE.search(url)
        if not match:
            raise ValueError(f"cannot read owner/repo from remote {url!r}")
        owner, repo = match.groups()
    if not number:
        branch = git(["branch", "--show-current"], cwd)
        query = f"repos/{owner}/{repo}/pulls?head={owner}:{branch}&state=open"
        number = run(["api", query, "--jq", ".[0].number"], cwd).strip()
        if not number.isdigit():
            raise ValueError(f"no open PR for branch {branch!r}")
    return owner, repo, number


def problems(owner: str, repo: str, number: str, cwd: str, run: Runner) -> list[str]:
    base = f"repos/{owner}/{repo}"
    sha = run(["api", f"{base}/pulls/{number}", "--jq", ".head.sha"], cwd).strip()
    runs = json.loads(
        run(
            [
                "api",
                f"{base}/commits/{sha}/check-runs?per_page=100",
                "--jq",
                "[.check_runs[] | {name, status, conclusion}]",
            ],
            cwd,
        )
        or "[]"
    )
    statuses = json.loads(
        run(
            [
                "api",
                f"{base}/commits/{sha}/status",
                "--jq",
                "[.statuses[] | {name: .context, state}]",
            ],
            cwd,
        )
        or "[]"
    )
    bad = []
    for check in runs:
        if check.get("status") != "completed":
            bad.append(f"{check.get('name')} still running")
        elif check.get("conclusion") not in PASSING:
            bad.append(f"{check.get('name')} {check.get('conclusion')}")
    for status in statuses:
        if status.get("state") != "success":
            bad.append(f"{status.get('name')} {status.get('state')}")
    return bad


def pre_tool(
    payload: dict[str, Any], run: Runner = run_gh, git: Runner = run_git
) -> str:
    name = str(payload.get("tool_name", ""))
    tool_input = payload.get("tool_input")
    tool_input = tool_input if isinstance(tool_input, dict) else {}
    cwd = str(payload.get("cwd", ""))
    if name == "Bash":
        targets = bash_targets(str(tool_input.get("command", "")))
    elif name.startswith("mcp__") and MCP_MERGE_RE.search(name):
        targets = [mcp_target(tool_input)]
    else:
        return ""
    reasons = []
    for target in targets:
        try:
            owner, repo, number = resolve(target, cwd, run, git)
            bad = problems(owner, repo, number, cwd, run)
        except Exception as exc:  # noqa: BLE001
            note = f"merge_gate: could not read CI for this merge ({exc!r}); not held."
            return json.dumps({"systemMessage": note})
        if bad:
            reasons.append(f"{owner}/{repo}#{number}: {', '.join(bad[:8])}")
    if not reasons:
        return ""
    reason = (
        "merge_gate: CI on the PR's head commit is not green, so the merge is "
        f"refused ({'; '.join(reasons)}). Fix the failure or wait for the run, "
        "then merge again."
    )
    return json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }
    )


def main(argv: list[str]) -> int:
    if len(argv) > 1 and argv[1] == "pre-tool":
        try:
            output = pre_tool(json.loads(sys.stdin.read()))
            if output:
                print(output)
        except Exception as exc:  # noqa: BLE001
            print(f"merge_gate: {exc!r}", file=sys.stderr)
        return 0
    print("usage: merge_gate.py pre-tool", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
