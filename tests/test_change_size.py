import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import merge_gate
import pstack_usage
from test_pstack_usage import MERGE, Env

OTHER = MERGE.replace("/7/", "/6/")
CARRY = "Follow /d/skills/goal-check/brief.md.\nCarry-over:\n- none: nothing to teach"


PLAYBOOK = "/p/pstack/skills/poteto-mode/playbooks/feature.md"


def premerge(
    env: Env,
    pr: dict[str, int] | None = None,
    repo: str = "r",
    config: str | None = None,
    command: str = MERGE,
    commits: list[str] | None = None,
) -> str:
    """The hold on merging a PR that changes these files; None: GitHub is down.
    `commits`: the minute of each commit GitHub shows on the PR."""

    def gh(args: list[str], cwd: str) -> str:
        if pr is None:
            raise OSError
        if "/contents/" in args[1]:
            if config is None:
                raise subprocess.CalledProcessError(1, "gh")
            return config
        if "/commits" in args[1]:
            return json.dumps([f"2026-12-25T00:{t}Z" for t in commits or ["00:00"]])
        assert f"repos/o/{repo}/pulls/" in args[1]
        return json.dumps(list(pr.items()))

    merge_gate.run_gh = gh
    command = command.replace("o/r/", f"o/{repo}/")
    payload = env.payload(tool_name="Bash", tool_input={"command": command})
    return pstack_usage.run_premerge(payload, env.cache, env.records, env.devkit)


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
    assert rec["size"] == "light"


def test_a_large_pr_gets_the_full_chain(tmp_path: Path) -> None:
    env = change(tracked_env(tmp_path), "feature.py", 41)
    out, rec = env.run()
    assert out == "" and rec["size"] == "full"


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
    assert rec["size"] == "global" and "global" in rec["triggers"]


def test_a_repo_without_an_origin_branch_is_full(tmp_path: Path) -> None:
    env = tracked_env(tmp_path)
    git(env.cwd, "update-ref", "-d", "refs/remotes/origin/main")
    assert size(env) == "full: repo: no origin branch to measure against"


def test_merge_command_is_still_recognised(tmp_path: Path) -> None:
    env = change(tracked_env(tmp_path), "fix.py", 2).call("Bash", command=MERGE)
    _, rec = env.run()
    assert "pr_merged" in rec["triggers"]


def test_merging_does_not_drop_the_session_back_to_light(tmp_path: Path) -> None:
    env = change(tracked_env(tmp_path), "feature.py", 41)
    env.run()
    (env.cwd / "feature.py").unlink()
    env.call("Bash", command=MERGE)
    assert size(env) == "light: repo: no changes"
    _, rec = env.run()
    assert rec["size"] == "full"


def test_small_edits_in_two_repositories_are_not_light(tmp_path: Path) -> None:
    env = change(tracked_env(tmp_path), "fix.py", 5)
    other = tmp_path / "other"
    (other / ".git").mkdir(parents=True)
    env.call("Edit", file_path=str(other / "fix.py"))
    _, rec = env.run()
    assert rec["size"] == "full"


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
    assert rec["size"] == "full"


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


def devkit_env(tmp_path: Path) -> Any:
    env = tracked_env(tmp_path)
    (env.cwd / ".claude-plugin").mkdir()
    (env.cwd / ".claude-plugin" / "plugin.json").write_text('{"name": "devkit"}')
    return env


def test_a_global_merge_waits_for_interrogate(tmp_path: Path) -> None:
    env = change(devkit_env(tmp_path), "README.md", 1)
    env.call("Read", file_path=str(env.devkit / "skills/goal-check/SKILL.md"))
    reason = json.loads(premerge(env))["hookSpecificOutput"]["permissionDecisionReason"]
    assert "interrogate" in reason
    assert "interrogate" in premerge(env)


def test_interrogate_read_lets_a_global_merge_through(tmp_path: Path) -> None:
    env = change(devkit_env(tmp_path), "README.md", 1)
    env.call("Read", file_path=PLAYBOOK)
    env.call("Read", file_path=str(env.devkit / "skills/goal-check/SKILL.md"))
    skill = (
        env.cache / "x" / "pstack" / "0.15.48" / "skills" / "interrogate" / "SKILL.md"
    )
    skill.parent.mkdir(parents=True)
    skill.write_text("x")
    env.call("Read", file_path=str(skill))
    assert "goal-check" in premerge(env)  # loaded, but no subagent ran
    env.call("Agent", prompt=CARRY)
    assert premerge(env) == ""


