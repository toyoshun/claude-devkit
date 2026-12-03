"""Watch a public website from outside, with no keys.

    python3 site_monitor.py health [--repo DIR] [--log FILE]  # hourly: pages answer
    python3 site_monitor.py links  [--repo DIR] [--log FILE]  # daily: links work
    python3 site_monitor.py expiry [--repo DIR] [--log FILE]  # daily: TLS and domain
    python3 site_monitor.py summary --log FILE [--days 7]     # weekly: uptime, speed

The repository sets the site in `.claude/devkit.json`:

    {"site_monitor": {
        "url": "https://example.com",
        "must_contain": "Example",           # text the home page must show
        "skip_hosts": ["a8.net"],            # never request these (e.g. affiliate)
        "no_follow_prefixes": ["/go/"],      # only check that these redirect
        "expect_cmd": ["python3", "tools/due_slugs.py"], # slugs that must be public
        "slow_seconds": 5                    # home page slower than this fails
    }}

health fails when the home page does not answer 200 (with `must_contain`), when
a page in the sitemap (`/wp-sitemap.xml` or `/sitemap.xml`) does not answer 200,
or when a slug printed by `expect_cmd` (one per line) is not in the sitemap,
which catches a scheduled post that never went out. It also fails when the
home page takes longer than `slow_seconds` (default 5).

links fails on links that answer 404, 410 or 5xx, or whose host does not answer.
Links that refuse automated readers (401, 403, 429...) are listed as UNVERIFIED,
not failed, for a browser to check. Hosts in `skip_hosts` are never requested;
links under `no_follow_prefixes` are requested without following the redirect,
so an affiliate click is never registered.

expiry fails when the TLS certificate does not verify or expires within 14 days
(it connects directly, so a TLS-inspecting proxy cannot hide the real
certificate), or when the domain's registration (RDAP) ends within 30 days.

--log appends one JSON line per run, so `summary` can report the share of
health runs that passed and the home page's median and 95th-percentile time.
Keep the log outside Git: it is operational data.

Exit 0 when all is fine, 1 when something needs action, 2 on bad config.
Stdlib only and 3.9-safe, so a scheduled run needs no install.
"""

from __future__ import annotations

import datetime
import html.parser
import json
import re
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

