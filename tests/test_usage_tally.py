import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "usage_tally.py"
NOW = "2026-12-14T08:00:00+09:00"


def run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args, "--now", NOW],
        capture_output=True,
        text=True,
        check=False,
    )


def session(title: str, category: str, cost: float, created: str) -> str:
    return json.dumps(
        {"title": title, "category": category, "cost_usd": cost, "created_at": created}
    )


def test_row_sums_last_complete_week_by_category(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions.jsonl"
    sessions.write_text(
        "\n".join(
            [
                session("rig the arm", "rd", 30.5, "2026-12-07T01:00:00+09:00"),
                session("fix links", "build", 4.25, "2026-12-10T12:00:00Z"),
                session("digest", "recurring", 1.2, "2026-12-13T23:59:00+09:00"),
                session("coordinator", "coordinator", 2.8, "2026-12-09T00:00:00Z"),
                session("too old", "rd", 99, "2026-12-06T23:59:00+09:00"),
                session("this week", "rd", 99, "2026-12-14T00:00:00+09:00"),
                session("late Sunday in UTC", "build", 1, "2026-12-13T15:30:00Z"),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    result = run(
        "row", "--project", "計画", "--slug", "plan", "--sessions", str(sessions)
    )
    assert result.returncode == 0, result.stderr
    doc = json.loads(result.stdout)
    assert doc["id"] == "2026-12-07_plan"
    data = doc["data"]
    assert data["week"] == "2026-12-07"
    assert data["project"] == "計画"
    assert (data["rd_usd"], data["build_usd"]) == (30.5, 4.25)
    assert (data["recurring_usd"], data["coordinator_usd"]) == (1.2, 2.8)
    assert data["total_usd"] == 38.75
    assert data["sessions"] == 4
    assert [t["title"] for t in data["top"]] == [
        "rig the arm",
        "fix links",
        "coordinator",
    ]


def test_row_refuses_an_unknown_category(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions.jsonl"
    sessions.write_text(
        session("x", "misc", 1, "2026-12-08T00:00:00Z") + "\n", encoding="utf-8"
    )
    result = run("row", "--project", "p", "--slug", "p", "--sessions", str(sessions))
    assert result.returncode == 2
    assert "line 1" in result.stderr


def test_total_adds_projects_and_names_categories_over_budget(tmp_path: Path) -> None:
    def row(week: str, rd: float, recurring: float) -> dict[str, object]:
        return {
            "kind": "project",
            "week": week,
            "rd_usd": rd,
            "recurring_usd": recurring,
        }

    docs = tmp_path / "docs.json"
    docs.write_text(
        json.dumps(
            [
                row("2026-12-07", 70, 40),
                row("2026-12-07", 50, 0),
                row("2026-11-30", 150, 10),
                {"kind": "total", "week": "2026-12-07", "rd_usd": 999},
            ]
        ),
        encoding="utf-8",
    )
    result = run("total", "--docs", str(docs), "--label", "合計")
    assert result.returncode == 0, result.stderr
    doc = json.loads(result.stdout)
    assert doc["id"] == "2026-12-07_total"
    data = doc["data"]
    assert data["project"] == "合計"
    assert data["rd_usd"] == 120
    assert data["total_usd"] == 160
    assert data["projects"] == 2
    assert data["over"] == ["rd", "recurring"]
    assert data["over_two_weeks"] == ["rd"]


def test_budget_matches_the_rule_table() -> None:
    rule = (ROOT / "rules" / "usage-ladder.md").read_text(encoding="utf-8")
    amounts = [
        int(n) for n in re.findall(r"^\| [^|]+ \| \$(\d+) \|", rule, re.MULTILINE)
    ]
    sys.path.insert(0, str(SCRIPT.parent))
    try:
        import usage_tally
    finally:
        sys.path.pop(0)
    assert amounts == list(usage_tally.BUDGET_USD.values())
