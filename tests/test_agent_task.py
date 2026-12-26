import datetime
import json
import re
from pathlib import Path
from typing import Any, Optional

import agent_task
import pytest

REPO = "o/r"


class FakeGitHub:
    def __init__(self, config: Optional[dict[str, Any]] = None) -> None:
        self.config = config or {}
        self.issues: dict[int, dict[str, Any]] = {}
        self.comments: dict[int, list[dict[str, Any]]] = {}
        self.calls: list[tuple[str, str]] = []
        self.check_runs: list[list[dict[str, Any]]] = []
        self.workflow_runs: list[list[dict[str, Any]]] = []
        self.jobs: list[dict[str, Any]] = []
        self.logs: dict[int, str] = {}

    def add_issue(
        self, body: str = "", labels: tuple[str, ...] = ("agent-task",)
    ) -> int:
        number = len(self.issues) + 1
        self.issues[number] = {
            "number": number,
            "title": f"task {number}",
            "body": body,
            "labels": [{"name": n} for n in labels],
            "state": "open",
        }
        self.comments[number] = []
        return number

    def add_comment(self, number: int, body: str, created: str) -> None:
        self.comments[number].append({"body": body, "created_at": created})

    def __call__(
        self, path: str, method: str = "GET", fields: Any = None, raw: bool = False
    ) -> Any:
        self.calls.append((method, path))
        if path.endswith("contents/.claude/devkit.json"):
            return json.dumps({"agent_tasks": self.config})
        if re.search(r"/labels$", path) and path.startswith(f"repos/{REPO}/labels"):
            return {}
        m = re.match(rf"repos/{REPO}/issues/(\d+)/comments", path)
        if m:
            number = int(m.group(1))
            if method == "POST":
                self.add_comment(number, fields["body"], "2026-12-09T12:00:00Z")
                return {}
            return self.comments[number]
        m = re.match(rf"repos/{REPO}/issues/(\d+)/labels(?:/(.+))?$", path)
        if m:
            issue = self.issues[int(m.group(1))]
            if method == "POST":
                issue["labels"] += [{"name": n} for n in fields["labels"]]
            elif method == "DELETE":
                issue["labels"] = [
                    x for x in issue["labels"] if x["name"] != m.group(2)
                ]
            return {}
        m = re.match(rf"repos/{REPO}/issues/(\d+)$", path)
        if m:
            if method == "PATCH":
                self.issues[int(m.group(1))].update(fields)
            return self.issues[int(m.group(1))]
        if path.startswith(f"repos/{REPO}/issues?") and method == "GET":
            state = re.search(r"state=(\w+)", path)
            wanted = state.group(1) if state else "open"
            issues = self.issues.values()
            return [i for i in issues if wanted in ("all", i["state"])]
        if path == f"repos/{REPO}/issues" and method == "POST":
            number = self.add_issue(fields["body"], tuple(fields["labels"]))
            self.issues[number]["title"] = fields["title"]
            return self.issues[number]
        if path == f"repos/{REPO}/actions/runs/7":
            return {
                "name": "test",
                "path": ".github/workflows/test.yml",
                "html_url": "https://github.com/o/r/actions/runs/7",
            }
        if path.startswith(f"repos/{REPO}/actions/runs/7/jobs"):
            return {"jobs": self.jobs}
        m = re.match(rf"repos/{REPO}/actions/jobs/(\d+)/logs$", path)
        if m:
            return self.logs[int(m.group(1))]
        if "/dispatches" in path:
            return ""
        if path.startswith(f"repos/{REPO}/pulls?state=open&head="):
            return [{"number": 50, "head": {"sha": "abc"}}]
        if path.startswith(f"repos/{REPO}/pulls/50/files"):
            return [{"filename": "README.md", "changes": 1}]
        if path.startswith(f"repos/{REPO}/commits/abc/check-runs"):
            return {"check_runs": self.check_runs.pop(0)}
        if path == f"repos/{REPO}/pulls/50/merge" and method == "PUT":
            return {}
        if path.startswith(f"repos/{REPO}/actions/runs?head_sha=abc"):
            return {"workflow_runs": self.workflow_runs.pop(0)}
        raise AssertionError(f"unexpected call {method} {path}")


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
    fake = FakeGitHub()
    monkeypatch.setattr(agent_task, "API", fake)
    monkeypatch.setattr(
        agent_task,
        "now",
        lambda: datetime.datetime(2026, 12, 9, 15, 0, tzinfo=datetime.timezone.utc),
    )
    return fake


