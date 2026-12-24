"""Check a message for the owner against the corrections the owner keeps making.

    report_check.py FILE [--opens-with TEXT] [--max-chars N] [--no-unknowns]
                    [--proposal]
    report_check.py pre-tool

The owner has asked for the same things again and again (`owner-report`
skill): the conclusion first, short, no bare IDs, no gap that more research
could close, and a proposal that names its pick with the reason and rests on
sources checked now, with their dates. This turns the checkable part into an
`improve` signal of type `repeat`: exit 0 when the message passes, exit 1
with one line per problem, exit 2 when the file cannot be read.

`pre-tool` is the PreToolUse hook on owner-facing posts and cards. It refuses, every
time, a post that shows a secret's value or asks the owner to paste one into the
chat. It refuses once, because each can be meant, a post with a bare ID and one that
asks the owner to review, approve or merge on GitHub.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

import deny_log

LINK_TARGET = re.compile(r"\]\([^)]*\)|<https?://[^>]*>|https?://\S+")
BARE_ID = re.compile(
    r"(?<![A-Za-z0-9_/#-])(?:(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}"
    r"|(?:cmsg|trig|session|cse|chan|fdrl|svac|wrkspc|user)_(?=[A-Za-z]*\d)[0-9A-Za-z]{8,})(?![A-Za-z0-9_-])"
)
UNKNOWN = re.compile(r"未確認|要確認|確認できていない|unconfirmed", re.I)
URL = re.compile(r"https?://")
DATE = re.compile(r"\b20\d\d[-/年.]\d{1,2}(?:[-/月.]\d{1,2})?")
PICK = re.compile(r"おすすめ|推奨|勧め|recommend", re.I)
REASON = re.compile(r"理由|ため|から|because", re.I)
NONE_LEFT = re.compile(r"(?:未確認|要確認)\S{0,6}は?(?:ありません|ない)")


def problems(
    text: str,
    opens_with: str,
    max_chars: int,
    no_unknowns: bool,
    proposal: bool = False,
) -> list[str]:
    found = []
    lines = [line for line in text.splitlines() if line.strip()]
    if opens_with and not (lines and lines[0].strip().startswith(opens_with)):
        found.append(f"does not open with the conclusion ({opens_with!r})")
    if max_chars and len(text) > max_chars:
        found.append(f"too long: {len(text)} characters, the bar is {max_chars}")
    if proposal:
        if not URL.search(text):
            found.append("a proposal with no source link")
        if not DATE.search(LINK_TARGET.sub("", text)):
            found.append("a proposal with no dated fact (YYYY-MM-DD)")
        picks = [line for line in lines if PICK.search(line)]
        if not any(REASON.search(line) for line in picks):
            found.append("no stated pick with its reason")
    for line in lines:
        visible = LINK_TARGET.sub("", line)
        for match in BARE_ID.findall(visible):
            found.append(f"bare ID {match!r} in: {line.strip()[:120]}")
        if no_unknowns and UNKNOWN.search(NONE_LEFT.sub("", visible)):
            found.append(f"open gap left for the owner: {line.strip()[:120]}")
    return found


POST = re.compile(r"__(?:post_message|edit_message|request_decision|post_widget)$")
SENTENCE = re.compile(r"[。\n!?！？]")
PLEASE = r"(?:ください|下さい|もらえ|いただけ|お願い|ほしい)"
ON_GITHUB = re.compile(
    r"(?:GitHub|プルリク|(?<![A-Za-z])PR(?![A-Za-z]))[^。\n]{0,80}"
    r"(?:マージ|承認|レビュー|確認|見て|チェック|approve|merge|review)"
    rf"[^。\n、]{{0,8}}{PLEASE}"
    rf"|マージ(?:を|して)?[^。\n、]{{0,4}}(?:{PLEASE}|よい|いい)"
    r"|\bplease\b[^.\n]{0,80}\b(?:review|approve|merge)\b",
    re.I,
)
PASTE_SECRET = re.compile(
    r"(?:API\s*キー|シークレット|トークン|パスワード|秘密鍵)[^。、\n]{0,25}"
    rf"(?:貼|送|教え|共有)[^。、\n]{{0,8}}{PLEASE}",
    re.I,
)
# Naming where a secret is stored is the right ask, not a paste into the chat.
STORE = re.compile(r"Secrets|Console|コンソール|設定|画面|欄|GitHub", re.I)
FENCED = re.compile(r"```.*?(?:```|\Z)", re.S)
SECRET_VALUE = re.compile(
    r"\b(?:sk-(?:ant|proj)-[\w-]{16,}|AIza[\w-]{30,}|gh[pousr]_[A-Za-z0-9]{30,}"
    r"|github_pat_\w{30,}|AKIA[0-9A-Z]{16}|xox[abprs]-[\w-]{16,})"
)
NEGATED = re.compile(
    r"ないで|不要|しなくて|必要はあり|マージ後|(?:マージ|承認)されたら"
)


def strings(value: Any) -> list[str]:
    """Text the owner sees in a post or card: no ids, files or drawing code."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [text for item in value for text in strings(item)]
    if isinstance(value, dict):
        return [
            text
            for key, item in value.items()
            if not key.endswith(("_id", "_ids", "_code"))
            and key not in ("attached_outputs", "path", "href", "url", "in_reply_to")
            for text in strings(item)
        ]
    return []


