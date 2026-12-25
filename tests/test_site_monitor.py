import datetime
import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Iterator, Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "site_monitor.py"
REQUESTS: list[str] = []
AGENTS: list[str] = []


class Site(BaseHTTPRequestHandler):
    routes: dict[str, tuple[int, str]] = {}

    def do_GET(self) -> None:
        REQUESTS.append(self.path)
        AGENTS.append(self.headers.get("User-Agent", ""))
        status, body = self.routes.get(self.path, (404, "missing"))
        self.send_response(status)
        if status in (301, 302):
            self.send_header("Location", body)
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def site() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    Site.routes = {
        "/": (200, "<h1>Example Site</h1>"),
        "/wp-sitemap.xml": (
            200,
            f"<sitemapindex><sitemap><loc>{base}/wp-sitemap-posts-post-1.xml</loc>"
            "</sitemap></sitemapindex>",
        ),
        "/wp-sitemap-posts-post-1.xml": (
            200,
            f"<urlset><url><loc>{base}/moving-checklist/</loc></url></urlset>",
        ),
        "/moving-checklist/": (
            200,
            f'<a href="/ok/">ok</a> <a href="{base}/gone/">gone</a>'
            ' <a href="/go/quote/">ad</a> <a href="/blocked/">b</a>'
            ' <a href="https://px.a8.net/x">a8</a>',
        ),
        "/ok/": (200, "fine"),
        "/blocked/": (403, ""),
        "/go/quote/": (302, f"{base}/landing/"),
    }
    REQUESTS.clear()
    yield base
    server.shutdown()


