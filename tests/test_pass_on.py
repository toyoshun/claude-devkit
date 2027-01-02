"""The coordinator's own reading of a task reaches no thread (pass_on.py)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from test_coordinator_check import (  # noqa: F401 - fixtures
    START,
    denied,
    did,
    hook,
    in_thread,
    prompt,
    raw,
    report,
    use,
)

RENAME = "mcp__hearthbot__rename_thread"
RELAY = "mcp__hearthbot__message_thread"
APPEND = "mcp__memory__memory_append"
REPLACE = "mcp__memory__memory_str_replace"
ASKED = "どうすればより検索上位になるか、上位の記事と比べて教えて"
MEMO = "/mnt/project-files/handoffs/rank-higher.md"
WAKE = (
    '<wake reason="mention"><message trigger="true" from="human" trust="principal"'
    f' author="O" id="cmsg_9">{ASKED}</message></wake>'
)


@pytest.fixture
def asked(hook: Any) -> Any:  # noqa: F811
    hook(prompt(WAKE))
    return hook


def start(**given: Any) -> dict[str, Any]:
    call = {"title": "", "message_id": "cmsg_9", "model": "claude-opus-5"}
    return use(START, **{**call, "effort": "medium", **given})


def test_a_start_with_only_the_owner_message_passes(asked: Any) -> None:
    call = start(title="どうすれば、より検索上位になるか")
    assert not denied(asked(call))


@pytest.mark.parametrize(
    "given",
    [
        {"title": "記事を検索の上位に出す方法を決める"},
        {"instructions": f"handoff: {MEMO}"},
        {"instructions": "ref: /channel_private/search-traffic-loop.md"},
        {"instructions": f"runbook: {MEMO}"},
        {"project_ack": "何をすれば順位が上がるかを、上位の記事と見比べます。"},
    ],
)
def test_a_start_that_carries_a_reading_is_held(asked: Any, given: Any) -> None:
    assert denied(asked(start(**given)))
    assert denied(asked(start(**given)))


def test_what_a_thread_handed_over_passes(asked: Any) -> None:
    asked(
        prompt(report(f"次のスレッドをお願いします。題: 記事を直す。handoff: {MEMO}"))
    )
    call = start(title="記事を直す", instructions=f"handoff: {MEMO}", message_id="")
    assert not denied(asked(call))


def test_a_message_read_back_counts_as_shown(hook: Any) -> None:  # noqa: F811
    call = start(title="より検索上位になるか")
    assert denied(hook(call))
    shown = {"messages": [{"author": "user", "id": "cmsg_9", "body": ASKED}]}
    read = did("mcp__hearthbot__read_messages_by_id", message_ids=["cmsg_9"])
    hook({**read, "tool_response": json.dumps(shown, ensure_ascii=False)})
    assert not denied(hook(call))


def test_notes_shown_before_the_wake_are_no_request(hook: Any) -> None:  # noqa: F811
    notes = f"<session-context>rewrite six articles {MEMO}</session-context>"
    hook(prompt(f"{notes}\n{WAKE}"))
    assert denied(hook(start(title="rewrite six articles")))
    assert denied(hook(start(instructions=f"handoff: {MEMO}")))


def test_a_runbook_in_a_repository_passes(asked: Any) -> None:
    assert not denied(asked(start(instructions="runbook: ~/site/docs/publish.md")))


def test_a_follow_up_names_no_file_of_its_own(asked: Any) -> None:
    given = {"thread_id": "cmsg_5", "context_message_ids": ["cmsg_9"]}
    assert denied(asked(use(RELAY, text=f"handoff: {MEMO}", **given)))
    assert not denied(asked(use(RELAY, text="", **given)))


def test_only_the_coordinator_is_held_to_the_title(asked: Any) -> None:
    call = use(RENAME, thread_id="cmsg_5", title="Gemini に任せる作業を決める")
    assert denied(asked(call))


@pytest.mark.parametrize("tool", ["WebSearch", "WebFetch", "Agent"])
def test_the_coordinator_does_not_research(asked: Any, tool: str) -> None:
    assert denied(asked(use(tool, prompt="x")))


def test_a_thread_renames_itself_searches_and_notes(raw: Any) -> None:  # noqa: F811
    raw(in_thread(ASKED))
    assert not denied(raw(use(RENAME, title="検索順位を上げる")))
    assert not denied(raw(use("WebSearch", query="x")))
    assert not denied(raw(use(APPEND, content="順位が低い理由は本文の短さ。" * 20)))


READING = (
    "Coordinator: pass the message on as it is; the thread reads the sources and "
    "interprets. A second thread began rewriting six articles before the answer."
)


def test_a_memory_note_is_the_owner_words(asked: Any) -> None:
    quote = f"- OWNER 2027-01-02 12:35Z cmsg_9 「{ASKED}」"
    assert not denied(asked(use(APPEND, content=quote)))
    assert denied(asked(use(APPEND, content=f"{quote} {READING}")))
    assert denied(asked(use(APPEND, content=f"- OWNER cmsg_9 「{READING}」")))


def test_only_what_an_edit_adds_to_memory_counts(asked: Any) -> None:
    grown = use(REPLACE, old_str=READING, new_str=f"{READING} → rank.md")
    assert not denied(asked(grown))
    assert denied(asked(use(REPLACE, old_str="→ rank.md", new_str=READING)))


def test_a_start_no_check_saw_is_told_once(asked: Any) -> None:
    done = {**did(START, title="x"), "tool_use_id": "t1"}
    assert "without the coordinator check" in asked(done)
    assert asked(done) == ""


def test_a_checked_start_is_not_reported(asked: Any) -> None:
    asked({**start(), "tool_use_id": "t2"})
    assert asked({**did(START, title=""), "tool_use_id": "t2"}) == ""
