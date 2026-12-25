"""Watch a public website from outside, with no keys.

    python3 site_monitor.py health [--repo DIR] [--log FILE]  # pages answer
        [--config FILE]  # health, links, expiry: read the site from FILE
    python3 site_monitor.py links  [--repo DIR] [--log FILE]  # daily: links work
    python3 site_monitor.py expiry [--repo DIR] [--log FILE]  # daily: TLS and domain
    python3 site_monitor.py summary --log FILE [--days 7]     # weekly: uptime, speed
    python3 site_monitor.py summary --actions OWNER/REPO [--workflow site-monitor.yml]
    python3 site_monitor.py visits ACCESS_LOG...              # people vs robots
    python3 site_monitor.py selftest                          # checks catch faults

The repository sets the site in `.claude/devkit.json`:

    {"site_monitor": {
        "url": "https://example.com",
        "must_contain": "Example",           # text the home page must show
        "skip_hosts": ["a8.net"],            # never request these (e.g. affiliate)
        "browser_hosts": ["shop.example"],   # stall or 5xx for robots only
        "no_follow_prefixes": ["/go/"],      # only check that these redirect
        "expect_cmd": ["python3", "tools/due_slugs.py"], # slugs that must be public
        "slow_seconds": 5                    # home page slower than this fails
    }}

A repository with several sites passes `--config FILE` instead, where FILE
holds one site's object (the value of `site_monitor` above), once per site.

health fails when the home page does not answer 200 (with `must_contain`), when
a page in the sitemap (`/wp-sitemap.xml` or `/sitemap.xml`) does not answer 200,
or when a slug printed by `expect_cmd` (one per line) is not in the sitemap,
which catches a scheduled post that never went out. It also fails when the
home page takes longer than `slow_seconds` (default 5).

links fails on links that answer 404, 410 or 5xx, or whose host does not answer.
Links that refuse automated readers (401, 403, 429...) are listed as UNVERIFIED,
not failed, for a browser to check, and so are links on `browser_hosts` that
give no answer or a 5xx (hosts seen to stall or throttle robots while a browser
loads the same page); a 404 or 410 there still fails. Hosts in `skip_hosts` are
never requested,
not even through a redirect; same-site links under `no_follow_prefixes` (any
scheme, with or without www) are requested without following the redirect, so
an affiliate click is never registered.

expiry fails when the TLS certificate does not verify or expires within 14 days
(it connects directly, so a TLS-inspecting proxy cannot hide the real
certificate), or when the domain's registration (RDAP) ends within 30 days.
A domain whose registry publishes no RDAP date (many ccTLDs) is UNVERIFIED.
On a WordPress site whose feed shows its version, expiry also fails when a newer
security release of the same branch exists (wordpress.org's version API), and
lists a newer major release as UNVERIFIED.

UNVERIFIED is never a failure: it does not change the exit code, and a wrapper
should not wake anyone for it. `summary` lists the latest run's UNVERIFIED lines
so a person can open them in a browser once a week.

selftest serves a small site on 127.0.0.1 with planted faults (a dead link, a
link that refuses robots, a missing scheduled post, a home page without its
name) and fails unless health and links report each one, and the same site
without the faults passes. It needs no config and no network.

health matches expected slugs against the last path segment of sitemap URLs,
so it needs pretty permalinks.

--log appends one JSON line per run, so `summary` can report the share of
health runs that passed, how many ran, and the home page's median and
95th-percentile time. Keep the log outside Git: it is
operational data. When the checks run in GitHub Actions instead, each run
leaves a notice annotation titled with the mode whose text is the run's output
(first line "OK health (1431 ms)"; newlines escaped as %0A), and
`summary --actions` reads those through the `gh` CLI in place of a log.

Every request sends the User-Agent `site-monitor/1.0`, so the site's access
log can tell these checks from real readers. visits reads Apache "combined"
access logs (plain or .gz, as most hosts offer them) and counts, per day, the
pages people viewed and how many distinct addresses viewed them, apart from the
requests of this monitor and of other robots (crawlers, scripts, previews).
A person here is any request whose User-Agent does not look automated; only
GETs of pages that answered 200 or 304 count (not assets, feeds, sitemaps,
wp-admin or previews). Robots that pretend to be browsers, and the owner's own
visits, still count as people, so treat the people numbers as an upper bound.
It needs no config and prints counts only; keep the logs and counts out of Git.

Exit 0 when all is fine, 1 when something needs action, 2 on bad config.
Stdlib only and 3.9-safe, so a scheduled run needs no install.
"""

from __future__ import annotations

import datetime
import gzip
import html.parser
import http.client
import http.server
import json
import re
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

