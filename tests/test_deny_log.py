import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import deny_log
import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
GATING = (
    "model_guard",
    "merge_gate",
    "research_gate",
    "study_gate",
    "pstack_usage",
    "reply_language",
    "install_gate",
)


@pytest.fixture
def records(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("PSTACK_USAGE_DIR", str(tmp_path / "records"))
    return tmp_path / "records"


def lines(records: Path) -> list[dict[str, Any]]:
    path = records / deny_log.FILE_NAME
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def deny(reason: str) -> str:
    hook = {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": reason,
    }
    return json.dumps({"hookSpecificOutput": hook})


def test_one_line_per_deny_or_block_and_none_otherwise(records: Path) -> None:
    payload = {"session_id": "s", "tool_name": "Bash", "agent_id": "a1"}
    deny_log.record("x", payload, deny("This session runs on claude-fable-5-2: no"))
    deny_log.record("x", json.dumps(payload), json.dumps({"decision": "block"}))
    updated = {"hookSpecificOutput": {"updatedInput": {"command": "ls"}}}
    deny_log.record("x", payload, json.dumps(updated))
    deny_log.record("x", payload, "")
    deny_log.record("x", payload, "not json")
    rows = lines(records)
    assert [r["decision"] for r in rows] == ["deny", "block"]
    first = rows[0]
    assert set(first) == {"at", "session", "script", "decision", "check", "tool"} | {
        "subagent"
    }
    assert first["check"] == "This session runs on MODEL: no"
    assert (first["session"], first["script"], first["tool"]) == ("s", "x", "Bash")
    assert first["subagent"] is True


def test_check_names_group_the_same_check() -> None:
    a = deny_log.check_name("検証：未計画。オーナーの頼み3件のうち2件\n・cmsg_1")
    b = deny_log.check_name("検証：未計画。オーナーの頼み5件のうち1件\n・cmsg_9")
    assert a == b == "検証：未計画。オーナーの頼みN件のうちN件"
    assert deny_log.check_name("see /a/b/c.py:3") == "see PATH:N"


def test_a_log_failure_changes_nothing(
    records: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    records.mkdir(parents=True)
    (records / deny_log.FILE_NAME).mkdir()
    deny_log.record("x", {}, deny("no"))


def run(script: str, mode: str, payload: dict[str, Any], tmp: Path) -> str:
    env = {"HOME": str(tmp), "PATH": "/usr/bin:/bin", "PSTACK_USAGE_DIR": str(tmp)}
    done = subprocess.run(
        [sys.executable, str(SCRIPTS / f"{script}.py"), mode],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


def test_each_gating_hook_logs_its_denials(tmp_path: Path) -> None:
    fable = {
        "session_id": "s1",
        "model": "claude-fable-5-2",
        "tool_name": "Bash",
        "tool_input": {"command": "gh pr merge 3"},
    }
    assert run("model_guard", "pre-tool", fable, tmp_path)
    records = {
        "session_id": "s2",
        "tool_name": "Bash",
        "tool_use_id": "t1",
        "tool_input": {
            "command": "gh api graphql -f query='mutation{mergePullRequest}'"
        },
        "cwd": str(tmp_path),
    }
    assert run("merge_gate", "pre-tool", records, tmp_path)
    english = {
        "session_id": "s3",
        "tool_name": "mcp__hearthbot__post_message",
        "tool_input": {
            "text": "I opened the pull request and the tests pass. Please review it."
        },
    }
    assert run("reply_language", "pre-tool", english, tmp_path)
    assert not run("model_guard", "pre-tool", {**fable, "agent_id": "a"}, tmp_path)
    rows = lines(tmp_path)
    assert [(r["script"], r["session"]) for r in rows] == [
        ("model_guard", "s1"),
        ("merge_gate", "s2"),
        ("reply_language", "s3"),
    ]
    for name in GATING:
        text = (SCRIPTS / f"{name}.py").read_text()
        assert f'deny_log.record("{name}"' in text, name
