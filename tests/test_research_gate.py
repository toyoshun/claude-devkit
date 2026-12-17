import io
import json
import sys
from pathlib import Path
from typing import Any

import grounding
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
    fetch = use("WebFetch", url="https://example.com/plans")
    assert run(POST, {"text": linked}, fetch, POSTED, POSTED) == ""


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


def test_request_to_pay_needs_a_lookup_every_time(run: Any) -> None:
    assert "pay, subscribe" in run(POST, {"text": PAY})
    assert run(POST, {"text": PAY}) != ""
    assert run(POST, {"text": PAY + " https://example.com/terms"}) != ""
    assert run(POST, {"text": PAY}, SEARCH) == ""
    fetch = use("WebFetch", url="https://example.com/terms")
    assert run(POST, {"text": PAY}, fetch) == ""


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
    assert first["evidence"] == 2 and first["unopened"] == ["other.example/b"]
    assert second["evidence"] == 0 and second["denied"] == ["unread"]
    assert third["evidence"] == 1 and not third["unread"]


def test_instructions_to_a_thread_are_logged_and_pass_without_owner_words(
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
    assert [r["evidence"] > 0 for r in rows] == [True, True, False]


LONG = "説明です。" * 50
READ = use("Read", file_path="/x")


def said(text: str) -> dict[str, Any]:
    return {"message": {"role": "user", "content": text}}


def result(use_id: str, content: str) -> dict[str, Any]:
    item = {"type": "tool_result", "tool_use_id": use_id, "content": content}
    return {"message": {"role": "user", "content": [item]}}


def call(name: str, use_id: str, **tool_input: Any) -> dict[str, Any]:
    item = {"type": "tool_use", "id": use_id, "name": name, "input": tool_input}
    return {"message": {"role": "assistant", "content": [item]}}


def rows(tmp_path: Path) -> list[dict[str, Any]]:
    lines = (tmp_path / "usage" / "grounding.jsonl").read_text().splitlines()
    return [json.loads(line) for line in lines]


def denial(out: str) -> str:
    return str(json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"])


def test_long_post_on_nothing_read_is_denied_and_no_line_clears_it(
    run: Any, tmp_path: Path
) -> None:
    owner = said("結果を教えて")
    assert "Do not add a sources line" in denial(run(POST, {"text": LONG}, owner))
    assert rows(tmp_path)[-1]["denied"] == ["unread"]
    assert run(POST, {"text": LONG + "\n根拠: README.md"}, owner) != ""
    assert run(POST, {"text": LONG}, owner, READ) == ""


@pytest.mark.parametrize(
    "between",
    [
        POSTED,
        use("mcp__hearthbot__message_coordinator", text="FYI"),
        said("<task-notification>agent done</task-notification>"),
        said('<wake reason="relay"><coordinator-relay>状況です</coordinator-relay>'),
        {"message": {"role": "user", "content": "続けて"}, "isMeta": True},
    ],
)
def test_reads_count_until_the_owner_speaks_again(run: Any, between: Any) -> None:
    assert run(POST, {"text": LONG}, said("調べて"), READ, between) == ""


@pytest.mark.parametrize(
    "owner",
    [
        "次は何?",
        '<wake x="1"><message trust="principal" id="m" from="human">次</message>',
    ],
)
def test_owner_message_starts_a_new_window(
    run: Any, tmp_path: Path, owner: str
) -> None:
    assert "nothing read" in denial(run(POST, {"text": LONG}, READ, said(owner)))
    assert rows(tmp_path)[-1]["evidence"] == 0


def test_post_citing_an_unopened_link_is_denied(run: Any, tmp_path: Path) -> None:
    text = "見てください https://example.com/guide"
    assert "example.com/guide" in denial(run(POST, {"text": text}, READ))
    search = call("WebSearch", "w", query="guide")
    seen = result("w", "https://example.com/guide")
    memory = call("Read", "r", file_path="/m.md")
    noted = result("r", "https://example.com/guide")
    assert run(POST, {"text": text}, search, seen, memory, noted) != ""
    fetch = use("WebFetch", url="https://example.com/guide")
    assert run(POST, {"text": text}, fetch) == ""
    assert rows(tmp_path)[-1]["denied"] == []


@pytest.mark.parametrize(
    ("before", "cited"),
    [
        ([use("Bash", command="gh api repos/o/r/pulls/76")], "o/r/pull/76"),
        (
            [use("Bash", command="gh api repos/o/r/issues/12/comments --jq .")],
            "o/r/issues/12",
        ),
        ([use("Bash", command="gh pr view 9 -R o/r")], "o/r/pull/9"),
        ([use("Bash", command="gh issue view --repo o/r 3")], "o/r/issues/3"),
        ([use("Bash", command="gh api repos/o/r/commits/abc123")], "o/r/commit/abc123"),
        (
            [
                call("Bash", "g", command="gh api -X POST repos/o/r/pulls -f t=x"),
                result("g", '{"html_url": "https://github.com/o/r/pull/8"}'),
            ],
            "o/r/pull/8",
        ),
        (
            [
                call(
                    "mcp__github__get_pull_request",
                    "m",
                    owner="o",
                    repo="r",
                    pullNumber=4,
                ),
            ],
            "o/r/pull/4",
        ),
    ],
)
def test_github_reads_open_their_links(
    run: Any, before: list[dict[str, Any]], cited: str
) -> None:
    text = f"見ました https://github.com/{cited}"
    assert run(POST, {"text": text}, *before) == ""


def test_one_pull_request_does_not_open_another(run: Any) -> None:
    read = use("Bash", command="gh api repos/o/r/pulls/4")
    for other in ("pull/5", "pull/45"):
        text = f"https://github.com/o/r/{other}"
        assert other in denial(run(POST, {"text": text}, read))
    assert run(POST, {"text": "https://github.com/o/r/pull/4/files"}, read) == ""


def test_a_published_page_opens_its_own_link(run: Any) -> None:
    publish = call(
        "mcp__claude-artifacts__publish_version", "p", content="<!DOCTYPE html>"
    )
    done = result("p", '{"url": "https://claude.ai/artifact/abc"}')
    text = "公開しました https://claude.ai/artifact/abc"
    assert run(POST, {"text": text}, READ, publish, done) == ""


def test_a_subagent_gh_call_opens_its_links(
    run: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = tmp_path / "agent.jsonl"
    log.write_text(json.dumps(use("Bash", command="gh pr view 7 -R o/r")))
    monkeypatch.setattr(research_gate, "agent_links", lambda _: {"a": log})
    assert run(POST, {"text": "https://github.com/o/r/pull/7"}) == ""


RELAY = "mcp__hearthbot__message_thread"
OWNER_WORDS = "オーナーは記事を短くしてほしいと言っています。"


def test_relay_of_the_owners_words_needs_their_message(
    run: Any, tmp_path: Path
) -> None:
    assert "context_message_ids" in denial(run(RELAY, {"text": OWNER_WORDS}))
    assert rows(tmp_path)[-1]["unattached"] and rows(tmp_path)[-1]["attached"] is False
    attached = {"text": OWNER_WORDS, "context_message_ids": ["cmsg_1"]}
    assert run(RELAY, attached) == ""
    quoted = "オーナー（cmsg_01ABCDEFGHIJ）「表にして」と言っています"
    assert run(RELAY, {"text": quoted}) == ""
    assert run(RELAY, {"text": "Please ask the owner which domain they want."}) == ""


def test_relays_are_never_held_for_links(run: Any, tmp_path: Path) -> None:
    assert run(RELAY, {"text": LONG + " https://example.com/x"}) == ""
    row = rows(tmp_path)[-1]
    assert not row["unread"] and row["unopened"] and row["denied"] == []


def test_only_blocking_kinds_deny(
    run: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(grounding, "BLOCKING", frozenset({"unattached"}))
    assert run(POST, {"text": LONG + " https://example.com/x"}) == ""
    row = rows(tmp_path)[-1]
    assert row["unread"] and row["unopened"] and row["denied"] == []


def test_terminal_replies_are_only_logged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(research_gate, "log_dir", lambda: tmp_path / "log")
    monkeypatch.setenv("PSTACK_USAGE_DIR", str(tmp_path / "usage"))
    transcript = tmp_path / "t.jsonl"
    transcript.write_text(json.dumps(said("どう?")))
    payload = {
        "session_id": "s3",
        "transcript_path": str(transcript),
        "last_assistant_message": LONG + " https://example.com/x",
    }
    assert research_gate.stop(payload) == ""
    row = rows(tmp_path)[-1]
    assert row["tool"] == "terminal" and row["unread"] and row["denied"] == []


OWNER_WAKE = {
    "message": {
        "role": "user",
        "content": '<wake reason="mention"><message id="cmsg_01o" from="human" '
        'trust="principal">どう?</message></wake>',
    }
}
LONG = "確かめた結果を書きます。" * 20


def step(
    use_id: str, name: str, result: str = "ok", error: bool = False, **tool_input: Any
) -> list[dict[str, Any]]:
    item = {"type": "tool_use", "id": use_id, "name": name, "input": tool_input}
    back: dict[str, Any] = {"type": "tool_result", "tool_use_id": use_id}
    back["content"] = result
    if error:
        back["is_error"] = True
    return [
        {"message": {"role": "assistant", "content": [item]}},
        {"message": {"role": "user", "content": [back]}},
    ]


GH_PR = "https://github.com/o/r/pull/12"
RELEASE = "https://github.com/o/r/releases/tag/v1"
PLANS = "https://example.com/plans"


@pytest.mark.parametrize(
    ("before", "text"),
    [
        (step("a", "Bash", command="gh pr view 12 --json state"), GH_PR),
        (
            step("a", "Bash", command="gh api repos/{owner}/{repo}/pulls/12 -q .s"),
            GH_PR,
        ),
        (step("a", "Bash", command="cd /r && gh pr " + "mer" + "ge 12"), GH_PR),
        (
            step("a", "Bash", command="gh run view 7"),
            "https://github.com/o/r/actions/runs/7",
        ),
        (step("a", "Bash", command="gh release create v1", result=RELEASE), RELEASE),
        (step("a", "WebFetch", url=PLANS, prompt="p"), f"資料: **{PLANS}**"),
        (step("a", "WebFetch", url=PLANS, prompt="p"), f"[{PLANS}]"),
        (step("a", "Read", file_path="/x"), LONG + "\n## 根拠\n- docs"),
        (step("a", "Read", file_path="/x"), LONG + "\n出典: docs/site.md"),
    ],
)
def test_grounded_posts_pass(run: Any, before: list[dict[str, Any]], text: str) -> None:
    assert run(POST, {"text": text}, OWNER_WAKE, *before) == ""


@pytest.mark.parametrize(
    "before",
    [
        [],
        step("a", "Write", file_path="/x", content="c"),
        step("a", "Read", error=True, file_path="/x"),
    ],
)
def test_long_post_on_nothing_read_is_denied(
    run: Any, before: list[dict[str, Any]]
) -> None:
    assert "rests on nothing" in run(POST, {"text": LONG}, OWNER_WAKE, *before)


def test_malformed_url_still_denies(run: Any) -> None:
    out = run(POST, {"text": LONG + " https://[your-host]/x"}, OWNER_WAKE)
    assert "rests on nothing" in out and "never opened" in out


@pytest.mark.parametrize(
    "text",
    [
        "報告はオーナーが読んで分かる言葉で書いてください。",
        "サイトのユーザーが選んだプランの表を直してください。",
        "Fix the user-facing error so it says which file failed.",
        "Run the checks, then tell the owner what you decided.",
        "完了したら、オーナーに報告する図の色を選んでください。",
        "Post the owner a short report; the owner-approvals skill says who decides.",
        "オーナーへの依頼は1回にまとめてください。",
    ],
)
def test_relays_that_do_not_speak_for_the_owner_pass(run: Any, text: str) -> None:
    send = "mcp__hearthbot__message_thread"
    assert run(send, {"text": text, "thread_id": "t"}, OWNER_WAKE) == ""


STATUS_ASKS = [
    {"id": "cmsg_1", "text": "Sunoの有料プランを契約してほしい。料金も教えて"},
    {
        "id": "cmsg_2",
        "text": "https://docs.example.com/en/guides/hooks/pre-tool-use を読んで",
    },
]


def test_the_goal_gate_status_is_not_judged_as_the_post(run: Any) -> None:
    import goal_gate

    status = goal_gate.make_gate("検証：未計画", STATUS_ASKS).post
    text = "残りクレジットは 1,250 です。"
    assert run(POST, {"text": f"{text}\n\n{status}"}) == ""
    card = {"question": f"どちらにしますか？（{status.splitlines()[0]}）"}
    assert run("mcp__hearthbot__request_decision", card) == ""


@pytest.mark.parametrize(
    "head",
    [
        "検証：機械の確かめのみ合格（1件）、別の目の確認なし",
        "確かめの状態を計算できない: boom",
    ],
)
def test_without_status_keeps_only_the_message(head: str) -> None:
    import goal_gate

    status = goal_gate.make_gate(head, STATUS_ASKS).post
    assert grounding.without_status(f"Done.\n\n{status}") == "Done."
    assert grounding.without_status(f"Merge?（{head}）") == "Merge?"
    assert grounding.without_status("検証が一番大事だと言われた") == (
        "検証が一番大事だと言われた"
    )
