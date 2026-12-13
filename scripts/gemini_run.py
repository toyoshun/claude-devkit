"""Hand reading, collecting and second-opinion review to Gemini, and keep the result
out of the calling thread's context.

    python3 gemini_run.py read --question TEXT [--url URL ...] [--file PATH ...]
        [--search] [--model ID] --out FILE
    python3 gemini_run.py review --file PLAN [--file PATH ...] [--focus TEXT]
        [--model ID] --out FILE
    python3 gemini_run.py research --question TEXT [--max] [--no-wait] --out FILE
    python3 gemini_run.py fetch INTERACTION_ID --out FILE

`read` answers a question from the given pages, files and (with --search) Google
Search. `review` has a strong model criticise a plan or design document.
`research` runs the Deep Research agent (most finish within 20 minutes; run the
command in the background, or use --no-wait and `fetch` later). Every answer cites
its sources, and the cited URLs are listed at the end of the file.

The full answer goes to --out; stdout gets one short summary (id, status, tokens,
estimated cost), so the caller reads the file by range instead of carrying it.
Every call, failed ones included, also appends that summary with the time, mode
and --tag (say, "A27 plan") to a JSON-lines log, so paid use can be added up
later (a research run fetched more than once logs one line per fetch: count the
last line per id). The log is $GEMINI_USAGE_LOG, else api-usage/gemini.jsonl
under /mnt/project-files (a claude.ai project's shared folder) when it exists,
else under ~/.claude.

The key: in a cloud session, a network secret adds `x-goog-api-key` for
generativelanguage.googleapis.com, so no command can read it and this script sends
none. Elsewhere, GEMINI_API_KEY is sent when set.

Exit 0 when the answer is written; 1 when the run failed or is still running at
the timeout (the summary says how to fetch it later); 2 on bad arguments or an API
failure, such as a missing key. On 1 or 2 the caller goes on without Gemini.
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
READ_MODEL = "gemini-4-carbon"
REVIEW_MODEL = "gemini-4-carbon"
AGENTS = {
    False: "deep-research-preview-04-2026",
    True: "deep-research-max-preview-04-2026",
}
# USD per million tokens: input, cached input, output (thinking is billed as
# output). From aistudio.google.com/docs/pricing, read 2026-12-13.
PRICES = {
    "gemini-4-carbon": (4.00, 0.20, 20.00),
    "gemini-4-neon": (3.00, 0.15, 15.00),
    "gemini-4-hydrogen": (1.50, 0.075, 7.50),
    "gemini-3.8-flash": (0.75, 0.075, 3.75),
    "gemini-3.1-flash-lite": (0.25, 0.025, 1.50),
}
# Deep Research bills at Gemini 3.1 Pro rates plus Google Search grounding.
for _agent in AGENTS.values():
    PRICES[_agent] = (2.00, 0.20, 12.00)
SEARCH_USD = 0.014
REDIRECT = "https://vertexaisearch.cloud.google.com/grounding-api-redirect/"
CLOUD_DIR = Path("/mnt/project-files")
MAX_FILE_BYTES = 20 * 1024 * 1024
TEXT_TYPES = {"application/json", "application/xml", "application/toml"}

COLLECT = (
    "You collect facts for another AI that writes the conclusion. Answer in "
    "English. Give each fact with its source URL, and quote numbers, prices, "
    "dates and versions exactly as the source states them. Quote sentences word "
    "for word in the source's own language; never translate a quote. Mark a source as "
    "official (the vendor's own page) or secondary. Say 'not found' instead of "
    "guessing, and list what you could not open."
)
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
    if (
        mime.startswith("text/")
        or mime in TEXT_TYPES
        or path.suffix in (".md", ".toml")
    ):
        text = raw.decode("utf-8", errors="replace")
        return {"type": "text", "text": f"--- file {path.name} ---\n{text}"}
    kind = "image" if mime.startswith("image/") else "document"
    return {"type": kind, "data": base64.b64encode(raw).decode(), "mime_type": mime}


def model_body(
    model: str, system: str, prompt: str, files: list[Path], tools: list[str]
) -> dict[str, Any]:
    parts = [{"type": "text", "text": prompt}] + [file_part(p) for p in files]
    return {
        "model": model,
        "input": parts,
        "system_instruction": system,
        "tools": [{"type": t} for t in tools],
        "store": False,
    }


def read_body(args: argparse.Namespace) -> dict[str, Any]:
    if len(args.url) > 20:
        raise ValueError("at most 20 URLs per call")
    prompt = args.question
    if args.url:
        prompt += "\n\nRead these pages:\n" + "\n".join(args.url)
    tools = (["url_context"] if args.url else []) + (
        ["google_search"] if args.search else []
    )
    return model_body(args.model, COLLECT, prompt, [Path(f) for f in args.file], tools)


def review_body(args: argparse.Namespace) -> dict[str, Any]:
    prompt = (
        "Review the plan or document in the first file. "
        "Other files are its sources or background."
    )
    if args.focus:
        prompt += "\nFocus: " + args.focus
    return model_body(
        args.model, REVIEW, prompt, [Path(f) for f in args.file], ["google_search"]
    )


def research_body(args: argparse.Namespace) -> dict[str, Any]:
    return {
        "agent": AGENTS[args.max],
        "input": args.question + "\n\n" + COLLECT,
        "background": True,
        "store": True,
        "agent_config": {
            "type": "deep-research",
            "thinking_summaries": "none",
            "visualization": "off",
            "collaborative_planning": False,
        },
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
        "model": interaction.get("model") or interaction.get("agent"),
        "tokens": tokens,
        "searches": n_searches,
    }
    price = PRICES.get(str(fields["model"]))
    if price:
        fresh = max(tokens["in"] - tokens["cached"], 0)
        cost = fresh * price[0] + tokens["cached"] * price[1] + tokens["out"] * price[2]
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


def record(line: str, mode: str, tag: str) -> None:
    entry = {
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "mode": mode,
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


def report(
    interaction: dict[str, Any], out: Path | None, args: argparse.Namespace
) -> None:
    line = summary(interaction, out)
    print(line)
    record(line, args.mode, args.tag)


def wait(interaction_id: str, timeout: float, poll: float) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while True:
        interaction = call("GET", f"{API}/{interaction_id}")
        if interaction.get("status") != "in_progress" or time.monotonic() >= deadline:
            return interaction
        time.sleep(poll)


def finish(interaction: dict[str, Any], args: argparse.Namespace) -> int:
    out = args.out
    status = interaction.get("status")
    if status in ("completed", "incomplete"):
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(answer(interaction), encoding="utf-8")
        report(interaction, out, args)
        return 0 if status == "completed" else 1
    report(interaction, None, args)
    if status == "in_progress":
        print(
            f"still running: python3 {sys.argv[0]} fetch",
            interaction.get("id"),
            f"--out {out}",
        )
    return 1


def parse(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="mode", required=True)
    read = sub.add_parser("read")
    read.add_argument("--question", required=True)
    read.add_argument("--url", action="append", default=[])
    read.add_argument("--file", action="append", default=[])
    read.add_argument("--search", action="store_true")
    read.add_argument("--model", default=READ_MODEL)
    review = sub.add_parser("review")
    review.add_argument("--file", action="append", required=True)
    review.add_argument("--focus", default="")
    review.add_argument("--model", default=REVIEW_MODEL)
    research = sub.add_parser("research")
    research.add_argument("--question", required=True)
    research.add_argument("--max", action="store_true")
    research.add_argument("--no-wait", action="store_true")
    fetch = sub.add_parser("fetch")
    fetch.add_argument("interaction_id")
    for p in (read, review, research, fetch):
        p.add_argument("--out", type=Path, required=True)
        p.add_argument("--tag", default="", help="what the call is for, for the log")
    for p in (research, fetch):
        p.add_argument("--timeout", type=float, default=3600)
        p.add_argument("--poll", type=float, default=30)
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse(argv)
    try:
        if args.mode == "fetch":
            return finish(wait(args.interaction_id, args.timeout, args.poll), args)
        build = {"read": read_body, "review": review_body, "research": research_body}
        started = call("POST", API, build[args.mode](args))
        if args.mode != "research":
            return finish(started, args)
        if args.no_wait:
            report(started, None, args)
            return 0
        return finish(wait(started["id"], args.timeout, args.poll), args)
    except (ApiError, ValueError, KeyError, OSError) as err:
        # A POST that reached the server may already be a paid run, so log it.
        record(
            json.dumps({"status": "error", "error": str(err)[:300]}),
            args.mode,
            args.tag,
        )
        print(f"gemini_run: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
