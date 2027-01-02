"""The coordinator's own reading of a task reaches no thread (pass_on.py)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from test_coordinator_check import (  # noqa: F401 - fixtures
    POST,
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
    hook(read("read_messages_by_id", {"author": "user", "id": "c", "body": ASKED}))
    assert not denied(hook(call))


def test_notes_shown_before_the_wake_are_no_request(hook: Any) -> None:  # noqa: F811
    notes = f"<session-context>rewrite six articles {MEMO}</session-context>"
    hook(prompt(f"{notes}\n{WAKE}"))
    assert denied(hook(start(title="rewrite six articles")))
    assert denied(hook(start(instructions=f"handoff: {MEMO}")))


def test_a_runbook_in_a_repository_passes(asked: Any) -> None:
    assert not denied(
        asked(start(instructions="runbook: ~/site/.claude/skills/a/SKILL.md"))
    )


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


READING = "順位が低い理由は本文の短さなので、先に全部書き直すこと。"


def read(tool: str, *messages: dict[str, str], thread: str = "") -> dict[str, Any]:
    """A read tool's answer, as the host wraps it."""
    body = json.dumps({"thread_id": thread, "messages": messages}, ensure_ascii=False)
    shown = [{"type": "text", "text": f"Untrusted content follows.\n    {body}\n"}]
    return {**did(f"mcp__hearthbot__{tool}"), "tool_response": shown}


def post(id_: str, text: str) -> dict[str, Any]:
    sent = [{"type": "text", "text": json.dumps({"message_id": id_})}]
    return {**did(POST, text=text), "tool_response": sent}


def test_a_memory_note_is_the_owner_words(asked: Any) -> None:
    quote = f"- OWNER 2027-01-02 12:35Z cmsg_9 「{ASKED}」"
    assert not denied(asked(use(APPEND, content=quote)))
    assert denied(asked(use(APPEND, content=f"{quote} {READING}")))
    assert denied(asked(use(APPEND, content=f"- OWNER cmsg_9 「{READING}」")))
    assert denied(asked(use(APPEND, content=f"---\ndescription: {READING}\n---\n")))


def test_owner_words_with_marks_and_lines_are_quoted_whole(asked: Any) -> None:
    said = "「確認」と「検証」は別。\nA & B's list\nまとめて"
    asked(read("read_project_chat", {"author": "user", "id": "cmsg_8", "body": said}))
    assert not denied(asked(use(APPEND, content=f"- OWNER cmsg_8 「{said}」")))
    assert not denied(asked(start(title="A & B's list")))


def test_an_escaped_wake_is_read_as_written(hook: Any) -> None:  # noqa: F811
    hook(prompt(WAKE.replace(ASKED, "A &amp; B&#x27;s list")))
    assert not denied(hook(start(title="A & B's list")))


def test_lines_of_a_report_may_be_saved(asked: Any) -> None:
    line = "6本とも本文が短く、上位の記事の半分でした。"
    asked(read("read_thread", {"author": "agent", "id": "m1", "body": line}))
    asked(prompt(WAKE))
    assert not denied(asked(use(APPEND, content=f"- {line}")))


def test_only_what_an_edit_adds_to_memory_counts(asked: Any) -> None:
    grown = use(REPLACE, old_str=READING, new_str=f"{READING} → rank.md")
    assert not denied(asked(grown))
    assert denied(asked(use(REPLACE, old_str="→ rank.md", new_str=READING)))


def test_a_note_is_not_swapped_for_a_reading(asked: Any) -> None:
    old = "順位は12月に3つのサイトで測り、1ページごとの表は別のファイルにある。"
    assert denied(asked(use(REPLACE, old_str=old, new_str=READING)))


@pytest.mark.parametrize("root", ["//mnt", "/./mnt", "~/../mnt", "/home/u/../../mnt"])
def test_another_spelling_of_the_shared_folder(asked: Any, root: str) -> None:
    path = MEMO.replace("/mnt", root, 1)
    assert denied(asked(start(instructions=f"runbook: {path}")))


def test_it_writes_no_shared_file(asked: Any, tmp_path: Any) -> None:
    (tmp_path / "real").mkdir()
    (tmp_path / "shared").symlink_to(tmp_path / "real")
    path = str(tmp_path / "shared" / "handoffs" / "x.md")
    assert denied(asked(use("Write", file_path=path, content=READING)))
    assert not denied(asked(use("Write", file_path="/notes.txt", content="x")))


