from __future__ import annotations

import io
import json
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path
from typing import Any

import gemini_run as gr
import pytest

DONE = {
    "id": "int_1",
    "status": "completed",
    "model": "gemini-4-carbon",
    "steps": [
        {"type": "user_input", "content": [{"type": "text", "text": "q"}]},
        {"type": "thought", "content": [{"type": "text", "text": "hidden"}]},
        {
            "type": "model_output",
            "content": [
                {
                    "type": "text",
                    "text": "Plan A costs $5.",
                    "annotations": [
                        {
                            "type": "url_citation",
                            "url": "https://example.com/p",
                            "title": "Pricing",
                            "start_index": 0,
                            "end_index": 16,
                        },
                        {"type": "url_citation", "url": "https://example.com/p"},
                    ],
                }
            ],
        },
    ],
    "usage": {
        "total_input_tokens": 90_000,
        "total_tool_use_tokens": 10_000,
        "total_cached_tokens": 50_000,
        "total_output_tokens": 1_000,
        "total_thought_tokens": 1_000,
    },
}


class FakeApi:
    def __init__(self) -> None:
        self.requests: list[tuple[str, str, dict[str, Any] | None]] = []

    def __call__(
        self, method: str, url: str, body: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        self.requests.append((method, url, body))
        return DONE


def plan_args(tmp_path: Path, tag: str = "A27 plan") -> list[str]:
    plan = tmp_path / "plan.md"
    plan.write_text("# Plan\nDo X.", encoding="utf-8")
    return [
        "review",
        "--file",
        str(plan),
        "--tag",
        tag,
        "--out",
        str(tmp_path / "r.md"),
    ]


@pytest.fixture(autouse=True)
def usage_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    log = tmp_path / "usage" / "gemini.jsonl"
    monkeypatch.setenv("GEMINI_USAGE_LOG", str(log))
    return log


def test_every_call_is_logged_with_its_tag_even_when_it_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, usage_log: Path
) -> None:
    monkeypatch.setattr(gr, "call", lambda *a, **k: {**DONE, "status": "failed"})
    assert gr.main(plan_args(tmp_path)) == 1
    monkeypatch.setattr(gr, "call", FakeApi())
    assert gr.main(plan_args(tmp_path)) == 0
    first, second = (json.loads(x) for x in usage_log.read_text().splitlines())
    assert (first["tag"], first["status"]) == ("A27 plan", "failed")
    assert (second["tag"], second["mode"], second["est_usd"]) == (
        "A27 plan",
        "review",
        0.25,
    )


def test_a_plan_gets_one_completed_review_only(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    usage_log: Path,
) -> None:
    api = FakeApi()
    monkeypatch.setattr(gr, "call", api)
    assert gr.main(plan_args(tmp_path)) == 0
    assert gr.main(plan_args(tmp_path)) == 2
    assert "already has a Carbon review" in capsys.readouterr().err
    assert len(api.requests) == 1
    assert gr.main(plan_args(tmp_path, tag="B plan")) == 0


def test_a_review_without_a_tag_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    api = FakeApi()
    monkeypatch.setattr(gr, "call", api)
    assert gr.main(plan_args(tmp_path, tag=" ")) == 2
    with pytest.raises(SystemExit):
        gr.main(["review", "--file", "p.md", "--out", str(tmp_path / "r.md")])
    assert api.requests == []


def test_only_review_exists(tmp_path: Path) -> None:
    for mode in ("read", "research", "fetch"):
        with pytest.raises(SystemExit):
            gr.main([mode, "--out", str(tmp_path / "a.md")])


def test_an_api_error_is_logged_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, usage_log: Path
) -> None:
    def broken(*a: object, **k: object) -> dict[str, object]:
        raise gr.ApiError("POST answered 500")

    monkeypatch.setattr(gr, "call", broken)
    assert gr.main(plan_args(tmp_path)) == 2
    entry = json.loads(usage_log.read_text())
    assert (entry["tag"], entry["status"], entry["error"]) == (
        "A27 plan",
        "error",
        "POST answered 500",
    )


def test_review_writes_answer_with_cited_urls_and_cost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(gr, "call", FakeApi())
    assert gr.main(plan_args(tmp_path)) == 0
    assert (tmp_path / "r.md").read_text() == (
        "Plan A costs $5.\n\n## Cited URLs\n\n- Pricing: https://example.com/p\n"
    )
    line = json.loads(capsys.readouterr().out)
    assert line["est_usd"] == 0.25
    assert line["tokens"] == {"in": 100_000, "cached": 50_000, "out": 2_000}


