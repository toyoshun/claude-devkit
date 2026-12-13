"""Remove what Claude sessions left behind once nothing needs it.

    cleanup.py local [--root DIR]... [--apply]
    cleanup.py branches --repo OWNER/NAME [--apply]
    cleanup.py files DIR --keep FILE [--refs PATH]... [--days N] [--apply]

Every mode prints what it would remove (a dry run) unless --apply is given,
then one line per item left for the owner to decide, and the space freed.

- local: in each git repository under the roots (default ~/dev, two levels),
  prune stale worktree records, remove linked worktrees that are clean, idle
  for --idle-days (default 2, so a session still using one keeps it), whose
  branch has no open pull request and whose commits are all on the remote or
  are the head of the branch's closed pull request, and delete local branches
  that pass the same test. Then `uv cache prune` when uv is installed.
- branches: delete remote branches whose pull requests are all merged or
  closed and whose tip is still the last pull request's head, or whose commits
  are all in the default branch already. Any other branch is listed, never
  deleted.
- files: remove top-level entries of a shared folder whose newest file is
  older than --days, unless the keep file names them or a file under --refs
  mentions them as `project-files/<name>`.

Pull request state comes from `gh api`, matched by branch and head commit
(the way gh-poi finds squash-merged branches). Without gh, local mode removes
only what the remote already holds, and branches mode removes nothing.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import NamedTuple
from urllib.parse import quote

PR_PAGES = 5
SKIP_DIRS = {".git", "node_modules", ".venv"}
UV = "uv"
MENTION = re.compile(r"project-files/([A-Za-z0-9._-]+)")
CACHES = {
    "node_modules",
    ".venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
}
MIN_AGE_DAYS = 7


class Pr(NamedTuple):
    head: str
    sha: str
    open: bool
    base: str


class Report:
    def __init__(self, apply: bool) -> None:
        self.apply = apply
        self.freed = 0
        self.removed: list[str] = []
        self.ask: list[str] = []

    def remove(self, what: str, size: int = 0) -> None:
        self.freed += size
        self.removed.append(f"{what} ({human(size)})" if size else what)

    def show(self) -> str:
        verb = "removed" if self.apply else "would remove"
        lines = [f"{verb}: {item}" for item in self.removed]
        lines += [f"owner decides: {item}" for item in self.ask]
        done = "freed" if self.apply else "to free"
        lines.append(f"space {done}: {human(self.freed)}")
        return "\n".join(lines)


def human(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB"):
        if value < 1024:
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"


def walk_files(path: Path) -> list[Path]:
    if path.is_symlink() or not path.is_dir():
        return [path]
    return [Path(root) / name for root, _dirs, files in os.walk(path) for name in files]


def size_of(path: Path) -> int:
    total = 0
    for item in walk_files(path):
        try:
            total += item.lstat().st_size
        except OSError:
            continue
    return total


def newest_mtime(path: Path) -> float:
    newest = path.lstat().st_mtime
    for item in walk_files(path):
        try:
            newest = max(newest, item.lstat().st_mtime)
        except OSError:
            continue
    return newest


def run(args: list[str]) -> str | None:
    try:
        done = subprocess.run(  # noqa: S603
            args, capture_output=True, text=True, timeout=120, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def git(repo: Path, *args: str) -> str | None:
    return run(["git", "-C", str(repo), *args])


def pulls(repo: str) -> list[Pr] | None:
    """Every open and the newest closed pull requests, or None when gh fails."""
    jq = ".[] | [.head.ref, .head.sha, .state, .base.ref] | @tsv"
    out = run(
        [
            "gh",
            "api",
            f"repos/{repo}/pulls?state=open&per_page=100",
            "--paginate",
            "--jq",
            jq,
        ]
    )
    if out is None:
        return None
    found = [
        Pr(h, s, True, b) for h, s, _st, b in (x.split("\t") for x in out.splitlines())
    ]
    jq = "[.[] | {h: .head.ref, s: .head.sha, b: .base.ref}]"
    for page in range(1, PR_PAGES + 1):
        query = f"repos/{repo}/pulls?state=closed&per_page=100&page={page}"
        out = run(["gh", "api", query, "--jq", jq])
        if out is None:
            return None
        items = json.loads(out or "[]")
        found += [Pr(i["h"], i["s"], False, i["b"]) for i in items]
        if len(items) < 100:
            break
    return found


def github_repo(repo: Path) -> str | None:
    url = (git(repo, "remote", "get-url", "origin") or "").strip()
    match = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?$", url)
    return match.group(1) if match else None


def done_with(where: Path, ref: str, branch: str, prs: list[Pr] | None) -> str | None:
    """Why `ref` can go, or None while it may still hold work.

    Without pull request data nothing goes: an open PR could not be seen.
    """
    if prs is None or any(p.open and branch in (p.head, p.base) for p in prs):
        return None
    ahead = git(where, "rev-list", "--count", ref, "--not", "--remotes")
    if ahead is not None and ahead.strip() == "0":
        return "on the remote"
    tip = (git(where, "rev-parse", ref) or "").strip()
    closed = [p for p in prs if not p.open and p.head == branch]
    if branch and tip and any(p.sha == tip for p in closed):
        return "pull request closed"
    return None


def repositories(roots: list[Path]) -> list[Path]:
    found = []
    for root in roots:
        for pattern in ("*/.git", "*/*/.git"):
            found += [g.parent for g in sorted(root.glob(pattern)) if g.is_dir()]
    return found


def worktrees(repo: Path) -> list[tuple[Path, str]]:
    out = git(repo, "worktree", "list", "--porcelain") or ""
    items = []
    for block in out.strip().split("\n\n")[1:]:
        fields = dict(line.split(" ", 1) for line in block.splitlines() if " " in line)
        if "worktree" in fields and "prunable" not in fields:
            branch = fields.get("branch", "").removeprefix("refs/heads/")
            items.append((Path(fields["worktree"]), branch))
    return items


def inside(path: Path, here: Path) -> bool:
    path = path.resolve()
    return here == path or path in here.parents


def idle_days(worktree: Path) -> float:
    """Days since git last wrote the worktree's index (checkout, add, commit)."""
    index = (
        git(worktree, "rev-parse", "--path-format=absolute", "--git-path", "index")
        or ""
    ).strip()
    try:
        return (time.time() - Path(index).stat().st_mtime) / 86400
    except OSError:
        return 0.0


