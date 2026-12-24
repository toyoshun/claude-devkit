import time
from pathlib import Path
from typing import Any

import pytest
import report_check

GOOD = (
    "## 結論\n対応は要りません。\n\n- [記事](https://x.test/abc1234def)：要点です。\n"
)


def check(tmp_path: Path, text: str, *flags: str) -> int:
    path = tmp_path / "r.md"
    path.write_text(text, encoding="utf-8")
    return report_check.main([str(path), *flags])


def test_a_good_report_passes(tmp_path: Path) -> None:
    flags = ("--opens-with", "## 結論", "--max-chars", "500", "--no-unknowns")
    assert check(tmp_path, GOOD, *flags) == 0


def test_each_repeated_correction_fires(tmp_path: Path) -> None:
    assert check(tmp_path, "経緯\n## 結論\n", "--opens-with", "## 結論") == 1
    assert check(tmp_path, GOOD, "--max-chars", "10") == 1
    assert check(tmp_path, GOOD + "コミット 8bbef9c を入れました\n") == 1
    assert check(tmp_path, GOOD + "trig_01PHP6wpitRdArvFzGTsV7mG を止めた\n") == 1
    assert check(tmp_path, GOOD + "コミット8bbef9cを入れました\n") == 1
    assert check(tmp_path, GOOD + "料金は未確認です\n", "--no-unknowns") == 1


def test_ordinary_sentences_are_not_gaps(tmp_path: Path) -> None:
    text = GOOD + "原因不明のエラーを直しました\n未確認の点はありません\n"
    assert check(tmp_path, text, "--no-unknowns") == 0


def test_words_and_numbers_are_not_ids(tmp_path: Path) -> None:
    assert check(tmp_path, GOOD + "deadbeef cafe 2026 1234567 #123\n") == 0


def test_unreadable_file_is_a_broken_reader(tmp_path: Path) -> None:
    assert report_check.main([str(tmp_path / "missing.md")]) == 2


def test_a_proposal_needs_dated_sources_and_a_reasoned_pick(tmp_path: Path) -> None:
    good = (
        "## 結論\nA をおすすめします。月額が半分で済むためです。\n"
        "- 料金表（2026-12-13 確認）: https://a.test/pricing\n"
    )
    assert check(tmp_path, good, "--proposal") == 0
    assert check(tmp_path, good.replace("2026-12-13 ", ""), "--proposal") == 1
    assert (
        check(tmp_path, good.replace("https://a.test/pricing", "料金表"), "--proposal")
        == 1
    )
    assert (
        check(tmp_path, good.replace("月額が半分で済むためです。", ""), "--proposal")
        == 1
    )


POST = "mcp__hearthbot__post_message"


@pytest.fixture
def post(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("HOME", str(tmp_path))

    def send(tool: str = POST, **tool_input: Any) -> bool:
        payload = {"session_id": "s", "tool_name": tool, "tool_input": tool_input}
        return bool(report_check.pre_tool(payload))

    return send


def test_a_bare_id_is_held_once(post: Any) -> None:
    assert post(text="コミット 211af3a で直しました。")
    assert not post(text="コミット 211af3a で直しました。")  # the owner needs the value
    assert not post(text="`user_settings` に列を足し、session_duration を直しました。")
    assert not post(text="貼る内容です。\n```\ngit checkout 211af3a\n```")
    assert not post(
        "mcp__hearthbot__post_widget", body="注文番号 a1b2c3d4e5 の返金をお願いします"
    )
    assert not post(text="[直した変更](https://github.com/a/b/commit/211af3a) です。")
    assert not post(text="[前の相談](#cmsg_01LsYwDQw4Rwn3uT9hRrqmDM) の続きです。")
    assert not post(text="できました。", in_reply_to="cmsg_01LsYwDQw4Rwn3uT9h")


def test_no_secret_in_or_asked_for_in_chat(post: Any) -> None:
    assert post(text="キーは sk-ant-api03-abcdefghijklmnopqrst です。")
    assert post(text="APIキーをこのチャットに貼ってください。")
    assert post(text="APIキーをこのチャットに貼ってください。")
    assert post(text="トークンを教えてください。")
    assert post(text="パスワードをこちらに送ってください。")
    assert not post(
        text="トークンは Console で作り、終わったらこのスレッドに書いてください。"
    )
    assert not post(text="パスワードは画面のここに入力してください。")
    assert not post(text="APIキーはこのチャットに貼らないでください。")
    assert not post(text="APIキーを GitHub の Secrets に貼ってください。")


def test_an_ask_to_merge_on_github_is_held_once(post: Any) -> None:
    ask = "GitHub でプルリクをマージしてください。"
    assert post(text=ask)
    assert not post(text=ask)  # a repository whose rules have the owner read it
    assert post(text="PRを出しました。問題なければマージしてください。")
    assert post(text="PR #12 の確認をお願いします。")
    assert not post(text="PRのマージ後に確認してください。")
    # sent to the owner 2026-12-17
    assert post(
        text="お手数ですが、[PR #82](https://github.com/a/b/pull/82) の"
        "「Squash and merge」を押してください。"
    )
    assert not post(text="PR はこちらでマージしました。確認は不要です。")
    assert post(
        "mcp__hearthbot__request_decision", question="PRのレビューをお願いできますか"
    )


def test_a_long_line_is_checked_quickly() -> None:
    start = time.monotonic()
    report_check.asks_on_github("PR " * 17_000)
    assert time.monotonic() - start < 5
