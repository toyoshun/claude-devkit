import json
from pathlib import Path

import grounding
import pytest


def test_report_counts_long_posts_by_how_they_are_grounded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PSTACK_USAGE_DIR", str(tmp_path))
    long = "あ" * 250
    grounding.record(long + "\n根拠: README.md", "x__post_message", "s", 0, 0, set())
    grounding.record(long + "（推測）", "x__post_message", "s", 0, 0, set())
    grounding.record(long, "x__post_message", "s", 0, 0, set())
    grounding.record("短い", "x__post_message", "s", 0, 0, set())
    out = grounding.report(7)
    assert "posts: 4" in out and "posts of 200+ characters: 3" in out
    assert "with a 根拠 line: 1" in out and "with 推測/未確認 marks: 1" in out
    assert "no 根拠): 2" in out
    rows = [
        json.loads(x) for x in (tmp_path / "grounding.jsonl").read_text().splitlines()
    ]
    assert [r["tool"] for r in rows] == ["post_message"] * 4


def test_links_match_by_host_and_path_prefix() -> None:
    opened = {"https://www.example.com/docs/"}
    cited = ["https://example.com/docs/page#x", "https://example.com/blog"]
    assert grounding.unopened(cited, opened) == ["https://example.com/blog"]