def clean_worktrees(
    repo: Path, prs: list[Pr] | None, idle: float, report: Report
) -> set[str]:
    """Remove finished worktrees; return the branches still checked out."""
    here = Path.cwd().resolve()
    in_use = set()
    for path, branch in worktrees(repo):
        if inside(path, here):
            in_use.add(branch)
            continue
        status = git(path, "status", "--porcelain", "--ignored")
        dirty = [
            x
            for x in (status or "").splitlines()
            if not (x.startswith("!! ") and x[3:].rstrip("/").split("/")[-1] in CACHES)
        ]
        if status is None or dirty:
            report.ask.append(f"worktree {path}: uncommitted changes or unreadable")
            in_use.add(branch)
            continue
        why = done_with(path, "HEAD", branch, prs)
        if why is None or idle_days(path) < idle:
            in_use.add(branch)
            continue
        report.remove(f"worktree {path} [{why}]", size_of(path))
        if report.apply and git(repo, "worktree", "remove", str(path)) is None:
            in_use.add(branch)
    return in_use


def clean_local(roots: list[Path], idle: float, report: Report) -> None:
    for repo in repositories(roots):
        if (
            git(
                repo, "worktree", "prune", "--dry-run", "-v", "--expire", "3.months.ago"
            )
            or ""
        ).strip():
            report.remove(f"{repo.name}: stale worktree records")
            if report.apply:
                git(repo, "worktree", "prune", "--expire", "3.months.ago")
        slug = github_repo(repo)
        prs = pulls(slug) if slug else None
        keep = clean_worktrees(repo, prs, idle, report)
        keep.add((git(repo, "symbolic-ref", "--short", "-q", "HEAD") or "").strip())
        origin = git(repo, "symbolic-ref", "--short", "-q", "refs/remotes/origin/HEAD")
        keep |= {(origin or "").strip().removeprefix("origin/"), "main", "master"}
        refs = git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads")
        for branch in (refs or "").split():
            why = None if branch in keep else done_with(repo, branch, branch, prs)
            if why is None:
                continue
            report.remove(f"{repo.name}: branch {branch} [{why}]")
            if report.apply:
                git(repo, "branch", "-D", branch)
    if UV and shutil.which(UV):
        report.remove("uv cache entries no project uses")
        if report.apply:
            run([UV, "cache", "prune"])


