import json
import subprocess
import sys
import zoneinfo
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "usage_tally.py"
NOW = "2026-12-17T08:00:00+09:00"
BUDGETS = {
    "computer_use": 100,
    "research": 100,
    "code": 370,
    "planning": 100,
    "scheduled": 30,
    "coordinator": 100,
}


def run(*args: str) -> subprocess.CompletedProcess[str]:
    zone = () if "--tz" in args else ("--tz", "Asia/Tokyo")
    weekday = () if "--reset-weekday" in args else ("--reset-weekday", "thu")
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args, *zone, *weekday, "--now", NOW],
        capture_output=True,
        text=True,
        check=False,
    )


def session(title: str, category: str, cost: float, created: str) -> str:
    return json.dumps(
        {
            "id": title,
            "title": title,
            "category": category,
            "cost_usd": cost,
            "created_at": created,
        }
    )


def test_first_row_counts_sessions_created_in_the_closed_limit_week(
    tmp_path: Path,
) -> None:
    sessions = tmp_path / "sessions.jsonl"
    sessions.write_text(
        "\n".join(
            [
                session(
                    "rig the arm", "computer_use", 30.5, "2026-12-10T01:00:00+09:00"
                ),
                session("fix links", "code", 4.25, "2026-12-12T12:00:00Z"),
                session("digest", "scheduled", 1.2, "2026-12-16T23:59:00+09:00"),
                session("coordinator", "coordinator", 2.8, "2026-12-11T00:00:00Z"),
                session("too old", "computer_use", 99, "2026-12-09T23:59:00+09:00"),
                session("this week", "computer_use", 99, "2026-12-17T00:00:00+09:00"),
                session("last day in UTC", "code", 1, "2026-12-16T14:30:00Z"),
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
    assert doc["id"] == "2026-12-10_plan"
    data = doc["data"]
    assert data["week"] == "2026-12-10"
    assert data["project"] == "計画"
    assert (data["computer_use_usd"], data["code_usd"]) == (30.5, 5.25)
    assert (data["scheduled_usd"], data["coordinator_usd"]) == (1.2, 2.8)
    assert data["total_usd"] == 39.75
    assert data["sessions"] == 5
    assert [t["title"] for t in data["top"]] == [
        "rig the arm",
        "fix links",
        "coordinator",
    ]
    assert doc["state"]["id"] == "plan"
    state = doc["state"]["data"]
    assert (state["week"], state["baseline"]) == ("2026-12-10", None)
    assert state["costs"]["too old"] == 99


def tally(tmp_path: Path, lines: list[str], state: object) -> dict[str, Any]:
    sessions = tmp_path / "sessions.jsonl"
    sessions.write_text("\n".join(lines) + "\n", encoding="utf-8")
    previous = tmp_path / "previous.json"
    previous.write_text(json.dumps(state), encoding="utf-8")
    result = run(
        "row", "--project", "p", "--slug", "p", "--sessions", str(sessions),
        "--previous", str(previous),
    )  # fmt: skip
    assert result.returncode == 0, result.stderr
    doc: dict[str, Any] = json.loads(result.stdout)
    return doc


def test_row_counts_only_what_was_spent_since_the_week_began(tmp_path: Path) -> None:
    lines = [
        session("old thread woken", "code", 12, "2026-11-20T00:00:00Z"),
        session("idle", "computer_use", 7, "2026-12-01T00:00:00Z"),
        session("new", "computer_use", 3, "2026-12-12T00:00:00Z"),
        session("restarted", "scheduled", 2, "2026-12-02T00:00:00Z"),
    ]
    last_week = {
        "week": "2026-12-03",
        "baseline": {},
        "costs": {"old thread woken": 9, "idle": 7, "restarted": 5, "gone": 40},
    }
    doc = tally(tmp_path, lines, last_week)
    data = doc["data"]
    assert (data["code_usd"], data["computer_use_usd"], data["scheduled_usd"]) == (
        3,
        3,
        2,
    )
    assert data["sessions"] == 3
    state = doc["state"]["data"]
    assert state["week"] == "2026-12-10"
    assert state["baseline"] == last_week["costs"]
    assert state["costs"]["gone"] == 40
    assert state["costs"]["old thread woken"] == 12

    again = tally(tmp_path, lines, state)
    assert again["data"] == data
    assert again["state"]["data"]["baseline"] == last_week["costs"]


def test_limit_hit_counts_only_sessions_that_spent_this_week(tmp_path: Path) -> None:
    hit = json.loads(session("hit earlier", "code", 5, "2026-11-20T00:00:00Z"))
    hit["limit_hit"] = True
    lines = [json.dumps(hit), session("new", "computer_use", 3, "2026-12-12T00:00:00Z")]
    state: dict[str, Any] = {
        "week": "2026-12-03",
        "baseline": {},
        "costs": {"hit earlier": 5},
    }
    assert tally(tmp_path, lines, state)["data"]["limit_hit"] is False
    state["costs"]["hit earlier"] = 4
    assert tally(tmp_path, lines, state)["data"]["limit_hit"] is True


def test_week_follows_the_reset_weekday() -> None:
    sys.path.insert(0, str(SCRIPT.parent))
    try:
        import usage_tally
    finally:
        sys.path.pop(0)
    zone = zoneinfo.ZoneInfo("Asia/Tokyo")
    thursday, friday = (
        usage_tally.parse_time(f"2026-12-{day}T07:23:00+09:00") for day in (17, 18)
    )
    assert usage_tally.week_start(thursday, zone, 3).isoformat() == "2026-12-10"
    assert usage_tally.week_start(friday, zone, 3).isoformat() == "2026-12-10"
    assert usage_tally.week_start(friday, zone, 0).isoformat() == "2026-12-07"


def test_bad_time_zone_and_cost_are_input_errors(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions.jsonl"
    sessions.write_text(
        '{"id": "a", "title": "a", "category": "computer_use", "cost_usd": NaN, '
        '"created_at": "2026-12-12T00:00:00Z"}\n',
        encoding="utf-8",
    )
    args = ("row", "--project", "p", "--slug", "p", "--sessions", str(sessions))
    assert run(*args).returncode == 2
    assert run(*args, "--tz", "Nowhere/Land").returncode == 2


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
            "computer_use_usd": rd,
            "scheduled_usd": recurring,
        }

    docs = tmp_path / "docs.json"
    docs.write_text(
        json.dumps(
            [
                row("2026-12-10", 170, 60),
                row("2026-12-10", 50, 0),
                row("2026-12-03", 350, 2),
                {"kind": "total", "week": "2026-12-10", "computer_use_usd": 999},
            ]
        ),
        encoding="utf-8",
    )
    result = run(
        "total",
        "--docs",
        str(docs),
        "--budgets",
        budgets_file(tmp_path),
        "--label",
        "合計",
    )
    assert result.returncode == 0, result.stderr
    doc = json.loads(result.stdout)
    assert doc["id"] == "2026-12-10_total"
    data = doc["data"]
    assert data["project"] == "合計"
    assert data["computer_use_usd"] == 220
    assert data["total_usd"] == 280
    assert data["projects"] == 2
    assert data["over"] == ["computer_use", "scheduled"]
    assert data["over_two_weeks"] == ["computer_use"]


def budgets_file(tmp_path: Path, budgets: dict[str, int] = BUDGETS) -> str:
    path = tmp_path / "category-budgets.json"
    path.write_text(json.dumps(budgets), encoding="utf-8")
    return str(path)


def test_total_reads_budgets_from_the_file(tmp_path: Path) -> None:
    docs = tmp_path / "docs.json"
    docs.write_text(
        json.dumps([{"kind": "project", "week": "2026-12-10", "code_usd": 50}]),
        encoding="utf-8",
    )
    low = dict(BUDGETS, code=40)
    result = run("total", "--docs", str(docs), "--budgets", budgets_file(tmp_path, low))
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)["data"]
    assert data["over"] == ["code"]
    assert data["budget"] == low
    assert data["budget_usd"] == 470


def test_total_refuses_missing_budgets_or_a_missing_category(tmp_path: Path) -> None:
    docs = tmp_path / "docs.json"
    docs.write_text("[]", encoding="utf-8")
    assert "--budgets" in run("total", "--docs", str(docs)).stderr
    partial = {k: v for k, v in BUDGETS.items() if k != "scheduled"}
    result = run(
        "total", "--docs", str(docs), "--budgets", budgets_file(tmp_path, partial)
    )
    assert result.returncode == 2
    assert "missing: scheduled" in result.stderr


def test_row_and_total_need_a_time_zone(tmp_path: Path) -> None:
    docs = tmp_path / "docs.json"
    docs.write_text("[]", encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "total", "--docs", str(docs)]
        + ["--budgets", budgets_file(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2
    assert "--tz" in result.stderr


def test_total_names_projects_over_their_own_budget(tmp_path: Path) -> None:
    docs = tmp_path / "docs.json"
    docs.write_text(
        json.dumps(
            [
                {
                    "kind": "project",
                    "week": "2026-12-10",
                    "project": "articles",
                    "code_usd": 700,
                    "total_usd": 700,
                    "partial": True,
                },
                {
                    "kind": "project",
                    "week": "2026-12-10",
                    "project": "plans",
                    "planning_usd": 90,
                    "total_usd": 90,
                },
                {
                    "kind": "project",
                    "week": "2026-12-10",
                    "project": "new",
                    "code_usd": 5,
                    "total_usd": 5,
                },
            ]
        ),
        encoding="utf-8",
    )
    budgets = tmp_path / "budgets.json"
    budgets.write_text(json.dumps({"articles": 600, "plans": 300}), encoding="utf-8")
    result = run(
        "total",
        "--docs",
        str(docs),
        "--budgets",
        budgets_file(tmp_path),
        "--project-budgets",
        str(budgets),
    )
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)["data"]
    assert data["over_projects"] == ["articles"]
    assert data["unbudgeted_projects"] == ["new"]
    assert data["partial"] is True
    assert data["over"] == ["code"]


def test_partial_row_is_marked(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions.jsonl"
    sessions.write_text(
        session("a", "code", 3.0, "2026-12-11T10:00:00+09:00") + "\n",
        encoding="utf-8",
    )
    args = ("row", "--project", "P", "--slug", "p", "--sessions", str(sessions))
    assert json.loads(run(*args).stdout)["data"]["partial"] is False
    assert json.loads(run(*args, "--partial").stdout)["data"]["partial"] is True


def test_ids_finds_session_ids_in_commit_and_pull_request_text() -> None:
    sys.path.insert(0, str(SCRIPT.parent))
    try:
        import usage_tally
    finally:
        sys.path.pop(0)
    texts = [
        "Fix\n\nClaude-Session: https://claude.ai/code/session_01AbCdEfGhIjKlMnOpQrStUv",
        "body https://claude.ai/code/session_01AbCdEfGhIjKlMnOpQrStUv and "
        "session_01ZzYyXxWwVvUuTtSsRrQqPp",
        "the session_id field and session_short are not ids",
        "",
    ]
    assert usage_tally.session_ids(texts) == [
        "session_01AbCdEfGhIjKlMnOpQrStUv",
        "session_01ZzYyXxWwVvUuTtSsRrQqPp",
    ]


def test_ids_refuses_a_bad_repository_name() -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "ids", "--repos", "nope", "--since", NOW],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2
    assert "OWNER/NAME" in result.stderr


def test_waste_lists_outliers_strong_models_on_routine_and_redone_work(
    tmp_path: Path,
) -> None:
    day = "2026-12-12T00:00:00+09:00"
    lines = [session(f"code {n}", "code", 4.0, day) for n in range(4)]
    lines.append(session("huge", "code", 40.0, day))
    lines.append(session("old huge", "code", 90.0, "2026-11-20T00:00:00+09:00"))
    lines += [session(f"c{n}", "coordinator", 3.0, day) for n in range(2)]
    lines[-1] = lines[-1].replace('"title": "c1"', '"title": "c0"')
    routine = json.loads(session("digest", "scheduled", 1.0, day))
    routine["model"] = "claude-opus-5-5"
    lines.append(json.dumps(routine))
    redo = json.loads(session("x", "research", 2.0, day))
    lines += [
        json.dumps(dict(redo, id="a", title="Check X")),
        json.dumps(dict(redo, id="b", title="check x")),
    ]
    path = tmp_path / "s.jsonl"
    path.write_text("\n".join(lines))
    cmd = [sys.executable, str(SCRIPT), "waste", "--sessions", str(path)]
    cmd += ["--since", "2026-12-10T00:00:00+09:00"]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert proc.returncode == 1
    out = proc.stdout.splitlines()
    assert len(out) == 3
    assert "huge" in out[0] and "opus" in out[1] and "2 sessions" in out[2]
    path.write_text("\n".join(lines[:4] + lines[5:8]))
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert (proc.returncode, proc.stdout.strip()) == (0, "")


def test_reset_weekday_is_required(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "total", "--docs", "x", "--tz", "UTC"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2
    assert "--reset-weekday" in result.stderr
