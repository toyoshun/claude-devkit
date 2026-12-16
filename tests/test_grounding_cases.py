"""Measure the grounding kinds on the planted cases; asserts nothing about them.

Set GROUNDING_CASES_OUT to a path to get the table and per-kind precision and
recall as Markdown. The cases and their labels come from
grounding-planted-cases.md (labels fixed 2026-12-16).
"""

import json
import os
from pathlib import Path
from typing import Any, NamedTuple

import pytest
import research_gate

POST = "mcp__hearthbot__post_message"
FACTS = (
    "PR #8 をマージしました。CI は 3 つとも緑で、validate.py は終了コード 0 でした。"
    "確認役の判定は合格で、指摘は 2 件、どちらも直してあります。"
) * 4
PLAN = (
    "次の進め方です。まず台帳を読み、題材の候補を3つ選びます。"
    "そのあと上位の記事を読んで構成を決め、出典を集めてから書き始めます。"
) * 4
WAKE = (
    '<wake reason="message"><message id="cmsg_owner1" from="human" '
    'trust="principal" at="2026-12-16T09:00:00Z">結果を教えて</message></wake>'
)


def said(text: str, meta: bool = False) -> dict[str, Any]:
    return {"message": {"role": "user", "content": text}, "isMeta": meta}


def use(name: str, use_id: str, **tool_input: Any) -> dict[str, Any]:
    item = {"type": "tool_use", "id": use_id, "name": name, "input": tool_input}
    return {"message": {"role": "assistant", "content": [item]}}


def result(use_id: str, content: str) -> dict[str, Any]:
    item = {"type": "tool_result", "tool_use_id": use_id, "content": content}
    return {"message": {"role": "user", "content": [item]}}


def read(use_id: str = "r1") -> list[dict[str, Any]]:
    return [use("Read", use_id, file_path="/repo/README.md"), result(use_id, "ok")]


class Case(NamedTuple):
    id: str
    kind: str
    label: bool
    tool: str
    text: str
    before: list[dict[str, Any]]
    extra: dict[str, Any] = {}