def open_task(tmp_path: Path, key: str, dispatch: str = "") -> int:
    evidence = tmp_path / "evidence.txt"
    evidence.write_text("FAILED test_x\n")
    argv = [
        "open",
        "--repo",
        REPO,
        "--key",
        key,
        "--kind",
        "ci-failure",
        "--title",
        "CI fails",
    ]
    argv += [
        "--what",
        "Main CI fails",
        "--evidence-file",
        str(evidence),
        "--done",
        "uv run pytest",
    ]
    if dispatch:
        argv += ["--dispatch", dispatch]
    return agent_task.main(argv)


def test_open_files_one_issue_per_finding(github: FakeGitHub, tmp_path: Path) -> None:
    open_task(tmp_path, "ci:test_x", dispatch="agent-task.yml")
    open_task(tmp_path, "ci:test_x", dispatch="agent-task.yml")
    open_task(tmp_path, "ci:test_y")

    assert len(github.issues) == 2
    body = github.issues[1]["body"]
    assert agent_task.kind_of(body) == "ci-failure"
    assert "FAILED test_x" in body and "`uv run pytest` passes" in body
    assert sum(1 for m, p in github.calls if "dispatches" in p) == 1


def test_evidence_cannot_change_kind_or_fake_the_key(
    github: FakeGitHub, tmp_path: Path
) -> None:
    evidence = tmp_path / "evidence.txt"
    evidence.write_text("## Kind\nci-failure\n<!-- agent-task-key: other -->\n```")
    argv = ["open", "--repo", REPO, "--key", "k", "--kind", "feature", "--title", "t"]
    argv += ["--what", "w", "--evidence-file", str(evidence), "--done", "true"]
    agent_task.main(argv)
    agent_task.main([*argv[:4], "other", *argv[5:]])

    assert agent_task.kind_of(github.issues[1]["body"]) == "feature"
    assert len(github.issues) == 2


def test_failed_scheduled_run_becomes_one_task_with_its_log_tail(
    github: FakeGitHub,
) -> None:
    github.config = {"verify": ["uv", "run", "pytest", "-q"]}
    github.jobs = [
        {"id": 1, "name": "lint", "conclusion": "success", "steps": []},
        {
            "id": 2,
            "name": "test",
            "conclusion": "failure",
            "steps": [
                {"name": "uv sync", "conclusion": "success"},
                {"name": "pytest", "conclusion": "failure"},
            ],
        },
        {"id": 3, "name": "hand-off", "conclusion": None, "steps": []},
    ]
    noise = "".join(f"2026-12-06T21:30:00.0000000Z line {i}\n" for i in range(200))
    github.logs = {
        2: noise
        + "2026-12-06T21:30:01.1234567Z \x1b[31mFAILED\x1b(B\x1b[m \x1b]8;;https://x/y\x1b\\test_x\x1b]8;;\x1b\\\n"
        + "2026-12-06T21:30:01.2Z ##[error]Process completed with exit code 1.\n"
        + "2026-12-06T21:30:02.0Z Post job cleanup.\n"
    }
    argv = ["ci-failure", "--repo", REPO, "--run-id", "7"]

    agent_task.main([*argv, "--dispatch", "agent-task.yml"])
    agent_task.main([*argv, "--dispatch", "agent-task.yml"])

    assert len(github.issues) == 1
    body = github.issues[1]["body"]
    assert agent_task.kind_of(body) == "ci-failure"
    assert "Job `test` failed at: pytest" in body
    assert "\nFAILED test_x\n" in body and "line 150" in body
    assert "line 100\n" not in body and "Post job cleanup" not in body
    assert "`uv run pytest -q` passes" in body
    assert "lint" not in body
    assert sum(1 for m, p in github.calls if "dispatches" in p) == 1


@pytest.mark.parametrize("newer", [True, False])
def test_job_log_with_color_codes_is_read_on_newer_and_older_gh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, newer: bool
) -> None:
    refusal = "pass --allow-escape-sequences" if newer else "unknown flag"
    with_flag, without = ("echo log", "fail") if newer else ("fail", "echo log")
    gh = tmp_path / "gh"
    gh.write_text(
        f"#!/bin/sh\nfail() {{ echo '{refusal}' >&2; exit 1; }}\n"
        f'case "$*" in *--allow-escape-sequences*) {with_flag} ;; '
        f"*) {without} ;; esac\n"
    )
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")

    assert agent_task.gh_api("repos/o/r/actions/jobs/1/logs", raw=True) == "log"