TIMEOUT = 20
AGENT = "Mozilla/5.0 (compatible; site-monitor/1.0)"
OURS = "site-monitor/"
# Some hosts (Xserver) put the virtual host before the client address. An address
# never starts with "-", so a plain line is not read as having a host.
LINE = re.compile(
    r"^(?:\S+ )?([^-\s]\S*) \S+ \S+ "
    r'\[(\d{2}/\w{3}/\d{4}):[^\]]*\] "(\S+) (\S+)[^"]*" (\d{3}) \S+'
    r'(?: "[^"]*" "([^"]*)")?'
)
ROBOT = re.compile(
    r"bot|crawl|spider|slurp|scan|monitor|fetch|preview|headless|python|curl|wget"
    r"|go-http|java/|okhttp|httpclient|libwww|axios|node-fetch|lighthouse"
    r"|inspectiontool|externalhit|mediapartners|google-|^-?$",
    re.IGNORECASE,
)
NOT_A_PAGE = re.compile(
    r"^/(wp-admin|wp-json|wp-login|wp-cron|wp-content|wp-includes|xmlrpc|feed"
    r"|wp-sitemap|sitemap|robots\.txt|favicon)|/feed/?$"
    r"|\.(css|js|png|jpe?g|gif|svg|webp|avif|ico|xml|txt|json|woff2?|map)$",
    re.IGNORECASE,
)
BLOCKED = {401, 403, 405, 406, 429, 999}
REDIRECTS = {301, 302, 303, 307, 308}
SITEMAPS = ("/wp-sitemap.xml", "/sitemap.xml", "/sitemap_index.xml")
LOC = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>")
TLS_MIN_DAYS = 14
LINK_HOSTS = 8
DOMAIN_MIN_DAYS = 30


SKIPPED = -1
MODES = ("health", "links", "expiry", "selftest")


class _SkipHost(Exception):
    pass


def host_in(url: str, hosts: tuple[str, ...]) -> bool:
    host = urllib.parse.urlsplit(url).hostname or ""
    return any(host == h or host.endswith("." + h) for h in hosts)


