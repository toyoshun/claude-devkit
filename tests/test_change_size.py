import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pstack_usage
from test_pstack_usage import MERGE, Env, premerge


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def tracked_env(tmp_path: Path) -> Env:
    env = Env(tmp_path)
    shutil.rmtree(env.cwd / ".git")
    git(env.cwd, "init", "-q", "-b", "main")
    (env.cwd / "app.py").write_text("".join(f"line {n}\n" for n in range(100)))
    git(env.cwd, "add", "app.py")
    git(env.cwd, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
    git(env.cwd, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(env.cwd, "checkout", "-qb", "work")
    return env


def change(env: Env, rel: str, lines: int) -> Env:
    path = env.cwd / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"new {n}\n" for n in range(lines)))
    return env.edit(rel).call("mcp__github__create_pull_request")


def size(env: Env) -> str:
    result = pstack_usage.repo_size(env.cwd)
    return f"{result.tier}: {result.reason}"


def test_a_small_pr_finishes_without_the_chain(tmp_path: Path) -> None:
    env = change(tracked_env(tmp_path), "fix.py", 5)
    out, rec = env.run()
    assert out == ""
    assert rec["size"] == "light" and rec["missing"] == []
    assert premerge(env) == ""


def test_a_large_pr_gets_the_full_chain(tmp_path: Path) -> None:
    env = change(tracked_env(tmp_path), "feature.py", 41)
    out, rec = env.run()
    assert rec["size"] == "full"
    assert "goal-check" in rec["missing"] and "pstack" in rec["missing"]
    assert (
        "goal-check"
        in json.loads(premerge(env))["hookSpecificOutput"]["permissionDecisionReason"]
    )


def test_more_than_three_files_is_full(tmp_path: Path) -> None:
    env = tracked_env(tmp_path)
    for n in range(4):
        change(env, f"f{n}.py", 1)
    assert size(env) == "full: repo: 4 files, 4 changed lines"


def test_committed_and_uncommitted_lines_both_count(tmp_path: Path) -> None:
    env = change(tracked_env(tmp_path), "fix.py", 30)
    git(env.cwd, "add", "fix.py")
    git(env.cwd, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "c")
    assert size(env).startswith("light")
    with (env.cwd / "app.py").open("a") as f:
        f.write("more\n" * 11)
    assert size(env) == "full: repo: 2 files, 41 changed lines"


def test_lockfile_lines_do_not_count(tmp_path: Path) -> None:
    env = change(tracked_env(tmp_path), "uv.lock", 300)
    change(env, "pyproject.toml", 2)
    assert size(env) == "light: repo: 2 files, 2 changed lines"


def test_a_one_line_change_to_session_or_ci_setup_is_full(tmp_path: Path) -> None:
    for rel in (".github/workflows/ci.yml", "CLAUDE.md", ".claude/devkit.json"):
        env = change(tracked_env(tmp_path / rel), rel, 1)
        assert size(env) == f"full: repo: {rel} steers sessions or CI"


def test_any_change_to_claude_devkit_is_global(tmp_path: Path) -> None:
    env = tracked_env(tmp_path)
    assert size(env) == "light: repo: no changes"
    (env.cwd / ".claude-plugin").mkdir()
    (env.cwd / ".claude-plugin" / "plugin.json").write_text('{"name": "devkit"}')
    change(env, "README.md", 1)
    _, rec = env.run()
    assert rec["size"] == "global" and "goal-check" in rec["missing"]
    assert "interrogate" in rec["missing"]


def test_a_repo_without_an_origin_branch_is_full(tmp_path: Path) -> None:
    env = tracked_env(tmp_path)
    git(env.cwd, "update-ref", "-d", "refs/remotes/origin/main")
    assert size(env) == "full: repo: no origin branch to measure against"


def test_repo_rules_still_apply_to_a_small_change(tmp_path: Path) -> None:
    env = tracked_env(tmp_path)
    rule = {"edited": "content/*.md", "skill": "review", "message": "Review it."}
    config = env.cwd / ".claude" / "devkit.json"
    config.write_text(json.dumps({"usage_rules": [rule]}))
    git(env.cwd, "add", "-f", str(config))
    git(env.cwd, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "c")
    git(env.cwd, "update-ref", "refs/remotes/origin/main", "HEAD")
    change(env, "content/a.md", 3)
    out, rec = env.run()
    assert rec["size"] == "light" and rec["missing"] == ["repo:review"]
    assert "Review it." in json.loads(out)["reason"]


def test_merge_command_is_still_recognised(tmp_path: Path) -> None:
    env = change(tracked_env(tmp_path), "fix.py", 2).call("Bash", command=MERGE)
    _, rec = env.run()
    assert "pr_merged" in rec["triggers"] and rec["missing"] == []


