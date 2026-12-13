from pathlib import Path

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