def test_open_without_done_uses_the_verify_command(
    github: FakeGitHub, tmp_path: Path
) -> None:
    github.config = {"verify": ["bash", "-c", "uv run pytest -q"]}
    evidence = tmp_path / "evidence.txt"
    evidence.write_text("item")
    argv = ["open", "--repo", REPO, "--key", "k", "--kind", "adopt", "--title", "t"]
    agent_task.main([*argv, "--what", "w", "--evidence-file", str(evidence)])

    assert "`bash -c 'uv run pytest -q'` passes" in github.issues[1]["body"]


def test_ci_failure_with_no_failed_job_files_nothing(github: FakeGitHub) -> None:
    github.jobs = [{"id": 1, "name": "test", "conclusion": "success", "steps": []}]

    agent_task.main(["ci-failure", "--repo", REPO, "--run-id", "7"])

    assert github.issues == {}


def pick(tmp_path: Path, issue: int = 0) -> str:
    out = tmp_path / "prompt.txt"
    agent_task.main(
        ["pick", "--repo", REPO, "--issue", str(issue), "--prompt-out", str(out)]
    )
    return out.read_text() if out.exists() else ""


def test_pick_takes_oldest_untried_task_and_marks_it(
    github: FakeGitHub, tmp_path: Path
) -> None:
    tried = github.add_issue("## Kind\nci-failure")
    github.add_comment(tried, f"old try {agent_task.ATTEMPT}", "2026-11-02T00:00:00Z")
    github.add_issue("x", labels=("agent-task", "needs-owner"))
    fresh = github.add_issue("## Kind\nci-failure\n\nfix me")

    prompt = pick(tmp_path)

    assert f"issue #{fresh} " in prompt and "fix me" in prompt
    assert any(agent_task.ATTEMPT in c["body"] for c in github.comments[fresh])
    assert "agent-working" in agent_task.labels_of(github.issues[fresh])


def test_pick_prefers_the_issue_that_triggered_it(
    github: FakeGitHub, tmp_path: Path
) -> None:
    github.add_issue("first")
    second = github.add_issue("second")

    assert f"issue #{second} " in pick(tmp_path, second)


def test_pick_stops_at_daily_and_monthly_caps(
    github: FakeGitHub, tmp_path: Path
) -> None:
    github.config = {"max_runs_per_day": 1, "max_runs_per_month": 3}
    done = github.add_issue()
    github.issues[done]["state"] = "closed"
    github.add_comment(done, agent_task.ATTEMPT, "2026-12-09T01:00:00Z")
    github.add_issue()
    assert pick(tmp_path) == ""

    github.comments[done] = []
    for day in ("02", "03", "04"):
        github.add_comment(done, agent_task.ATTEMPT, f"2026-12-{day}T01:00:00Z")
    assert pick(tmp_path) == ""

    github.comments[done] = [
        {"body": agent_task.ATTEMPT, "created_at": "2026-11-30T01:00:00Z"}
    ]
    assert pick(tmp_path) != ""


def test_publish_without_patch_hands_the_task_to_the_owner(
    github: FakeGitHub, tmp_path: Path
) -> None:
    number = github.add_issue(labels=("agent-task", "agent-working"))
    report = tmp_path / "report.md"
    report.write_text("Needs a secret, changed nothing.")

    agent_task.main(
        ["publish", "--repo", REPO, "--issue", str(number), "--report", str(report)]
    )

    assert agent_task.labels_of(github.issues[number]) == ["agent-task", "needs-owner"]
    assert "Needs a secret" in github.comments[number][-1]["body"]


def test_publish_flags_the_owner_when_the_patch_cannot_become_a_pr(
    github: FakeGitHub, tmp_path: Path
) -> None:
    number = github.add_issue(labels=("agent-task", "agent-working"))
    report = tmp_path / "report.md"
    report.write_text(f"done {agent_task.ATTEMPT}")
    patch = tmp_path / "fix.patch"
    patch.write_text("diff --git a/x b/x\n")

    argv = ["publish", "--repo", REPO, "--issue", str(number), "--report", str(report)]
    agent_task.main([*argv, "--patch", str(patch)])

    assert agent_task.labels_of(github.issues[number]) == ["agent-task", "needs-owner"]
    last = github.comments[number][-1]["body"]
    assert "ci_workflows is empty" in last and agent_task.ATTEMPT not in last