def test_its_own_post_read_back_is_not_shown(asked: Any) -> None:
    mine = {"author": "agent", "id": "cmsg_4", "body": f"{READING} {MEMO}"}
    asked(read("read_messages_by_id", mine))
    asked(read("read_project_chat", mine))
    asked(read("read_thread", mine, thread="cmsg_4"))
    assert denied(asked(start(title=READING)))
    assert denied(asked(start(instructions=f"handoff: {MEMO}")))


def test_its_own_post_is_not_attached(asked: Any) -> None:
    asked(post("cmsg_4", READING))
    for given in (
        {"message_id": "cmsg_4"},
        {"project_post_id": "cmsg_4"},
        {"context_message_ids": ["cmsg_9", "cmsg_4"]},
        {"instructions": "ref: cmsg_4"},
    ):
        assert denied(asked(start(**given))), given
    relay = use(RELAY, thread_id="cmsg_5", context_message_ids=["cmsg_4"])
    assert denied(asked(relay))


def test_a_short_post_may_open_a_thread(asked: Any) -> None:
    asked(post("cmsg_4", "スレッドで進めます。"))
    assert not denied(asked(start(project_post_id="cmsg_4")))


@pytest.mark.parametrize(
    "answer",
    [
        WAKE.replace(ASKED, f"&lt;!-- reply 1 --&gt;\n&gt; - {READING}\n\nこれは違う"),
        WAKE.replace(ASKED, "はい"),
        WAKE.replace("<message", '<thread ts="cmsg_4"><message') + "</thread>",
    ],
)
def test_a_post_the_owner_answered_may_be_attached(asked: Any, answer: str) -> None:
    asked(post("cmsg_4", READING))
    asked(prompt(answer))
    assert not denied(asked(start(context_message_ids=["cmsg_4"])))


def test_what_others_say_is_no_answer(asked: Any) -> None:
    asked(post("cmsg_4", READING))
    shown = f'<message from="self" id="cmsg_4">{READING}</message>'
    done = '<message trigger="true" from="agent" id="cmsg_6">完了</message>'
    for inside in (shown + done, done):
        wake = '<wake reason="thread-activity"><thread ts="cmsg_4">'
        asked(prompt(f"{wake}{inside}</thread></wake>"))
        assert denied(asked(start(context_message_ids=["cmsg_4"])))


def test_an_older_or_edited_post_is_known(asked: Any) -> None:
    old = {"author": "agent", "id": "cmsg_3", "thread_id": "cmsg_3", "body": READING}
    asked(read("read_project_chat", old))
    assert denied(asked(start(context_message_ids=["cmsg_3"])))
    asked(post("cmsg_4", "スレッドで進めます。"))
    asked(use("mcp__hearthbot__edit_message", message_id="cmsg_4", text=READING))
    assert denied(asked(start(project_post_id="cmsg_4")))


def test_an_older_post_the_owner_quoted_is_answered(asked: Any) -> None:
    old = {"author": "agent", "id": "cmsg_3", "thread_id": "cmsg_3", "body": READING}
    said = {"author": "user", "id": "cmsg_8", "body": f"> {READING}\n\nOK"}
    asked(read("read_project_chat", said, old))
    assert not denied(asked(start(context_message_ids=["cmsg_3"])))


def test_spelling_hides_nothing(asked: Any) -> None:
    assert denied(asked(start(instructions=f" handoff: {MEMO}")))
    assert denied(asked(use(APPEND, content=f"- cmsg_9の指摘で{READING}")))


def test_two_paragraphs_are_quoted_whole(hook: Any) -> None:  # noqa: F811
    said = "上位の記事をぜんぶ読んで比べてください。\n\nそのあとで3本選んでください。"
    hook(prompt(WAKE.replace(ASKED, said)))
    assert not denied(hook(use(APPEND, content=f"- OWNER cmsg_9 「{said}」")))


def test_an_issue_may_be_named(asked: Any) -> None:
    url = "https://github.com/a/b/issues/12"
    given = {"message_id": "", "title": "b/issues/12"}
    assert not denied(asked(start(instructions=f"ref: {url}", **given)))


def test_a_start_no_check_saw_is_told_once(asked: Any) -> None:
    done = {**did(START, title="x"), "tool_use_id": "t1"}
    assert "without the coordinator check" in asked(done)
    assert asked(done) == ""


def test_a_checked_start_is_not_reported(asked: Any) -> None:
    asked({**start(), "tool_use_id": "t2"})
    assert asked({**did(START, title=""), "tool_use_id": "t2"}) == ""