def test_review_sends_plan_and_background_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    api = FakeApi()
    monkeypatch.setattr(gr, "call", api)
    plan = tmp_path / "plan.md"
    plan.write_text("# 計画\nDo X.", encoding="utf-8")
    pdf = tmp_path / "notes.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    out = tmp_path / "r.md"
    args = ["review", "--file", str(plan), "--file", str(pdf), "--focus", "cost"]
    assert gr.main(args + ["--tag", "t", "--out", str(out)]) == 0
    body = api.requests[0][2]
    assert body is not None
    parts = body["input"]
    assert "Focus: cost" in parts[0]["text"]
    assert parts[1] == {"type": "text", "text": "--- file plan.md ---\n# 計画\nDo X."}
    assert parts[2] == {
        "type": "document",
        "data": "JVBERi0xLjQ=",
        "mime_type": "application/pdf",
    }
    assert body["system_instruction"] == gr.REVIEW
    assert body["model"] == "gemini-4-carbon"


def test_missing_key_explains_and_exits_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def refuse(req: Any, timeout: float) -> Any:
        raise urllib.error.HTTPError(
            req.full_url, 403, "denied", Message(), io.BytesIO(b'{"error": "denied"}')
        )

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    assert gr.main(plan_args(tmp_path)) == 2
    assert "network secret" in capsys.readouterr().err


def test_incomplete_run_keeps_partial_answer_and_exits_1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gr, "call", lambda *a, **k: {**DONE, "status": "incomplete"})
    assert gr.main(plan_args(tmp_path)) == 1
    assert (tmp_path / "r.md").read_text().startswith("Plan A costs $5.")


def test_search_citations_name_the_real_page_not_the_redirect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    link = gr.REDIRECT + "AUZ1"
    headers = Message()
    headers["Location"] = "https://ai.google.dev/pricing"

    class Opener:
        def open(self, req: urllib.request.Request, timeout: float) -> Any:
            assert req.get_method() == "HEAD"
            raise urllib.error.HTTPError(req.full_url, 302, "Found", headers, None)

    monkeypatch.setattr(urllib.request, "build_opener", lambda *a: Opener())
    run = {
        "status": "completed",
        "model": "gemini-4-carbon",
        "steps": [
            {
                "type": "model_output",
                "content": [
                    {
                        "type": "text",
                        "text": f"Carbon is $4 ({link}).",
                        "annotations": [
                            {"type": "url_citation", "url": link, "title": "google.dev"}
                        ],
                    }
                ],
            }
        ],
    }
    assert gr.answer(run) == (
        "Carbon is $4 (https://ai.google.dev/pricing).\n\n## Cited URLs\n\n"
        "- google.dev: https://ai.google.dev/pricing\n"
    )


def test_a_yaml_file_goes_as_text_not_as_an_unsupported_document(
    tmp_path: Path,
) -> None:
    ci = tmp_path / "ci.yml"
    ci.write_text("on: push\n", encoding="utf-8")
    assert gr.file_part(ci) == {
        "type": "text",
        "text": "--- file ci.yml ---\non: push\n",
    }


@pytest.mark.parametrize("tag", ["A27 plan ", "a27 PLAN"])
def test_a_tag_variant_is_the_same_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tag: str
) -> None:
    api = FakeApi()
    monkeypatch.setattr(gr, "call", api)
    assert gr.main(plan_args(tmp_path)) == 0
    assert gr.main(plan_args(tmp_path, tag=tag)) == 2
    assert len(api.requests) == 1


def test_an_incomplete_answer_also_uses_up_the_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gr, "call", lambda *a, **k: {**DONE, "status": "incomplete"})
    assert gr.main(plan_args(tmp_path)) == 1
    assert gr.main(plan_args(tmp_path)) == 2


def test_a_broken_log_line_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, usage_log: Path
) -> None:
    usage_log.parent.mkdir(parents=True)
    usage_log.write_bytes(b'123\n[1]\n\xff\xfe\n{"tag": 5}\n')
    monkeypatch.setattr(gr, "call", FakeApi())
    assert gr.main(plan_args(tmp_path)) == 0


def test_nothing_is_sent_when_the_log_or_out_cannot_be_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, usage_log: Path
) -> None:
    api = FakeApi()
    monkeypatch.setattr(gr, "call", api)
    usage_log.mkdir(parents=True)
    assert gr.main(plan_args(tmp_path)) == 2
    usage_log.rmdir()
    blocker = tmp_path / "file"
    blocker.write_text("x")
    args = plan_args(tmp_path)
    args[-1] = str(blocker / "r.md")
    assert gr.main(args) == 2
    assert api.requests == []


def test_an_answer_that_cannot_be_saved_still_counts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    api = FakeApi()
    monkeypatch.setattr(gr, "call", api)

    args = plan_args(tmp_path)
    real_answer = gr.answer

    def fail(interaction: dict[str, Any]) -> str:
        raise OSError("disk full")

    monkeypatch.setattr(gr, "answer", fail)
    assert gr.main(args) == 2
    monkeypatch.setattr(gr, "answer", real_answer)
    assert gr.main(args) == 2
    assert len(api.requests) == 1
