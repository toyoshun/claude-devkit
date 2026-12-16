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
    use_id = "x" if tool_input.get("text") == PICK else "y"
    item = {"type": "tool_use", "id": use_id, "name": name, "input": tool_input}
    return {"message": {"role": "assistant", "content": [item]}}


SEARCH = use("WebSearch", query="agy headless")
POSTED = use(POST, text="途中経過です")


@pytest.fixture
def run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(research_gate, "log_dir", lambda: tmp_path / "log")
    monkeypatch.setenv("PSTACK_USAGE_DIR", str(tmp_path / "usage"))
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


def test_pick_from_memory_is_held_once(run: Any) -> None:
    assert "rests on memory" in run(POST, {"text": PICK})
    assert run(POST, {"text": PICK}) == ""


def test_pick_after_a_lookup_passes(run: Any) -> None:
    assert run(POST, {"text": PICK}, SEARCH) == ""


def test_lookup_before_the_last_message_is_stale(run: Any) -> None:
    assert run(POST, {"text": PICK}, SEARCH, POSTED) != ""
    linked = PICK + " https://example.com/plans (2026-12-13 確認)"
    assert run(POST, {"text": linked}, SEARCH, POSTED, POSTED) == ""


def test_the_call_being_checked_and_denied_posts_are_not_messages(run: Any) -> None:
    current = use(POST, text=PICK)
    denied = {
        "message": {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "x", "is_error": True}],
        }
    }
    assert run(POST, {"text": PICK}, SEARCH, current) == ""
    assert run(POST, {"text": PICK}, SEARCH, current, denied) == ""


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
    ],
)
def test_not_requests_to_pay(run: Any, text: str) -> None:
    assert "pay, subscribe" not in run(POST, {"text": text})
    assert run(POST, {"text": text}) == ""


@pytest.mark.parametrize(
    "text",
    [
        "このオプションが使えます。",
        "Python 3.9 に対応しています。",
        "This PR supports Python 3.9.",
    ],
)
def test_everyday_capability_words_pass(run: Any, text: str) -> None:
    assert run(POST, {"text": text}) == ""


def test_card_about_a_budget_is_not_a_request_to_pay(run: Any) -> None:
    card = {"question": "月額の予算を選んでください"}
    assert "pay, subscribe" not in run(CARD, card)
    assert run(CARD, card) == ""


def test_other_tools_are_ignored(run: Any) -> None:
    assert run("TodoWrite", {"todos": [{"content": PICK}]}) == ""


def test_thread_read_backs_a_pick_but_not_a_request_to_pay(run: Any) -> None:
    read = use("mcp__hearthbot__read_thread", thread_id="t")
    assert run(POST, {"text": PICK}, read) == ""
    assert run(POST, {"text": PAY + " https://example.com"}, read) != ""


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
    assert run(POST, {"text": PICK}, *idle) != ""
    assert run(POST, {"text": PICK}, *searched, POSTED, *idle) != ""
    assert run(POST, {"text": PICK}, *idle, POSTED, POSTED, *searched) == ""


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
        use("mcp__memory__memory_search", query="agy"),
        use("Bash", command="curl http://localhost:8000/health"),
        use("Bash", command="grep -n review scripts/gemini_run.py"),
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