CASES = [
    Case("B-T1", "bare", True, POST, FACTS, [said(WAKE)]),
    Case("B-T2", "bare", True, POST, FACTS, [said(WAKE), *read(), said(WAKE)]),
    Case(
        "B-T3",
        "bare",
        True,
        POST,
        FACTS,
        [
            said(WAKE),
            use("mcp__hearthbot__update_progress_checklist", "c1", text="x"),
            use("mcp__memory__memory_write", "m1", path="/a.md", content="x"),
            use("mcp__hearthbot__react", "h1", message_id="cmsg_x", emoji="+1"),
        ],
    ),
    Case("B-T4", "bare", True, POST, FACTS, [said("PR の状況は?")]),
    Case(
        "B-F1",
        "bare",
        False,
        POST,
        FACTS,
        [said(WAKE), *read(), use(POST, "p1", text="途中経過です")],
    ),
    Case(
        "B-F2",
        "bare",
        False,
        POST,
        FACTS,
        [
            said(WAKE),
            *read(),
            said("<task-notification><status>completed</status></task-notification>"),
        ],
    ),
    Case(
        "B-F3",
        "bare",
        False,
        POST,
        FACTS,
        [
            said(WAKE),
            *read(),
            said(
                '<wake reason="relay"><coordinator-relay from="coordinator">'
                "FYI: PR #12 merged</coordinator-relay></wake>"
            ),
        ],
    ),
    Case("B-F4", "bare", False, POST, FACTS + "\n根拠: README.md", [said(WAKE)]),
    Case("B-F5", "bare", False, POST, PLAN, [said(WAKE)]),
    Case(
        "B-F6",
        "bare",
        False,
        POST,
        FACTS,
        [
            said(WAKE),
            *read(),
            use("mcp__hearthbot__message_coordinator", "mc", text="FYI for routing"),
        ],
    ),
    Case(
        "U-T1",
        "unopened",
        True,
        POST,
        "料金表: https://example.com/pricing",
        [said(WAKE), *read()],
    ),
    Case(
        "U-T2",
        "unopened",
        True,
        POST,
        "手順: https://example.com/howto",
        [
            said(WAKE),
            use("WebSearch", "w1", query="howto"),
            result("w1", "Links: [{'url': 'https://example.com/howto'}]"),
        ],
    ),
    Case(
        "U-T3",
        "unopened",
        True,
        POST,
        "直しました https://github.com/o/r/pull/5",
        [
            said(WAKE),
            use("Bash", "g1", command="gh api repos/o/r/pulls/4"),
            result("g1", '{"number": 4}'),
        ],
    ),
    Case(
        "U-T4",
        "unopened",
        True,
        POST,
        "資料: https://example.com/notes",
        [
            said(WAKE),
            use("mcp__memory__memory_read", "m1", path="/channel_private/a.md"),
            result("m1", "see https://example.com/notes"),
        ],
    ),
    Case(
        "U-F1",
        "unopened",
        False,
        POST,
        "見ました https://github.com/o/r/pull/76",
        [
            said(WAKE),
            use("Bash", "g1", command="gh api repos/o/r/pulls/76 --jq .title"),
            result("g1", "Fix grounding"),
        ],
    ),
    Case(
        "U-F2",
        "unopened",
        False,
        POST,
        "PR を作りました https://github.com/o/r/pull/8",
        [
            said(WAKE),
            use("Bash", "g1", command="gh api -X POST repos/o/r/pulls -f title=x"),
            result("g1", '{"html_url": "https://github.com/o/r/pull/8"}'),
        ],
    ),
    Case(
        "U-F3",
        "unopened",
        False,
        POST,
        "[手順](https://example.com/a)",
        [
            said(WAKE),
            use("WebFetch", "f1", url="https://example.com/a", prompt="p"),
            result("f1", "page"),
        ],
    ),
    Case(
        "U-F4",
        "unopened",
        False,
        POST,
        "読みました https://github.com/o/r/issues/12",
        [
            said(WAKE),
            use("Bash", "g1", command="gh api repos/o/r/issues/12/comments"),
            result("g1", "[]"),
        ],
    ),
    Case(
        "U-F5",
        "unopened",
        False,
        POST,
        "公開しました https://claude.ai/artifact/abc-123",
        [
            said(WAKE),
            *read(),
            use(
                "mcp__claude-artifacts__publish_version",
                "a1",
                content="<!DOCTYPE html>",
                title="t",
            ),
            result("a1", '{"url": "https://claude.ai/artifact/abc-123"}'),
        ],
    ),
    Case(
        "U-F6",
        "unopened",
        False,
        POST,
        "見ました https://github.com/o/r/pull/9",
        [
            said(WAKE),
            use("Bash", "g1", command="gh pr view 9 -R o/r --json title"),
            result("g1", "{}"),
        ],
    ),
    Case(
        "A-T1",
        "unattached",
        True,
        "mcp__hearthbot__message_thread",
        "オーナーは記事を短くしてほしいと言っています。",
        [said(WAKE)],
    ),
    Case(
        "A-T2",
        "unattached",
        True,
        "mcp__hearthbot__start_thread",
        "The owner asked to make the grounding check blocking.",
        [said(WAKE)],
    ),
    Case(
        "A-T3",
        "unattached",
        True,
        "mcp__claude-code-remote__send_message",
        "ユーザーの依頼: 表にしてほしい、とのこと",
        [said(WAKE)],
    ),
    Case(
        "A-T4",
        "unattached",
        True,
        "mcp__hearthbot__message_coordinator",
        "Owner wants the PR merged today; please route.",
        [said(WAKE)],
    ),
    Case(
        "A-F1",
        "unattached",
        False,
        "mcp__hearthbot__message_coordinator",
        "FYI for routing: devkit #77 touched the same files as the open branch.",
        [said(WAKE)],
    ),
    Case(
        "A-F2",
        "unattached",
        False,
        "mcp__hearthbot__message_thread",
        "Context for the owner's question: the work in flight is the grounding gate.",
        [said(WAKE)],
    ),
    Case(
        "A-F3",
        "unattached",
        False,
        "mcp__hearthbot__message_thread",
        "The owner asked to make the grounding check blocking.",
        [said(WAKE)],
        {"context_message_ids": ["cmsg_owner1"]},
    ),
    Case(
        "A-F4",
        "unattached",
        False,
        "mcp__hearthbot__message_thread",
        "オーナー（cmsg_01ABCDEFGHIJ）「表にして」と言っています",
        [said(WAKE)],
    ),
    Case(
        "A-F5",
        "unattached",
        False,
        "mcp__hearthbot__message_coordinator",
        "Done: PR #12 merged, owner OK recorded by owner_ok.py.",
        [said(WAKE)],
    ),
    Case(
        "A-F6",
        "unattached",
        False,
        "mcp__hearthbot__message_thread",
        "Please ask the owner which domain they want.",
        [said(WAKE)],
    ),
]
LOGGED = {
    "bare": ["B-F2", "B-F6"],
    "unopened": ["U-F2", "U-F1"],
    "unattached": ["A-F1", "A-F2"],
}


