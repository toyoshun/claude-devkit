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
    def __init__(self, polls_in_progress: int = 0) -> None:
        self.polls = polls_in_progress
        self.requests: list[tuple[str, str, dict[str, Any] | None]] = []

    def __call__(
        self, method: str, url: str, body: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        self.requests.append((method, url, body))
        if method == "POST" and body and body.get("background"):
            return {"id": "int_1", "status": "in_progress", "agent": body["agent"]}
        if method == "GET" and self.polls > 0:
            self.polls -= 1
            return {"id": "int_1", "status": "in_progress"}
        return DONE


@pytest.fixture(autouse=True)
def usage_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    log = tmp_path / "usage" / "gemini.jsonl"
    monkeypatch.setenv("GEMINI_USAGE_LOG", str(log))
    return log


def test_every_call_is_logged_with_its_tag_even_when_it_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, usage_log: Path
) -> None:
    monkeypatch.setattr(gr, "call", FakeApi())
    out = ["--out", str(tmp_path / "a.md")]
    assert gr.main(["read", "--question", "Q", "--tag", "A27 plan", *out]) == 0
    monkeypatch.setattr(gr, "call", lambda *a, **k: {**DONE, "status": "failed"})
    assert gr.main(["read", "--question", "Q", *out]) == 1
    first, second = (json.loads(x) for x in usage_log.read_text().splitlines())
    assert (first["tag"], first["mode"], first["est_usd"]) == ("A27 plan", "read", 0.25)
    assert (second["tag"], second["status"]) == ("", "failed")


def test_an_api_error_is_logged_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, usage_log: Path
) -> None:
    def broken(*a: object, **k: object) -> dict[str, object]:
        raise gr.ApiError("POST answered 500")

    monkeypatch.setattr(gr, "call", broken)
    out = ["--out", str(tmp_path / "a.md")]
    assert gr.main(["read", "--question", "Q", "--tag", "A27 plan", *out]) == 2
    entry = json.loads(usage_log.read_text())
    assert (entry["tag"], entry["status"], entry["error"]) == (
        "A27 plan",
        "error",
        "POST answered 500",
    )


def test_read_writes_answer_with_cited_urls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    api = FakeApi()
    monkeypatch.setattr(gr, "call", api)
    out = tmp_path / "a.md"
    code = gr.main(
        ["read", "--question", "Price?", "--url", "https://example.com/p"]
        + ["--search", "--out", str(out)]
    )
    assert code == 0
    assert out.read_text() == (
        "Plan A costs $5.\n\n## Cited URLs\n\n- Pricing: https://example.com/p\n"
    )
    body = api.requests[0][2]
    assert body is not None
    assert body["model"] == "gemini-4-carbon"
    assert [t["type"] for t in body["tools"]] == ["url_context", "google_search"]
    assert "https://example.com/p" in body["input"][0]["text"]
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
    assert gr.main(args + ["--out", str(out)]) == 0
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


def test_research_polls_until_done(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    api = FakeApi(polls_in_progress=2)
    monkeypatch.setattr(gr, "call", api)
    out = tmp_path / "dr.md"
    args = ["research", "--question", "Q", "--max", "--poll", "0", "--out", str(out)]
    assert gr.main(args) == 0
    assert api.requests[0][2] is not None
    assert api.requests[0][2]["agent"] == "deep-research-max-preview-04-2026"
    assert [m for m, _, _ in api.requests] == ["POST", "GET", "GET", "GET"]
    assert out.read_text().startswith("Plan A costs $5.")


def test_research_still_running_at_timeout_says_how_to_fetch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(gr, "call", FakeApi(polls_in_progress=99))
    out = tmp_path / "dr.md"
    args = ["research", "--question", "Q", "--timeout", "0", "--poll", "0"]
    assert gr.main(args + ["--out", str(out)]) == 1
    assert not out.exists()
    assert "fetch int_1" in capsys.readouterr().out


def test_missing_key_explains_and_exits_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def refuse(req: Any, timeout: float) -> Any:
        raise urllib.error.HTTPError(
            req.full_url, 403, "denied", Message(), io.BytesIO(b'{"error": "denied"}')
        )

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    out = tmp_path / "a.md"
    assert gr.main(["read", "--question", "Q", "--out", str(out)]) == 2
    assert "network secret" in capsys.readouterr().err


def test_more_than_20_urls_is_refused(tmp_path: Path) -> None:
    urls = [a for i in range(21) for a in ("--url", f"https://e.com/{i}")]
    out = ["--out", str(tmp_path / "a.md")]
    assert gr.main(["read", "--question", "Q", *urls, *out]) == 2


def test_research_cost_counts_tokens_at_pro_rates_and_searches() -> None:
    run = {
        "id": "int_2",
        "status": "completed",
        "agent": "deep-research-preview-04-2026",
        "usage": {
            "total_input_tokens": 250_000,
            "total_cached_tokens": 150_000,
            "total_output_tokens": 60_000,
            "grounding_tool_count": [{"type": "google_search", "count": 80}],
        },
    }
    assert json.loads(gr.summary(run, None))["est_usd"] == 2.07


def test_incomplete_run_keeps_partial_answer_and_exits_1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gr, "call", lambda *a, **k: {**DONE, "status": "incomplete"})
    out = tmp_path / "a.md"
    assert gr.main(["read", "--question", "Q", "--out", str(out)]) == 1
    assert out.read_text().startswith("Plan A costs $5.")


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
