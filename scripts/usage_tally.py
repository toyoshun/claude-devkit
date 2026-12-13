"""Weekly usage tally for the owner's status board (rules/usage-ladder.md).

    python3 usage_tally.py row --project NAME --slug SLUG --sessions FILE
    python3 usage_tally.py total --docs FILE [--label NAME]

Both take [--now ISO] [--tz ZONE].

`row` reads one JSON object per line, {"title", "category", "cost_usd",
"created_at"}, keeps the sessions created in the last complete Monday-to-Sunday
week, and prints that project's board document. `total` reads a JSON array of
the board's usage documents and prints the all-projects document for the same
week: sums, the categories over budget, and the ones over two weeks in a row.

Both print {"id": ..., "data": ...}. Exit 2 on input that cannot be read.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

BUDGET_USD = {"rd": 100, "build": 180, "recurring": 35, "coordinator": 35}
CATEGORIES = tuple(BUDGET_USD)
TOP = 3
SLUG_RE = re.compile(r"^[A-Za-z0-9-]+$")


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


def last_week(now: datetime, zone: ZoneInfo) -> date:
    today = now.astimezone(zone).date()
    return today - timedelta(days=today.weekday() + 7)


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
                    or cost < 0
                ):
                    raise InputError("cost_usd must be a number, zero or more")
                sessions.append(
                    {
                        "title": str(item["title"]),
                        "category": item["category"],
                        "cost_usd": float(cost),
                        "created": parse_time(item["created_at"]),
                    }
                )
            except (InputError, KeyError, TypeError, ValueError) as error:
                raise InputError(f"{path} line {number}: {error}") from None
    return sessions


def project_row(
    project: str,
    slug: str,
    sessions: list[dict[str, Any]],
    now: datetime,
    zone: ZoneInfo,
) -> dict[str, Any]:
    monday = last_week(now, zone)
    in_week = [
        s
        for s in sessions
        if 0 <= (s["created"].astimezone(zone).date() - monday).days < 7
    ]
    data: dict[str, Any] = {
        "week": monday.isoformat(),
        "project": project,
        "kind": "project",
    }
    for category in CATEGORIES:
        data[category + "_usd"] = round(
            sum(s["cost_usd"] for s in in_week if s["category"] == category), 2
        )
    data["total_usd"] = round(sum(data[c + "_usd"] for c in CATEGORIES), 2)
    data["sessions"] = len(in_week)
    costliest = sorted(in_week, key=lambda s: s["cost_usd"], reverse=True)[:TOP]
    data["top"] = [
        {"title": s["title"], "usd": round(s["cost_usd"], 2)} for s in costliest
    ]
    data["at"] = now.astimezone(zone).isoformat(timespec="seconds")
    return {"id": f"{monday.isoformat()}_{slug}", "data": data}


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


def over_budget(sums: dict[str, float]) -> list[str]:
    return [c for c in CATEGORIES if sums[c] > BUDGET_USD[c]]


def total_row(
    docs: list[dict[str, Any]], label: str, now: datetime, zone: ZoneInfo
) -> dict[str, Any]:
    monday = last_week(now, zone)
    sums, projects = week_sums(docs, monday.isoformat())
    before, _ = week_sums(docs, (monday - timedelta(days=7)).isoformat())
    over = over_budget(sums)
    data: dict[str, Any] = {
        "week": monday.isoformat(),
        "project": label,
        "kind": "total",
    }
    for category in CATEGORIES:
        data[category + "_usd"] = sums[category]
    data["total_usd"] = round(sum(sums.values()), 2)
    data["budget_usd"] = sum(BUDGET_USD.values())
    data["budget"] = dict(BUDGET_USD)
    data["projects"] = projects
    data["over"] = over
    data["over_two_weeks"] = [c for c in over if c in over_budget(before)]
    data["at"] = now.astimezone(zone).isoformat(timespec="seconds")
    return {"id": f"{monday.isoformat()}_total", "data": data}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    row = commands.add_parser("row")
    row.add_argument("--project", required=True)
    row.add_argument("--slug", required=True)
    row.add_argument("--sessions", required=True)
    total = commands.add_parser("total")
    total.add_argument("--docs", required=True)
    total.add_argument("--label", default="Total")
    for command in (row, total):
        command.add_argument("--now")
        command.add_argument("--tz", default="Asia/Tokyo")
    args = parser.parse_args(argv)
    try:
        zone = ZoneInfo(args.tz)
        now = parse_time(args.now) if args.now else datetime.now(timezone.utc)
        if args.command == "row":
            if not SLUG_RE.match(args.slug):
                raise InputError("--slug takes letters, digits and hyphens only")
            result = project_row(
                args.project, args.slug, read_sessions(args.sessions), now, zone
            )
        else:
            with open(args.docs, encoding="utf-8") as handle:
                docs = json.load(handle)
            if not isinstance(docs, list) or not all(isinstance(d, dict) for d in docs):
                raise InputError(f"{args.docs} must hold a JSON array of documents")
            result = total_row(docs, args.label, now, zone)
    except (InputError, OSError, ValueError) as error:
        print(f"usage_tally: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
