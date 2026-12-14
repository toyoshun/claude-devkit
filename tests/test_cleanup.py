import os
import subprocess
import time
from pathlib import Path

import cleanup
import pytest


def sh(cwd: Path, *args: str) -> str:
    return subprocess.run(
        args, cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def commit(repo: Path, name: str) -> str:
    (repo / name).write_text(name)
    sh(repo, "git", "add", name)
    sh(repo, "git", "commit", "-qm", name)
    return sh(repo, "git", "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for key, value in {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(cleanup, "UV", "")
    origin = tmp_path / "origin.git"
    sh(tmp_path, "git", "init", "-q", "--bare", "-b", "main", str(origin))
    root = tmp_path / "dev"
    root.mkdir()
    clone = root / "app"
    sh(root, "git", "clone", "-q", str(origin), "app")
    sh(clone, "git", "checkout", "-qb", "main")
    commit(clone, "base")
    sh(clone, "git", "push", "-q", "origin", "main")
    monkeypatch.chdir(clone)
    return clone


def worktree(repo: Path, branch: str) -> Path:
    path = repo.parent / branch
    sh(repo, "git", "worktree", "add", "-q", "-b", branch, str(path))
    return path


def test_local_removes_only_finished_work(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pushed = worktree(repo, "pushed")
    commit(pushed, "p")
    sh(pushed, "git", "push", "-q", "origin", "pushed")
    unpushed = worktree(repo, "unpushed")
    commit(unpushed, "u")
    dirty = worktree(repo, "dirty")
    (dirty / "scratch.txt").write_text("x")
    squashed = worktree(repo, "squashed")
    tip = commit(squashed, "s")
    opened = worktree(repo, "opened")
    sh(opened, "git", "push", "-q", "origin", "opened")
    prs = [
        cleanup.Pr("squashed", tip, False, "main"),
        cleanup.Pr("opened", "x", True, "main"),
    ]
    monkeypatch.setattr(cleanup, "github_repo", lambda _repo: "o/app")
    monkeypatch.setattr(cleanup, "pulls", lambda _slug: prs)

    report = cleanup.Report(apply=True)
    cleanup.clean_local([repo.parent], 0, report)

    assert not pushed.exists()
    assert not squashed.exists()
    assert unpushed.exists() and dirty.exists() and opened.exists()
    branches = sh(repo, "git", "branch", "--format=%(refname:short)").split()
    assert sorted(branches) == ["dirty", "main", "opened", "unpushed"]
    assert any("dirty" in line for line in report.ask)
    assert report.freed > 0


def test_local_without_pull_requests_removes_nothing(repo: Path) -> None:
    pushed = worktree(repo, "pushed")
    sh(pushed, "git", "push", "-q", "origin", "pushed")

    report = cleanup.Report(apply=True)
    cleanup.clean_local([repo.parent], 0, report)

    assert pushed.exists()


def test_local_keeps_ignored_files_but_not_caches(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (repo / ".gitignore").write_text(".env\nnode_modules/\n")
    sh(repo, "git", "add", ".gitignore")
    sh(repo, "git", "commit", "-qm", "ignore")
    sh(repo, "git", "push", "-q", "origin", "main")
    secret = worktree(repo, "secret")
    (secret / ".env").write_text("x")
    cache = worktree(repo, "cache")
    (cache / "node_modules").mkdir()
    (cache / "node_modules" / "a.js").write_text("x")
    for path in (secret, cache):
        sh(path, "git", "push", "-q", "origin", path.name)
    monkeypatch.setattr(cleanup, "github_repo", lambda _repo: "o/app")
    monkeypatch.setattr(cleanup, "pulls", lambda _slug: [])

    report = cleanup.Report(apply=True)
    cleanup.clean_local([repo.parent], 0, report)

    assert secret.exists() and not cache.exists()


def test_local_dry_run_changes_nothing(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cleanup, "github_repo", lambda _repo: "o/app")
    monkeypatch.setattr(cleanup, "pulls", lambda _slug: [])
    pushed = worktree(repo, "pushed")
    sh(pushed, "git", "push", "-q", "origin", "pushed")

    report = cleanup.Report(apply=False)
    cleanup.clean_local([repo.parent], 0, report)

    assert pushed.exists()
    assert any("pushed" in line for line in report.removed)
    assert report.show().startswith("would remove:")


def test_files_keeps_named_mentioned_and_recent(tmp_path: Path) -> None:
    shared = tmp_path / "shared"
    for name in ("old", "kept", "cited", "fresh", ".hidden"):
        (shared / name).mkdir(parents=True)
        (shared / name / "f.md").write_text(name)
    month_ago = time.time() - 40 * 86400
    for name in ("old", "kept", "cited", ".hidden"):
        for path in (shared / name, shared / name / "f.md"):
            os.utime(path, (month_ago, month_ago))
    keep = tmp_path / "keep"
    keep.write_text("kept/sub  # owner's\n")
    refs = tmp_path / "docs"
    refs.mkdir()
    (refs / "a.md").write_text("see /mnt/project-files/cited/f.md")

    report = cleanup.Report(apply=True)
    cleanup.clean_files(shared, keep, [refs], 30, report)

    assert sorted(p.name for p in shared.iterdir()) == [
        ".hidden",
        "cited",
        "fresh",
        "kept",
    ]
    assert report.removed == [f"{shared / 'old'} (3 B)"]


def test_local_keeps_a_worktree_in_use(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cleanup, "github_repo", lambda _repo: "o/app")
    monkeypatch.setattr(cleanup, "pulls", lambda _slug: [])
    pushed = worktree(repo, "pushed")
    sh(pushed, "git", "push", "-q", "origin", "pushed")

    report = cleanup.Report(apply=True)
    cleanup.clean_local([repo.parent], 2, report)

    assert pushed.exists()


def test_age_days_is_exact_under_daylight_saving_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TZ", "America/Los_Angeles")
    time.tzset()
    try:
        monkeypatch.setattr(cleanup, "run", lambda _args: "2026-07-01T00:00:00Z")
        monkeypatch.setattr(time, "time", lambda: 1782864000.0 + 86400)
        assert cleanup.age_days("o/app", "abc") == 1.0
    finally:
        monkeypatch.undo()
        time.tzset()
