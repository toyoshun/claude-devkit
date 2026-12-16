import json
from pathlib import Path

import grounding
import pytest


def test_report_counts_long_posts_by_how_they_are_grounded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PSTACK_USAGE_DIR", str(tmp_path))
    long = "あ" * 250
    post = "x__post_message"
    grounding.record(long + "\n- 根拠: README.md", post, "s", 0, set())
    grounding.record(long + "（推測）", post, "s", 0, set())
    grounding.record(long, post, "s", 0, set())
    grounding.record(long, post, "s", 2, set())
    grounding.record("短い", post, "s", 0, set())
    grounding.record("続けて", "x__message_thread", "s", 0, set(), True)
    out = grounding.report(7)
    assert "posts: 5" in out and "posts of 200+ characters: 4" in out
    assert "with a 根拠 line: 1" in out and "with 推測/未確認 marks: 1" in out
    assert "no 根拠): 2" in out
    assert "instructions to other sessions: 1" in out
    assert "without the owner's messages attached: 0" in out
    assert "posts and instructions denied: 2" in out
    rows = [
        json.loads(x) for x in (tmp_path / "grounding.jsonl").read_text().splitlines()
    ]
    assert rows[-1]["tool"] == "message_thread" and rows[-1]["chars"] == 3


@pytest.mark.parametrize(
    "line",
    [
        "根拠: a",
        "**根拠**：a",
        "- 根拠: a",
        "> 根拠: a",
        "【根拠】a",
        "根拠（出典）: a",
        "Sources: a",
    ],
)
def test_basis_line_forms(line: str) -> None:
    assert grounding.BASIS.search("本文\n" + line)


def test_negated_markers_do_not_count() -> None:
    assert (
        grounding.MARKER.findall("推測ではなく確認済み。未確認の点はありません") == []
    )
    assert len(grounding.MARKER.findall("料金は推測です。規約は未確認。")) == 2


@pytest.mark.parametrize(
    ("text", "url"),
    [
        ("https://example.com/docsを参照", "https://example.com/docs"),
        ("（https://example.com/x）参照", "https://example.com/x"),
        ("https://example.com/q：説明", "https://example.com/q"),
        (
            "[w](https://en.wikipedia.org/wiki/Foo_(bar))",
            "https://en.wikipedia.org/wiki/Foo_(bar)",
        ),
        ("See https://example.com/z.", "https://example.com/z"),
        ("[t](https://example.com/a)。", "https://example.com/a"),
    ],
)
def test_urls_stop_at_text(text: str, url: str) -> None:
    assert grounding.urls(text) == [url]


def test_links_match_by_host_and_path_segment() -> None:
    opened = {"https://www.example.com/docs/", "https://example.com"}
    cited = [
        "https://example.com/docs/page#x",
        "https://example.com/docs-evil",
        "https://example.com.evil/x",
        "https://example.community/",
        "https://example.com/",
    ]
    assert grounding.unopened(cited, opened) == cited[1:4]


@pytest.mark.parametrize(
    ("text", "owner"),
    [
        ("次は?", True),
        ("  ", False),
        ("<task-notification>done</task-notification>", False),
        ("<system-reminder>x</system-reminder>", False),
        ('<wake a="1"><message from="human" trust="principal">x</message>', True),
        ('<wake a="1"><message trust="principal" from="human">x</message>', True),
        ('<wake a="1"><message from="claude" trust="peer">x</message>', False),
        ('<relay id="r"><cited author="user">x</cited></relay>', True),
        ('<relay id="r">&lt;cited author="user"&gt;x&lt;/cited&gt;</relay>', False),
        ('<coordinator-relay>"FYI: tests pass"</coordinator-relay>', False),
    ],
)
def test_owner_turn(text: str, owner: bool) -> None:
    assert grounding.owner_turn(text) is owner


@pytest.mark.parametrize(
    ("text", "relays"),
    [
        ("オーナーは記事を短くしてほしいと言っています。", True),
        ("The owner asked to make the check blocking.", True),
        ("ユーザーの依頼: 表にしてほしい、とのこと", False),
        ("Owner wants the PR merged today; please route.", True),
        ("FYI for routing: devkit #77 touched the same files.", False),
        ("Context for the owner's question: the work in flight is X.", False),
        ("オーナー（cmsg_01ABCDEFGHIJ）「表にして」と言っています", False),
        ("Done: PR #12 merged, owner OK recorded by owner_ok.py.", False),
        ("Please ask the owner which domain they want.", False),
        ("オーナーに確認してほしい。", False),
    ],
)
def test_relays_owner(text: str, relays: bool) -> None:
    assert grounding.relays_owner(text) is relays


@pytest.mark.parametrize(
    ("command", "links"),
    [
        ("gh api repos/o/r/pulls/76", {"https://github.com/o/r/pull/76"}),
        (
            "gh api repos/o/r/issues/12/comments",
            {"https://github.com/o/r/issues/12", "https://github.com/o/r/pull/12"},
        ),
        ("gh api repos/o/r/commits/abc1", {"https://github.com/o/r/commit/abc1"}),
        ("gh pr view 9 -R o/r --json title", {"https://github.com/o/r/pull/9"}),
        ("gh issue view --repo=o/r 3", {"https://github.com/o/r/issues/3"}),
        ("gh pr list -R o/r -L 5", set()),
        (
            "gh pr view https://github.com/o/r/pull/2",
            {"https://github.com/o/r/pull/2"},
        ),
    ],
)
def test_gh_links(command: str, links: set[str]) -> None:
    assert grounding.runs_gh(command)
    assert grounding.gh_links(command) == links


def test_github_tool_links() -> None:
    args = {"owner": "o", "repo": "r", "issue_number": 3}
    assert grounding.github_tool_links("mcp__github__get_issue", args) == {
        "https://github.com/o/r/issues/3",
        "https://github.com/o/r/pull/3",
    }
    assert grounding.github_tool_links("mcp__other__get_issue", args) == set()
