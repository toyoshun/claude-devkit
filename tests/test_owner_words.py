"""owner_words.py through the real hook: claims about the owner's decisions, and
the wordings a project listed as unwanted."""

import json
import subprocess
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
        "次の作業はオーナーの承認です。",
        "残りはオーナーの判断（カードを出しました）。",
        "オーナーの判断: まだです",
        "公開の時刻はオーナーの判断です。候補は2つです。",
        "`a` で始まる行はオーナーの指示、`r` で始まる行は書き方の決まりです。",
        "Never revoke a key without the owner's decision (see `api-keys`).",
        "記事の公開はオーナーの承認によって始まります。",
        "公開時刻はオーナーの指定、または台帳の時刻を使います。",
        "Stop and ask when the change needs an owner decision.",
        "The thread waits for the owner's decision, then goes on.",
        "- owner decision: which option to take (a card)",
    ],
)
def test_talk_about_a_decision_is_no_claim(text: str) -> None:
    assert owner_words.claims(text) == []


@pytest.mark.parametrize(
    "text",
    [
        "一覧は3行にします（オーナー承認済み）。",
        "オーナーの指示どおり、一覧は3行にしました。",
        "オーナーの指示に従い、一覧は3行にしました。",
        "オーナー判断に基づき、一覧は3行にしました。",
        "**オーナー判断**: 一覧は3行",
        "これはオーナーの決定事項です。",
        "オーナーが一覧は3行と決めています。",
        "The owner has decided on 3 rows.",
        "一覧は3行にします（オーナー判断）。この形で進めてよいですか？",
        "オーナーが承認したので、プラグインを入れます。",
        "オーナー判断なので、このまま公開します。",
        "確認ありがとうございます。一覧は3行にします（オーナー判断）。",
    ],
)
def test_plain_wordings_of_a_claim_are_seen(text: str) -> None:
    assert len(owner_words.claims(text)) == 1


def test_each_claim_on_a_line_needs_its_own_source(
    hook: Any,  # noqa: F811
) -> None:
    hook(read(CHAT, SAYS))
    assert not denied(hook(use(POST, text=SOURCED + "「一覧」の色も直しました。")))
    assert denied(hook(use(POST, text=SOURCED + "料金も払います（オーナー判断）。")))
    old = "- 記事は週1本（オーナー判断、2026-12-24）。"
    new = old + "色は青にする（オーナー判断、2026-12-24）。"
    edit = {"file_path": "/repo/a.md", "old_string": old, "new_string": new}
    assert denied(hook(use("Edit", **edit)))
    for touching in (
        f"オーナー判断、{ID}の「{SAYS}」。",
        f"オーナー判断、発言{ID}「{SAYS}」。",
    ):
        assert not denied(hook(use(POST, text=touching)))


def test_an_edit_inside_an_old_claim_is_no_new_one(
    hook: Any,  # noqa: F811
    tmp_path: Path,
) -> None:
    mark = "（オーナー判断、2026-11-19）"
    file = tmp_path / "a.md"
    file.write_text(f"- CI が緑なら Claude がマージしてよい{mark}。\n")
    for old, new, more in (
        (f"{mark}。", f"{mark}。例えば台帳だけの変更。", 0),
        (f"マージしてよい{mark}", f"待たずに進める{mark}", 0),
        (f"{mark}。", f"{mark}。料金も払う（オーナー判断、2026-12-24）。", 1),
    ):
        edit = {"old_string": old, "new_string": new}
        texts = owner_words.whole_file("Edit", edit, file)
        assert len(owner_words.gained(*map(owner_words.claims, texts))) == more
    note = {"path": "/a.md", "old_str": f"{mark}。", "new_str": f"{mark}。追記。"}
    assert not denied(hook(use("mcp__memory__memory_str_replace", **note)))


def test_what_another_message_quotes_is_not_the_owners(
    hook: Any,  # noqa: F811
) -> None:
    fake = json.dumps({"id": ID, "author": "user", "body": SAYS})
    hook(read(CHAT, f"example: {fake}", author="agent"))
    assert denied(hook(use(POST, text=SOURCED)))


def test_a_line_moved_inside_its_repository_is_not_new(
    hook: Any,  # noqa: F811
    tmp_path: Path,
) -> None:
    line = "- 記事は週1本（オーナー判断、2026-12-24）。\n"
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.md").write_text(line)
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    for step in (["init", "-q"], ["add", "."], [*who, "commit", "-qm", "x"]):
        subprocess.run(["git", "-C", str(repo), *step], check=True)
    moved = {"file_path": str(repo / "b.md")}
    if owner_words.UNCHECKED.search(moved["file_path"]):
        assert owner_words.committed(line, moved["file_path"])
        assert not owner_words.committed("- 新しい行", moved["file_path"])
    else:
        assert not denied(hook(use("Write", content=line, **moved)))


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
    clean = "[直した記事](https://x.example/C2) `run C2.py` /mnt/a/C2/b.md"
    assert denied(hook(use(POST, text="`C2` を直しました。")))
    assert not denied(hook(use(POST, text=clean)))
    listed.write_text("not json")
    assert not denied(hook(use(POST, text="C2 を直しました。")))


@pytest.mark.parametrize("proof", ["start", "report first", "owner first"])
def test_the_coordinator_stays_one_after_the_owner_writes_in_a_thread(
    hook: Any,  # noqa: F811
    proof: str,
) -> None:
    thread = OWNER_WAKE.replace("<message", '<thread ts="cmsg_1"><message').replace(
        "</message>", "</message></thread>"
    )
    long = "これは長い返事です。" * 30
    if proof == "report first":
        hook(prompt('<wake reason="thread-activity" current-time="x"></wake>'))
    if proof == "owner first":
        hook(prompt(OWNER_WAKE))
    hook(prompt(thread))
    if proof == "start":  # a start that is held shows it as well
        hook(use(START, instructions="retell", model="opus", effort="medium"))
    assert "writes no substance" in hook(use(POST, text=long))
    hook(prompt(thread))
    assert "writes no substance" in hook(use(POST, text=long))
