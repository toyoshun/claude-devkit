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
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    (tmp_path / "r" / ".git").mkdir(parents=True)
    monkeypatch.setattr(model_guard, "in_repository", in_test_repository(tmp_path))
    return tmp_path


def in_test_repository(tmp_path: Path) -> Any:
    """Paths under /repo and /r stand for files in a git working tree."""
    real = model_guard.in_repository

    def check(path: str) -> bool:
        for fake in ("/repo/", "/r/"):
            if path.startswith(fake):
                return real(str(tmp_path / fake.strip("/") / path[len(fake) :]))
        return real(path)

    return check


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
    assert call("mcp__github__merge_pull_request", {"pull": 3}, tr=tr) == "deny"
    assert call("mcp__claude-in-chrome__navigate", {"url": "x"}, tr=tr) == "deny"
    assert call("mcp__hearthbot__connect_device", {"purpose": "run"}, tr=tr) == "deny"


def test_a_fable_main_loop_writes_plan_files_and_runs_commands(
    tmp_path: Path,
) -> None:
    """2026-12-17: a Fable thread could not write its goal-gate plan (JSON) or
    run a read-only `python3 -c`."""
    tr = transcript(tmp_path, "claude-fable-5-2")
    plan = str(tmp_path / "plan.json")
    assert call("Write", {"file_path": plan}, tr=tr) == "allow"
    assert call("Write", {"file_path": str(tmp_path / "x.py")}, tr=tr) == "allow"
    assert call("Bash", {"command": "python3 -c 'print(1)'"}, tr=tr) == "allow"
    for tool in ("mcp__claude-artifacts__publish_version", "SubagentHandback"):
        assert call(tool, {"x": 1}, tr=tr) == "allow"
    results = [call("Bash", {"command": f"ls {i}"}, tr=tr) for i in range(40)]
    assert results == ["allow"] * 40


def test_a_fable_parents_subagent_is_never_held(tmp_path: Path) -> None:
    """2026-12-17: Opus subagents of a Fable thread were denied commands and
    their SubagentHandback, so their reports were lost."""
    tr = transcript(tmp_path, "claude-fable-5-2")

    def sub(tool: str, tool_input: dict[str, Any]) -> str:
        payload = {
            "session_id": "s1",
            "transcript_path": tr,
            "agent_id": "a1",
            "tool_name": tool,
            "tool_input": tool_input,
        }
        return model_guard.pre_tool(payload)

    for _ in range(model_guard.CALL_CAP + 1):
        call("Read", {"file_path": "/a"}, tr=tr)
    assert call("Bash", {"command": "ls"}, tr=tr) == "deny"
    assert sub("SubagentHandback", {"message": "report"}) == ""
    assert sub("Bash", {"command": "python3 -c 'print(1)'"}) == ""
    assert sub("Write", {"file_path": "/repo/tool.py"}) == ""


def test_opus_session_is_not_held(tmp_path: Path) -> None:
    tr = transcript(tmp_path, "claude-opus-5-5")
    assert call("Write", {"file_path": "/repo/tool.py"}, tr=tr) == "allow"
    assert call("mcp__remote-devices__computer_left_click", {"x": 1}, tr=tr) == "allow"
    assert call("Agent", {"model": "fable", "prompt": "plan"}, tr=tr) == "allow"


def test_call_cap(tmp_path: Path) -> None:
    tr = transcript(tmp_path, "claude-fable-5-2")
    for _ in range(model_guard.CALL_CAP):
        assert call("Bash", {"command": "ls"}, tr=tr) == "allow"
    assert call("Read", {"file_path": "/a"}, tr=tr) == "deny"
    assert call("Write", {"file_path": str(tmp_path / "plan.json")}, tr=tr) == "deny"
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


def test_marker_counts_only_in_the_first_prompt() -> None:
    model_guard.prompt({"session_id": "o1", "prompt": "run stage A3"})
    model_guard.prompt(
        {"session_id": "o1", "prompt": "the brief said [fable-plan-only]"}
    )
    assert call("Write", {"file_path": "/repo/tool.py"}, session="o1") == "allow"


def test_marker_on_a_non_fable_thread_is_refused() -> None:
    start = "mcp__hearthbot__start_thread"
    quoted = {"instructions": "[fable-plan-only] build it", "model": "claude-opus-5-5"}
    assert call(start, quoted) == "deny"


def test_fable_session_cannot_start_an_unmarked_fable_thread(tmp_path: Path) -> None:
    tr = transcript(tmp_path, "claude-fable-5-2")
    start = "mcp__hearthbot__start_thread"
    assert (
        call(start, {"instructions": "x", "model": "claude-fable-5-2"}, tr=tr) == "deny"
    )


