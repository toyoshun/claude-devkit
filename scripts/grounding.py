"""Record, and hold, messages to the owner that do not show where their facts
came from.

    grounding.py report [--days N]

`research_gate.py` calls `record()` for every owner-facing post and every
instruction one session sends another (a coordinator to a thread), and denies
the call when a kind in `BLOCKING` fires (`rules/pstack-principles.md`, "In
every reply"):

bare        A post of 200+ characters with no 根拠/Sources line and nothing
            read or run since the owner's last message.
unopened    A post citing a link the session never opened.
unattached  An instruction to another session that relays the owner's words
            without their message attached or quoted by id.

Terminal replies are only logged. One JSON line per message goes to
`grounding.jsonl` beside the pstack usage records, with the kinds that were
denied.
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
    r"^[\s>*-]*(?:\**(?:根拠|出典|sources?)\**\s*(?:（[^）]*）)?\s*[:：]|【(?:根拠|出典)】)"
    r"|^#{1,6}\s*(?:根拠|出典|sources?)\s*$",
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
BLOCKING = frozenset({"bare", "unopened", "unattached"})
DENIABLE = {"post": {"bare", "unopened"}, "relay": {"unattached"}, "terminal": set()}
PROJECT_MARKERS = ("<wake ", "<coordinator-relay", "<relay ")
HOST_TAGS = (
    "<task-notification",
    "<agent-message",
    "<command-name",
    "<local-command",
    "<system-reminder",
    "<command-message",
    "<command-args",
    "<user-prompt-submit-hook",
)
OPEN_TAG = re.compile(r"<(message|cited)\b([^>]*)>")
ATTR = re.compile(r'([\w:-]+)="([^"]*)"')
GH = re.compile(r"(?:^|[\s;&|(`$])gh\s+[a-z]")
ANY = "*"
API_PATH = re.compile(
    r"repos/(\{owner\}|[\w.-]+)/(\{repo\}|[\w.-]+)"
    r"/(pulls|issues|commits|actions/runs)/(\w+)"
)
GH_VIEW = re.compile(r"\bgh\s+(pr|issue|run)\s+[\w-]+((?:\s+[^\s;&|]+)*)")
GH_REPO = re.compile(r"(?:-R|--repo)[=\s]+([\w.-]+/[\w.-]+)")
OWNER_SAYS = re.compile(
    r"\bowner(?![-\w])(?:'s)?\s+(?:has\s+|had\s+|just\s+|also\s+)?"
    r"(?:asked|said|says|wants?|wanted|requested|told|wrote|decided|chose|prefers?)\b"
    r"|(?:オーナー|依頼人)(?:さん)?"
    r"(?:は|が|から|の(?:依頼|指示|要望|希望|言葉|発言)(?:は|では|によると)?\s*[:：]?)"
    r"[^。\n]{0,25}?"
    r"(?:と言|って言|とのこと|ほしい|欲しい|頼ま|求めて|望んで|希望して|指示して|依頼して"
    r"|決めた|選んだ)",
    re.I,
)
MESSAGE_ID = re.compile(r"cmsg_\w{8,}")


# The verification status goal_gate.py makes owner posts carry: a block at the
# end of a message, or a parenthesised head line at the end of a question. It
# quotes the owner's asks, so the reply checks judge the post without it.
STATUS_HEAD = r"(?:検証：|確かめの状態を計算できない)"
STATUS_BLOCK = re.compile(rf"\s*^{STATUS_HEAD}[^\n]*(?:\n・[^\n]*)*\s*\Z", re.M)
STATUS_PAREN = re.compile(rf"（{STATUS_HEAD}[^\n]*）\s*\Z")


def without_status(text: str) -> str:
    return STATUS_PAREN.sub("", STATUS_BLOCK.sub("", text))


def clean(url: str) -> str:
    url = url.rstrip(".,;:!?'*")
    for close, open_ in ((")", "("), ("]", "[")):
        while url.endswith(close) and url.count(close) > url.count(open_):
            url = url[:-1].rstrip(".,;:!?'*")
    return url


def urls(text: str) -> list[str]:
    return [clean(u) for u in URL.findall(text)]


def owner_turn(text: str) -> bool:
    if any(marker in text for marker in PROJECT_MARKERS):
        for tag, raw in OPEN_TAG.findall(text):
            attrs = dict(ATTR.findall(raw))
            if tag == "message" and (attrs.get("from"), attrs.get("trust")) == (
                "human",
                "principal",
            ):
                return True
            if tag == "cited" and attrs.get("author") == "user":
                return True
        return False
    text = text.strip()
    return bool(text) and not text.startswith(HOST_TAGS)


def runs_gh(command: str) -> bool:
    return bool(GH.search(command))


def gh_links(command: str) -> set[str]:
    found = set(urls(command))
    for owner, repo, kind, ref in API_PATH.findall(command):
        if owner.startswith("{") or repo.startswith("{"):
            owner, repo = ANY, ANY
        base = f"https://github.com/{owner}/{repo}"
        if kind == "commits":
            found.add(f"{base}/commit/{ref}")
        elif kind == "actions/runs":
            found.add(f"{base}/actions/runs/{ref}")
        else:
            found.add(f"{base}/pull/{ref}")
            if kind == "issues":
                found.add(f"{base}/issues/{ref}")
    for kind, rest in GH_VIEW.findall(command):
        repo = GH_REPO.search(rest)
        tokens = rest.split()
        number = next(
            (
                t
                for i, t in enumerate(tokens)
                if t.isdigit() and (i == 0 or tokens[i - 1] not in ("-L", "--limit"))
            ),
            None,
        )
        if number:
            path = {"pr": "pull", "issue": "issues", "run": "actions/runs"}[kind]
            name = repo.group(1) if repo else f"{ANY}/{ANY}"
            found.add(f"https://github.com/{name}/{path}/{number}")
    return found


def github_tool_links(name: str, tool_input: Any) -> set[str]:
    if "github" not in name.lower() or not isinstance(tool_input, dict):
        return set()
    owner, repo = tool_input.get("owner"), tool_input.get("repo")
    if not owner or not repo:
        return set()
    base = f"https://github.com/{owner}/{repo}"
    pull = tool_input.get("pull_number") or tool_input.get("pullNumber")
    issue = tool_input.get("issue_number") or tool_input.get("issueNumber")
    found = {f"{base}/pull/{pull}"} if pull else set()
    if issue:
        found |= {f"{base}/issues/{issue}", f"{base}/pull/{issue}"}
    return found


def relays_owner(text: str) -> bool:
    return not MESSAGE_ID.search(text) and bool(OWNER_SAYS.search(text))


def log_path() -> Path:
    return record_dir() / "grounding.jsonl"


def key(url: str) -> tuple[str, str]:
    try:
        parts = urlsplit(url)
    except ValueError:
        return url.split("://", 1)[-1].lower(), ""
    host = parts.netloc.lower()
    host = host[4:] if host.startswith("www.") else host
    return host, parts.path.rstrip("/")


def show(url: str) -> str:
    return "".join(key(url))


def covers(opened: tuple[str, str], cited: tuple[str, str]) -> bool:
    if opened[0] != cited[0]:
        return False
    if not opened[1]:
        return not cited[1]
    want, have = opened[1].split("/"), cited[1].split("/")
    if len(have) < len(want):
        return False
    return all(w in (ANY, h) for w, h in zip(want, have))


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
    short = tool.rsplit("__", 1)[-1]
    kind = "relay" if short in RELAYS else "terminal" if short == "terminal" else "post"
    row = {
        "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "session": session,
        "tool": short,
        "chars": prose,
        "basis": bool(BASIS.search(text)),
        "markers": len(MARKER.findall(text)),
        "cited": len(cited),
        "unopened": [show(u) for u in unopened(cited, opened)],
        "evidence": evidence,
        "attached": attached,
        "bare": kind != "relay"
        and prose >= LONG
        and evidence == 0
        and not BASIS.search(text),
        "unattached": kind == "relay" and not attached and relays_owner(text),
    }
    fired = [k for k in ("bare", "unopened", "unattached") if row[k]]
    row["denied"] = [k for k in fired if k in BLOCKING and k in DENIABLE[kind]]
    return row


def record(
    text: str,
    tool: str,
    session: str,
    evidence: int,
    opened: set[str],
    attached: bool = False,
) -> dict[str, Any]:
    path = log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    line = entry(text, tool, session, evidence, opened, attached)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(line, ensure_ascii=False) + "\n")
    return line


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
    denied = sum(1 for r in rows if r.get("denied"))
    relays = [r for r in rows if r.get("tool") in RELAYS]
    rows = [r for r in rows if r.get("tool") not in RELAYS]
    long_rows = [r for r in rows if r.get("chars", 0) >= LONG]
    count = {
        "posts": len(rows),
        "sessions": len({r.get("session") for r in rows}),
        f"posts of {LONG}+ characters": len(long_rows),
        "  with a 根拠 line": sum(1 for r in long_rows if r.get("basis")),
        "  with 推測/未確認 marks": sum(1 for r in long_rows if r.get("markers")),
        "  bare (nothing read or run since the owner's last message, no 根拠)": sum(
            1 for r in long_rows if r.get("bare")
        ),
        "instructions to other sessions": len(relays),
        "  without the owner's messages attached": sum(
            1 for r in relays if not r.get("attached")
        ),
        "  relaying the owner's words unattached": sum(
            1 for r in relays if r.get("unattached")
        ),
        "posts citing a link never opened": sum(1 for r in rows if r.get("unopened")),
        "posts and instructions denied": denied,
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