TIMEOUT = 20
AGENT = "Mozilla/5.0 (compatible; site-monitor/1.0)"
BLOCKED = {401, 403, 405, 406, 429, 999}
REDIRECTS = {301, 302, 303, 307, 308}
SITEMAPS = ("/wp-sitemap.xml", "/sitemap.xml", "/sitemap_index.xml")
LOC = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>")
TLS_MIN_DAYS = 14
DOMAIN_MIN_DAYS = 30


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def fetch(url: str, follow: bool = True) -> tuple[int, str]:
    """Return (status, body); status 0 means no answer at all."""
    req = urllib.request.Request(url, headers={"User-Agent": AGENT})  # noqa: S310
    handlers = [] if follow else [_NoRedirect()]
    try:
        with urllib.request.build_opener(*handlers).open(req, timeout=TIMEOUT) as r:
            return r.status, r.read(2_000_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, ""
    except (urllib.error.URLError, OSError) as error:
        return 0, str(error)


class _Links(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        href = dict(attrs).get("href") if tag == "a" else None
        if href:
            self.hrefs.append(href)


def sitemap_pages(site: str) -> tuple[list[str], list[str]]:
    """Return (page URLs, problems), walking one level of sitemap index."""
    for path in SITEMAPS:
        status, body = fetch(site + path)
        if status == 200 and "<loc>" in body:
            break
    else:
        return [], [f"no sitemap answered at {site} ({', '.join(SITEMAPS)})"]
    pages: list[str] = []
    problems: list[str] = []
    for loc in LOC.findall(body):
        if not loc.endswith(".xml"):
            pages.append(loc)
            continue
        if re.search(r"-(users|taxonomies)-", loc):
            continue
        status, sub = fetch(loc)
        if status != 200:
            problems.append(f"{loc} answered {status}")
        pages += [u for u in LOC.findall(sub) if not u.endswith(".xml")]
    return pages, problems


def expected_slugs(repo: Path, conf: dict[str, Any]) -> tuple[list[str], list[str]]:
    cmd = conf.get("expect_cmd")
    if not cmd:
        return [], []
    run = subprocess.run(  # noqa: S603 - command comes from the repo's own config
        cmd, cwd=repo, capture_output=True, text=True, timeout=60, check=False
    )
    if run.returncode != 0:
        return [], [f"expect_cmd failed: {run.stderr.strip()[:300]}"]
    return [s.strip().strip("/") for s in run.stdout.splitlines() if s.strip()], []


def health(repo: Path, conf: dict[str, Any]) -> tuple[list[str], int]:
    """Return (problems, home page milliseconds)."""
    site = conf["url"].rstrip("/")
    problems = []
    start = time.monotonic()
    status, body = fetch(site + "/")
    ms = int((time.monotonic() - start) * 1000)
    if status == 200 and ms > float(conf.get("slow_seconds", 5)) * 1000:
        problems.append(f"{site}/ took {ms} ms")
    if status != 200:
        problems.append(f"{site}/ answered {status} {body[:200] if not status else ''}")
    elif conf.get("must_contain") and conf["must_contain"] not in body:
        problems.append(f"{site}/ answered 200 without {conf['must_contain']!r}")
    pages, found = sitemap_pages(site)
    problems += found
    for page in pages:
        status, _ = fetch(page)
        if status != 200:
            problems.append(f"{page} answered {status}")
    last = {urllib.parse.urlsplit(p).path.strip("/").split("/")[-1] for p in pages}
    slugs, found = expected_slugs(repo, conf)
    problems += found
    problems += [
        f"{s} should be public but is not in the sitemap"
        for s in slugs
        if s.split("/")[-1] not in last
    ]
    return problems, ms


def tls_days_left(host: str, now: datetime.datetime) -> int:
    context = ssl.create_default_context()
    raw = socket.create_connection((host, 443), timeout=TIMEOUT)
    with raw, context.wrap_socket(raw, server_hostname=host) as tls:
        cert = tls.getpeercert() or {}
    ends = ssl.cert_time_to_seconds(str(cert["notAfter"]))
    return int((ends - now.timestamp()) // 86400)


def domain_days_left(domain: str, now: datetime.datetime) -> int:
    status, body = fetch(f"https://rdap.org/domain/{domain}")
    if status != 200:
        raise ValueError(f"RDAP answered {status}")
    for event in json.loads(body).get("events", []):
        if event.get("eventAction") == "expiration":
            ends = datetime.datetime.fromisoformat(
                event["eventDate"].replace("Z", "+00:00")
            )
            return (ends - now).days
    raise ValueError("RDAP has no expiration date")


def expiry(conf: dict[str, Any], now: datetime.datetime) -> list[str]:
    host = urllib.parse.urlsplit(conf["url"]).hostname or ""
    domain = conf.get("domain") or re.sub(r"^www\.", "", host)
    problems = []
    try:
        days = tls_days_left(host, now)
        if days < TLS_MIN_DAYS:
            problems.append(f"TLS certificate for {host} expires in {days} days")
    except (OSError, KeyError, ValueError) as error:
        problems.append(f"TLS check for {host} failed: {error}")
    try:
        days = domain_days_left(domain, now)
        if days < DOMAIN_MIN_DAYS:
            problems.append(f"domain {domain} registration ends in {days} days")
    except (ValueError, KeyError) as error:
        problems.append(f"domain check for {domain} failed: {error}")
    return problems


def summary(log: Path, days: int, now: datetime.datetime) -> str:
    since = now - datetime.timedelta(days=days)
    runs = []
    for line in log.read_text(encoding="utf-8").splitlines():
        entry = json.loads(line)
        if datetime.datetime.fromisoformat(entry["t"]) >= since:
            runs.append(entry)
    checks = [r for r in runs if r["mode"] == "health"]
    if not checks:
        return f"no health runs in the last {days} days"
    passed = sum(r["ok"] for r in checks)
    times = sorted(r["ms"] for r in checks if r.get("ms") is not None)
    p95 = times[min(len(times) - 1, int(len(times) * 0.95))] if times else None
    seen = sorted({p for r in runs for p in r["problems"]})
    lines = [
        f"health passed {passed}/{len(checks)} runs "
        f"({100 * passed / len(checks):.1f}%) in the last {days} days",
        f"home page median {times[len(times) // 2] if times else '-'} ms, "
        f"95th percentile {p95 if p95 is not None else '-'} ms",
    ]
    return "\n".join(lines + [f"seen: {p}" for p in seen])


def links(conf: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Return (broken, unverified) links found on the sitemap's pages."""
    site = conf["url"].rstrip("/")
    skip = tuple(conf.get("skip_hosts", []))
    no_follow = tuple(site + p for p in conf.get("no_follow_prefixes", []))
    pages, broken = sitemap_pages(site)
    found: dict[str, str] = {}
    for page in pages:
        parser = _Links()
        parser.feed(fetch(page)[1])
        for href in parser.hrefs:
            target = urllib.parse.urljoin(page, href).split("#")[0]
            if target.startswith(("http://", "https://")):
                found.setdefault(target, page)
    unverified: list[str] = []
    for target, page in sorted(found.items()):
        host = urllib.parse.urlsplit(target).hostname or ""
        if any(host == h or host.endswith("." + h) for h in skip):
            continue
        if target.startswith(no_follow):
            status, _ = fetch(target, follow=False)
            if status not in REDIRECTS:
                broken.append(f"{target} (on {page}) did not redirect: {status}")
            continue
        status, detail = fetch(target)
        if status == 0 or status >= 500:
            status, detail = fetch(target)
        if status == 0:
            broken.append(f"{target} (on {page}) no answer: {detail[:120]}")
        elif status in BLOCKED:
            unverified.append(f"{target} (on {page}) answered {status}")
        elif status >= 400:
            broken.append(f"{target} (on {page}) answered {status}")
    return broken, unverified


def main(argv: list[str]) -> int:
    args = argv[1:]
    options: dict[str, str] = {}
    for name in ("--repo", "--log", "--days"):
        if name in args:
            i = args.index(name)
            options[name] = args[i + 1]
            del args[i : i + 2]
    repo = Path(options.get("--repo", "."))
    log = Path(options["--log"]) if "--log" in options else None
    now = datetime.datetime.now(datetime.timezone.utc)
    if args == ["summary"] and log:
        print(summary(log, int(options.get("--days", 7)), now))
        return 0
    config = repo / ".claude" / "devkit.json"
    try:
        conf = json.loads(config.read_text(encoding="utf-8"))["site_monitor"]
        conf["url"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"site_monitor: no usable site_monitor.url in {config}: {error}")
        return 2
    ms = None
    unverified: list[str] = []
    if args == ["health"]:
        problems, ms = health(repo, conf)
    elif args == ["links"]:
        problems, unverified = links(conf)
    elif args == ["expiry"]:
        problems = expiry(conf, now)
    else:
        print(__doc__)
        return 2
    for line in problems:
        print(f"FAIL {line}")
    for line in unverified:
        print(f"UNVERIFIED {line}")
    if not problems:
        print(f"OK {args[0]}" + (f" ({ms} ms)" if ms is not None else ""))
    if log:
        entry = {
            "t": now.isoformat(),
            "mode": args[0],
            "ok": not problems,
            "ms": ms,
            "problems": problems,
        }
        with log.open("a", encoding="utf-8") as out:
            out.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
