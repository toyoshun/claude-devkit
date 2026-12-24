"""owner_words.py through the real hook: claims about the owner's decisions, and
the wordings a project listed as unwanted."""

import json
import sys
from pathlib import Path
from typing import Any

import pytest
from test_coordinator_check import (  # noqa: F401 - hook is a fixture
    OWNER_WAKE,
    PLUGIN,
    POST,
    START,
    denied,
    hook,
    prompt,
    use,
)

sys.path.insert(0, str(PLUGIN / "scripts"))

import owner_words  # noqa: E402

ID = "cmsg_01RHjthasK2BtaGaE113TETe"
SAYS = "一覧は短くして"
CHAT = "mcp__hearthbot__read_project_chat"
WRITE = "mcp__memory__memory_write"


def read(tool: str, body: str, author: str = "user") -> dict[str, Any]:
    page = {"messages": [{"id": ID, "author": author, "body": body}]}
    return {
        "hook_event_name": "PostToolUse",
        "tool_name": tool,
        "tool_input": {},
        "tool_response": [{"type": "text", "text": f"Data:\n{json.dumps(page)}"}],
    }


SOURCED = f"一覧は3行にします（オーナー判断、{ID} 「一覧は短く」）。"


def test_a_claim_needs_the_owners_words_as_this_session_read_them(
    hook: Any,  # noqa: F811
) -> None:
    assert denied(hook(use(POST, text="一覧は3行にします（オーナー判断）。")))
    out = hook(use(POST, text=SOURCED))
    assert denied(out) and "is not an owner message this session read" in out
    hook(read(CHAT, SAYS, author="agent"))  # another Claude's words are no source
    assert denied(hook(use(POST, text=SOURCED)))
    hook(read(CHAT, SAYS))
    assert not denied(hook(use(POST, text=SOURCED)))
    assert denied(hook(use(POST, text=SOURCED.replace("一覧は短く", "一覧は長く"))))


def test_a_claim_is_held_in_notes_files_and_the_coordinator(
    hook: Any,  # noqa: F811
    tmp_path: Path,
) -> None:
    claim = "- 記事は週1本（オーナー判断、2026-12-24）\n"
    assert denied(hook(use(WRITE, path="/channel_private/a.md", content=claim)))
    assert denied(hook(use("Write", file_path="/repo/docs/a.md", content=claim)))
    edit = {"file_path": "/repo/docs/a.md", "old_string": "x"}
    assert denied(hook(use("Edit", new_string=claim, **edit)))
    assert not denied(hook(use("Write", file_path="/repo/a.txt", content=claim)))
    assert not denied(hook(use("Write", file_path="/repo/tests/a.py", content=claim)))
    hook(prompt(OWNER_WAKE))
    assert denied(hook(use(POST, text="オーナーが決めたので進めます。")))


def test_a_rewrite_keeps_the_old_claims_of_a_note(hook: Any) -> None:  # noqa: F811
    old = "- 記事は週1本（オーナー判断、2026-12-24）"
    hook({**read("mcp__memory__memory_read", ""), "tool_response": old})
    new = f"{old}\n- 新しい事実\n"
    assert not denied(hook(use(WRITE, path="/a.md", content=new)))
    more = new + "- 色は青（オーナー判断）\n"
    assert denied(hook(use(WRITE, path="/a.md", content=more)))


@pytest.mark.parametrize(
    "text",
    [
        "オーナーが選んだ案はどれですか",
        "オーナーが決めた時刻に公開します。",
        "オーナーの承認、ありがとうございます",
        "オーナーの判断を仰ぎます。",
        "オーナーが決めたら始めます。",
        "一覧は3行にします（Claude 案）。",
    ],
)
def test_talk_about_a_decision_is_no_claim(text: str) -> None:
    assert owner_words.claims(text) == []


def test_a_pick_on_a_card_needs_the_card_to_have_been_seen(
    hook: Any,  # noqa: F811
) -> None:
    text = f"青にします（オーナー判断、カード {ID} 「青」）。"
    assert denied(hook(use(POST, text=text)))
    hook(read(CHAT, "色はどれにしますか", author="agent"))
    assert not denied(hook(use(POST, text=text)))


def test_a_projects_own_words_are_held(
    hook: Any,  # noqa: F811
    tmp_path: Path,
) -> None:
    assert not denied(hook(use(POST, text="C2 を直しました。")))
    folder = tmp_path / "shared" / "coordinator-checks"
    folder.mkdir(parents=True, exist_ok=True)
    listed = folder / "held-words.json"
    listed.write_text(
        json.dumps(
            [
                {"pattern": "(", "say": "broken, skipped"},
                {"pattern": r"(?<![A-Za-z0-9])C\d", "say": "記事の名前で書く"},
            ]
        )
    )
    out = hook(use(POST, text="C2 を直しました。"))
    assert denied(out) and "held-words.json" in out
    assert denied(hook(use(START, title="Ｃ２を直す", instructions="ref: /x")))
    clean = "[直した記事](https://x.example/C2) `C2` /mnt/a/C2/b.md"
    assert not denied(hook(use(POST, text=clean)))
    listed.write_text("not json")
    assert not denied(hook(use(POST, text="C2 を直しました。")))


def test_the_coordinator_stays_one_after_the_owner_writes_in_a_thread(
    hook: Any,  # noqa: F811
) -> None:
    thread = OWNER_WAKE.replace("<message", '<thread ts="cmsg_1"><message').replace(
        "</message>", "</message></thread>"
    )
    long = "これは長い返事です。" * 30
    hook(prompt(thread))
    hook(use(START, instructions="ref: /x", model="opus", effort="medium"))
    assert denied(hook(use(POST, text=long)))
    hook(prompt(thread))
    assert denied(hook(use(POST, text=long)))
