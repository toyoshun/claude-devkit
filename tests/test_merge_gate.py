import json
from pathlib import Path
from typing import Any

import merge_gate
import pytest

ROOT = Path(__file__).resolve().parent.parent
GREEN = [{"name": "test", "status": "completed", "conclusion": "success"}]
RED = [{"name": "test", "status": "completed", "conclusion": "failure"}]


@pytest.fixture(autouse=True)
def state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(merge_gate, "STATE", tmp_path / "state.json")


def fake_gh(
    runs: list[dict[str, Any]],
    statuses: list[dict[str, Any]] | None = None,
    red_pr: str = "",
) -> tuple[merge_gate.Runner, list[str]]:
    """GitHub where every PR has `runs`, or only `red_pr` (owner/repo/pulls/N)
    is red and the rest green. Records each API path asked."""
    calls: list[str] = []
    heads: dict[str, str] = {}

    def run(args: list[str], cwd: str) -> str:
        path = args[1]
        calls.append(path)
        if "pulls?head=" in path:
            return "12\n" if "head=acme:feature-x" in path else "7\n"
        if "/pulls/" in path:
            sha = f"sha{len(heads)}"
            heads[sha] = path.split("repos/")[1]
            return sha + "\n"
        sha = path.split("/commits/")[1].split("/")[0]
        if path.endswith("/status"):
            return json.dumps(statuses or [])
        if red_pr:
            return json.dumps(RED if heads[sha] == red_pr else GREEN)
        return json.dumps(runs)

    return run, calls


def fake_git(args: list[str], cwd: str) -> str:
    if args[:2] == ["remote", "get-url"]:
        if cwd.startswith("/nogit"):
            raise OSError("not a git repository")
        return "http://local_proxy@127.0.0.1:1234/git/acme/app"
    return "feature"


def decide(
    name: str, tool_input: dict[str, Any], run: merge_gate.Runner, cwd: str = "/r"
) -> str:
    out = merge_gate.pre_tool(
        {"tool_name": name, "tool_input": tool_input, "cwd": cwd},
        run,
        fake_git,
        now=1000.0,
    )
    if not out:
        return "allow"
    data = json.loads(out)
    return "deny" if "hookSpecificOutput" in data else "note"


def bash(command: str, run: merge_gate.Runner, cwd: str = "/r") -> str:
    return decide("Bash", {"command": command}, run, cwd)


MERGES = [
    "gh api -X PUT repos/acme/app/pulls/12/merge -f merge_method=squash",
    "gh api --method PUT repos/acme/app/pulls/12/merge",
    "gh api -XPUT repos/{owner}/{repo}/pulls/12/merge",
    "gh api repos/acme/app/pulls/12/ccr/auto_merge -X PUT -f merge_method=squash",
    "cd /r && gh api -X PUT repos/acme/app/pulls/12/merge",
    "gh pr merge 12 --squash",
    "gh pr merge --squash",
    "gh pr merge https://github.com/acme/app/pull/12",
    "git push\ngh pr merge 12 --squash",
    "curl -s https://example.com/docs#merge; gh pr merge 12 --squash",
    "GH_PAGER= gh pr merge 12",
    "(gh pr merge 12)",
    "if gh pr checks 12; then gh pr merge 12; fi",
    "command gh pr merge 12",
    "/usr/bin/gh pr merge 12",
    "bash -c 'gh pr merge 12'",
    "gh -R acme/app pr merge 12",
    "gh pr merge feature-x --squash",
    "gh pr merge --subject 'Release 2' 12",
]


@pytest.mark.parametrize("command", MERGES)
def test_red_ci_refuses_every_merge_form(command: str) -> None:
    run, _ = fake_gh(RED)
    assert bash(command, run) == "deny"


@pytest.mark.parametrize("command", MERGES)
def test_green_ci_lets_every_merge_form_through(command: str) -> None:
    run, _ = fake_gh(GREEN)
    assert bash(command, run) == "allow"


@pytest.mark.parametrize(
    "command,checked",
    [
        ("gh pr merge 9 --repo acme/other", "repos/acme/other/pulls/9"),
        ("gh pr merge -R acme/other 9", "repos/acme/other/pulls/9"),
        ("GH_REPO=acme/other gh pr merge 9", "repos/acme/other/pulls/9"),
        ("gh pr merge --subject 'Release 2' 404", "repos/acme/app/pulls/404"),
        ("gh pr merge feature-x", "repos/acme/app/pulls/12"),
        ("gh pr merge", "repos/acme/app/pulls/7"),
    ],
)
def test_the_named_pr_is_the_one_checked(command: str, checked: str) -> None:
    run, calls = fake_gh(GREEN)
    bash(command, run)
    assert checked in calls


