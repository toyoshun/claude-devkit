"""Have Gemini 4 Carbon review a large or important plan once, as a second opinion
from another vendor, and keep its answer out of the calling thread's context.

    python3 gemini_run.py review --file PLAN [--file PATH ...] [--focus TEXT]
        --tag NAME --out FILE

This is the only paid Gemini API use the owner allows (2026-12-17): one Carbon
review per large plan or design. Collecting and reading go to a Claude subagent,
and any other Gemini model runs on the owner's Google AI Pro subscription, never
on this key. So the model is fixed, `--tag` names the plan, and a second review
of a tag that already has a review with an answer in the log (tags compared
without case or outer spaces) is refused, and nothing is sent unless the log
and --out can be written.

The first file is the plan; the others are its sources or background. The full
answer goes to --out with the cited URLs listed at the end; stdout gets one short
summary (status, tokens, estimated cost). Every call, failed ones included, also
appends that summary with the time and tag to a JSON-lines log: $GEMINI_USAGE_LOG,
else api-usage/gemini.jsonl under /mnt/project-files (a claude.ai project's shared
folder) when it exists, else under ~/.claude.

The key: in a cloud session, a network secret adds `x-goog-api-key` for
generativelanguage.googleapis.com, so no command can read it and this script sends
none. Elsewhere, GEMINI_API_KEY is sent when set.

Exit 0 when the answer is written; 1 when the run failed; 2 on bad arguments, a
repeated tag or an API failure, such as a missing key. On 1 or 2 the caller goes
on without Gemini.
"""

from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

API = "https://generativelanguage.googleapis.com/v1beta/interactions"
HEADERS = {"Api-Revision": "2026-05-20", "Content-Type": "application/json"}
MODEL = "gemini-4-carbon"
# USD per million tokens: input, cached input, output (thinking is billed as
# output). From aistudio.google.com/docs/pricing, read 2026-12-13.
PRICE = (4.00, 0.20, 20.00)
SEARCH_USD = 0.014
REDIRECT = "https://vertexaisearch.cloud.google.com/grounding-api-redirect/"
CLOUD_DIR = Path("/mnt/project-files")
MAX_FILE_BYTES = 20 * 1024 * 1024

REVIEW = (
    "You review a plan or document written by another AI before its owner acts "
    "on it or publishes it. Find what would make it fail: wrong or unsupported "
    "facts, numbers that do not add up, missing steps, risks it ignores, cheaper "
    "or simpler options it missed, and goals it does not meet. Check facts "
    "against the other files first when they hold the sources, otherwise with "
    "Google Search, and cite the page. Answer in English, most serious problem "
    "first: for each, quote the passage, say what is wrong, why it matters, and "
    "what a fix must achieve. End with what it gets right in at most three lines. "
    "Do not rewrite it."
)


class ApiError(Exception):
    pass


def call(method: str, url: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    headers = dict(HEADERS)
    key = os.environ.get("GEMINI_API_KEY")
    if key:
        headers["x-goog-api-key"] = key
    data = json.dumps(body).encode() if body is not None else None
    for attempt in range(4):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)  # noqa: S310
        try:
            with urllib.request.urlopen(req, timeout=600) as resp:  # noqa: S310
                result: dict[str, Any] = json.loads(resp.read() or b"{}")
                return result
        except urllib.error.HTTPError as err:
            detail = err.read().decode(errors="replace")[:500]
            # A POST that reached the server may already be a paid run.
            retry = (429,) if method == "POST" else (429, 500, 502, 503)
            if err.code in retry and attempt < 3:
                time.sleep(2**attempt * 5)
                continue
            hint = ""
            if err.code in (401, 403):
                hint = (
                    " (no usable key: in a cloud session, the environment needs the "
                    "network secret for generativelanguage.googleapis.com)"
                )
            elif err.code in (402, 429):
                hint = " (monthly spend cap reached or rate limited)"
            raise ApiError(f"{method} answered {err.code}{hint}: {detail}") from err
        except (urllib.error.URLError, TimeoutError) as err:
            if method == "GET" and attempt < 3:
                time.sleep(2**attempt * 5)
                continue
            raise ApiError(f"{method} failed: {err}") from err
    raise ApiError(f"{method} failed after retries")


