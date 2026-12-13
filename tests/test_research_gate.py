import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest
import research_gate

POST = "mcp__hearthbot__post_message"
CARD = "mcp__hearthbot__request_decision"
PICK = "Google AI Pro をおすすめします。月額は安いです。"
PAY = "Google AI Pro を契約してください。agy が使えます。"
PLAIN = "PR を取り込みました。テストは通っています。"


def use(name: str, **tool_input: Any) -> dict[str, Any]:
    item = {"type": "tool_use", "id": "x", "name": name, "input": tool_input}
    return {"message": {"role": "assistant", "content": [item]}}


SEARCH = use("WebSearch", query="agy headless")
POSTED = use(POST, text="途中経過です")


@pytest.fixture
def run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(research_gate, "log_dir", lambda: tmp_path / "log")
    transcript = tmp_path / "t.jsonl"

    def call(name: str, tool_input: dict[str, Any], *before: dict[str, Any]) -> str:
        transcript.write_text("\n".join(json.dumps(line) for line in before))
        payload = {
            "session_id": "s1",
            "transcript_path": str(transcript),
            "tool_name": name,
            "tool_input": tool_input,
        }
        return research_gate.pre_tool(payload)

    return call


def test_pick_from_memory_is_held_once(run: Any) -> None:
    assert "rests on memory" in run(POST, {"text": PICK})
    assert run(POST, {"text": PICK}) == ""


def test_pick_after_a_lookup_passes(run: Any) -> None:
    assert run(POST, {"text": PICK}, SEARCH) == ""


def test_lookup_before_the_last_message_is_stale(run: Any) -> None:
    assert run(POST, {"text": PICK}, SEARCH, POSTED) != ""
    linked = PICK + " https://example.com/plans (2026-12-13 確認)"
    assert run(POST, {"text": linked}, SEARCH, POSTED, POSTED) == ""


def test_plain_report_passes(run: Any) -> None:
    assert run(POST, {"text": PLAIN}) == ""


def test_request_to_pay_needs_lookup_and_link_every_time(run: Any) -> None:
    assert "pay, subscribe" in run(POST, {"text": PAY})
    assert run(POST, {"text": PAY}) != ""
    assert run(POST, {"text": PAY}, SEARCH) != ""
    assert run(POST, {"text": PAY + " https://example.com/terms"}) != ""
    assert run(POST, {"text": PAY + " https://example.com/terms"}, SEARCH) == ""


def test_decision_card_about_a_paid_plan_is_a_request_to_pay(run: Any) -> None:
    card = {"question": "どうしますか", "options": [{"label": "有料版に加入"}]}
    assert "pay, subscribe" in run(CARD, card)


@pytest.mark.parametrize(
    "lookup",
    [
        use("WebFetch", url="https://example.com"),
        use("Agent", prompt="collect", model="haiku"),
        use("mcp__hearthbot__read_thread", thread_id="t"),
        use("Bash", command="python3 scripts/gemini_run.py research q.md"),
        use("Bash", command="npm view left-pad"),
    ],
)
def test_what_counts_as_a_lookup(run: Any, lookup: dict[str, Any]) -> None:
    assert run(POST, {"text": PICK}, lookup) == ""


@pytest.mark.parametrize(
    "other",
    [
        use("Bash", command="git status"),
        use("mcp__memory__memory_read", path="/x.md"),
        use("Read", file_path="/x.md"),
    ],
)
def test_what_does_not_count(run: Any, other: dict[str, Any]) -> None:
    assert run(POST, {"text": PICK}, other) != ""


def test_first_edit_with_nothing_looked_up_is_held_once(
    run: Any, tmp_path: Path
) -> None:
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    target = str(tmp_path / "repo" / "tool.py")
    assert "gathering information" in run("Write", {"file_path": target})
    assert run("Edit", {"file_path": target}) == ""


def test_edits_that_are_not_a_start_of_work_pass(run: Any, tmp_path: Path) -> None:
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    repo = tmp_path / "repo"
    assert run("Write", {"file_path": str(repo / "tool.py")}, SEARCH) == ""
    assert run("Write", {"file_path": str(repo / "tests" / "test_tool.py")}) == ""
    assert run("Write", {"file_path": str(repo / "notes.md")}) == ""
    assert run("Write", {"file_path": str(tmp_path / "scratch.py")}) == ""


def test_new_shared_file_is_held(run: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    shared = Path("/mnt/project-files")
    monkeypatch.setattr(Path, "exists", lambda self: False)
    assert run("Write", {"file_path": str(shared / "plan" / "plan.md")}) != ""


def test_user_message_starts_a_new_window(run: Any) -> None:
    user = {"message": {"role": "user", "content": "agy はクラウドで動く?"}}
    assert run(POST, {"text": PICK}, SEARCH, user) != ""


def test_stop_blocks_a_terminal_reply_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(research_gate, "log_dir", lambda: tmp_path / "log")
    payload = {
        "session_id": "s2",
        "transcript_path": str(tmp_path / "none.jsonl"),
        "last_assistant_message": PICK,
    }
    assert json.loads(research_gate.stop(payload))["decision"] == "block"
    assert research_gate.stop(payload) == ""
    assert research_gate.stop({**payload, "stop_hook_active": True}) == ""


def test_main_never_fails(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO("not json"))
    assert research_gate.main(["x", "pre-tool"]) == 0
    assert "research_gate" in capsys.readouterr().err
    assert research_gate.main(["x"]) == 2
