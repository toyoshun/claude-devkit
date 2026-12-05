from __future__ import annotations

from pathlib import Path
from typing import Any

import managed_agent_run as mar
import pytest

IDLE_BEFORE_MESSAGE = {
    "type": "session.status_idle",
    "stop_reason": {"type": "end_turn"},
}


class FakeApi:
    def __init__(self, final: list[dict[str, Any]], polls_before_idle: int = 1) -> None:
        self.final = final
        self.polls = polls_before_idle
        self.requests: list[tuple[str, str, dict[str, Any] | None]] = []
        self.log: list[dict[str, Any]] = [IDLE_BEFORE_MESSAGE]

    def __call__(
        self, method: str, path: str, key: str, body: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        self.requests.append((method, path, body))
        if method == "POST" and path == "/sessions":
            return {"id": "sesn_1"}
        if method == "POST" and path.endswith("/events"):
            self.log.extend(body["events"] if body else [])
            return {}
        if path.startswith("/sessions/sesn_1/events"):
            return {"data": self.log}
        if self.polls > 0:
            self.polls -= 1
            return {"id": "sesn_1", "status": "idle"}
        if self.final:
            self.log.extend(self.final)
            self.final = []
        return {
            "id": "sesn_1",
            "status": "idle",
            "usage": {"list_cost": {"amount": "37"}, "active_seconds": 61.4},
        }


def run(
    api: FakeApi, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[int, str, str]:
    monkeypatch.setattr(mar, "call", api)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("GITHUB_TOKEN", "gh-token")
    report, patch = tmp_path / "report.md", tmp_path / "fix.patch"
    code = mar.main(
        [
            "--agent=agent_1",
            "--environment=env_1",
            "--repo=https://github.com/o/r",
            "--prompt=Fix issue 5",
            "--poll=0",
            f"--report={report}",
            f"--patch={patch}",
        ]
    )
    return (
        code,
        report.read_text() if report.exists() else "",
        patch.read_text() if patch.exists() else "",
    )


def answer(text: str, stop: str = "end_turn") -> list[dict[str, Any]]:
    return [
        {"type": "agent.message", "content": [{"type": "text", "text": text}]},
        {"type": "session.status_idle", "stop_reason": {"type": stop}},
    ]


def test_waits_past_the_idle_before_the_message_and_reports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    api = FakeApi(answer("All links work again."), polls_before_idle=2)
    code, report, patch = run(api, tmp_path, monkeypatch)
    assert code == 0
    assert report.startswith("All links work again.")
    assert "list cost $0.37, active 61 s" in report
    assert patch == ""
    created = api.requests[0][2] or {}
    assert created["resources"][0]["authorization_token"] == "gh-token"  # noqa: S105
    assert created["budget"]["max_list_cost"] == {"amount": "100", "currency": "USD"}


def test_cuts_the_patch_out_of_the_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    diff = "--- a/x\n+++ b/x\n@@ -1 +1 @@\n-old\n+new\n"
    api = FakeApi(answer(f"Replaced the moved link.\n\n```patch\n{diff}```\n"))
    code, report, patch = run(api, tmp_path, monkeypatch)
    assert code == 0
    assert patch == diff
    assert "```" not in report
    assert report.startswith("Replaced the moved link.")


def test_budget_stop_exits_1(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    api = FakeApi(answer("Half done.", stop="budget_exceeded"))
    code, report, _ = run(api, tmp_path, monkeypatch)
    assert code == 1
    assert "stopped by budget_exceeded" in report


def test_api_failure_exits_2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_: Any, **__: Any) -> dict[str, Any]:
        raise mar.ApiError("POST /sessions answered 401: bad key")

    monkeypatch.setattr(mar, "call", broken)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    assert (
        mar.main(
            [
                "--agent=a",
                "--environment=e",
                "--repo=https://github.com/o/r",
                "--prompt=p",
            ]
        )
        == 2
    )


def test_patch_keeps_code_fences_inside_the_diff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    diff = (
        "--- a/article.md\n+++ b/article.md\n@@ -1,3 +1,3 @@\n"
        " ```mermaid\n-old link\n+new link\n ```\n"
    )
    api = FakeApi(answer(f"Moved link replaced.\n\n```patch\n{diff}```\n"))
    code, _, patch = run(api, tmp_path, monkeypatch)
    assert code == 0
    assert patch == diff


def test_no_answer_until_the_message_shows_in_the_events() -> None:
    assert mar.stop_after_message([IDLE_BEFORE_MESSAGE]) is None