def run(repo: Path, conf: Mapping[str, object], mode: str) -> tuple[int, str]:
    (repo / ".claude").mkdir(parents=True, exist_ok=True)
    (repo / ".claude" / "devkit.json").write_text(json.dumps({"site_monitor": conf}))
    result = subprocess.run(
        [sys.executable, str(SCRIPT), mode, "--repo", str(repo)],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode, result.stdout


def test_health_passes_and_catches_a_missed_scheduled_post(
    site: str, tmp_path: Path
) -> None:
    conf = {"url": site, "must_contain": "Example Site"}
    code, out = run(tmp_path, conf, "health")
    assert code == 0 and out.startswith("OK health (")
    assert AGENTS and all("site-monitor/1.0" in a for a in AGENTS)

    expect = ["python3", "-c", "print('moving-checklist'); print('quote-timing')"]
    code, out = run(tmp_path, {**conf, "expect_cmd": expect}, "health")
    assert code == 1
    assert out == "FAIL quote-timing should be public but is not in the sitemap\n"


def test_health_fails_when_the_home_page_loses_its_name(
    site: str, tmp_path: Path
) -> None:
    Site.routes["/"] = (200, "<h1>Hacked</h1>")
    code, out = run(tmp_path, {"url": site, "must_contain": "Example Site"}, "health")
    assert code == 1
    assert "without 'Example Site'" in out


def test_links_reports_broken_and_never_follows_affiliate_links(
    site: str, tmp_path: Path
) -> None:
    conf = {"url": site, "skip_hosts": ["a8.net"], "no_follow_prefixes": ["/go/"]}
    code, out = run(tmp_path, conf, "links")
    assert code == 1
    assert f"FAIL {site}/gone/ (on {site}/moving-checklist/) answered 404" in out
    assert f"UNVERIFIED {site}/blocked/" in out
    assert "/ok/" not in out and "a8.net" not in out
    assert "/go/quote/" in REQUESTS and "/landing/" not in REQUESTS


def test_missing_config_is_a_config_error(tmp_path: Path) -> None:
    assert run(tmp_path, {}, "health")[0] == 2


def test_config_file_picks_the_site_instead_of_devkit_json(
    site: str, tmp_path: Path
) -> None:
    other = tmp_path / "other.json"
    other.write_text(json.dumps({"url": site, "must_contain": "Example Site"}))
    repo = tmp_path / "repo"
    (repo / ".claude").mkdir(parents=True)
    wrong = {"url": site, "must_contain": "Another Site"}
    (repo / ".claude" / "devkit.json").write_text(json.dumps({"site_monitor": wrong}))
    command = [sys.executable, str(SCRIPT), "health", "--repo", str(repo)]

    result = subprocess.run(
        [*command, "--config", str(other)], capture_output=True, text=True
    )
    assert result.returncode == 0 and result.stdout.startswith("OK health (")

    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode == 1 and "without 'Another Site'" in result.stdout

    other.write_text("{}")
    result = subprocess.run(
        [*command, "--config", str(other)], capture_output=True, text=True
    )
    assert result.returncode == 2


def test_summary_reports_uptime_and_speed(tmp_path: Path) -> None:
    log = tmp_path / "log.jsonl"
    now = "2099-01-01T00:00:00+00:00"
    rows = [
        {"t": now, "mode": "health", "ok": True, "ms": ms, "problems": []}
        for ms in (100, 200, 300)
    ]
    rows.append(
        {
            "t": now,
            "mode": "health",
            "ok": False,
            "ms": 900,
            "problems": ["https://x/ answered 500"],
        }
    )
    log.write_text("".join(json.dumps(r) + "\n" for r in rows))
    out = subprocess.run(
        [sys.executable, str(SCRIPT), "summary", "--log", str(log), "--days", "36500"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "health passed 3/4 runs (75.0%)" in out
    assert "median 300 ms, 95th percentile 900 ms" in out
    assert "seen: https://x/ answered 500" in out


def test_summary_reads_github_actions_runs(tmp_path: Path) -> None:
    now = datetime.datetime.now(datetime.timezone.utc)
    recent = (now - datetime.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    old = (now - datetime.timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def note(title: str, message: str, level: str = "notice") -> dict[str, str]:
        return {"title": title, "message": message, "annotation_level": level}

    notes = {
        1: [note("health", "OK health (100 ms)")],
        2: [note("health", "OK health (300 ms)")],
        3: [note("health", "FAIL https://x/ answered 500")],
        4: [
            note("links", "UNVERIFIED https://gov.example/ answered 403\nOK links"),
            note("expiry", "OK expiry"),
            note("", "Node.js 20 actions are deprecated", "warning"),
        ],
        5: [note("health", "FAIL long ago")],
    }
    api: dict[str, object] = {
        "runs": [{"id": i, "created_at": old if i == 5 else recent} for i in notes]
    }
    api.update({f"jobs/{i}": {"jobs": [{"id": 10 + i}]} for i in notes})
    api.update({f"notes/{10 + i}": n for i, n in notes.items()})
    (tmp_path / "api.json").write_text(json.dumps(api))
    fake = tmp_path / "gh"
    fake.write_text(
        f"""#!{sys.executable}
import json, re, sys
api = json.load(open({str(tmp_path / "api.json")!r}))
path = sys.argv[2]
if "/workflows/site-monitor.yml/runs?" in path:
    print(json.dumps({{"workflow_runs": api["runs"]}}))
elif m := re.search(r"/runs/(\\d+)/jobs", path):
    print(json.dumps(api["jobs/" + m.group(1)]))
elif m := re.search(r"/check-runs/(\\d+)/annotations", path):
    print(json.dumps(api["notes/" + m.group(1)]))
else:
    sys.exit(1)
"""
    )
    fake.chmod(0o755)
    out = subprocess.run(
        [sys.executable, str(SCRIPT), "summary", "--actions", "o/r", "--days", "7"],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"},
    ).stdout
    assert "health passed 2/3 runs (66.7%) in the last 7 days" in out
    assert "median 300 ms, 95th percentile 300 ms" in out
    assert "seen: FAIL https://x/ answered 500" in out
    assert "long ago" not in out
    assert (
        "open in a browser (refuses robots): https://gov.example/ answered 403" in out
    )
    assert "seen: UNVERIFIED" not in out and "deprecated" not in out


def test_summary_reports_a_github_failure_as_a_config_error(tmp_path: Path) -> None:
    fake = tmp_path / "gh"
    fake.write_text("#!/bin/sh\necho 'HTTP 404' >&2\nexit 1\n")
    fake.chmod(0o755)
    done = subprocess.run(
        [sys.executable, str(SCRIPT), "summary", "--actions", "o/r"],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"},
    )
    assert done.returncode == 2 and "cannot read the runs" in done.stdout
    assert "HTTP 404" in done.stdout


def test_links_survive_odd_urls_and_never_redirect_into_a_skipped_host(
    site: str, tmp_path: Path
) -> None:
    port = site.rsplit(":", 1)[1]
    Site.routes["/moving-checklist/"] = (
        200,
        '<a href="/引越し/">ja</a> <a href="/a b/">space</a>'
        ' <a href="/hop/">hop</a> <a href="file:///etc/passwd">f</a>',
    )
    Site.routes["/%E5%BC%95%E8%B6%8A%E3%81%97/"] = (200, "ok")
    Site.routes["/hop/"] = (302, f"http://localhost:{port}/landing/")
    conf = {"url": site, "skip_hosts": ["localhost"]}
    code, out = run(tmp_path, conf, "links")
    assert "/landing/" not in REQUESTS
    assert "/a b/ (on" in out and "answered 404" in out
    assert "引越し" not in out and "hop" not in out and "passwd" not in out
    assert code == 1


def test_bad_arguments_and_missing_log_do_not_crash(tmp_path: Path) -> None:
    def call(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            capture_output=True,
            text=True,
            check=False,
        )

    assert call("health", "--repo").returncode == 2
    missing = call("summary", "--log", str(tmp_path / "none.jsonl"))
    assert missing.returncode == 0 and "no log" in missing.stdout


@pytest.mark.parametrize(
    ("running", "expected"),
    [
        ("7.1.5", ([], [])),
        ("7.1.3", (["WordPress 7.1.3 lacks security release 7.1.5"], [])),
        ("7.0.9", ([], ["WordPress 7.0.9 is behind 7.1.5"])),
    ],
)
def test_wordpress_security_release_is_flagged(
    monkeypatch: pytest.MonkeyPatch,
    running: str,
    expected: tuple[list[str], list[str]],
) -> None:
    import site_monitor

    offers = {"offers": [{"current": v} for v in ("7.1.5", "7.0.9", "6.9.12")]}

    def fake(
        url: str, follow: bool = True, skip: tuple[str, ...] = ()
    ) -> tuple[int, str]:
        if url.endswith("/feed/"):
            return 200, f"<generator>https://wordpress.org/?v={running}</generator>"
        return 200, json.dumps(offers)

    monkeypatch.setattr(site_monitor, "fetch", fake)
    assert site_monitor.wordpress_behind("https://example.com") == expected


@pytest.mark.parametrize("vhost", ["", "example.com "])
def test_visits_counts_people_apart_from_the_monitor_and_robots(
    tmp_path: Path, vhost: str
) -> None:
    def line(ip: str, path: str, agent: str, status: int = 200) -> str:
        return (
            f"{vhost}{ip} - - [03/Dec/2026:20:18:01 +0900]"
            f' "GET {path} HTTP/1.1" {status} 512 "-" "{agent}"\n'
        )

    phone = "Mozilla/5.0 (iPhone; CPU iPhone OS 19_0) Safari/605.1.15"
    log = tmp_path / "access_log"
    log.write_text(
        line("1.1.1.1", "/moving-checklist/", phone)
        + line("1.1.1.1", "/moving-checklist/?utm=x", phone)
        + line("2.2.2.2", "/", phone)
        + line("2.2.2.2", "/wp-content/style.css", phone)
        + line("2.2.2.2", "/gone/", phone, 404)
        + line("3.3.3.3", "/", "Mozilla/5.0 (compatible; site-monitor/1.0)")
        + line("4.4.4.4", "/", "Mozilla/5.0 (compatible; Googlebot/2.1)")
        + line("5.5.5.5", "/", "-")
        + line("1.1.1.1", "/", phone, 304)
        + line("6.6.6.6", "/?p=9&preview=true", phone)
        + line("7.7.7.7", "/", "Mozilla/5.0 Google-InspectionTool/1.0")
        + line("8.8.8.8", "/", phone).replace("03/Dec", "99/Foo")
        # A user name with a space must not turn the address into "-".
        + line("9.9.9.9", "/", phone).replace("- - [", "- John Smith [")
        + "not a log line\n"
    )
    out = subprocess.run(
        [sys.executable, str(SCRIPT), "visits", str(log)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert out.splitlines()[1].split() == ["2026-12-03", "4", "2", "1", "3"]
    assert "people viewed /moving-checklist/ 2 times" in out


def test_visits_reports_a_cut_off_gzip_log_without_crashing(tmp_path: Path) -> None:
    import gzip

    whole = gzip.compress(b"x" * 100_000)
    log = tmp_path / "access_log.gz"
    log.write_bytes(whole[: len(whole) // 2])
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "visits", str(log)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2 and "cannot read access log" in result.stdout


def test_selftest_passes_and_needs_no_config(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "selftest", "--repo", str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert (result.returncode, result.stdout) == (0, "OK selftest\n")


def test_selftest_fails_when_a_check_stops_catching_its_fault(tmp_path: Path) -> None:
    broken = tmp_path / "site_monitor.py"
    broken.write_text(
        SCRIPT.read_text().replace("BLOCKED = {401,", "BLOCKED = {-1} or {401,")
    )
    result = subprocess.run(
        [sys.executable, str(broken), "selftest", "--repo", str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert (
        "FAIL selftest a link that refuses robots was reported as broken"
        in result.stdout
    )


def test_browser_hosts_list_a_throttling_host_but_fail_its_404(
    site: str, tmp_path: Path
) -> None:
    Site.routes["/moving-checklist/"] = (
        200,
        '<a href="/busy/">busy</a> <a href="/gone/">gone</a>',
    )
    Site.routes["/busy/"] = (503, "throttled")
    conf = {"url": site, "browser_hosts": ["127.0.0.1"]}
    code, out = run(tmp_path, conf, "links")
    assert "/busy/ (on" in out and "robots get no page: 503" in out
    assert "FAIL" not in out.split("/busy/")[0].splitlines()[-1]
    assert "/gone/ (on" in out and "answered 404" in out
    assert code == 1


class _OneAtATime(Site):
    """A host that throttles: 503 to a request that arrives while one is open."""

    open = threading.Lock()

    def do_GET(self) -> None:
        if not self.open.acquire(blocking=False):
            self.send_response(503)
            self.end_headers()
            return
        try:
            time.sleep(0.05)
            super().do_GET()
        finally:
            self.open.release()


def test_links_never_asks_one_host_twice_at_once(tmp_path: Path) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _OneAtATime)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    pages = [f"{base}/p{n}/" for n in range(6)]
    _OneAtATime.routes = {
        "/sitemap.xml": (200, "".join(f"<loc>{page}</loc>" for page in pages)),
        **{
            f"/p{n}/": (200, f'<a href="/ok{n}/">a</a><a href="/gone/">b</a>')
            for n in range(6)
        },
        **{f"/ok{n}/": (200, "fine") for n in range(6)},
    }
    try:
        code, out = run(tmp_path, {"url": base}, "links")
    finally:
        server.shutdown()
    assert code == 1
    assert out.splitlines() == [f"FAIL {base}/gone/ (on {pages[0]}) answered 404"]