def test_subagent_calls_do_not_use_the_allowance(tmp_path: Path) -> None:
    tr = transcript(tmp_path, "claude-fable-5-2")
    for _ in range(model_guard.CALL_CAP + 5):
        payload = {
            "session_id": "s1",
            "transcript_path": tr,
            "agent_id": "a1",
            "tool_name": "Read",
            "tool_input": {"file_path": "/a"},
        }
        model_guard.pre_tool(payload)
    assert call("Read", {"file_path": "/a"}, tr=tr) == "allow"


def test_markdown_and_skills_after_the_cap(tmp_path: Path) -> None:
    tr = transcript(tmp_path, "claude-fable-5-2")
    for _ in range(model_guard.CALL_CAP + 1):
        call("Read", {"file_path": "/a"}, tr=tr)
    assert call("Write", {"file_path": "/repo/plan.md"}, tr=tr) == "allow"
    assert call("Write", {"file_path": "/repo/skills/x/SKILL.md"}, tr=tr) == "allow"


def test_code_under_a_skills_folder_is_denied(tmp_path: Path) -> None:
    tr = transcript(tmp_path, "claude-fable-5-2")
    path = "/repo/.claude/skills/devkit/scripts/model_guard.py"
    assert call("Write", {"file_path": path}, tr=tr) == "deny"
    assert call("Edit", {"file_path": "/repo/skills/x/run.sh"}, tr=tr) == "deny"


def test_switching_off_fable_releases_the_session(tmp_path: Path) -> None:
    tr = transcript(tmp_path, "claude-fable-5-2")
    assert call("Write", {"file_path": "/repo/tool.py"}, tr=tr) == "deny"
    tr = transcript(tmp_path, "claude-opus-5-5")
    assert call("Write", {"file_path": "/repo/tool.py"}, tr=tr) == "allow"


def test_no_session_id_keeps_no_state(home: Path) -> None:
    model_guard.prompt({"session_id": "", "prompt": "[fable-plan-only]"})
    assert call("Write", {"file_path": "/repo/tool.py"}, session="") == "allow"
    assert not list((home / ".claude").glob("devkit-model-guard/*.json"))


def test_first_call_knows_the_model_from_the_api_request(tmp_path: Path) -> None:
    path = tmp_path / "first.jsonl"
    lines = [
        {"type": "user", "isSidechain": False, "message": {"content": "hi"}},
        {
            "type": "api-request",
            "querySource": "x",
            "params": {"model": "claude-haiku-5-5"},
        },
        {
            "type": "api-request",
            "querySource": "repl_main_thread",
            "params": {"model": "claude-fable-5-2"},
        },
        {
            "type": "api-request",
            "querySource": "agent:custom",
            "params": {"model": "claude-opus-5-5"},
        },
    ]
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n")
    assert call("Write", {"file_path": "/repo/tool.py"}, tr=str(path)) == "deny"


def test_a_fable_subagent_request_does_not_hold_an_opus_thread(tmp_path: Path) -> None:
    path = tmp_path / "sub.jsonl"
    lines = [
        {"type": "assistant", "message": {"model": "claude-opus-5-5"}},
        {
            "type": "api-request",
            "querySource": "agent:custom",
            "params": {"model": "claude-fable-5-2"},
        },
    ]
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n")
    assert call("Write", {"file_path": "/repo/tool.py"}, tr=str(path)) == "allow"


def test_opus_routine_streak_is_nudged_once(tmp_path: Path) -> None:
    tr = transcript(tmp_path, "claude-opus-5-5")
    n = model_guard.ROUTINE_STREAK
    results = [call("Bash", {"command": f"ls {i}"}, tr=tr) for i in range(n - 1)]
    assert results == ["allow"] * (n - 1)
    assert call("Bash", {"command": "ls x"}, tr=tr) == "deny"
    assert call("Bash", {"command": "ls x"}, tr=tr) == "allow"
    later = [call("Bash", {"command": f"ls {i}"}, tr=tr) for i in range(5 * n)]
    assert later.count("deny") == model_guard.MAX_NUDGES - 1


def test_a_new_prompt_restarts_the_streak(tmp_path: Path) -> None:
    tr = transcript(tmp_path, "claude-opus-5-5")
    for i in range(model_guard.ROUTINE_STREAK - 1):
        call("Bash", {"command": f"ls {i}"}, tr=tr)
    model_guard.prompt({"session_id": "s1", "prompt": "next"})
    assert call("Bash", {"command": "ls x"}, tr=tr) == "allow"


