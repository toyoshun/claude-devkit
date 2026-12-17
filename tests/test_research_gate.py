import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest
import research_gate

POST = "mcp__hearthbot__post_message"
CARD = "mcp__hearthbot__request_decision"
PAY = "Google AI Pro を契約してください。agy が使えます。"
PLAIN = "PR を取り込みました。テストは通っています。"


def use(name: str, use_id: str = "y", **tool_input: Any) -> dict[str, Any]:
    item = {"type": "tool_use", "id": use_id, "name": name, "input": tool_input}
    return {"message": {"role": "assistant", "content": [item]}}


SEARCH = use("WebSearch", query="agy headless")
POSTED = use(POST, text="途中経過です")


@pytest.fixture
def run(tmp_path: Path) -> Any:
    transcript = tmp_path / "t.jsonl"

    def call(name: str, tool_input: dict[str, Any], *before: dict[str, Any]) -> str:
        transcript.write_text("\n".join(json.dumps(line) for line in before))
        payload = {
            "session_id": "s1",
            "transcript_path": str(transcript),
            "tool_name": name,
            "tool_use_id": "x",
            "tool_input": tool_input,
        }
        return research_gate.pre_tool(payload)

    return call


def test_request_to_pay_needs_a_lookup_every_time(run: Any) -> None:
    assert "pay, subscribe" in run(POST, {"text": PAY})
    assert run(POST, {"text": PAY}) != ""
    assert run(POST, {"text": PAY + " https://example.com/terms"}) != ""
    assert run(POST, {"text": PAY}, SEARCH) == ""
    fetch = use("WebFetch", url="https://example.com/terms")
    assert run(POST, {"text": PAY}, fetch) == ""


def test_the_hold_asks_for_primary_sources_first(run: Any) -> None:
    assert "primary sources first" in run(POST, {"text": PAY})


def test_lookup_before_the_last_message_is_stale(run: Any) -> None:
    assert run(POST, {"text": PAY}, SEARCH, POSTED) != ""


def test_user_message_starts_a_new_window(run: Any) -> None:
    user = {"message": {"role": "user", "content": "agy はクラウドで動く?"}}
    assert run(POST, {"text": PAY}, SEARCH, user) != ""


def test_the_call_being_checked_and_denied_posts_are_not_messages(run: Any) -> None:
    current = use(POST, use_id="x", text=PAY)
    denied = {
        "message": {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "x", "is_error": True}],
        }
    }
    assert run(POST, {"text": PAY}, SEARCH, current) == ""
    assert run(POST, {"text": PAY}, SEARCH, current, denied) == ""


@pytest.mark.parametrize(
    "text",
    [
        "Google AI Pro に入っておいてください。",
        "サブスクを有効にしておいてもらえますか。",
        "有料プランへの加入が必要です。",
    ],
)
def test_requests_to_pay(run: Any, text: str) -> None:
    assert "pay, subscribe" in run(POST, {"text": text})


@pytest.mark.parametrize(
    "text",
    [
        "Secrets に GEMINI_KEY を登録してください。",
        "Python をアップグレードしてください。",
        "プランの上限の約41%を使いました。",
        "購入が必要なものはありません。",
        "課金は不要です。契約するか迷う場合は教えてください。",
        "サブスクの枠が必要な作業は新スレッドに回します。",
        "有料化するか確認しました。",
        "Google AI Pro をおすすめします。月額は安いです。",
        PLAIN,
    ],
)
def test_not_requests_to_pay(run: Any, text: str) -> None:
    assert run(POST, {"text": text}) == ""


def test_card_about_a_budget_is_not_a_request_to_pay(run: Any) -> None:
    assert run(CARD, {"question": "月額の予算を選んでください"}) == ""


def test_decision_card_about_a_paid_plan_is_a_request_to_pay(run: Any) -> None:
    card = {"question": "どうしますか", "options": [{"label": "有料版に加入"}]}
    assert "pay, subscribe" in run(CARD, card)


def test_other_tools_are_ignored(run: Any) -> None:
    assert run("TodoWrite", {"todos": [{"content": PAY}]}) == ""
    assert run("Write", {"file_path": "/x.md", "content": PAY}) == ""


def test_thread_read_does_not_back_a_request_to_pay(run: Any) -> None:
    read = use("mcp__hearthbot__read_thread", thread_id="t")
    assert run(POST, {"text": PAY}, read) != ""


def agent_call(use_id: str, agent: str, real: bool = False) -> list[dict[str, Any]]:
    item = {"type": "tool_use", "id": use_id, "name": "Agent", "input": {}}
    if not real:
        item["agent_id"] = agent
        return [{"message": {"role": "assistant", "content": [item]}}]
    result = {"type": "tool_result", "tool_use_id": use_id, "content": "done"}
    return [
        {"message": {"role": "assistant", "content": [item]}},
        {
            "message": {"role": "user", "content": [result]},
            "toolUseResult": {"agentId": agent},
        },
    ]


@pytest.mark.parametrize("real", [False, True])
def test_subagent_counts_only_for_its_own_call(
    run: Any, tmp_path: Path, real: bool
) -> None:
    folder = tmp_path / "t" / "subagents"
    folder.mkdir(parents=True)
    name = "agent-a.jsonl" if real else "a.jsonl"
    (folder / name).write_text(json.dumps(SEARCH))
    (folder / "b.jsonl").write_text(json.dumps(use("Read", file_path="/x")))
    searched, idle = agent_call("u1", "a", real), agent_call("u2", "b", real)
    assert run(POST, {"text": PAY}, *idle) != ""
    assert run(POST, {"text": PAY}, *searched, POSTED, *idle) != ""
    assert run(POST, {"text": PAY}, *idle, POSTED, POSTED, *searched) == ""


@pytest.mark.parametrize(
    "lookup",
    [
        use("WebFetch", url="https://example.com"),
        use("Bash", command="python3 scripts/gemini_run.py research q.md"),
        use("Bash", command="npm view left-pad"),
    ],
)
def test_what_counts_as_a_lookup(run: Any, lookup: dict[str, Any]) -> None:
    assert run(POST, {"text": PAY}, lookup) == ""


@pytest.mark.parametrize(
    "other",
    [
        use("Bash", command="git status"),
        use("mcp__memory__memory_search", query="agy"),
        use("Bash", command="curl http://localhost:8000/health"),
        use("Bash", command="grep -n review scripts/gemini_run.py"),
        use("Read", file_path="/x.md"),
    ],
)
def test_what_does_not_count(run: Any, other: dict[str, Any]) -> None:
    assert run(POST, {"text": PAY}, other) != ""


def test_main_never_fails(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO("not json"))
    assert research_gate.main(["x", "pre-tool"]) == 0
    assert "research_gate" in capsys.readouterr().err
    assert research_gate.main(["x", "stop"]) == 0