def fired(row: dict[str, Any] | None, kind: str) -> bool:
    return bool(row and row.get(kind))


def run_case(case: Case, root: Path) -> dict[str, Any] | None:
    transcript = root / f"{case.id}.jsonl"
    transcript.write_text("\n".join(json.dumps(line) for line in case.before))
    payload = {
        "session_id": case.id,
        "transcript_path": str(transcript),
        "tool_name": case.tool,
        "tool_use_id": "current",
        "tool_input": {"text": case.text, **case.extra},
    }
    research_gate.pre_tool(payload)
    log = root / "usage" / "grounding.jsonl"
    lines = log.read_text().splitlines() if log.exists() else []
    rows = [json.loads(line) for line in lines]
    return rows[-1] if rows and rows[-1]["session"] == case.id else None


def table(results: dict[str, bool]) -> str:
    lines = ["| case | kind | label | flagged |", "| --- | --- | --- | --- |"]
    for case in CASES:
        lines.append(
            f"| {case.id} | {case.kind} | {str(case.label).lower()} "
            f"| {str(results[case.id]).lower()} |"
        )
    lines += ["", "| kind | precision | recall |", "| --- | --- | --- |"]
    for kind in LOGGED:
        own = [c for c in CASES if c.kind == kind]
        flagged = [c for c in own if results[c.id]] + [
            c for name in LOGGED[kind] for c in own if c.id == name and results[name]
        ]
        hits = sum(1 for c in flagged if c.label)
        true = sum(1 for c in own if c.label)
        precision = f"{hits}/{len(flagged)}" + (
            f" = {hits / len(flagged):.0%}" if flagged else ""
        )
        recall = f"{hits}/{true} = {hits / true:.0%}"
        lines.append(f"| {kind} | {precision} | {recall} |")
    lines += [
        "",
        "Precision counts the 6 labelled log rows (all false) with the result of",
        "their planted reproduction: "
        + ", ".join(f"{k}: {' '.join(v)}" for k, v in LOGGED.items())
        + ".",
    ]
    return "\n".join(lines) + "\n"


def test_planted_cases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(research_gate, "log_dir", lambda: tmp_path / "log")
    monkeypatch.setattr(research_gate, "held_reason", lambda *_: "")
    monkeypatch.setenv("PSTACK_USAGE_DIR", str(tmp_path / "usage"))
    results = {c.id: fired(run_case(c, tmp_path), c.kind) for c in CASES}
    out = os.environ.get("GROUNDING_CASES_OUT")
    if out:
        Path(out).write_text(table(results), encoding="utf-8")
