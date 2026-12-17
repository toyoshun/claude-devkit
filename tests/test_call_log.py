import json
import os
import subprocess
import sys
from pathlib import Path

import call_log
import goal_gate
import pstack_usage

ROOT = Path(__file__).resolve().parent.parent


def hook(home: Path, payload: dict[str, object], *args: str) -> None:
    env = {**os.environ, "HOME": str(home)}
    subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "call_log.py"), *args],
        input=json.dumps(payload),
        env=env,
        text=True,
        check=True,
    )


def call(
    name: str, tool_input: dict[str, object], **extra: object
) -> dict[str, object]:
    return {
        "session_id": "s1",
        "transcript_path": "",
        "tool_name": name,
        "tool_input": tool_input,
        "tool_use_id": f"id-{name}",
        **extra,
    }


def test_empty_transcript_path_logs_calls_the_readers_understand(
    tmp_path: Path,
) -> None:
    hook(tmp_path, call("Read", {"file_path": "/x/SKILL.md"}, model="claude-fable-5-2"))
    hook(tmp_path, call("Bash", {"command": "false"}), "failed")
    hook(tmp_path, call("Read", {"file_path": "/y"}, agent_id="a1"))
    main = tmp_path / ".claude" / "devkit-transcripts" / "s1.jsonl"
    calls = pstack_usage.tool_calls([main])
    assert calls == [
        ("Read", {"file_path": "/x/SKILL.md"}, True),
        ("Bash", {"command": "false"}, False),
    ]
    assert pstack_usage.used_fable([main])
    files = pstack_usage.transcript_files(main)
    assert [p.name for p in files] == ["s1.jsonl", "a1.jsonl"]


def test_real_transcript_wins_and_nothing_is_logged(tmp_path: Path) -> None:
    given = tmp_path / "t.jsonl"
    hook(tmp_path, call("Read", {"file_path": "/x"}, transcript_path=str(given)))
    assert not (tmp_path / ".claude").exists()
    assert call_log.transcript_path({"transcript_path": str(given)}) == given


def test_bad_input_never_fails(tmp_path: Path) -> None:
    env = {**os.environ, "HOME": str(tmp_path)}
    done = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "call_log.py")],
        input="not json",
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert done.returncode == 0


def test_agent_call_links_to_its_subagent_log(tmp_path: Path) -> None:
    hook(tmp_path, call("WebSearch", {"query": "q"}, agent_id="a1"))
    response = {"status": "completed", "agentId": "a1"}
    hook(tmp_path, call("Agent", {"prompt": "p"}, tool_response=response))
    main = tmp_path / ".claude" / "devkit-transcripts" / "s1.jsonl"
    links = call_log.agent_links(main)
    assert links == {"id-Agent": main.with_suffix("") / "subagents" / "a1.jsonl"}


def test_message_reads_keep_their_result_for_the_goal_gate(tmp_path: Path) -> None:
    body = '{"messages":[{"id":"cmsg_A","author":"user","body":"hi"}]}'
    hook(
        tmp_path,
        call(
            "mcp__hearthbot__read_messages_by_id",
            {"message_ids": ["cmsg_A"]},
            tool_response={"content": [{"type": "text", "text": "Untrusted\n" + body}]},
        ),
    )
    hook(tmp_path, call("Bash", {"command": "true"}, tool_response={"stdout": body}))
    main = tmp_path / ".claude" / "devkit-transcripts" / "s1.jsonl"
    reads = goal_gate.session_reads(main)
    assert "cmsg_A" in reads.ids
    assert main.read_text("utf-8").count("tool_result") == 1