def post_problems(text: str) -> list[str]:
    found = []
    if SECRET_VALUE.search(text):
        found.append("it shows a secret's value; take it out")
    for sentence in SENTENCE.split(LINK_TARGET.sub("", text)):
        if NEGATED.search(sentence):
            continue
        if PASTE_SECRET.search(sentence) and not STORE.search(sentence):
            found.append(
                "it asks the owner to put a secret into the chat; name the place "
                "to store it instead (`api-keys` skill)"
            )
    return list(dict.fromkeys(found))


def asks_on_github(text: str) -> bool:
    return any(
        ON_GITHUB.search(sentence) and not NEGATED.search(sentence)
        for sentence in SENTENCE.split(LINK_TARGET.sub("", text))
    )


def slips(payload: dict[str, Any], text: str) -> list[str]:
    """What is nearly always a slip but can be meant, so a resend passes."""
    found = []
    # A widget can carry a draft for someone else, with an order number in it.
    if not str(payload.get("tool_name")).endswith("post_widget"):
        found = problems(FENCED.sub("", text), "", 0, False)
        if found:
            found.append(
                "name a thing in plain words or behind a link. Only if the owner needs "
                "that exact value, send it again unchanged"
            )
    if asks_on_github(text):
        found.append(
            "it asks the owner to review, approve or merge on GitHub, which is yours "
            "to finish. Only where the repository's own rules have the owner read "
            "this kind of pull request, send it again unchanged"
        )
    return found


def first_time(session: str, text: str) -> bool:
    """True once per session and text; without a place to note it, never holds."""
    folder = Path.home() / ".claude" / "devkit-report-check"
    key = hashlib.sha256(f"{session}\n{text}".encode()).hexdigest()[:24]
    try:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / key).touch(exist_ok=False)
    except OSError:
        return False
    return True


def pre_tool(payload: dict[str, Any]) -> str:
    if not POST.search(str(payload.get("tool_name") or "")):
        return ""
    text = "\n".join(strings(payload.get("tool_input")))
    found = post_problems(text)
    if not found:
        found = slips(payload, text)
        if found and not first_time(str(payload.get("session_id")), text):
            return ""
    if not found:
        return ""
    decision = {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": "This message to the owner is held: "
        + "; ".join(found)
        + ".",
    }
    return json.dumps({"hookSpecificOutput": decision}, ensure_ascii=False)


def hook() -> int:
    try:
        payload = json.loads(sys.stdin.read())
        output = pre_tool(payload)
        if output:
            deny_log.record("report_check", payload, output)
            print(output)
    except Exception as exc:  # noqa: BLE001
        print(f"report_check: {exc!r}", file=sys.stderr)
    return 0


def main(argv: list[str] | None = None) -> int:
    if (sys.argv[1:] if argv is None else argv) == ["pre-tool"]:
        return hook()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("file")
    parser.add_argument("--opens-with", default="")
    parser.add_argument("--max-chars", type=int, default=0)
    parser.add_argument("--no-unknowns", action="store_true")
    parser.add_argument("--proposal", action="store_true")
    args = parser.parse_args(argv)
    try:
        with open(args.file, encoding="utf-8") as handle:
            text = handle.read()
    except OSError as err:
        print(err, file=sys.stderr)
        return 2
    found = problems(
        text, args.opens_with, args.max_chars, args.no_unknowns, args.proposal
    )
    for line in found:
        print(line)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
