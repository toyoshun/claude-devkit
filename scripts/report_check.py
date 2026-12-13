"""Check a message for the owner against the corrections the owner keeps making.

    report_check.py FILE [--opens-with TEXT] [--max-chars N] [--no-unknowns]
                    [--proposal]

The owner has asked for the same things again and again (`owner-report`
skill): the conclusion first, short, no bare IDs, no gap that more research
could close, and a proposal that names its pick with the reason and rests on
sources checked now, with their dates. This turns the checkable part into an
`improve` signal of type `repeat`: exit 0 when the message passes, exit 1 with one line per problem,
exit 2 when the file cannot be read.
"""

from __future__ import annotations

import argparse
import re
import sys

LINK_TARGET = re.compile(r"\]\([^)]*\)|<https?://[^>]*>|https?://\S+")
BARE_ID = re.compile(
    r"(?<![A-Za-z0-9_/#-])(?:(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}"
    r"|(?:cmsg|trig|session|cse|chan|fdrl|svac|wrkspc|user)_[0-9A-Za-z]{8,})(?![A-Za-z0-9_-])"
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


def main(argv: list[str] | None = None) -> int:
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
