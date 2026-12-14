import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import model_guard
import pytest

SCRIPT = Path(__file__).parent.parent / "scripts" / "model_guard.py"


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    return tmp_path


def transcript(tmp_path: Path, model: str) -> str:
    path = tmp_path / "t.jsonl"
    lines = [
        {"type": "user", "message": {"content": "hi"}},
        {"type": "assistant", "message": {"model": model, "content": []}},
        {
            "type": "assistant",
            "isSidechain": True,
            "message": {"model": "claude-opus-5-5"},
        },
        {"type": "assistant", "message": {"model": "<synthetic>"}},
    ]
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n")
    return str(path)


def call(
    tool: str, tool_input: dict[str, Any], session: str = "s1", tr: str = ""
) -> str:
    payload = {
        "session_id": session,
        "transcript_path": tr,
        "tool_name": tool,
        "tool_input": tool_input,
    }
    out = model_guard.pre_tool(payload)
    if not out:
        return "allow"
    return str(json.loads(out)["hookSpecificOutput"]["permissionDecision"])


def test_fable_main_session_is_plan_only(tmp_path: Path) -> None:
    tr = transcript(tmp_path, "claude-fable-5-2")
    assert call("Read", {"file_path": "/x.py"}, tr=tr) == "allow"
    assert call("Write", {"file_path": "/repo/plan.md"}, tr=tr) == "allow"
    assert call("Write", {"file_path": "/repo/tool.py"}, tr=tr) == "deny"
    assert call("mcp__remote-devices__computer_left_click", {"x": 1}, tr=tr) == "deny"
    assert call("mcp__hearthbot__start_remote_control", {"model": "x"}, tr=tr) == "deny"
    assert (
        call("mcp__hearthbot__message_coordinator", {"text": "handoff"}, tr=tr)
        == "allow"
    )
    assert call("Bash", {"command": "gh pr merge 3 --squash"}, tr=tr) == "deny"
    assert (
        call("Bash", {"command": "gh api -X PUT repos/o/r/pulls/3/merge"}, tr=tr)
        == "deny"
    )


def test_opus_session_is_not_held(tmp_path: Path) -> None:
    tr = transcript(tmp_path, "claude-opus-5-5")
    assert call("Write", {"file_path": "/repo/tool.py"}, tr=tr) == "allow"
    assert call("mcp__remote-devices__computer_left_click", {"x": 1}, tr=tr) == "allow"
    assert call("Agent", {"model": "fable", "prompt": "plan"}, tr=tr) == "allow"


def test_bash_allowance_then_call_cap(tmp_path: Path) -> None:
    tr = transcript(tmp_path, "claude-fable-5-2")
    results = [call("Bash", {"command": f"ls {i}"}, tr=tr) for i in range(30)]
    assert results.count("allow") == model_guard.BASH_ALLOWANCE
    for _ in range(model_guard.CALL_CAP):
        call("Read", {"file_path": "/a"}, tr=tr)
    assert call("Read", {"file_path": "/a"}, tr=tr) == "deny"
    assert call("mcp__hearthbot__post_message", {"text": "done"}, tr=tr) == "allow"


def test_marker_makes_a_cloud_thread_plan_only() -> None:
    assert call("Write", {"file_path": "/repo/tool.py"}, session="c1") == "allow"
    model_guard.prompt(
        {"session_id": "c1", "prompt": "<note>[fable-plan-only] plan A3</note>"}
    )
    assert call("Write", {"file_path": "/repo/tool2.py"}, session="c1") == "deny"
    assert (
        call(
            "mcp__hearthbot__start_remote_control",
            {"model": "claude-opus-5-5"},
            session="c1",
        )
        == "deny"
    )


def test_start_thread_needs_a_model_and_fable_needs_the_marker() -> None:
    start = "mcp__hearthbot__start_thread"
    assert call(start, {"instructions": "do A"}) == "deny"
    assert call(start, {"instructions": "do A"}) == "allow"
    assert call(start, {"instructions": "build", "model": "claude-fable-5-2"}) == "deny"
    assert call(start, {"instructions": "build", "model": "claude-fable-5-2"}) == "deny"
    marked = {
        "instructions": "[fable-plan-only] write the A3 plan",
        "model": "claude-fable-5-2",
    }
    assert call(start, marked) == "allow"
    assert (
        call(start, {"instructions": "run it", "model": "claude-sonnet-5-5"}) == "allow"
    )


def test_remote_control_never_on_fable() -> None:
    rc = "mcp__hearthbot__start_remote_control"
    assert call(rc, {"instructions": "x", "model": "claude-fable-5-2"}) == "deny"
    assert call(rc, {"instructions": "x", "model": "claude-fable-5-2"}) == "deny"
    assert call(rc, {"instructions": "y"}) == "deny"
    assert call(rc, {"instructions": "y"}) == "allow"
    assert call(rc, {"instructions": "z", "model": "claude-opus-5-5"}) == "allow"


def test_script_never_fails_the_session(tmp_path: Path) -> None:
    for mode, stdin in (("pre-tool", "not json"), ("prompt", "{}"), ("pre-tool", "")):
        done = subprocess.run(
            [sys.executable, str(SCRIPT), mode],
            input=stdin,
            capture_output=True,
            text=True,
            env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"},
            check=False,
        )
        assert done.returncode == 0
        assert done.stdout == ""


def test_hook_is_registered() -> None:
    hooks = json.loads(
        (SCRIPT.parent.parent / "hooks" / "devkit-hooks.json").read_text()
    )["hooks"]
    pre = [
        h["command"]
        for e in hooks["PreToolUse"]
        if not e.get("matcher")
        for h in e["hooks"]
    ]
    assert any('model_guard.py" pre-tool' in c for c in pre)
    prompts = [h["command"] for e in hooks["UserPromptSubmit"] for h in e["hooks"]]
    assert any('model_guard.py" prompt' in c for c in prompts)