def test_merging_does_not_drop_the_session_back_to_light(tmp_path: Path) -> None:
    env = change(tracked_env(tmp_path), "feature.py", 41)
    env.run()
    (env.cwd / "feature.py").unlink()
    env.call("Bash", command=MERGE)
    assert size(env) == "light: repo: no changes"
    _, rec = env.run()
    assert rec["size"] == "full" and "goal-check" in rec["missing"]


def test_small_edits_in_two_repositories_are_not_light(tmp_path: Path) -> None:
    env = change(tracked_env(tmp_path), "fix.py", 5)
    other = tmp_path / "other"
    (other / ".git").mkdir(parents=True)
    env.call("Edit", file_path=str(other / "fix.py"))
    _, rec = env.run()
    assert rec["size"] == "full" and "pstack" in rec["missing"]


def test_a_worktree_is_the_same_repository(tmp_path: Path) -> None:
    env = change(tracked_env(tmp_path), "fix.py", 5)
    tree = tmp_path / "tree"
    git(env.cwd, "worktree", "add", "-q", str(tree), "-b", "side")
    env.call("Edit", file_path=str(tree / "app.py"))
    _, rec = env.run()
    assert rec["size"] == "light"


def test_changes_in_no_measurable_repo_get_the_full_chain(tmp_path: Path) -> None:
    env = Env(tmp_path).call("Bash", command="cd /elsewhere && git commit -qm x")
    _, rec = env.run(cwd=tmp_path)
    assert rec["size"] == "full" and rec["missing"] == ["pstack"]


def test_read_only_session_outside_a_repo_stays_light(tmp_path: Path) -> None:
    env = Env(tmp_path).call("Read", file_path="/etc/hosts")
    _, rec = env.run(cwd=tmp_path)
    assert rec["size"] == "light"


def test_a_large_untracked_file_counts_as_over_the_limit(tmp_path: Path) -> None:
    env = tracked_env(tmp_path)
    (env.cwd / "render.mp3").write_bytes(b"x" * 10_000)
    assert size(env) == "full: repo: 1 files, 41 changed lines"


def test_size_command_outside_a_repo(tmp_path: Path, capsys: Any) -> None:
    pstack_usage.main(["pstack_usage.py", "size", str(tmp_path)])
    assert capsys.readouterr().out == "not a git repository\n"


def own_review(env: Env) -> Env:
    config = {"own_review": ["content/*"]}
    (env.cwd / ".claude" / "devkit.json").write_text(json.dumps(config))
    git(env.cwd, "add", ".claude/devkit.json")
    git(env.cwd, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "cfg")
    git(env.cwd, "update-ref", "refs/remotes/origin/main", "HEAD")
    return env


def test_a_change_under_the_repos_own_review_skips_goal_check(tmp_path: Path) -> None:
    env = change(own_review(tracked_env(tmp_path)), "content/a/article.md", 80)
    _, rec = env.run()
    assert rec["size"] == "full"
    assert "goal-check" not in rec["missing"]
    assert premerge(env) == ""


def test_a_change_partly_outside_the_own_review_still_needs_goal_check(
    tmp_path: Path,
) -> None:
    env = change(own_review(tracked_env(tmp_path)), "content/a/article.md", 80)
    change(env, "tooling/x.py", 5)
    _, rec = env.run()
    assert "goal-check" in rec["missing"]
    assert "goal-check" in premerge(env)


def devkit_env(tmp_path: Path) -> Any:
    env = tracked_env(tmp_path)
    (env.cwd / ".claude-plugin").mkdir()
    (env.cwd / ".claude-plugin" / "plugin.json").write_text('{"name": "devkit"}')
    return env


def test_a_global_merge_waits_once_for_interrogate(tmp_path: Path) -> None:
    env = change(devkit_env(tmp_path), "README.md", 1)
    env.call("Read", file_path=str(env.devkit / "skills/goal-check/SKILL.md"))
    reason = json.loads(premerge(env))["hookSpecificOutput"]["permissionDecisionReason"]
    assert "interrogate" in reason
    assert premerge(env) == ""


def test_interrogate_read_lets_a_global_merge_through(tmp_path: Path) -> None:
    env = change(devkit_env(tmp_path), "README.md", 1)
    env.call("Read", file_path=str(env.devkit / "skills/goal-check/SKILL.md"))
    skill = (
        env.cache / "x" / "pstack" / "0.15.48" / "skills" / "interrogate" / "SKILL.md"
    )
    skill.parent.mkdir(parents=True)
    skill.write_text("x")
    env.call("Read", file_path=str(skill))
    assert premerge(env) == ""


def test_a_dirty_devkit_checkout_does_not_make_other_work_global(
    tmp_path: Path,
) -> None:
    env = devkit_env(tmp_path)
    (env.cwd / "stray.txt").write_text("x\n")
    other = tmp_path / "other"
    other.mkdir()
    git(other, "init", "-q")
    env.call("Write", file_path=str(other / "a.py"), content="x")
    env.call("mcp__github__create_pull_request")
    _, rec = env.run()
    assert "interrogate" not in rec["missing"]
