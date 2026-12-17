import json
from pathlib import Path
from typing import Any

import merge_gate
import pytest

ROOT = Path(__file__).resolve().parent.parent
GREEN = [{"name": "test", "status": "completed", "conclusion": "success"}]


def fake_gh(
    runs: list[dict[str, Any]], statuses: list[dict[str, Any]] | None = None
) -> tuple[merge_gate.Runner, list[list[str]]]:
    calls: list[list[str]] = []

    def run(args: list[str], cwd: str) -> str:
        calls.append(args)
        path = args[1]
        if path.endswith("/check-runs?per_page=100"):
            return json.dumps(runs)
        if path.endswith("/status"):
            return json.dumps(statuses or [])
        if "pulls?head=" in path:
            return "12\n"
        return "abc123\n"

    return run, calls


def fake_git(args: list[str], cwd: str) -> str:
    if args[:2] == ["remote", "get-url"]:
        return "http://local_proxy@127.0.0.1:1234/git/acme/app"
    return "feature"


def decide(name: str, tool_input: dict[str, Any], run: merge_gate.Runner) -> str:
    out = merge_gate.pre_tool(
        {"tool_name": name, "tool_input": tool_input, "cwd": "/r"}, run, fake_git
    )
    if not out:
        return "allow"
    data = json.loads(out)
    return "deny" if "hookSpecificOutput" in data else "note"


MERGES = [
    "gh api -X PUT repos/acme/app/pulls/12/merge -f merge_method=squash",
    "gh api --method PUT repos/acme/app/pulls/12/merge",
    "gh api -XPUT repos/{owner}/{repo}/pulls/12/merge",
    "gh api repos/acme/app/pulls/12/ccr/auto_merge -X PUT -f merge_method=squash",
    "cd /r && gh api -X PUT repos/acme/app/pulls/12/merge",
    "gh pr merge 12 --squash",
    "gh pr merge --squash",
    "gh pr merge https://github.com/acme/app/pull/12",
]


@pytest.mark.parametrize("command", MERGES)
def test_red_ci_refuses_every_merge_form(command: str) -> None:
    run, _ = fake_gh([{"name": "test", "status": "completed", "conclusion": "failure"}])
    assert decide("Bash", {"command": command}, run) == "deny"


@pytest.mark.parametrize("command", MERGES)
def test_green_ci_lets_every_merge_form_through(command: str) -> None:
    run, _ = fake_gh(GREEN)
    assert decide("Bash", {"command": command}, run) == "allow"


@pytest.mark.parametrize(
    "command",
    [
        "gh api repos/acme/app/pulls/12/merge",
        "gh api repos/acme/app/pulls/12",
        "gh api -X PUT repos/acme/app/pulls/12/ccr/review_threads",
        "echo 'gh api -X PUT repos/acme/app/pulls/12/merge'",
        "git merge --no-edit FETCH_HEAD",
    ],
)
def test_other_calls_are_not_looked_up(command: str) -> None:
    run, calls = fake_gh([])
    assert decide("Bash", {"command": command}, run) == "allow"
    assert calls == []


@pytest.mark.parametrize(
    "runs,statuses",
    [
        ([{"name": "test", "status": "in_progress", "conclusion": None}], []),
        ([{"name": "test", "status": "completed", "conclusion": "cancelled"}], []),
        ([{"name": "test", "status": "completed", "conclusion": "timed_out"}], []),
        (GREEN, [{"name": "ci/legacy", "state": "pending"}]),
        (GREEN, [{"name": "ci/legacy", "state": "failure"}]),
    ],
)
def test_pending_or_failed_checks_refuse(
    runs: list[dict[str, Any]], statuses: list[dict[str, Any]]
) -> None:
    run, _ = fake_gh(runs, statuses)
    assert decide("Bash", {"command": MERGES[0]}, run) == "deny"


def test_skipped_and_neutral_count_as_green() -> None:
    run, _ = fake_gh(
        [
            {"name": "a", "status": "completed", "conclusion": "skipped"},
            {"name": "b", "status": "completed", "conclusion": "neutral"},
        ],
        [{"name": "c", "state": "success"}],
    )
    assert decide("Bash", {"command": MERGES[0]}, run) == "allow"


def test_repository_without_ci_merges() -> None:
    run, _ = fake_gh([])
    assert decide("Bash", {"command": MERGES[0]}, run) == "allow"


def test_current_repo_and_branch_are_resolved() -> None:
    run, calls = fake_gh(GREEN)
    decide("Bash", {"command": "gh pr merge --squash"}, run)
    assert calls[0][1] == "repos/acme/app/pulls?head=acme:feature&state=open"
    assert calls[1][1] == "repos/acme/app/pulls/12"


def test_mcp_merge_tool_is_checked() -> None:
    run, calls = fake_gh(
        [{"name": "t", "status": "completed", "conclusion": "failure"}]
    )
    tool_input = {"owner": "acme", "repo": "app", "pullNumber": 12}
    assert decide("mcp__github__merge_pull_request", tool_input, run) == "deny"
    assert calls[0][1] == "repos/acme/app/pulls/12"


def test_lookup_failure_lets_the_merge_through_with_a_note() -> None:
    def broken(args: list[str], cwd: str) -> str:
        raise OSError("gh missing")

    assert decide("Bash", {"command": MERGES[0]}, broken) == "note"


def test_registered_on_bash_and_mcp_merge_tools() -> None:
    hooks = json.loads((ROOT / "hooks" / "devkit-hooks.json").read_text())["hooks"]
    entry = next(
        e for e in hooks["PreToolUse"] if "merge_gate.py" in e["hooks"][0]["command"]
    )
    assert entry["matcher"].startswith("Bash|")
    assert "merge_pull_request" in entry["matcher"]
