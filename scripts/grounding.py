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
GH = re.compile(r"(?:^|[\s;&|(`$])gh\s+(?:api|pr|issue)\b")
API_PATH = re.compile(r"repos/([\w.-]+)/([\w.-]+)/(pulls|issues|commits)/(\w+)")
GH_VIEW = re.compile(r"\bgh\s+(pr|issue)\s+[\w-]+((?:\s+[^\s;&|]+)*)")
GH_REPO = re.compile(r"(?:-R|--repo)[=\s]+([\w.-]+/[\w.-]+)")
OWNER = re.compile(r"オーナー|依頼人|ユーザー|\b(?:owner|the user)\b", re.I)
ASKED_OF = re.compile(
    r"(?:\bask|\bcheck with|\bconfirm with|\bcheck in with)\s+(?:the\s+)?$", re.I
)
ASKING = re.compile(r"^\s*(?:に|へ)(?:聞|確認|質問|尋ね|相談)")
WISH = re.compile(
    r"言|頼|求め|望|希望|指示|依頼|要望|ほしい|欲しい|とのこと|決め|選"
    r"|\b(?:asked|said|says|wants?|requested|told|wrote|decided|chose)\b",
    re.I,
)
END = re.compile(r"[。!?！？\n]|\.\s")
MESSAGE_ID = re.compile(r"cmsg_\w{8,}")
WORDS = 25


def clean(url: str) -> str:
    url = url.rstrip(".,;:!?'")
    while url.endswith(")") and url.count(")") > url.count("("):
        url = url[:-1].rstrip(".,;:!?'")
    return url


def urls(text: str) -> list[str]:
    return [clean(u) for u in URL.findall(text)]


def unescape(text: str) -> str:
    for entity, char in (("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"')):
        text = text.replace(entity, char)
    return text.replace("&amp;", "&")


def owner_turn(text: str) -> bool:
    if any(marker in text for marker in PROJECT_MARKERS):
        for tag, raw in OPEN_TAG.findall(unescape(text)):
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
        base = f"https://github.com/{owner}/{repo}"
        if kind == "commits":
            found.add(f"{base}/commit/{ref}")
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
        if repo and number:
            path = "pull" if kind == "pr" else "issues"
            found.add(f"https://github.com/{repo.group(1)}/{path}/{number}")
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
    if MESSAGE_ID.search(text):
        return False
    for noun in OWNER.finditer(text):
        before, after = text[: noun.start()], text[noun.end() :]
        if ASKED_OF.search(before) or ASKING.match(after):
            continue
        clause = END.split(after[:WORDS], 1)[0]
        if WISH.search(clause):
            return True
    return False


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