def test_a_full_code_merge_waits_for_both_reviews(tmp_path: Path) -> None:
    env = change(tracked_env(tmp_path), "app.py", 60)
    env.call("Read", file_path=PLAYBOOK)
    assert "goal-check" in premerge(env) and "code-review" in premerge(env)
    env.call("Read", file_path=str(env.devkit / "skills/goal-check/SKILL.md"))
    env.call("Agent", prompt=CARRY)
    held = premerge(env)
    assert "code-review" in held and "goal-check" not in held
    env.call("Skill", skill="code-review")
    assert premerge(env) == ""


def test_a_full_prose_merge_needs_no_bug_review(tmp_path: Path) -> None:
    env = change(tracked_env(tmp_path), "article.md", 60)
    env.call("Read", file_path=PLAYBOOK)
    assert "code-review" not in premerge(env)
    env.call("Skill", skill="devkit:goal-check").call("Task", prompt=CARRY)
    assert premerge(env) == ""


def test_a_light_merge_is_not_held(tmp_path: Path) -> None:
    assert premerge(change(tracked_env(tmp_path), "fix.py", 2)) == ""


def reviewed(env: Env) -> Env:
    env.call("Read", file_path=PLAYBOOK)
    env.call("Read", file_path="/d/skills/goal-check/SKILL.md")
    return env.call("Agent", prompt=CARRY).call("Skill", skill="code-review")


def committed(tmp_path: Path) -> Env:
    """Work done in the shell, with no Edit call to see."""
    return Env(tmp_path).call("Bash", command="sed -i s/a/b/ x && git commit -am x")


# Found by interrogate on PR 110.
def test_the_pull_request_itself_is_measured(tmp_path: Path) -> None:
    assert premerge(committed(tmp_path / "1"), {"a.py": 2}) == ""
    held = premerge(committed(tmp_path / "2"), {"README.md": 4, "b.py": 300})
    assert "code-review" in held and "goal-check" in held
    prose = premerge(committed(tmp_path / "3"), {"a.md": 200})
    assert "goal-check" in prose and "code-review" not in prose
    assert "interrogate" in premerge(
        committed(tmp_path / "4"), {"a.md": 1}, "claude-devkit"
    )


def test_a_thread_that_only_merges_is_not_held(tmp_path: Path) -> None:
    env = Env(tmp_path).call("Bash", command=MERGE)
    assert premerge(env, {"a.py": 300}) == ""


def test_a_second_pull_request_needs_its_own_reviews(tmp_path: Path) -> None:
    env = reviewed(committed(tmp_path))
    assert premerge(env, {"a.py": 300}) == ""
    env.call("Bash", command=OTHER)
    assert premerge(env, {"a.py": 300}) == ""  # stacked work, already reviewed
    env.call("Bash", command="git commit -am more")
    assert "goal-check" in premerge(env, {"b.py": 300})
    assert premerge(reviewed(env), {"b.py": 300}) == ""


def tried(tmp_path: Path, command: str) -> Env:
    """Reviewed work, a merge call at minute 4 that ended with exit code 0, then
    a commit that may be for another pull request."""
    env = reviewed(committed(tmp_path)).call("Bash", command=command)
    return env.call("Bash", command="git commit -am article")


def test_a_refused_merge_does_not_ask_for_the_reviews_again(tmp_path: Path) -> None:
    for n, command in enumerate(
        (f"{MERGE} 2>&1 | tail -3", f"cd gone && {MERGE}; echo", "gh pr merge 7 -R o/r")
    ):
        env = tried(tmp_path / str(n), command)
        assert premerge(env, {"a.py": 300}) == "", command


def test_new_work_after_a_refused_merge_needs_new_reviews(tmp_path: Path) -> None:
    env = tried(tmp_path, f"{MERGE} 2>&1 | tail -3")
    for commits in (["01:00", "06:00"], ["05:30"], ["01:00"] * 100):
        assert "goal-check" in premerge(env, {"a.py": 300}, commits=commits)
    assert premerge(reviewed(env), {"a.py": 300}, commits=["06:00"]) == ""


