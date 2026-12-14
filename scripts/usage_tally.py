"""Weekly usage tally for the owner's status board (skills/status-board).

    python3 usage_tally.py row --project NAME --slug SLUG --sessions FILE
        --tz ZONE --reset-weekday mon..sun [--previous FILE] [--partial]
    python3 usage_tally.py total --docs FILE --budgets FILE --tz ZONE
        --reset-weekday mon..sun [--label NAME] [--project-budgets FILE]
    python3 usage_tally.py ids --repos OWNER/NAME... --since ISO
    python3 usage_tally.py waste --sessions FILE --since ISO [--ratio 3]
        [--floor 10]

`row` and `total` take [--now ISO]. --tz and --reset-weekday are required. --tz is an
IANA zone such as UTC or Europe/Berlin; the board file names the owner's.

The week is the plan's limit window that just closed: it starts on the last
reset weekday on or before today, minus seven days.

`row` reads one JSON object per line, {"id", "title", "category", "cost_usd",
"created_at"} and optionally "limit_hit", where cost_usd is the session's cost
since it began. --previous is the state the last run printed. With it, a
session counts for what it cost since the week began, so an old thread woken
this week counts, last week's spend is not counted twice, and a rerun in the
same week gives the same row. Without it, a session created inside the week
counts in full. It prints the project's board document and, under "state",
the state to store for the next run. --partial marks a row whose session list
is known to be incomplete, so its sums are a floor.

`total` reads a JSON array of the board's usage documents and prints the
all-projects document for the same week: sums, the categories over budget, and
the ones over two weeks in a row. --budgets is a JSON object of category to
dollars a week and must name every category; the board file holds the amounts.
--project-budgets is a JSON object of project name to dollars a week; projects
over theirs are listed under "over_projects".

`ids` finds the sessions of projects whose threads cannot be listed: it reads
each repository's commit messages and pull request bodies since the given
time through `gh api` and prints the session ids they name, per repository.
A session that left no commit or pull request is not found, so a row built
from these ids is partial. A repository that could not be read, or that has
more pages than the command reads, is listed under "failed".

`waste` reads one project's session file and lists, for sessions created since
--since (the week's start, so a finding is not filed again next week), what
the owner keeps asking about: a session that cost more than --ratio times the
median of its category (and at least --floor dollars), Fable or Opus running a
scheduled job (when a line carries "model"), and the same title in more than
one work thread (not a coordinator or scheduled run), a sign of work redone.
It exits 1 when it lists anything, so it works as an `improve` signal.

Exit 2 on input that cannot be read.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

CATEGORIES = (
    "computer_use",
    "research",
    "code",
    "planning",
    "scheduled",
    "coordinator",
)
TOP = 3
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
SLUG_RE = re.compile(r"^[A-Za-z0-9-]+$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
SESSION_RE = re.compile(r"\bsession_[0-9A-Za-z]{16,}\b")
PAGE = 100
MAX_PAGES = 20


class InputError(Exception):
    pass


def parse_time(text: str) -> datetime:
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        raise InputError(f"not an ISO time: {text!r}") from None
    if moment.tzinfo is None:
        raise InputError(f"time has no offset: {text!r}")
    return moment


def week_start(now: datetime, zone: ZoneInfo, reset_weekday: int) -> date:
    today = now.astimezone(zone).date()
    return today - timedelta(days=(today.weekday() - reset_weekday) % 7 + 7)


def read_sessions(path: str) -> list[dict[str, Any]]:
    sessions = []
    with open(path, encoding="utf-8") as handle:
        for number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
                cost = item["cost_usd"]
                if item["category"] not in CATEGORIES:
                    raise InputError(
                        "category must be one of {}".format(", ".join(CATEGORIES))
                    )
                if (
                    isinstance(cost, bool)
                    or not isinstance(cost, (int, float))
                    or not math.isfinite(cost)
                    or cost < 0
                ):
                    raise InputError("cost_usd must be a number, zero or more")
                sessions.append(
                    {
                        "id": str(item["id"]),
                        "title": str(item["title"]),
                        "limit_hit": item.get("limit_hit") is True,
                        "category": item["category"],
                        "cost_usd": float(cost),
                        "created": parse_time(item["created_at"]),
                        "model": str(item.get("model") or ""),
                    }
                )
            except (InputError, KeyError, TypeError, ValueError) as error:
                raise InputError(f"{path} line {number}: {error}") from None
    return sessions


def spent(
    session: dict[str, Any],
    previous: dict[str, float] | None,
    start: date,
    zone: ZoneInfo,
) -> float:
    cost = float(session["cost_usd"])
    if previous is None:
        age = (session["created"].astimezone(zone).date() - start).days
        return cost if 0 <= age < 7 else 0.0
    before = previous.get(session["id"], 0.0)
    return cost - before if cost >= before else cost


def project_row(
    project: str,
    slug: str,
    sessions: list[dict[str, Any]],
    previous: dict[str, Any] | None,
    now: datetime,
    zone: ZoneInfo,
    reset_weekday: int,
    partial: bool = False,
) -> dict[str, Any]:
    start = week_start(now, zone, reset_weekday)
    week = start.isoformat()
    known: dict[str, float] = previous["costs"] if previous else {}
    baseline: dict[str, float] | None = None
    if previous:
        baseline = previous["baseline"] if previous["week"] == week else known
    used = [(s, spent(s, baseline, start, zone)) for s in sessions]
    used = [(s, usd) for s, usd in used if usd > 0]
    data: dict[str, Any] = {"week": week, "project": project, "kind": "project"}
    for category in CATEGORIES:
        data[category + "_usd"] = round(
            sum(usd for s, usd in used if s["category"] == category), 2
        )
    data["total_usd"] = round(sum(data[c + "_usd"] for c in CATEGORIES), 2)
    data["sessions"] = len(used)
    costliest = sorted(used, key=lambda pair: pair[1], reverse=True)[:TOP]
    data["top"] = [{"title": s["title"], "usd": round(usd, 2)} for s, usd in costliest]
    data["limit_hit"] = any(s["limit_hit"] for s, _ in used)
    data["partial"] = partial
    at = now.astimezone(zone).isoformat(timespec="seconds")
    data["at"] = at
    costs = {**known, **{s["id"]: s["cost_usd"] for s in sessions}}
    state = {"week": week, "baseline": baseline, "costs": costs, "at": at}
    return {"id": f"{week}_{slug}", "data": data, "state": {"id": slug, "data": state}}


def cost_map(value: Any, path: str) -> dict[str, float]:
    if not isinstance(value, dict) or not all(
        isinstance(v, (int, float)) and not isinstance(v, bool) for v in value.values()
    ):
        raise InputError(f"{path}: expected a JSON object of session id to cost")
    return {str(k): float(v) for k, v in value.items()}


def read_previous(path: str) -> dict[str, Any]:
    with open(path, encoding="utf-8") as handle:
        state = json.load(handle)
    if not isinstance(state, dict) or not isinstance(state.get("week"), str):
        raise InputError(f"{path} must hold the state a previous run printed")
    baseline = state.get("baseline")
    return {
        "week": state["week"],
        "baseline": None if baseline is None else cost_map(baseline, path),
        "costs": cost_map(state.get("costs"), path),
    }


def week_sums(docs: list[dict[str, Any]], week: str) -> tuple[dict[str, float], int]:
    rows = [d for d in docs if d.get("kind") == "project" and d.get("week") == week]
    sums = {}
    for category in CATEGORIES:
        try:
            sums[category] = round(
                sum(float(d.get(category + "_usd", 0)) for d in rows), 2
            )
        except (TypeError, ValueError):
            raise InputError(f"{category}_usd is not a number in week {week}") from None
    return sums, len(rows)


def over_budget(sums: dict[str, float], budget: dict[str, float]) -> list[str]:
    return [c for c in CATEGORIES if sums[c] > budget[c]]


def read_dollars(path: str, what: str) -> dict[str, Any]:
    with open(path, encoding="utf-8") as handle:
        budgets = json.load(handle)
    if not isinstance(budgets, dict) or not all(
        isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0
        for v in budgets.values()
    ):
        raise InputError(f"{path}: expected a JSON object of {what} to dollars")
    return budgets


def read_project_budgets(path: str) -> dict[str, float]:
    return {str(k): float(v) for k, v in read_dollars(path, "project").items()}


def read_budgets(path: str) -> dict[str, float]:
    budgets = read_dollars(path, "category")
    missing = [c for c in CATEGORIES if c not in budgets]
    unknown = sorted(k for k in budgets if k not in CATEGORIES)
    if missing or unknown:
        raise InputError(
            f"{path}: categories must be exactly {', '.join(CATEGORIES)}"
            f" (missing: {', '.join(missing) or 'none'};"
            f" unknown: {', '.join(unknown) or 'none'})"
        )
    return {c: budgets[c] for c in CATEGORIES}


def session_ids(texts: list[str]) -> list[str]:
    return sorted({found for text in texts for found in SESSION_RE.findall(text)})


def gh_pages(path: str, query: str, field: str, since: str) -> list[str]:
    texts: list[str] = []
    for page in range(1, MAX_PAGES + 1):
        url = f"{path}?{query}&per_page={PAGE}&page={page}"
        command = ["gh", "api", url]  # noqa: S607
        done = subprocess.run(command, capture_output=True, text=True, check=False)  # noqa: S603
        if done.returncode != 0:
            raise InputError(done.stderr.strip() or f"gh api {path} failed")
        items = json.loads(done.stdout)
        if not isinstance(items, list):
            raise InputError(f"gh api {path}: expected a list")
        if field == "commit":
            texts += [str(i["commit"]["message"]) for i in items]
        else:
            fresh = [i for i in items if str(i["updated_at"]) >= since]
            texts += [str(i.get("body") or "") for i in fresh]
            if len(fresh) < len(items):
                break
        if len(items) < PAGE:
            break
    else:
        raise InputError(f"gh api {path}: more than {MAX_PAGES} pages, narrow --since")
    return texts


def repo_ids(repos: list[str], since: datetime) -> dict[str, Any]:
    stamp = since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    found: dict[str, list[str]] = {}
    failed: dict[str, str] = {}
    for repo in repos:
        if not REPO_RE.match(repo):
            raise InputError(f"--repos takes OWNER/NAME, got {repo!r}")
        try:
            texts = gh_pages(f"repos/{repo}/commits", f"since={stamp}", "commit", stamp)
            texts += gh_pages(
                f"repos/{repo}/pulls",
                "state=all&sort=updated&direction=desc",
                "pull",
                stamp,
            )
        except (InputError, KeyError, TypeError, ValueError) as error:
            failed[repo] = str(error)
            continue
        found[repo] = session_ids(texts)
    return {"since": stamp, "repos": found, "failed": failed}


def total_row(
    docs: list[dict[str, Any]],
    label: str,
    now: datetime,
    zone: ZoneInfo,
    reset_weekday: int,
    budget: dict[str, float],
    project_budgets: dict[str, float] | None = None,
) -> dict[str, Any]:
    start = week_start(now, zone, reset_weekday)
    sums, projects = week_sums(docs, start.isoformat())
    before, _ = week_sums(docs, (start - timedelta(days=7)).isoformat())
    over = over_budget(sums, budget)
    data: dict[str, Any] = {
        "week": start.isoformat(),
        "project": label,
        "kind": "total",
    }
    for category in CATEGORIES:
        data[category + "_usd"] = sums[category]
    data["total_usd"] = round(sum(sums.values()), 2)
    data["budget_usd"] = sum(budget.values())
    data["budget"] = dict(budget)
    data["projects"] = projects
    rows = [
        d
        for d in docs
        if d.get("kind") == "project" and d.get("week") == start.isoformat()
    ]
    data["limit_hit"] = any(d.get("limit_hit") is True for d in rows)
    data["partial"] = any(d.get("partial") is True for d in rows)
    if project_budgets is not None:
        spent_by: dict[str, float] = {}
        for d in rows:
            name = str(d.get("project"))
            spent_by[name] = spent_by.get(name, 0.0) + float(d.get("total_usd", 0))
        data["project_budget"] = project_budgets
        data["over_projects"] = [
            name
            for name, usd in spent_by.items()
            if name in project_budgets and usd > project_budgets[name]
        ]
        data["unbudgeted_projects"] = sorted(
            name for name in spent_by if name not in project_budgets
        )
    data["over"] = over
    data["over_two_weeks"] = [c for c in over if c in over_budget(before, budget)]
    data["at"] = now.astimezone(zone).isoformat(timespec="seconds")
    return {"id": f"{start.isoformat()}_total", "data": data}


def waste(sessions: list[dict[str, Any]], ratio: float, floor: float) -> list[str]:
    found = []
    by_category: dict[str, list[float]] = {}
    for session in sessions:
        by_category.setdefault(session["category"], []).append(session["cost_usd"])
    for session in sessions:
        costs = sorted(by_category[session["category"]])
        median = costs[len(costs) // 2]
        cost = session["cost_usd"]
        if len(costs) >= 3 and cost >= floor and cost > ratio * median:
            found.append(
                f"${cost:.2f}, {cost / max(median, 0.01):.0f}x the "
                f"{session['category']} median: {session['title']} ({session['id']})"
            )
        model = session["model"].lower()
        if session["category"] == "scheduled" and ("fable" in model or "opus" in model):
            found.append(
                f"{session['model']} on a scheduled run: "
                f"{session['title']} ({session['id']})"
            )
    titles: dict[str, list[str]] = {}
    for session in sessions:
        if session["category"] not in ("scheduled", "coordinator"):
            key = session["title"].strip().lower()
            titles.setdefault(key, []).append(session["id"])
    for ids in titles.values():
        if len(ids) > 1:
            title = next(s["title"] for s in sessions if s["id"] == ids[0])
            found.append(
                f"same work in {len(ids)} sessions: {title} ({', '.join(ids)})"
            )
    return found


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    row = commands.add_parser("row")
    row.add_argument("--project", required=True)
    row.add_argument("--slug", required=True)
    row.add_argument("--sessions", required=True)
    row.add_argument("--previous")
    row.add_argument("--partial", action="store_true")
    total = commands.add_parser("total")
    total.add_argument("--docs", required=True)
    total.add_argument("--budgets", required=True)
    total.add_argument("--label", default="Total")
    total.add_argument("--project-budgets")
    waste_cmd = commands.add_parser("waste")
    waste_cmd.add_argument("--sessions", required=True)
    waste_cmd.add_argument("--since", required=True)
    waste_cmd.add_argument("--ratio", type=float, default=3.0)
    waste_cmd.add_argument("--floor", type=float, default=10.0)
    ids = commands.add_parser("ids")
    ids.add_argument("--repos", nargs="+", required=True)
    ids.add_argument("--since", required=True)
    for command in (row, total):
        command.add_argument("--now")
        command.add_argument("--tz", required=True)
        command.add_argument("--reset-weekday", choices=WEEKDAYS, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "ids":
            result = repo_ids(args.repos, parse_time(args.since))
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "waste":
            since = parse_time(args.since)
            sessions = [
                s for s in read_sessions(args.sessions) if s["created"] >= since
            ]
            found = waste(sessions, args.ratio, args.floor)
            print("\n".join(found))
            return 1 if found else 0
        try:
            zone = ZoneInfo(args.tz)
        except (ZoneInfoNotFoundError, ValueError):
            raise InputError(f"unknown time zone: {args.tz}") from None
        reset = WEEKDAYS.index(args.reset_weekday)
        now = parse_time(args.now) if args.now else datetime.now(timezone.utc)
        if args.command == "row":
            if not SLUG_RE.match(args.slug):
                raise InputError("--slug takes letters, digits and hyphens only")
            previous = read_previous(args.previous) if args.previous else None
            sessions = read_sessions(args.sessions)
            result = project_row(
                args.project,
                args.slug,
                sessions,
                previous,
                now,
                zone,
                reset,
                args.partial,
            )
        else:
            with open(args.docs, encoding="utf-8") as handle:
                docs = json.load(handle)
            if not isinstance(docs, list) or not all(isinstance(d, dict) for d in docs):
                raise InputError(f"{args.docs} must hold a JSON array of documents")
            budget = read_budgets(args.budgets)
            budgets = (
                read_project_budgets(args.project_budgets)
                if args.project_budgets
                else None
            )
            result = total_row(docs, args.label, now, zone, reset, budget, budgets)
    except (InputError, OSError, ValueError) as error:
        print(f"usage_tally: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