def file_part(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise ValueError(f"no such file: {path}")
    raw = path.read_bytes()
    if len(raw) > MAX_FILE_BYTES:
        raise ValueError(f"{path} is over 20 MB")
    mime = mimetypes.guess_type(path.name)[0] or "text/plain"
    if not (mime.startswith("image/") or mime == "application/pdf"):
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            pass
        else:
            return {"type": "text", "text": f"--- file {path.name} ---\n{text}"}
    kind = "image" if mime.startswith("image/") else "document"
    return {"type": kind, "data": base64.b64encode(raw).decode(), "mime_type": mime}


def review_body(args: argparse.Namespace) -> dict[str, Any]:
    prompt = (
        "Review the plan or document in the first file. "
        "Other files are its sources or background."
    )
    if args.focus:
        prompt += "\nFocus: " + args.focus
    parts = [{"type": "text", "text": prompt}] + [file_part(Path(f)) for f in args.file]
    return {
        "model": MODEL,
        "input": parts,
        "system_instruction": REVIEW,
        "tools": [{"type": "google_search"}],
        "store": False,
    }


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def resolve(url: str) -> str:
    """Google Search citations point at short-lived redirect links; keep the target."""
    if not url.startswith(REDIRECT):
        return url
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        req = urllib.request.Request(url, method="HEAD")  # noqa: S310
        opener.open(req, timeout=5).close()  # noqa: S310
    except urllib.error.HTTPError as err:
        return err.headers.get("Location") or url
    except (urllib.error.URLError, TimeoutError):
        pass
    return url


def answer(interaction: dict[str, Any]) -> str:
    texts: list[str] = []
    urls: dict[str, str] = {}
    for step in interaction.get("steps") or []:
        if step.get("type") != "model_output":
            continue
        for item in step.get("content") or []:
            if item.get("type") != "text":
                continue
            texts.append(item.get("text", ""))
            for note in item.get("annotations") or []:
                if note.get("type") == "url_citation" and note.get("url"):
                    urls.setdefault(note["url"], note.get("title") or "")
    body = "\n\n".join(t for t in texts if t)
    real = {url: resolve(url) for url in urls}
    for url in sorted(real, key=len, reverse=True):
        body = body.replace(url, real[url])
    urls = {real[url]: title for url, title in urls.items()}
    if urls:
        body += "\n\n## Cited URLs\n\n" + "\n".join(
            f"- {title + ': ' if title else ''}{url}" for url, title in urls.items()
        )
    return body + "\n"


def searches(usage: dict[str, Any]) -> int:
    return sum(c.get("count", 0) for c in usage.get("grounding_tool_count") or [])


def summary(interaction: dict[str, Any], out: Path | None) -> str:
    usage = interaction.get("usage") or {}
    tokens = {
        "in": usage.get("total_input_tokens", 0)
        + usage.get("total_tool_use_tokens", 0),
        "cached": usage.get("total_cached_tokens", 0),
        "out": usage.get("total_output_tokens", 0)
        + usage.get("total_thought_tokens", 0),
    }
    n_searches = searches(usage)
    fields = {
        "id": interaction.get("id"),
        "status": interaction.get("status"),
        "model": interaction.get("model"),
        "tokens": tokens,
        "searches": n_searches,
    }
    if fields["model"] == MODEL:
        fresh = max(tokens["in"] - tokens["cached"], 0)
        cost = fresh * PRICE[0] + tokens["cached"] * PRICE[1] + tokens["out"] * PRICE[2]
        cost += n_searches * SEARCH_USD * 1e6
        fields["est_usd"] = round(cost / 1e6, 4)
    if out is not None:
        fields["out"] = str(out)
    if interaction.get("errors"):
        fields["errors"] = interaction["errors"]
    return json.dumps(fields, ensure_ascii=False)


def log_path() -> Path:
    override = os.environ.get("GEMINI_USAGE_LOG")
    if override:
        return Path(override)
    base = CLOUD_DIR if CLOUD_DIR.exists() else Path.home() / ".claude"
    return base / "api-usage" / "gemini.jsonl"


def same_tag(a: object, b: str) -> bool:
    return isinstance(a, str) and a.strip().casefold() == b.strip().casefold()


def reviewed(tag: str) -> bool:
    """Whether the log already holds a review that returned an answer for this tag."""
    try:
        text = log_path().read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    for raw in text.splitlines():
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        if (
            isinstance(entry, dict)
            and same_tag(entry.get("tag"), tag)
            and entry.get("status") in ("completed", "incomplete")
        ):
            return True
    return False


def writable(path: Path) -> None:
    """Raise OSError unless a file can be appended at path, before any paid call."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8"):
        pass


def record(line: str, tag: str) -> None:
    entry = {
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "mode": "review",
        "tag": tag,
        **json.loads(line),
    }
    try:
        path = log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError as err:
        print(f"gemini_run: usage not logged: {err}", file=sys.stderr)


def report(interaction: dict[str, Any], out: Path | None, tag: str) -> None:
    line = summary(interaction, out)
    print(line)
    record(line, tag)


def finish(interaction: dict[str, Any], args: argparse.Namespace) -> int:
    status = interaction.get("status")
    if status in ("completed", "incomplete"):
        # Log first: a paid answer counts as the plan's one review even if
        # writing --out then fails.
        report(interaction, args.out, args.tag)
        args.out.write_text(answer(interaction), encoding="utf-8")
        return 0 if status == "completed" else 1
    report(interaction, None, args.tag)
    return 1


def parse(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="mode", required=True)
    review = sub.add_parser("review")
    review.add_argument("--file", action="append", required=True)
    review.add_argument("--focus", default="")
    review.add_argument("--out", type=Path, required=True)
    review.add_argument("--tag", required=True, help="the plan this review is for")
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse(argv)
    args.tag = args.tag.strip()
    if not args.tag:
        print("gemini_run: --tag must name the plan", file=sys.stderr)
        return 2
    if reviewed(args.tag):
        print(
            f"gemini_run: {args.tag!r} already has a Carbon review in {log_path()}; "
            "the owner allows one per plan, so use that review",
            file=sys.stderr,
        )
        return 2
    try:
        writable(log_path())
        args.out.parent.mkdir(parents=True, exist_ok=True)
        if args.out.is_dir() or not os.access(args.out.parent, os.W_OK):
            raise OSError(f"{args.out} is not a writable file path")
    except OSError as err:
        print(f"gemini_run: cannot write the log or --out: {err}", file=sys.stderr)
        return 2
    try:
        return finish(call("POST", API, review_body(args)), args)
    except (ApiError, ValueError, KeyError, OSError) as err:
        # A POST that reached the server may already be a paid run, so log it.
        record(json.dumps({"status": "error", "error": str(err)[:300]}), args.tag)
        print(f"gemini_run: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