def test_work_pushed_together_with_the_retry_needs_new_reviews(tmp_path: Path) -> None:
    env = tried(tmp_path, f"{MERGE} 2>&1 | tail -3")
    for first in ("git push", "git commit -am fix && git push"):
        retry = f"{first} && {MERGE}"
        assert "goal-check" in premerge(env, {"a.py": 300}, command=retry), retry


def test_a_refused_merge_does_not_cover_another_pull_request(tmp_path: Path) -> None:
    env = tried(tmp_path, f"{MERGE} 2>&1 | tail -3")
    assert "goal-check" in premerge(env, {"b.py": 300}, command=OTHER)


def test_a_merge_that_may_name_another_pull_request_counts(tmp_path: Path) -> None:
    for n, command in enumerate(
        (
            "gh pr merge --squash",
            "gh pr merge 7",
            f"{MERGE}; {OTHER}",
            f'{MERGE}; out="$({OTHER})"; echo "$out"',
        )
    ):
        env = tried(tmp_path / str(n), command)
        assert "goal-check" in premerge(env, {"a.py": 300}), command
        assert "goal-check" in premerge(env, {"a.py": 300}, command=command), command


def test_a_repository_with_its_own_code_review_skill_passes(tmp_path: Path) -> None:
    env = committed(tmp_path)
    (env.cwd / ".claude/skills/code-review").mkdir(parents=True)
    assert premerge(reviewed(env), {"a.py": 300}) == ""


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
    assert "global" not in rec["triggers"]


SETTINGS = "/d/skills/pstack-route/settings-text.md"


def test_text_later_sessions_follow_needs_its_own_reader(tmp_path: Path) -> None:
    env = reviewed(committed(tmp_path))
    changed = {".claude/skills/a/SKILL.md": 4}
    held = premerge(env, changed)
    assert "settings-text.md" in held and "code-review" not in held
    env.call("Read", file_path=SETTINGS)  # the author's own reading does not count
    assert "settings-text.md" in premerge(env, changed)
    env.call("Agent", prompt=f"Read {SETTINGS} and check the diff.")
    assert premerge(env, changed) == ""


def test_which_text_steers_sessions(tmp_path: Path) -> None:
    env = reviewed(committed(tmp_path))
    for path in ("CLAUDE.md", "app/AGENTS.md", ".claude/agents/a.md"):
        assert "settings-text.md" in premerge(env, {path: 1})
    for path in ("docs/a.md", "skills/a.md", ".claude/hooks/a.py"):
        assert "settings-text.md" not in premerge(env, {path: 1})
    assert "settings-text.md" in premerge(env, {"rules/a.md": 1}, "claude-devkit")
    assert "settings-text.md" in premerge(env, {"agents/a.md": 1}, "claude-devkit")


def test_settings_text_is_seen_without_github(tmp_path: Path) -> None:
    env = reviewed(change(tracked_env(tmp_path), ".claude/skills/a/SKILL.md", 3))
    assert "settings-text.md" in premerge(env)


def test_a_reader_must_come_after_the_last_edit(tmp_path: Path) -> None:
    rel = ".claude/skills/a/SKILL.md"
    env = reviewed(change(tracked_env(tmp_path), rel, 3))
    env.call("Agent", prompt=f"Read {SETTINGS} and check the diff.")
    assert premerge(env, {rel: 3}) == ""
    env.edit(rel).fail()
    assert premerge(env, {rel: 9}) == ""
    env.edit(rel)
    assert "settings-text.md" in premerge(env, {rel: 9})


def test_the_goal_check_is_not_also_the_settings_reader(tmp_path: Path) -> None:
    env = reviewed(committed(tmp_path))
    env.call("Agent", prompt=f"Read {SETTINGS} too.\n{CARRY}")
    assert "settings-text.md" in premerge(env, {"CLAUDE.md": 1})


def test_a_repository_names_its_own_settings_text(tmp_path: Path) -> None:
    env = reviewed(committed(tmp_path))
    env.call("Skill", skill="code-review")
    own = json.dumps({"settings_text": ["docs/rules.md"]})
    assert "settings-text.md" in premerge(env, {"docs/rules.md": 1}, config=own)
    assert premerge(env, {"docs/other.md": 90}, config=own) == ""
    assert premerge(env, {"docs/rules.md": 90}, config="[]") == ""