def test_cd_into_a_repository_is_followed() -> None:
    run, calls = fake_gh(GREEN)
    assert bash("cd /r/app && gh pr merge 5", run, cwd="/nogit") == "allow"
    assert "repos/acme/app/pulls/5" in calls


def test_one_unreadable_target_does_not_release_a_red_one() -> None:
    run, _ = fake_gh([], red_pr="acme/app/pulls/5")
    command = "gh api -X PUT repos/acme/app/pulls/5/merge; cd /nogit && gh pr merge 6"
    assert bash(command, run) == "deny"


@pytest.mark.parametrize(
    "command",
    [
        "gh api repos/acme/app/pulls/12/merge",
        "gh api repos/acme/app/pulls/12",
        "gh api -X PUT repos/acme/app/pulls/12/ccr/review_threads",
        "echo 'gh api -X PUT repos/acme/app/pulls/12/merge'",
        "git merge --no-edit FETCH_HEAD",
        "gh pr merge 12 --disable-auto",
        "gh pr merge --help",
        "gh api -X PUT repos/acme/app/pulls/12/merge --help",
        "gh pr comment 12 --body-file - <<EOF\nCI red; gh pr merge 12 must wait\nEOF",
        "gh pr create --body 'then gh pr merge 12'",
    ],
)
def test_other_calls_are_not_looked_up(command: str) -> None:
    run, calls = fake_gh(RED)
    assert bash(command, run) == "allow"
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
def test_pending_or_failed_checks_refuse_every_time(
    runs: list[dict[str, Any]], statuses: list[dict[str, Any]]
) -> None:
    run, _ = fake_gh(runs, statuses)
    assert bash(MERGES[0], run) == "deny"
    assert bash(MERGES[0], run) == "deny"


def test_skipped_and_neutral_beside_a_success_count_as_green() -> None:
    run, _ = fake_gh(
        [
            {"name": "a", "status": "completed", "conclusion": "skipped"},
            {"name": "b", "status": "completed", "conclusion": "neutral"},
        ],
        [{"name": "c", "state": "success"}],
    )
    assert bash(MERGES[0], run) == "allow"


@pytest.mark.parametrize(
    "runs",
    [[], [{"name": "test", "status": "completed", "conclusion": "skipped"}]],
)
def test_no_passing_check_is_refused_once(runs: list[dict[str, Any]]) -> None:
    run, _ = fake_gh(runs)
    assert bash(MERGES[0], run) == "deny"
    assert bash(MERGES[0], run) == "allow"


@pytest.mark.parametrize(
    "command",
    [
        "PR=5; gh api -X PUT repos/acme/app/pulls/$PR/merge",
        'gh api -X PUT "repos/$REPO/pulls/5/merge"',
        'gh pr merge "$PR"',
        "gh api graphql -f query='mutation { mergePullRequest(input: {}) { x } }'",
        "curl -X PUT https://api.github.com/repos/acme/app/pulls/5/merge",
    ],
)
def test_a_merge_the_gate_cannot_name_is_refused_once(command: str) -> None:
    run, _ = fake_gh(GREEN)
    assert bash(command, run) == "deny"
    assert bash(command, run) == "allow"


@pytest.mark.parametrize("key", ["pullNumber", "pull_number", "number"])
def test_mcp_merge_tool_is_checked(key: str) -> None:
    run, calls = fake_gh(RED)
    tool_input = {"owner": "acme", "repo": "app", key: 12}
    assert decide("mcp__github__merge_pull_request", tool_input, run) == "deny"
    assert calls[0] == "repos/acme/app/pulls/12"


def test_lookup_failure_lets_the_merge_through_with_a_note() -> None:
    def broken(args: list[str], cwd: str) -> str:
        raise OSError("gh missing")

    assert bash(MERGES[0], broken) == "note"


def test_registered_on_bash_and_mcp_merge_tools() -> None:
    hooks = json.loads((ROOT / "hooks" / "devkit-hooks.json").read_text())["hooks"]
    entry = next(
        e for e in hooks["PreToolUse"] if "merge_gate.py" in e["hooks"][0]["command"]
    )
    assert entry["matcher"].startswith("Bash|")
    assert "merge_pull_request" in entry["matcher"]
