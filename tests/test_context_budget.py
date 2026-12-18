import json
import subprocess
import sys
from pathlib import Path

import context_budget

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "context_budget.py"


def turn(tokens: int, sidechain: bool = False) -> str:
    usage = {
        "input_tokens": 2,
        "cache_creation_input_tokens": 1000,
        "cache_read_input_tokens": tokens - 1002,
    }
    row = {"type": "assistant", "isSidechain": sidechain, "message": {"usage": usage}}
    return json.dumps(row)


def write_transcript(path: Path, *lines: str) -> Path:
    path.write_text("\n".join([json.dumps({"type": "user"}), *lines]) + "\n")
    return path


def payload(transcript: Path, **extra: str) -> str:
    return json.dumps({"session_id": "s1", "transcript_path": str(transcript), **extra})


def run(transcript: Path, state: Path) -> str:
    return context_budget.run(payload(transcript), state, 200_000, 100_000)


def test_small_context_says_nothing(tmp_path: Path) -> None:
    transcript = write_transcript(tmp_path / "t.jsonl", turn(120_000))
    assert run(transcript, tmp_path / "state") == ""


def test_nudges_once_per_band(tmp_path: Path) -> None:
    state = tmp_path / "state"
    transcript = tmp_path / "t.jsonl"
    write_transcript(transcript, turn(260_000))
    note = json.loads(run(transcript, state))["hookSpecificOutput"]
    assert note["hookEventName"] == "PostToolUse"
    assert "260k tokens" in note["additionalContext"]
    write_transcript(transcript, turn(270_000))
    assert run(transcript, state) == ""
    write_transcript(transcript, turn(360_000))
    assert "360k" in run(transcript, state)


def test_compaction_rearms_the_nudge(tmp_path: Path) -> None:
    state = tmp_path / "state"
    transcript = tmp_path / "t.jsonl"
    write_transcript(transcript, turn(380_000))
    assert run(transcript, state)
    write_transcript(transcript, turn(90_000))
    assert run(transcript, state) == ""
    write_transcript(transcript, turn(255_000))
    assert run(transcript, state)


def test_reads_the_latest_main_turn(tmp_path: Path) -> None:
    transcript = write_transcript(
        tmp_path / "t.jsonl", turn(300_000), turn(100_000), turn(400_000, True)
    )
    assert run(transcript, tmp_path / "state") == ""


def test_huge_last_line_keeps_the_band(tmp_path: Path) -> None:
    state = tmp_path / "state"
    transcript = tmp_path / "t.jsonl"
    write_transcript(transcript, turn(260_000))
    assert run(transcript, state)
    huge = json.dumps({"type": "user", "content": "x" * 1_200_000})
    write_transcript(transcript, turn(260_000), huge)
    assert run(transcript, state) == ""
    write_transcript(transcript, turn(270_000))
    assert run(transcript, state) == ""


def test_subagent_calls_are_ignored(tmp_path: Path) -> None:
    transcript = write_transcript(tmp_path / "t.jsonl", turn(300_000))
    text = payload(transcript, agent_id="a1")
    assert context_budget.run(text, tmp_path / "state", 200_000, 100_000) == ""


def test_broken_input_never_fails_the_hook(tmp_path: Path) -> None:
    for stdin in (
        "not json",
        json.dumps({"session_id": "s", "transcript_path": "/nope"}),
    ):
        done = subprocess.run(
            [sys.executable, str(SCRIPT)],
            input=stdin,
            capture_output=True,
            text=True,
            env={"HOME": str(tmp_path)},
            check=False,
        )
        assert done.returncode == 0
        assert done.stdout == ""


def test_default_bands_never_split_a_unit_at_a_few_hundred_k(tmp_path: Path) -> None:
    state = tmp_path / "state"

    def note(tokens: int) -> str:
        transcript = write_transcript(tmp_path / "t.jsonl", turn(tokens))
        return context_budget.run(
            payload(transcript), state, context_budget.THRESHOLD, context_budget.STEP
        )

    assert note(200_000) == ""
    assert note(450_000) == ""
    text = json.loads(note(520_000))["hookSpecificOutput"]["additionalContext"]
    assert "do not split it" in text
    assert "take no new task here" in text


def test_project_thread_without_transcript_uses_an_estimate(tmp_path: Path) -> None:
    state = tmp_path / "state"

    def post(size: int) -> str:
        text = json.dumps(
            {"session_id": "s1", "transcript_path": "", "tool_response": "x" * size}
        )
        return context_budget.run(text, state, 200_000, 100_000)

    assert post(300_000) == ""
    note = post(160_000)
    assert "estimated" in note and "handoff" in note
    assert post(10) == ""
    edit = {"session_id": "s2", "transcript_path": "", "tool_name": "Write"}
    big = json.dumps({**edit, "tool_response": {"originalFile": "x" * 10**6}})
    assert context_budget.run(big, state, 200_000, 100_000) == ""
    sub = json.dumps(
        {"session_id": "s1", "agent_id": "a", "tool_response": "x" * 10**6}
    )
    assert context_budget.run(sub, state, 200_000, 100_000) == ""