def test_shell_edits_count_when_github_is_down(tmp_path: Path) -> None:
    env = reviewed(change(tracked_env(tmp_path), "app/a.py", 90))
    env.call("Skill", skill="code-review")
    assert premerge(env) == ""
    (env.cwd / "CLAUDE.md").write_text("new\n")  # as a heredoc would
    assert "settings-text.md" in premerge(env)


def test_a_merge_waits_for_the_lessons_list(tmp_path: Path) -> None:
    env = committed(tmp_path).call("Skill", skill="goal-check")
    env.call("Agent", prompt="Check the result.")
    assert "Carry-over" in premerge(env, {"CLAUDE.md": 1})
    lessons = CARRY.split("\n", 1)[1]
    env.call("Agent", prompt="Report only what is missing.\n" + lessons)
    assert "brief.md" in premerge(env, {"a.py": 90})


def test_a_shell_edit_after_the_reader_needs_another(tmp_path: Path) -> None:
    env = reviewed(committed(tmp_path))
    changed = {"CLAUDE.md": 9}
    env.call("Agent", prompt=f"Read {SETTINGS} and check the diff.")
    env.call("Bash", command="grep -n rule CLAUDE.md 2>/dev/null > out.txt")
    assert premerge(env, changed) == ""
    env.call("Bash", command="cat >> .claude/skills/a/SKILL.md <<'X'\nmore\nX")
    assert "settings-text.md" in premerge(env, changed)


def test_an_edit_in_another_repository_keeps_the_reader(tmp_path: Path) -> None:
    env = reviewed(change(tracked_env(tmp_path), "CLAUDE.md", 3))
    git(env.cwd, "remote", "add", "origin", "https://github.com/o/other.git")
    env.call("Agent", prompt=f"Read {SETTINGS} and check the diff.")
    env.edit("CLAUDE.md")
    assert premerge(env, {"CLAUDE.md": 9}) == ""
    assert "settings-text.md" in premerge(env, {"CLAUDE.md": 9}, "other")


def test_a_merge_waits_for_a_playbook(tmp_path: Path) -> None:
    env = committed(tmp_path / "1").call("Skill", skill="devkit:goal-check")
    env.call("Agent", prompt=CARRY).call("Skill", skill="code-review")
    assert "playbook" in premerge(env, {"a.py": 300})
    assert premerge(env, {"a.py": 3}) == ""
    env.call("Read", file_path=PLAYBOOK)
    assert premerge(env, {"a.py": 300}) == ""


def test_what_a_repositorys_runbooks_make_needs_no_playbook(tmp_path: Path) -> None:
    env = committed(tmp_path).call("Skill", skill="devkit:goal-check")
    env.call("Agent", prompt=CARRY).call("Skill", skill="code-review")
    own = json.dumps({"runbook_files": ["sites/*/articles/*"]})
    article = {"sites/a/articles/x/article.md": 300}
    assert premerge(env, article, config=own) == ""
    assert "playbook" in premerge(env, article)
    assert "playbook" in premerge(env, {**article, "tooling/a.py": 9}, config=own)


def test_no_playbook_is_asked_where_pstack_is_missing(tmp_path: Path) -> None:
    env = committed(tmp_path).call("Skill", skill="devkit:goal-check")
    env.call("Agent", prompt=CARRY).call("Skill", skill="code-review")
    shutil.rmtree(env.cache)
    assert premerge(env, {"a.py": 300}) == ""


def test_a_synced_pstack_counts_as_installed(tmp_path: Path) -> None:
    env = committed(tmp_path).call("Skill", skill="devkit:goal-check")
    env.call("Agent", prompt=CARRY).call("Skill", skill="code-review")
    shutil.rmtree(env.cache)
    synced = tmp_path / "synced" / "a" / "pstack" / "skills" / "figure-it-out"
    synced.mkdir(parents=True)
    (synced / "SKILL.md").write_text("")
    assert "a pstack playbook" in premerge(env, {"a.py": 300})
    env.call("Read", file_path=str(synced / "SKILL.md"))
    assert premerge(env, {"a.py": 300}) == ""
