"""Record how well each message to the owner shows where its facts came from.

    grounding.py report [--days N]

`research_gate.py` calls `record()` for every owner-facing post and every
instruction one session sends another (a coordinator to a thread). Nothing is
held: this is the log that decides, after a week, whether a blocking check
is worth its cost (`rules/pstack-principles.md`, "In every reply"). One JSON
line per post goes to `grounding.jsonl` beside the pstack usage records.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from pstack_usage import record_dir

BASIS = re.compile(r"^\s*\**根拠\**\s*[:：]", re.M)
MARKER = re.compile(r"推測|未確認")
URL = re.compile(r"https?://[^\s)>\]」』、。]+")
LONG = 200
RELAYS = {"message_thread", "start_thread", "message_coordinator"}


def log_path() -> Path:
    return record_dir() / "grounding.jsonl"


def key(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.netloc.lower().removeprefix('www.')}{parts.path.rstrip('/')}"


def unopened(cited: list[str], opened: set[str]) -> list[str]:
    seen = {key(u) for u in opened}
    return [u for u in cited if not any(key(u).startswith(s) for s in seen if s)]


def entry(
    text: str,
    tool: str,
    session: str,
    web: int,
    relayed: int,
    opened: set[str],
    attached: bool = False,
) -> dict[str, Any]:
    cited = URL.findall(text)
    prose = len(URL.sub("", text))
    return {
        "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "session": session,
        "tool": tool.rsplit("__", 1)[-1],
        "chars": prose,
        "basis": bool(BASIS.search(text)),
        "markers": len(MARKER.findall(text)),
        "cited": len(cited),
        "unopened": [key(u) for u in unopened(cited, opened)],
        "web": web,
        "relayed": relayed,
        "attached": attached,
        "bare": prose >= LONG and web == 0 and relayed == 0 and not BASIS.search(text),
    }


def record(
    text: str,
    tool: str,
    session: str,
    web: int,
    relayed: int,
    opened: set[str],
    attached: bool = False,
) -> None:
    path = log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    line = entry(text, tool, session, web, relayed, opened, attached)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(line, ensure_ascii=False) + "\n")


def report(days: int) -> str:
    since = time.strftime("%Y-%m-%d", time.gmtime(time.time() - days * 86400))
    rows = []
    try:
        lines = log_path().read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and str(row.get("time", "")) >= since:
            rows.append(row)
    if not rows:
        return f"no owner-facing posts logged since {since}"
    relays = [r for r in rows if r.get("tool") in RELAYS]
    rows = [r for r in rows if r.get("tool") not in RELAYS]
    long_rows = [r for r in rows if r.get("chars", 0) >= LONG]
    count = {
        "posts": len(rows),
        "sessions": len({r.get("session") for r in rows}),
        f"posts of {LONG}+ characters": len(long_rows),
        "  with a 根拠 line": sum(1 for r in long_rows if r.get("basis")),
        "  with 推測/未確認 marks": sum(1 for r in long_rows if r.get("markers")),
        "  bare (nothing read since the last message, no 根拠)": sum(
            1 for r in long_rows if r.get("bare")
        ),
        "instructions to other sessions": len(relays),
        "  without the owner's messages attached": sum(
            1 for r in relays if not r.get("attached")
        ),
        "posts citing a link never opened": sum(1 for r in rows if r.get("unopened")),
    }
    return "\n".join(f"{k}: {v}" for k, v in count.items())


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="grounding.py")
    sub = parser.add_subparsers(dest="mode", required=True)
    rep = sub.add_parser("report")
    rep.add_argument("--days", type=int, default=7)
    args = parser.parse_args(argv[1:])
    print(report(args.days))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