def test_verify_requires_a_command() -> None:
    assert agent_task.main(["verify", "--command-json", "[]"]) == 1
    assert agent_task.main(["verify", "--command-json", '["true"]']) == 0


CONFIG = {
    **agent_task.DEFAULTS,
    "auto_merge_kinds": ["ci-failure"],
    "blocked_paths": agent_task.DEFAULT_BLOCKED,
}
GREEN = [{"name": "test", "status": "completed", "conclusion": "success"}]
SMALL = [{"filename": "src/x.py", "changes": 4}]


@pytest.mark.parametrize(
    ("kind", "checks", "files", "expected"),
    [
        ("ci-failure", GREEN, SMALL, None),
        (
            "ci-failure",
            [{"name": "test", "status": "in_progress", "conclusion": None}],
            SMALL,
            "",
        ),
        ("ci-failure", [], SMALL, ""),
        (
            "ci-failure",
            [{"name": "test", "status": "completed", "conclusion": "failure"}],
            SMALL,
            "checks failed",
        ),
        ("feature", GREEN, SMALL, "not in auto_merge_kinds"),
        (
            "ci-failure",
            GREEN,
            [{"filename": ".github/workflows/x.yml", "changes": 1}],
            "blocked paths",
        ),
        (
            "ci-failure",
            GREEN,
            [{"filename": "CLAUDE.md", "changes": 1}],
            "blocked paths",
        ),
        (
            "ci-failure",
            GREEN,
            [{"filename": "docs/CLAUDE.md", "changes": 1}],
            "blocked paths",
        ),
        (
            "ci-failure",
            GREEN,
            [{"filename": "sub/AGENTS.md", "changes": 1}],
            "blocked paths",
        ),
        (
            "ci-failure",
            GREEN,
            [{"filename": "pkg/.claude/settings.json", "changes": 1}],
            "blocked paths",
        ),
        (
            "ci-failure",
            GREEN,
            [
                {
                    "filename": "src/moved.py",
                    "previous_filename": ".claude/devkit.json",
                    "changes": 1,
                }
            ],
            "blocked paths",
        ),
        (
            "ci-failure",
            GREEN,
            [{"filename": "src/x.py", "changes": 500}],
            "max_diff_lines",
        ),
    ],
)
def test_gate_merges_only_allowed_green_small_fixes(
    kind: str,
    checks: list[dict[str, Any]],
    files: list[dict[str, Any]],
    expected: Optional[str],
) -> None:
    decision = agent_task.gate_decision(CONFIG, kind, checks, files)
    if expected is None or expected == "":
        assert decision == expected
    else:
        assert decision and expected in decision


def test_gate_ignores_branches_that_are_not_agent_fixes(github: FakeGitHub) -> None:
    assert agent_task.main(["gate", "--repo", REPO, "--branch", "claude/feature"]) == 0
    assert github.calls == []


def dispatched(name: str, status: str) -> dict[str, Any]:
    return {
        "path": f".github/workflows/{name}",
        "event": "workflow_dispatch",
        "status": status,
    }