def test_writing_or_delegating_resets_the_streak(tmp_path: Path) -> None:
    tr = transcript(tmp_path, "claude-opus-5-5")
    for i in range(60):
        assert call("Bash", {"command": f"ls {i}"}, tr=tr) == "allow"
        if i % 20 == 19:
            call("Agent", {"model": "sonnet", "prompt": "run it"}, tr=tr)
    assert call("Read", {"file_path": "/a"}, tr=tr) == "allow"


def test_sonnet_and_subagents_are_not_counted(tmp_path: Path) -> None:
    tr = transcript(tmp_path, "claude-sonnet-5-5")
    assert all(
        call("Bash", {"command": f"ls {i}"}, tr=tr) == "allow" for i in range(40)
    )
    tr = transcript(tmp_path, "claude-opus-5-5")
    for i in range(40):
        payload = {
            "session_id": "s9",
            "transcript_path": tr,
            "agent_id": "a",
            "tool_name": "Bash",
            "tool_input": {"command": f"ls {i}"},
        }
        assert model_guard.pre_tool(payload) == ""


def test_report_counts_per_model(tmp_path: Path) -> None:
    tr = transcript(tmp_path, "claude-opus-5-5")
    n = model_guard.ROUTINE_STREAK
    for i in range(n + 1):
        call("Bash", {"command": f"ls {i}"}, tr=tr)
    (tmp_path / ".claude" / "devkit-model-guard" / "odd.json").write_text("[1]")
    out = model_guard.report(7)
    assert f"claude-opus-5-5 1 {n + 1} 1" in out


def payload_call(tool: str, tool_input: dict[str, Any], **extra: Any) -> str:
    payload = {
        "session_id": "cloud",
        "transcript_path": "",
        "tool_name": tool,
        "tool_input": tool_input,
        **extra,
    }
    out = model_guard.pre_tool(payload)
    if not out:
        return "allow"
    return str(json.loads(out)["hookSpecificOutput"]["permissionDecision"])


def test_project_thread_reads_the_model_from_the_payload() -> None:
    fable = {"model": "claude-fable-5-2"}
    assert payload_call("Write", {"file_path": "/r/plan.md"}, **fable) == "allow"
    assert payload_call("Write", {"file_path": "/r/tool.py"}, **fable) == "deny"
    sub = {"model": "claude-opus-5-5", "agent_id": "a1"}
    assert payload_call("Write", {"file_path": "/r/tool.py"}, **sub) == "allow"


def test_fable_subagent_in_an_opus_project_thread_is_free() -> None:
    assert payload_call("Bash", {"command": "ls"}, model="claude-opus-5-5") == "allow"
    sub = {"model": "claude-fable-5-2", "agent_id": "arena"}
    assert payload_call("Write", {"file_path": "/r/tool.py"}, **sub) == "allow"


@pytest.mark.parametrize(
    "tool,tool_input",
    [
        ("Bash", {"command": "gh -R o/r pr merge 12"}),
        ("Bash", {"command": "gh pr --repo o/r merge 5"}),
        ("Bash", {"command": "git push origin feature:main"}),
        ("Bash", {"command": "git push origin main"}),
        ("Bash", {"command": "gh api graphql -f query='mutation{mergePullRequest}'"}),
        ("mcp__github__enable_pr_auto_merge", {"pullNumber": 3}),
        ("mcp__github__create_or_update_file", {"path": "src/a.py"}),
        ("mcp__github__push_files", {"files": [{"path": "a.md"}, {"path": "b.ts"}]}),
        ("mcp__remote-devices__device_commit_files", {"files": []}),
        ("mcp__playwright__browser_click", {}),
        ("enable__mcp__claude-in-chrome", {}),
    ],
)
def test_a_fable_main_loop_cannot_merge_write_code_or_drive_screens(
    tmp_path: Path, tool: str, tool_input: dict[str, Any]
) -> None:
    tr = transcript(tmp_path, "claude-fable-5-2")
    assert call(tool, tool_input, tr=tr) == "deny"


def test_a_fable_main_loop_may_push_its_branch_and_write_docs(tmp_path: Path) -> None:
    tr = transcript(tmp_path, "claude-fable-5-2")
    assert call("Bash", {"command": "git push -u origin claude/x"}, tr=tr) == "allow"
    files = {"files": [{"path": "docs/plan.markdown"}, {"path": "notes.rst"}]}
    assert call("mcp__github__push_files", files, tr=tr) == "allow"


def test_a_symlink_out_of_a_repository_is_followed(tmp_path: Path) -> None:
    repo = tmp_path / "linked"
    (repo / ".git").mkdir(parents=True)
    (repo / "tool.py").write_text("")
    link = tmp_path / "link.py"
    link.symlink_to(repo / "tool.py")
    tr = transcript(tmp_path, "claude-fable-5-2")
    assert call("Write", {"file_path": str(link)}, tr=tr) == "deny"