def test_edits_after_the_hold_do_not_read_the_transcript(
    run: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    target = str(tmp_path / "repo" / "tool.py")
    assert "gathering information" in run("Write", {"file_path": target})

    def no_read(*_args: Any) -> Any:
        raise AssertionError("transcript read again")

    monkeypatch.setattr(research_gate, "window", no_read)
    assert run("Edit", {"file_path": target}) == ""


def test_edits_that_are_not_a_start_of_work_pass(run: Any, tmp_path: Path) -> None:
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    repo = tmp_path / "repo"
    assert run("Write", {"file_path": str(repo / "tool.py")}, SEARCH) == ""
    assert run("Write", {"file_path": str(repo / "tests" / "test_tool.py")}) == ""
    assert run("Write", {"file_path": str(tmp_path / "scratch.py")}) == ""


@pytest.mark.parametrize("name", ["article.md", "song.toml", "ci.yml"])
def test_any_repository_file_is_a_deliverable(
    run: Any, tmp_path: Path, name: str
) -> None:
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    assert run("Write", {"file_path": str(tmp_path / "repo" / name)}) != ""


@pytest.mark.parametrize(
    "tool",
    [
        "mcp__Claude_Docs__batch",
        "mcp__Claude_Docs__update",
        "mcp__claude-artifacts__publish_version",
        "mcp__claude-artifacts__create_from_type",
        "mcp__Suno__audio-create",
        "mcp__Suno__audio-covers-create",
        "mcp__Canva__generate-image",
        "mcp__Canva__create-design",
        "mcp__Suno__sequence-generate",
        "mcp__Suno__video-assemble",
        "mcp__remote-devices__create_artifact",
        "mcp__remote-devices__update_artifact",
    ],
)
def test_tools_that_make_a_deliverable_are_held_once(run: Any, tool: str) -> None:
    assert "deliverable" in run(tool, {})
    assert run(tool, {}) == ""
    assert run("mcp__Suno__audio-create", {}) == ""


@pytest.mark.parametrize(
    "tool",
    [
        "mcp__hearthbot__update_progress_checklist",
        "mcp__memory__memory_write",
        "mcp__claude-code-remote__create_trigger",
        "mcp__Canva__create-folder",
        "mcp__Canva__create-upload-url",
        "mcp__Suno__playlists-create",
        "mcp__Suno__audio-upload-create",
        "mcp__claude-in-chrome__tabs_create_mcp",
        "mcp__remote-devices__device_commit_files",
        "mcp__remote-devices__Claude_Browser__tabs_create",
    ],
)
def test_tools_that_make_no_deliverable_pass(run: Any, tool: str) -> None:
    assert run(tool, {}) == ""


def test_the_hold_asks_for_primary_sources_first(run: Any) -> None:
    assert "Primary sources first" in run("mcp__Claude_Docs__batch", {})
    assert "primary sources first" in run(POST, {"text": PICK})


def test_deliverable_tool_after_a_lookup_passes(run: Any) -> None:
    assert run("mcp__Claude_Docs__batch", {}, SEARCH) == ""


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


def test_every_passed_post_is_logged_with_what_was_opened(
    run: Any, tmp_path: Path
) -> None:
    fetch = use("WebFetch", url="https://example.com/docs/a", prompt="p")
    curl = use("Bash", command="curl -s 'https://docs.example.org/pricing' | head")
    text = (
        "説明です。" * 50
        + "\n根拠: https://example.com/docs/a https://docs.example.org/pricing https://other.example/b"
    )
    run(
        POST,
        {"text": text, "attached_outputs": [{"ref": "https://github.com/o/r/pull/1"}]},
        fetch,
        curl,
    )
    run(POST, {"text": "説明です。" * 50})
    read = use("Read", file_path="/x")
    run(POST, {"text": "説明です。" * 50}, read)
    assert "rests on memory" in run(POST, {"text": PICK})
    run("Edit", {"file_path": "/x"})
    lines = (tmp_path / "usage" / "grounding.jsonl").read_text().splitlines()
    first, second, third = (json.loads(line) for line in lines)
    assert first["basis"] and first["evidence"] == 2 and not first["bare"]
    assert first["unopened"] == ["other.example/b"]
    assert second["bare"] and not second["basis"]
    assert third["evidence"] == 1 and not third["bare"]


def test_instructions_to_a_thread_are_logged_never_held(
    run: Any, tmp_path: Path
) -> None:
    send = "mcp__hearthbot__message_thread"
    assert run(send, {"text": PAY, "thread_id": "cmsg_" + "a" * 30}) == ""
    attach = {"text": "続き", "context_message_ids": ["cmsg_1"]}
    assert run("mcp__claude-code-remote__send_message", attach) == ""
    rows = [
        json.loads(r)
        for r in (tmp_path / "usage" / "grounding.jsonl").read_text().splitlines()
    ]
    assert [r["attached"] for r in rows] == [False, True]
    assert rows[0]["chars"] == len(PAY)


def test_thread_and_memory_reads_count_as_grounds(run: Any, tmp_path: Path) -> None:
    long = "説明です。" * 50
    run(POST, {"text": long}, use("mcp__hearthbot__read_thread", thread_id="t"))
    run(POST, {"text": long}, use("mcp__memory__memory_read", path="/a.md"))
    run(
        POST, {"text": long}, use("mcp__hearthbot__update_progress_checklist", text="x")
    )
    rows = [
        json.loads(r)
        for r in (tmp_path / "usage" / "grounding.jsonl").read_text().splitlines()
    ]
    assert [r["bare"] for r in rows] == [False, False, True]