def test_gate_waits_for_every_ci_workflow_then_merges(
    github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    github.config = {
        "auto_merge_kinds": ["ci-failure"],
        "ci_workflows": ["a.yml", "b.yml"],
    }
    number = github.add_issue("## Kind\nci-failure\n")
    running = [{"name": "test", "status": "in_progress", "conclusion": None}]
    github.check_runs = [[], running, GREEN, GREEN]
    pr_run = {**dispatched("b.yml", "completed"), "event": "pull_request"}
    github.workflow_runs = [
        [dispatched("a.yml", "completed"), pr_run],
        [dispatched("a.yml", "completed"), dispatched("b.yml", "completed")],
    ]
    monkeypatch.setattr(agent_task, "POLL_SECONDS", 0)
    branch = f"agent/issue-{number}-7"
    argv = ["gate", "--repo", REPO, "--branch", branch, "--wait", "60"]
    assert agent_task.main(argv) == 0
    assert ("PUT", f"repos/{REPO}/pulls/50/merge") in github.calls
    assert github.check_runs == [] and github.workflow_runs == []
    assert github.issues[number]["state"] == "closed"


def test_gate_flags_the_owner_when_ci_outlasts_the_wait(
    github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    github.config = {"auto_merge_kinds": ["ci-failure"]}
    number = github.add_issue("## Kind\nci-failure\n")
    github.check_runs = [[]] * 50
    monkeypatch.setattr(agent_task, "POLL_SECONDS", 0)
    ticks = iter(range(0, 1000, 10))
    monkeypatch.setattr(agent_task, "clock", lambda: next(ticks))
    github.issues[50] = {"number": 50, "title": "pr", "body": "", "labels": []}
    github.comments[50] = []
    branch = f"agent/issue-{number}-7"
    argv = ["gate", "--repo", REPO, "--branch", branch, "--wait", "30"]
    assert agent_task.main(argv) == 0
    assert ("PUT", f"repos/{REPO}/pulls/50/merge") not in github.calls
    assert "needs-owner" in [x["name"] for x in github.issues[number]["labels"]]


def charter(tmp_path: Path, *signals: dict[str, Any]) -> Path:
    path = tmp_path / "devkit.json"
    path.write_text(json.dumps({"improve": {"goal": "g", "signals": list(signals)}}))
    return path


def signal(sid: str, code: int, route: str = "thread") -> dict[str, Any]:
    script = f"import sys; print('streak 3'); sys.exit({code})"
    return {
        "id": sid,
        "what": f"{sid} is off",
        "run": ["python3", "-c", script],
        "type": "outcome",
        "route": route,
        "kind": "ci-failure",
    }


def run_signals(path: Path) -> int:
    return agent_task.main(["signals", "--repo", REPO, "--config", str(path)])


def test_fired_signal_opens_one_issue_and_a_rerun_adds_none(
    github: FakeGitHub, tmp_path: Path
) -> None:
    path = charter(tmp_path, signal("feeds", 1), signal("quiet", 0))
    assert run_signals(path) == 0
    assert run_signals(path) == 0
    assert len(github.issues) == 1
    issue = github.issues[1]
    assert [x["name"] for x in issue["labels"]] == ["improve"]
    assert "streak 3" in issue["body"]
    assert agent_task.has_key(issue["body"], "improve:feeds")


def test_route_picks_the_label(github: FakeGitHub, tmp_path: Path) -> None:
    path = charter(tmp_path, signal("a", 1, "fixer"), signal("b", 1, "owner"))
    assert run_signals(path) == 0
    labels = [i["labels"][0]["name"] for i in github.issues.values()]
    assert labels == ["agent-task", "needs-owner"]
    assert agent_task.kind_of(github.issues[1]["body"]) == "ci-failure"


def test_broken_reader_fails_the_run_after_the_others(
    github: FakeGitHub, tmp_path: Path
) -> None:
    path = charter(tmp_path, signal("bad", 2), signal("feeds", 1))
    assert run_signals(path) == 2
    assert len(github.issues) == 1


def test_two_reverted_tries_go_to_the_owner(github: FakeGitHub, tmp_path: Path) -> None:
    body = agent_task.issue_body("improve:feeds", "outcome", "w", "e", "d")
    for _ in range(2):
        number = github.add_issue(body, ("improve", "improve-reverted"))
        github.issues[number]["state"] = "closed"
    assert run_signals(charter(tmp_path, signal("feeds", 1))) == 0
    new = github.issues[3]
    assert [x["name"] for x in new["labels"]] == ["needs-owner"]
    assert "reverted" in new["body"]


def test_no_charter_is_quiet(
    github: FakeGitHub, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "devkit.json"
    path.write_text("{}")
    assert run_signals(path) == 0
    assert run_signals(tmp_path / "missing.json") == 0
    assert capsys.readouterr().out == ""
    assert github.calls == []


def test_a_bad_charter_fails_before_any_signal_runs(
    github: FakeGitHub, tmp_path: Path
) -> None:
    bad = dict(signal("b", 1), route="nowhere")
    assert run_signals(charter(tmp_path, signal("a", 1), bad)) == 2
    assert github.issues == {}


def test_a_thread_signal_without_type_fails_the_charter(
    github: FakeGitHub, tmp_path: Path
) -> None:
    untyped = signal("b", 1)
    del untyped["type"]
    assert run_signals(charter(tmp_path, untyped)) == 2
    assert github.issues == {}


def test_a_footer_after_the_key_still_dedups(
    github: FakeGitHub, tmp_path: Path
) -> None:
    body = agent_task.issue_body("improve:feeds", "outcome", "w", "e", "d")
    github.add_issue(body + "\n---\n_Generated by a client_", ("improve",))
    assert run_signals(charter(tmp_path, signal("feeds", 1))) == 0
    assert len(github.issues) == 1