class _Redirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, follow: bool, skip: tuple[str, ...]) -> None:
        self.follow = follow
        self.skip = skip

    def redirect_request(
        self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> Any:
        if not self.follow:
            return None
        if host_in(newurl, self.skip):
            raise _SkipHost(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url: str, follow: bool = True, skip: tuple[str, ...] = ()) -> tuple[int, str]:
    """Return (status, body). Status 0 means no answer; SKIPPED means a redirect
    pointed into a skipped host and was not followed (body is that URL)."""
    if not url.startswith(("http://", "https://")):
        return 0, f"not an http(s) URL: {url[:80]}"
    url = urllib.parse.quote(url, safe=":/?#[]@!$&'()*+,;=%~")
    req = urllib.request.Request(url, headers={"User-Agent": AGENT})  # noqa: S310
    opener = urllib.request.build_opener(_Redirects(follow, skip))
    try:
        with opener.open(req, timeout=TIMEOUT) as r:
            return r.status, r.read(2_000_000).decode("utf-8", "replace")
    except _SkipHost as error:
        return SKIPPED, str(error)
    except urllib.error.HTTPError as error:
        return error.code, ""
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as e:
        return 0, str(e)


def same_site_path(url: str, site: str) -> str | None:
    """The path of `url` when it is on `site` (any scheme, with or without www)."""
    bare = re.sub(r"^www\.", "", urllib.parse.urlsplit(site).hostname or "")
    parts = urllib.parse.urlsplit(url)
    if re.sub(r"^www\.", "", parts.hostname or "") != bare:
        return None
    return parts.path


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
    try:
        run = subprocess.run(  # noqa: S603
            cmd, cwd=repo, capture_output=True, text=True, timeout=60, check=False
        )
    except (OSError, TypeError, ValueError, subprocess.TimeoutExpired) as error:
        return [], [f"expect_cmd could not run: {error}"]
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


def domain_days_left(domain: str, now: datetime.datetime) -> int | None:
    """Days until the registration ends, or None when RDAP does not say."""
    status, body = fetch(f"https://rdap.org/domain/{domain}")
    if status != 200:
        return None
    for event in json.loads(body).get("events", []):
        if event.get("eventAction") == "expiration":
            ends = datetime.date.fromisoformat(str(event["eventDate"])[:10])
            return (ends - now.date()).days
    return None


def wordpress_behind(site: str) -> tuple[list[str], list[str]]:
    """Compare the WordPress version the feed shows with wordpress.org's offers."""
    status, feed = fetch(f"{site}/feed/")
    found = re.search(r"<generator>https?://wordpress\.org/\?v=([\d.]+)<", feed)
    if status != 200 or not found:
        return [], []
    running = found.group(1)
    status, body = fetch("https://api.wordpress.org/core/version-check/1.7/")
    if status != 200:
        return [], [f"wordpress.org version check answered {status}"]
    offers = {str(o["current"]) for o in json.loads(body).get("offers", [])}
    branch = ".".join(running.split(".")[:2])
    fixes = [v for v in offers if v.startswith(branch + ".") or v == branch]

    def key(v: str) -> tuple[int, ...]:
        return tuple(int(x) for x in v.split(".") if x.isdigit())

    newest = max(offers, key=key, default=running)
    if fixes and key(max(fixes, key=key)) > key(running):
        return [f"WordPress {running} lacks security release {max(fixes, key=key)}"], []
    if key(newest) > key(running):
        return [], [f"WordPress {running} is behind {newest}"]
    return [], []


def expiry(conf: dict[str, Any], now: datetime.datetime) -> tuple[list[str], list[str]]:
    """Return (problems, unverified)."""
    host = urllib.parse.urlsplit(conf["url"]).hostname or ""
    domain = conf.get("domain") or re.sub(r"^www\.", "", host)
    problems, unverified = [], []
    try:
        days = tls_days_left(host, now)
        if days < TLS_MIN_DAYS:
            problems.append(f"TLS certificate for {host} expires in {days} days")
    except (OSError, KeyError, ValueError) as error:
        problems.append(f"TLS check for {host} failed: {error}")
    try:
        left = domain_days_left(domain, now)
    except (ValueError, KeyError, TypeError) as error:
        left, unverified = None, [f"domain expiry for {domain} unreadable: {error}"]
    if left is None and not unverified:
        unverified.append(f"domain expiry for {domain} is not published over RDAP")
    elif left is not None and left < DOMAIN_MIN_DAYS:
        problems.append(f"domain {domain} registration ends in {left} days")
    try:
        behind, unknown = wordpress_behind(conf["url"].rstrip("/"))
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        behind, unknown = [], [f"WordPress version check failed: {error}"]
    return problems + behind, unverified + unknown


def read_log(log: Path) -> list[dict[str, Any]]:
    runs = []
    for line in log.read_text(encoding="utf-8").splitlines():
        try:
            entry = json.loads(line)
            entry["t"] = datetime.datetime.fromisoformat(entry["t"])
        except (ValueError, KeyError, TypeError):
            continue
        runs.append(entry)
    return runs


def gh(path: str) -> Any:
    done = subprocess.run(  # noqa: S603
        ["gh", "api", path],  # noqa: S607
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if done.returncode:
        raise ValueError(f"gh api {path}: {done.stderr.strip()}")
    return json.loads(done.stdout)


def actions_runs(
    repo: str, workflow: str, since: datetime.datetime
) -> list[dict[str, Any]]:
    base = f"repos/{repo}/actions"
    runs: list[dict[str, Any]] = []
    for page in range(1, 100):
        query = f"created=%3E%3D{since.date().isoformat()}&per_page=100&page={page}"
        batch = gh(f"{base}/workflows/{workflow}/runs?{query}")["workflow_runs"]
        runs += batch
        if len(batch) < 100:
            break

    def notices(run: dict[str, Any]) -> list[dict[str, Any]]:
        jobs = gh(f"{base}/runs/{run['id']}/jobs?per_page=100")["jobs"]
        return [
            n
            for job in jobs
            for n in gh(f"repos/{repo}/check-runs/{job['id']}/annotations?per_page=100")
        ]

    with ThreadPoolExecutor(4) as pool:
        found = list(pool.map(notices, runs))
    entries = []
    for run, notes in zip(runs, found):
        when = datetime.datetime.fromisoformat(run["created_at"].replace("Z", "+00:00"))
        for note in notes:
            if (
                note.get("annotation_level") != "notice"
                or note.get("title") not in MODES
            ):
                continue
            lines = (note.get("message") or "").splitlines()
            problems = [x for x in lines if x.startswith("FAIL")]
            ms = re.search(r"\((\d+) ms\)", lines[0] if lines else "")
            entries.append(
                {
                    "t": when,
                    "mode": note.get("title"),
                    "ok": not problems,
                    "ms": int(ms.group(1)) if ms and not problems else None,
                    "problems": problems,
                    "unverified": [
                        x[len("UNVERIFIED ") :]
                        for x in lines
                        if x.startswith("UNVERIFIED ")
                    ],
                }
            )
    return entries


def summary(runs: list[dict[str, Any]], days: int, now: datetime.datetime) -> str:
    since = now - datetime.timedelta(days=days)
    runs = [r for r in runs if r["t"] >= since]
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
    lines += [f"seen: {p}" for p in seen]
    latest = [r for r in runs if r["mode"] == "links"]
    if latest:
        last = max(latest, key=lambda r: r["t"]).get("unverified") or []
        lines += [f"open in a browser (refuses robots): {u}" for u in last]
    return "\n".join(lines)


def visits(files: list[Path]) -> str:
    """Split access-log requests into people, this monitor and other robots."""
    days: dict[str, dict[str, Any]] = {}
    pages: dict[str, int] = {}
    for file in files:
        with file.open("rb") as head:
            packed = head.read(2) == b"\x1f\x8b"
        opener = gzip.open if packed else open
        with opener(file, "rt", encoding="utf-8", errors="replace") as lines:
            for line in lines:
                hit = LINE.match(line)
                if not hit:
                    continue
                ip, day, method, path, status, agent = hit.groups()
                try:
                    datetime.datetime.strptime(day, "%d/%b/%Y")
                except ValueError:
                    continue
                count = days.setdefault(
                    day, {"views": 0, "people": set(), "monitor": 0, "robots": 0}
                )
                agent = agent or ""
                if OURS in agent:
                    count["monitor"] += 1
                elif ROBOT.search(agent):
                    count["robots"] += 1
                elif method == "GET" and status in ("200", "304"):
                    path, _, query = path.partition("?")
                    if not NOT_A_PAGE.search(path) and "preview=" not in query:
                        count["views"] += 1
                        count["people"].add(ip)
                        pages[path] = pages.get(path, 0) + 1
    if not days:
        return "no access-log lines found"

    def when(day: str) -> datetime.datetime:
        return datetime.datetime.strptime(day, "%d/%b/%Y")

    rows = ["day         people_views people_addresses monitor robots"]
    for day in sorted(days, key=when):
        c = days[day]
        rows.append(
            f"{when(day).date()}  {c['views']:>12} {len(c['people']):>16}"
            f" {c['monitor']:>7} {c['robots']:>6}"
        )
    top = sorted(pages.items(), key=lambda kv: -kv[1])[:10]
    return "\n".join(rows + [f"people viewed {p} {n} times" for p, n in top])


def links(conf: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Return (broken, unverified) links found on the sitemap's pages."""
    site = conf["url"].rstrip("/")
    skip = tuple(conf.get("skip_hosts", []))
    no_follow = tuple(conf.get("no_follow_prefixes", []))
    browser = tuple(conf.get("browser_hosts", []))
    pages, broken = sitemap_pages(site)
    found: dict[str, str] = {}

    def check(item: tuple[str, str]) -> tuple[str, str]:
        """(broken or unverified, line) for one link; ("", "") when it is fine."""
        target, page = item
        if host_in(target, skip):
            return "", ""
        path = same_site_path(target, site)
        if no_follow and path is not None and path.startswith(no_follow):
            status, _ = fetch(target, follow=False)
            if status in REDIRECTS:
                return "", ""
            return "broken", f"{target} (on {page}) did not redirect: {status}"
        status, detail = fetch(target, skip=skip)
        if status == 0 or status >= 500:
            status, detail = fetch(target, skip=skip)
        if status == SKIPPED:
            return "", ""
        if (status == 0 or status >= 500) and host_in(target, browser):
            why = status or detail[:120]
            return "unverified", f"{target} (on {page}) robots get no page: {why}"
        if status == 0:
            return "broken", f"{target} (on {page}) no answer: {detail[:120]}"
        if status in BLOCKED:
            return "unverified", f"{target} (on {page}) answered {status}"
        if status >= 400:
            return "broken", f"{target} (on {page}) answered {status}"
        return "", ""

    for page in pages:
        parser = _Links()
        parser.feed(fetch(page)[1])
        for href in parser.hrefs:
            target = urllib.parse.urljoin(page, href).split("#")[0]
            if target.startswith(("http://", "https://")):
                found.setdefault(target, page)
    # Hosts side by side, one request at a time to each: one by one, slow hosts
    # add up past a CI job's time limit, and a host asked in parallel throttles,
    # which fails healthy links and hides dead ones.
    hosts: dict[str, list[tuple[str, str]]] = {}
    for item in found.items():
        hosts.setdefault(urllib.parse.urlsplit(item[0]).netloc, []).append(item)
    with ThreadPoolExecutor(LINK_HOSTS) as pool:
        groups = pool.map(
            lambda items: [(item, check(item)) for item in items], hosts.values()
        )
        results = [result for _, result in sorted(r for g in groups for r in g)]
    unverified = [line for kind, line in results if kind == "unverified"]
    broken += [line for kind, line in results if kind == "broken"]
    return broken, unverified


class _Planted(http.server.BaseHTTPRequestHandler):
    routes: dict[str, tuple[int, str]] = {}

    def do_GET(self) -> None:  # noqa: N802 - the stdlib's name
        status, body = self.routes.get(self.path, (404, "missing"))
        self.send_response(status)
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *args: object) -> None:
        pass


def selftest(repo: Path) -> list[str]:
    """Return what health and links missed on a local site with planted faults."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Planted)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    site = f"http://127.0.0.1:{server.server_address[1]}"
    good = {
        "/": (200, "<h1>Selftest Site</h1>"),
        "/sitemap.xml": (200, f"<urlset><url><loc>{site}/post/</loc></url></urlset>"),
        "/post/": (200, '<a href="/ok/">ok</a>'),
        "/ok/": (200, "fine"),
    }
    conf: dict[str, Any] = {"url": site, "must_contain": "Selftest Site"}
    expect = [sys.executable, "-c", "print('post')"]
    missed: list[str] = []
    try:
        _Planted.routes = good
        problems, _ = health(repo, {**conf, "expect_cmd": expect})
        broken, unverified = links(conf)
        missed += [f"a healthy site failed: {p}" for p in problems + broken]
        missed += [f"a healthy link was unverified: {u}" for u in unverified]
        _Planted.routes = {
            **good,
            "/": (200, "<h1>Hacked</h1>"),
            "/post/": (200, '<a href="/gone/">gone</a> <a href="/blocked/">b</a>'),
            "/blocked/": (403, ""),
        }
        late = [sys.executable, "-c", "print('post'); print('late-post')"]
        problems, _ = health(repo, {**conf, "expect_cmd": late})
        broken, unverified = links(conf)
        wanted = [
            ("a home page without its name", problems, "without 'Selftest Site'"),
            ("a scheduled post that is not public", problems, "late-post"),
            ("a dead link", broken, "/gone/"),
            ("a link that refuses robots", unverified, "/blocked/"),
        ]
        missed += [f"missed {what}" for what, got, key in wanted if key not in str(got)]
        if any("/blocked/" in b for b in broken):
            missed.append("a link that refuses robots was reported as broken")
    finally:
        server.shutdown()
    return missed


def main(argv: list[str]) -> int:
    args = argv[1:]
    options: dict[str, str] = {}
    for name in ("--repo", "--log", "--days", "--actions", "--workflow", "--config"):
        if name in args:
            i = args.index(name)
            if i + 1 >= len(args):
                print(__doc__)
                return 2
            options[name] = args[i + 1]
            del args[i : i + 2]
    repo = Path(options.get("--repo", "."))
    log = Path(options["--log"]) if "--log" in options else None
    now = datetime.datetime.now(datetime.timezone.utc)
    if args[:1] == ["visits"]:
        if len(args) < 2:
            print(__doc__)
            return 2
        try:
            print(visits([Path(a) for a in args[1:]]))
        except (OSError, EOFError, zlib.error) as error:
            print(f"site_monitor: cannot read access log: {error}")
            return 2
        return 0
    if args == ["selftest"]:
        missed = selftest(repo)
        print("\n".join(f"FAIL selftest {m}" for m in missed) or "OK selftest")
        return 1 if missed else 0
    if args == ["summary"] and (log or "--actions" in options):
        days = int(options.get("--days", 7))
        since = now - datetime.timedelta(days=days)
        if log and not log.exists():
            print(f"no log at {log}")
            return 0
        try:
            runs = (
                read_log(log)
                if log
                else actions_runs(
                    options["--actions"],
                    options.get("--workflow", "site-monitor.yml"),
                    since,
                )
            )
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            subprocess.SubprocessError,
        ) as error:
            print(f"site_monitor: cannot read the runs: {error}")
            return 2
        print(summary(runs, days, now))
        return 0
    config = Path(options.get("--config", repo / ".claude" / "devkit.json"))
    try:
        conf = json.loads(config.read_text(encoding="utf-8"))
        if "--config" not in options:
            conf = conf["site_monitor"]
        conf["url"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"site_monitor: no usable site url in {config}: {error}")
        return 2
    ms = None
    unverified: list[str] = []
    if args == ["health"]:
        problems, ms = health(repo, conf)
    elif args == ["links"]:
        problems, unverified = links(conf)
    elif args == ["expiry"]:
        problems, unverified = expiry(conf, now)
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
            "unverified": unverified,
        }
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as out:
            out.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
