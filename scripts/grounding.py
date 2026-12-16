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

BASIS = re.compile(
    r"^[\s>*-]*(?:\**(?:根拠|sources?)\**\s*(?:（[^）]*）)?\s*[:：]|【根拠】)",
    re.I | re.M,
)
MARKER = re.compile(
    r"(?:推測|未確認|not checked|inference)"
    r"(?!\s*(?:ではな|じゃな|の?(?:点|こと|もの)?は?(?:ありません|なし|ない)))",
    re.I,
)
URL = re.compile(r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'*+,;=%()]+")
LONG = 200
RELAYS = {"message_thread", "start_thread", "message_coordinator", "send_message"}


def clean(url: str) -> str:
    url = url.rstrip(".,;:!?'")
    while url.endswith(")") and url.count(")") > url.count("("):
        url = url[:-1].rstrip(".,;:!?'")
    return url


def urls(text: str) -> list[str]:
    return [clean(u) for u in URL.findall(text)]


def log_path() -> Path:
    return record_dir() / "grounding.jsonl"


def key(url: str) -> tuple[str, str]:
    parts = urlsplit(url)
    host = parts.netloc.lower()
    host = host[4:] if host.startswith("www.") else host
    return host, parts.path.rstrip("/")


def show(url: str) -> str:
    return "".join(key(url))


def covers(opened: tuple[str, str], cited: tuple[str, str]) -> bool:
    if opened[0] != cited[0]:
        return False
    return cited[1] == opened[1] or (
        bool(opened[1]) and cited[1].startswith(opened[1] + "/")
    )


def unopened(cited: list[str], opened: set[str]) -> list[str]:
    seen = [key(u) for u in opened]
    return [u for u in cited if not any(covers(s, key(u)) for s in seen)]


def entry(
    text: str,
    tool: str,
    session: str,
    evidence: int,
    opened: set[str],
    attached: bool = False,
) -> dict[str, Any]:
    cited = urls(text)
    prose = len(URL.sub("", text).strip())
    return {
        "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "session": session,
        "tool": tool.rsplit("__", 1)[-1],
        "chars": prose,
        "basis": bool(BASIS.search(text)),
        "markers": len(MARKER.findall(text)),
        "cited": len(cited),
        "unopened": [show(u) for u in unopened(cited, opened)],
        "evidence": evidence,
        "attached": attached,
        "bare": prose >= LONG and evidence == 0 and not BASIS.search(text),
    }


def record(
    text: str,
    tool: str,
    session: str,
    evidence: int,
    opened: set[str],
    attached: bool = False,
) -> None:
    path = log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    line = entry(text, tool, session, evidence, opened, attached)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(line, ensure_ascii=False) + "\n")


def report(days: int) -> str:
    since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - days * 86400))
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
        "  bare (nothing read or run since the last message, no 根拠)": sum(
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