def in_default(repo: str, default: str, branch: str) -> bool:
    """True when every commit of `branch` is already in the default branch."""
    query = f"repos/{repo}/compare/{default}...{quote(branch, safe='')}"
    out = run(["gh", "api", query, "--jq", ".ahead_by"])
    return out is not None and out.strip() == "0"


def age_days(repo: str, sha: str) -> float:
    out = run(
        ["gh", "api", f"repos/{repo}/commits/{sha}", "--jq", ".commit.committer.date"]
    )
    try:
        stamp = time.mktime(time.strptime((out or "").strip(), "%Y-%m-%dT%H:%M:%SZ"))
    except ValueError:
        return 0.0
    return (time.time() - stamp + time.timezone) / 86400


def clean_branches(repo: str, report: Report) -> int:
    prs = pulls(repo)
    default = run(["gh", "api", f"repos/{repo}", "--jq", ".default_branch"])
    jq = ".[] | [.name, .commit.sha, .protected] | @tsv"
    query = f"repos/{repo}/branches?per_page=100"
    listing = run(["gh", "api", query, "--paginate", "--jq", jq])
    if prs is None or default is None or listing is None:
        print("gh api failed; nothing removed", file=sys.stderr)
        return 1
    for line in listing.splitlines():
        name, sha, protected = line.split("\t")
        if name == default.strip() or protected == "true":
            continue
        own = [p for p in prs if p.head == name]
        if any(p.open and name in (p.head, p.base) for p in prs):
            continue
        if age_days(repo, sha) < MIN_AGE_DAYS:
            continue
        if own and own[0].sha == sha:
            why = "pull request closed"
        elif in_default(repo, default.strip(), name):
            why = "already in the default branch"
        else:
            late = "commits after its PR closed" if own else "no pull request"
            report.ask.append(f"{repo} branch {name}: {late}")
            continue
        report.remove(f"{repo} branch {name} [{why}]")
        if report.apply:
            ref = f"repos/{repo}/git/refs/heads/{name}"
            run(["gh", "api", "-X", "DELETE", ref])
    return 0


def keep_patterns(keep: Path) -> list[str]:
    if not keep.is_file():
        return []
    lines = keep.read_text("utf-8").splitlines()
    return [s.strip("/") for s in (x.split("#", 1)[0].strip() for x in lines) if s]


def mentioned(refs: list[Path]) -> set[str]:
    names: set[str] = set()
    for ref in refs:
        for path in walk_files(ref):
            if SKIP_DIRS & set(path.parts):
                continue
            try:
                names.update(MENTION.findall(path.read_text("utf-8", errors="ignore")))
            except OSError:
                continue
    return names


def clean_files(
    folder: Path, keep: Path, refs: list[Path], days: float, report: Report
) -> None:
    if not folder.is_dir():
        return
    patterns = keep_patterns(keep)
    used = mentioned(refs)
    cutoff = time.time() - days * 86400
    for entry in sorted(folder.iterdir()):
        name = entry.name
        if name.startswith(".") or name in used:
            continue
        if any(fnmatch.fnmatch(name, p.split("/", 1)[0]) for p in patterns):
            continue
        if newest_mtime(entry) > cutoff:
            continue
        report.remove(str(entry), size_of(entry))
        if report.apply:
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry, ignore_errors=True)
            else:
                entry.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Remove what sessions left behind.")
    sub = parser.add_subparsers(dest="mode", required=True)
    local = sub.add_parser("local")
    local.add_argument("--root", action="append", type=Path)
    local.add_argument("--idle-days", type=float, default=2)
    branches = sub.add_parser("branches")
    branches.add_argument("--repo", required=True)
    files = sub.add_parser("files")
    files.add_argument("folder", type=Path)
    files.add_argument("--keep", type=Path, required=True)
    files.add_argument("--refs", action="append", type=Path, default=[])
    files.add_argument("--days", type=float, default=30)
    for mode in (local, branches, files):
        mode.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    report = Report(args.apply)
    status = 0
    if args.mode == "local":
        clean_local(args.root or [Path.home() / "dev"], args.idle_days, report)
    elif args.mode == "branches":
        status = clean_branches(args.repo, report)
    else:
        clean_files(args.folder, args.keep, args.refs, args.days, report)
    print(report.show())
    return status


if __name__ == "__main__":
    sys.exit(main())
