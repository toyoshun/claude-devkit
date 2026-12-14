import json
import subprocess
import time
from pathlib import Path
from typing import Any

import pstack_usage
import pytest

SKILLS = ("poteto-mode", "no-comments", "unslop", "reflect")
FEATURE = "/p/skills/poteto-mode/playbooks/feature.md"


class Env:
    def __init__(self, tmp_path: Path) -> None:
        self.cwd = tmp_path / "repo"
        (self.cwd / ".git").mkdir(parents=True)
        (self.cwd / ".claude" / "skills" / "affiliate-weekly").mkdir(parents=True)
        self.devkit = tmp_path / "devkit"
        for name in ("pstack-route", "goal-check"):
            (self.devkit / "skills" / name).mkdir(parents=True)
        self.cache = tmp_path / "cache"
        for old, version in (("9", "0.9.0"), ("15", "0.15.48")):
            for name in SKILLS:
                skill = self.cache / "x" / "pstack" / version / "skills" / name
                skill.mkdir(parents=True)
                (skill / "SKILL.md").write_text(old)
        self.records = tmp_path / "records"
        self.transcript = tmp_path / "s.jsonl"
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.failed: set[int] = set()
        self.model = "claude-opus-5-5"

    def call(self, name: str, **tool_input: Any) -> "Env":
        self.calls.append((name, tool_input))
        return self

    def fail(self) -> "Env":
        self.failed.add(len(self.calls) - 1)
        return self

    def write(
        self,
        path: Path,
        calls: list[tuple[str, dict[str, Any]]],
        failed: frozenset[int] = frozenset(),
    ) -> None:
        lines = ["not json"]
        for n, (name, tool_input) in enumerate(calls):
            use = {"type": "tool_use", "id": f"t{n}", "name": name, "input": tool_input}
            result: dict[str, Any] = {"type": "tool_result", "tool_use_id": f"t{n}"}
            if n in failed:
                result["is_error"] = True
            message = {"model": self.model, "content": [use]}
            lines.append(json.dumps({"message": message}))
            lines.append(json.dumps({"message": {"content": [result]}}))
        path.write_text("\n".join(lines))

    def payload(self, **fields: Any) -> str:
        self.write(self.transcript, self.calls, frozenset(self.failed))
        return json.dumps(
            {
                "session_id": "s",
                "transcript_path": str(self.transcript),
                "cwd": str(self.cwd),
                **fields,
            }
        )

    def run(
        self, active: bool = False, cwd: Path | None = None
    ) -> tuple[str, dict[str, Any]]:
        payload = self.payload(cwd=str(cwd or self.cwd), stop_hook_active=active)
        out = pstack_usage.run_hook(payload, self.cache, self.records, self.devkit)
        return out, self.record()

    def record(self) -> dict[str, Any]:
        data: dict[str, Any] = json.loads((self.records / "s.json").read_text())
        return data

    def edit(self, rel: str = "tooling/x.py") -> "Env":
        return self.call("Edit", file_path=str(self.cwd / rel))


def test_edit_without_pstack_blocks_with_route_message(tmp_path: Path) -> None:
    env = Env(tmp_path).edit()
    out, rec = env.run()
    assert json.loads(out)["decision"] == "block"
    reason = json.loads(out)["reason"]
    assert f"{env.devkit}/skills/pstack-route/SKILL.md" in reason
    assert rec["missing"] == ["pstack"]
    assert rec["triggers"] == ["changed", "code"]


def test_read_only_session_never_blocks(tmp_path: Path) -> None:
    env = Env(tmp_path).call("Read", file_path="/etc/hosts")
    env.call("Edit", file_path="/elsewhere/x.py")
    out, rec = env.run()
    assert out == ""
    assert rec["triggers"] == [] and rec["missing"] == []


def test_each_way_of_reading_poteto_mode_is_recorded(tmp_path: Path) -> None:
    reads = (
        ("Read", {"file_path": "/p/pstack/0.15.48/skills/poteto-mode/SKILL.md"}),
        ("Skill", {"skill": "poteto-mode-auto"}),
        ("Skill", {"skill": "pstack:poteto-mode"}),
        ("Bash", {"command": "cat /p/skills/poteto-mode/playbooks/feature.md"}),
    )
    for i, (name, tool_input) in enumerate(reads):
        env = Env(tmp_path / str(i)).edit().call(name, **tool_input)
        out, rec = env.run()
        assert rec["skills"] == ["poteto-mode"]
        assert rec["playbooks"] == (["feature"] if name == "Bash" else [])
        assert rec["missing"] == ([] if name == "Bash" else ["pstack"])


def test_chain_steps_alone_are_not_an_entry(tmp_path: Path) -> None:
    env = Env(tmp_path).edit().call("Skill", skill="devkit:goal-check")
    env.call("Read", file_path="/p/skills/poteto-mode/playbooks/opening-a-pr.md")
    env.call("Skill", skill="pstack:unslop")
    out, rec = env.run()
    assert json.loads(out)["decision"] == "block"
    assert rec["missing"][0] == "pstack"


def test_an_entry_skill_from_the_table_counts(tmp_path: Path) -> None:
    env = Env(tmp_path).edit().call("Skill", skill="pstack:figure-it-out")
    skill = env.cache / "x" / "pstack" / "0.15.48" / "skills" / "figure-it-out"
    skill.mkdir()
    (skill / "SKILL.md").write_text("f")
    _, rec = env.run()
    assert "pstack" not in rec["missing"]


def research(env: Env, n: int) -> Env:
    for i in range(n):
        env.call("WebFetch", url=f"https://example.com/{i}")
    return env


def test_busy_research_without_an_entry_blocks_once(tmp_path: Path) -> None:
    env = research(Env(tmp_path), pstack_usage.BUSY_CALLS)
    out, rec = env.run()
    assert json.loads(out)["decision"] == "block"
    assert "pstack-route/SKILL.md" in json.loads(out)["reason"]
    assert rec["missing"] == ["pstack"] and rec["triggers"] == []
    assert rec["calls"] == pstack_usage.BUSY_CALLS
    assert env.run()[0] == ""


def test_short_read_only_work_and_bookkeeping_never_block(tmp_path: Path) -> None:
    env = research(Env(tmp_path), pstack_usage.BUSY_CALLS - 1)
    for name in ("mcp__hearthbot__post_message", "mcp__memory__memory_list"):
        env.call(name).call(name)
    env.call("TodoWrite").call("ToolSearch").call("Skill", skill="x")
    out, rec = env.run()
    assert out == "" and rec["calls"] == pstack_usage.BUSY_CALLS - 1


def test_research_with_an_investigation_entry_passes(tmp_path: Path) -> None:
    env = research(Env(tmp_path), 30)
    env.call("Read", file_path="/p/skills/poteto-mode/playbooks/investigation.md")
    out, rec = env.run()
    assert out == "" and rec["missing"] == []


def test_a_repo_entry_skill_clears_busy_work(tmp_path: Path) -> None:
    env = research(Env(tmp_path), 30)
    env.call("Read", file_path=".claude/skills/affiliate-weekly/SKILL.md")
    out, _ = env.run()
    assert out == ""


def test_a_light_change_with_many_calls_does_not_ask(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    env = research(Env(tmp_path), 30)
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t"]
    (root / "a.py").write_text("x = 1\n")
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "a"], check=True)
    subprocess.run([*git, "update-ref", "refs/remotes/origin/main", "HEAD"], check=True)
    (root / "a.py").write_text("x = 2\n")
    env.edit("a.py")
    out, rec = env.run()
    assert out == "" and rec["size"] == "light"


def test_subagent_calls_do_not_count_as_busy(tmp_path: Path) -> None:
    env = Env(tmp_path)
    subs = env.transcript.with_suffix("") / "subagents"
    subs.mkdir(parents=True)
    env.write(subs / "a.jsonl", [("WebFetch", {"url": "u"})] * 40)
    out, rec = env.call("Agent", prompt="p").run()
    assert out == "" and rec["calls"] == 1


def test_project_skill_and_prose_trigger(tmp_path: Path) -> None:
    env = Env(tmp_path).edit("content/a/article.md")
    env.call("Read", file_path=".claude/skills/affiliate-weekly/SKILL.md")
    env.call("Read", file_path=".claude/skills/unknown/SKILL.md")
    _, rec = env.run()
    assert rec["project_skills"] == ["affiliate-weekly"]
    assert rec["skills"] == [] and rec["triggers"] == ["changed", "prose"]


def test_md_edit_asks_for_unslop_when_a_pr_opens(tmp_path: Path) -> None:
    env = Env(tmp_path).edit("docs/a.md").call("mcp__github__create_pull_request")
    env.call("Read", file_path=FEATURE)
    _, rec = env.run()
    assert "unslop" in rec["missing"] and "no-comments" not in rec["missing"]


def test_devkit_own_skill_is_recorded_as_project_skill(tmp_path: Path) -> None:
    env = Env(tmp_path).edit()
    env.call("Read", file_path="/h/.claude/skills/devkit/skills/pstack-route/SKILL.md")
    env.call("Skill", skill="devkit:pstack-route")
    _, rec = env.run()
    assert rec["project_skills"] == ["pstack-route"]


def test_edit_outside_a_git_repo_is_ignored(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.call("Edit", file_path=str(tmp_path / "plain" / "x.py"))
    out, rec = env.run()
    assert out == "" and rec["triggers"] == []


def test_edit_under_dot_claude_is_ignored(tmp_path: Path, monkeypatch: Any) -> None:
    home = tmp_path / "home"
    (home / ".claude" / ".git").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: home)
    env = Env(tmp_path).call("Edit", file_path=str(home / ".claude" / "x.py"))
    out, rec = env.run()
    assert out == "" and rec["triggers"] == []


def test_cwd_outside_repo_still_sees_repo_of_edited_file(tmp_path: Path) -> None:
    env = Env(tmp_path).edit()
    env.call("Read", file_path="/r/.claude/skills/affiliate-weekly/SKILL.md")
    _, rec = env.run(cwd=tmp_path)
    assert rec["triggers"] == ["changed", "code"]
    assert rec["project_skills"] == ["affiliate-weekly"]


def test_pr_opened_blocks_once_per_missing_key(tmp_path: Path) -> None:
    env = Env(tmp_path).edit().call("mcp__github__create_pull_request")
    env.call("Read", file_path=FEATURE)
    out, rec = env.run()
    reason = json.loads(out)["reason"]
    assert rec["missing"] == ["goal-check", "no-comments"]
    assert "0.15.48/skills/no-comments/SKILL.md" in reason
    assert "devkit/skills/goal-check/SKILL.md" in reason
    assert "0.9.0" not in reason
    assert rec["warned"] == rec["missing"]
    out2, rec2 = env.run()
    assert out2 == "" and rec2["missing"] == rec["missing"]


def test_goal_check_counts_from_the_skill_tool_or_a_read(tmp_path: Path) -> None:
    for i, (name, tool_input) in enumerate(
        [
            ("Skill", {"skill": "devkit:goal-check"}),
            ("Read", {"file_path": "/d/skills/goal-check/SKILL.md"}),
        ]
    ):
        env = Env(tmp_path / str(i)).edit().call("mcp__github__create_pull_request")
        env.call(name, **tool_input)
        assert "goal-check" not in env.run()[1]["missing"]


def test_stop_hook_active_never_blocks_and_does_not_mark_warned(
    tmp_path: Path,
) -> None:
    env = Env(tmp_path).edit()
    out, rec = env.run(active=True)
    assert out == "" and rec["warned"] == []
    assert json.loads(env.run()[0])["decision"] == "block"


def test_subagent_reads_count(tmp_path: Path) -> None:
    env = Env(tmp_path).edit().call("mcp__x__merge_pull_request")
    subs = tmp_path / "s" / "subagents"
    subs.mkdir(parents=True)
    env.write(
        subs / "a.jsonl",
        [
            ("Read", {"file_path": "/p/skills/poteto-mode/playbooks/babysit.md"}),
            ("Read", {"file_path": "/p/skills/reflect/SKILL.md"}),
        ],
    )
    _, rec = env.run()
    assert rec["playbooks"] == ["babysit"]
    assert rec["skills"] == ["poteto-mode", "reflect"]
    assert rec["missing"] == []


def test_report_lists_newest_first(tmp_path: Path) -> None:
    env = Env(tmp_path).edit()
    env.run()
    (env.records / "old.json").write_text(
        json.dumps({"updated": "2020-01-02T03:04:05Z", "branch": "old"})
    )
    lines = pstack_usage.report(env.records).splitlines()
    assert lines[0].split()[0] == "updated"
    assert "pstack" in lines[1] and lines[2].startswith("2020-01-02 03:04  old")


def test_record_dir_prefers_env(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setenv("PSTACK_USAGE_DIR", str(tmp_path))
    assert pstack_usage.record_dir() == tmp_path


def test_route_picked_project_skill_clears_pstack(tmp_path: Path) -> None:
    env = Env(tmp_path).edit().call("Skill", skill="devkit:pstack-route")
    env.call("Read", file_path=".claude/skills/affiliate-weekly/SKILL.md")
    out, rec = env.run()
    assert out == "" and rec["missing"] == []


def test_reading_only_the_router_does_not_clear_pstack(tmp_path: Path) -> None:
    env = Env(tmp_path).edit().call("Skill", skill="devkit:pstack-route")
    out, rec = env.run()
    assert json.loads(out)["decision"] == "block"
    assert rec["missing"] == ["pstack"]


def test_chain_skills_alone_are_not_an_entry(tmp_path: Path) -> None:
    env = Env(tmp_path).edit().call("Skill", skill="devkit:pstack-route")
    env.call("Read", file_path="/d/skills/goal-check/SKILL.md")
    env.call("Read", file_path="/p/skills/unslop/SKILL.md")
    out, rec = env.run()
    assert "never a reason to skip pstack" in json.loads(out)["reason"]
    assert rec["missing"] == ["pstack"]


def test_gh_pr_create_in_bash_counts_as_pr_opened(tmp_path: Path) -> None:
    env = Env(tmp_path).edit().call("Read", file_path=FEATURE)
    env.call("Bash", command="git push -u origin b && gh pr create --title t")
    _, rec = env.run()
    assert "pr_opened" in rec["triggers"]
    assert "goal-check" in rec["missing"]


def test_gh_pr_merge_in_bash_counts_as_pr_merged(tmp_path: Path) -> None:
    env = Env(tmp_path).edit().call("Read", file_path=FEATURE)
    env.call("Bash", command="gh pr merge 120 --merge --delete-branch")
    _, rec = env.run()
    assert "pr_merged" in rec["triggers"] and rec["missing"] == []


def test_gh_api_post_to_pulls_counts_as_pr_opened(tmp_path: Path) -> None:
    commands = (
        "gh api repos/o/r/pulls -f title=t -f head=b -f base=main",
        "gh api /repos/o/r/pulls -F draft=true",
        'gh api "repos/{owner}/{repo}/pulls" --field title=t',
        "gh api 'repos/o/r/pulls' --raw-field=title=t | jq .number",
        "gh api repos/o/r/pulls --input body.json",
        "gh api -X POST repos/o/r/pulls",
        "gh api --method POST repos/o/r/pulls",
        "gh api \\\n  -XPOST \\\n  repos/o/r/pulls",
    )
    for i, command in enumerate(commands):
        env = Env(tmp_path / str(i)).edit().call("Read", file_path=FEATURE)
        env.call("Bash", command=command)
        assert "pr_opened" in env.run()[1]["triggers"], command


def test_other_gh_api_pulls_calls_do_not_count(tmp_path: Path) -> None:
    commands = (
        "gh api repos/o/r/pulls",
        "gh api 'repos/o/r/pulls?state=open'",
        "gh api -X GET repos/o/r/pulls -f state=open",
        "gh api repos/o/r/pulls/5",
        "gh api repos/o/r/pulls/5/comments -f body=hi",
        "gh api repos/o/r/pulls/5/requested_reviewers -f 'reviewers[]=a'",
        "gh api repos/o/r/pulls/5/ccr/auto_merge -X PUT",
        "gh api repos/o/r/pulls/5/merge",
    )
    for i, command in enumerate(commands):
        env = Env(tmp_path / str(i)).edit().call("Read", file_path=FEATURE)
        env.call("Bash", command=command)
        assert env.run()[1]["triggers"] == ["changed", "code"], command


def test_pr_commands_only_mentioned_in_text_do_not_count(tmp_path: Path) -> None:
    commands = (
        "echo 'gh pr create --title t'",
        "grep -n 'gh api -X PUT repos/o/r/pulls/1/merge' notes.txt",
        "cat >> t.py <<'EOF'\n    \"gh api repos/o/r/pulls -f title=t\",\nEOF",
    )
    for i, command in enumerate(commands):
        env = Env(tmp_path / str(i)).edit().call("Read", file_path=FEATURE)
        env.call("Bash", command=command)
        assert env.run()[1]["triggers"] == ["changed", "code"], command


def test_gh_api_put_to_merge_counts_as_pr_merged(tmp_path: Path) -> None:
    commands = (
        "gh api -X PUT repos/o/r/pulls/123/merge",
        "gh api --method put /repos/o/r/pulls/123/merge -f merge_method=squash",
    )
    for i, command in enumerate(commands):
        env = Env(tmp_path / str(i)).edit().call("Read", file_path=FEATURE)
        env.call("Bash", command=command)
        _, rec = env.run()
        assert rec["triggers"] == ["changed", "code", "pr_merged"], command
        assert rec["missing"] == []


def test_refused_pr_commands_do_not_count(tmp_path: Path) -> None:
    env = Env(tmp_path).edit().call("Read", file_path=FEATURE)
    env.call("Bash", command="gh pr create --title t").fail()
    env.call("Bash", command="gh pr merge 120 --merge").fail()
    env.call("Bash", command="gh api repos/o/r/pulls -f title=t").fail()
    env.call("Bash", command="gh api -X PUT repos/o/r/pulls/1/merge").fail()
    env.call("mcp__github__merge_pull_request").fail()
    _, rec = env.run()
    assert rec["triggers"] == ["changed", "code"] and rec["missing"] == []


def test_long_commands_in_the_transcript_stay_fast(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.call("Bash", command="echo " + "x" * 50_000)
    start = time.monotonic()
    env.run()
    assert time.monotonic() - start < 5


MERGE = "gh api -X PUT repos/o/r/pulls/7/merge -f merge_method=squash"


def premerge(env: Env, name: str = "Bash", **tool_input: Any) -> str:
    payload = env.payload(tool_name=name, tool_input=tool_input or {"command": MERGE})
    return pstack_usage.run_premerge(payload, env.cache, env.records, env.devkit)


def denial(out: str) -> str:
    hook = json.loads(out)["hookSpecificOutput"]
    assert hook["hookEventName"] == "PreToolUse"
    assert hook["permissionDecision"] == "deny"
    reason: str = hook["permissionDecisionReason"]
    return reason


def test_merge_without_goal_check_is_held_once(tmp_path: Path) -> None:
    env = Env(tmp_path).edit()
    assert "skills/goal-check/SKILL.md" in denial(premerge(env))
    assert premerge(env) == ""


def test_goal_check_before_the_last_change_does_not_count(tmp_path: Path) -> None:
    env = Env(tmp_path).call("Skill", skill="devkit:goal-check").edit()
    denial(premerge(env))


def test_goal_check_after_the_last_change_lets_the_merge_through(
    tmp_path: Path,
) -> None:
    env = Env(tmp_path).edit()
    env.call("Bash", command="git commit -qm x")
    env.call("Read", file_path=str(env.devkit / "skills/goal-check/SKILL.md"))
    assert premerge(env) == ""
    assert not (env.records / "s.json").exists()


def test_enabling_auto_merge_counts_as_a_merge(tmp_path: Path) -> None:
    env = Env(tmp_path).edit()
    command = "gh api -X PUT repos/o/r/pulls/7/ccr/auto_merge -f merge_method=squash"
    denial(premerge(env, command=command))


def test_mcp_merge_counts_and_other_calls_pass(tmp_path: Path) -> None:
    env = Env(tmp_path).edit()
    assert premerge(env, command="gh api repos/o/r/pulls/7/merge") == ""
    assert premerge(env, command="git push") == ""
    denial(premerge(env, "mcp__github__merge_pull_request", pullNumber=7))


def test_subagent_merge_is_not_held(tmp_path: Path) -> None:
    env = Env(tmp_path).edit()
    payload = env.payload(
        tool_name="Bash", tool_input={"command": MERGE}, agent_id="a1"
    )
    assert pstack_usage.run_premerge(payload, env.cache, env.records, env.devkit) == ""


def test_a_later_merge_after_new_changes_is_held_again(tmp_path: Path) -> None:
    env = Env(tmp_path).edit()
    denial(premerge(env))
    env.call("Bash", command=MERGE)
    env.edit("tooling/y.py")
    denial(premerge(env))


def usage_rules(env: Env, *rules: dict[str, str]) -> Env:
    config = {"usage_rules": list(rules)}
    (env.cwd / ".claude" / "devkit.json").write_text(json.dumps(config))
    for rule in rules:
        (env.cwd / ".claude" / "skills" / rule["skill"]).mkdir(exist_ok=True)
    return env


REVIEW = {
    "edited": "content/*/article.md",
    "skill": "affiliate-review",
    "message": "Run affiliate-review on the article.",
}


def test_repo_rule_asks_at_stop_for_its_skill(tmp_path: Path) -> None:
    env = usage_rules(Env(tmp_path), REVIEW).edit("content/a/article.md")
    env.call("Read", file_path=FEATURE)
    out, rec = env.run()
    assert rec["missing"] == ["repo:affiliate-review"]
    assert "- Run affiliate-review on the article." in json.loads(out)["reason"]


def test_repo_rule_is_met_by_a_subagent_reading_the_skill(tmp_path: Path) -> None:
    env = usage_rules(Env(tmp_path), REVIEW).edit("content/a/article.md")
    env.call("Read", file_path=FEATURE)
    sub = env.transcript.with_suffix("") / "subagents"
    sub.mkdir(parents=True)
    read = ("Read", {"file_path": ".claude/skills/affiliate-review/SKILL.md"})
    env.write(sub / "a.jsonl", [read])
    out, rec = env.run()
    assert out == "" and rec["missing"] == []


def test_repo_rule_ignores_files_it_does_not_name(tmp_path: Path) -> None:
    env = usage_rules(Env(tmp_path), REVIEW).edit("content/a/brief.md")
    env.call("Read", file_path=FEATURE)
    assert env.run()[1]["missing"] == []


def test_broken_repo_config_is_ignored(tmp_path: Path) -> None:
    env = Env(tmp_path).edit("content/a/article.md")
    (env.cwd / ".claude" / "devkit.json").write_text(
        '{"usage_rules": [1, {"edited": 2}]}'
    )
    env.call("Read", file_path=FEATURE)
    assert env.run()[1]["missing"] == []


def test_repo_rule_keeps_its_own_message_when_named_like_a_built_in(
    tmp_path: Path,
) -> None:
    rule = {"edited": "notes/*.txt", "skill": "unslop", "message": "REPO MESSAGE"}
    env = usage_rules(Env(tmp_path), rule).edit("notes/a.txt")
    env.call("Read", file_path=FEATURE)
    out, rec = env.run()
    assert rec["missing"] == ["repo:unslop"]
    assert json.loads(out)["reason"].endswith("- REPO MESSAGE")


def test_repo_rule_is_met_by_a_skill_from_any_plugin(tmp_path: Path) -> None:
    rule = {**REVIEW, "skill": "review"}
    env = Env(tmp_path).edit("content/a/article.md")
    (env.cwd / ".claude" / "devkit.json").write_text(
        json.dumps({"usage_rules": [rule]})
    )
    env.call("Read", file_path=FEATURE).call("Skill", skill="myplugin:review")
    assert env.run()[1]["missing"] == []


PLAN = "/p/skills/poteto-mode/playbooks/multi-phase-plan.md"


def test_a_plan_without_fable_is_asked_once_for_a_fable_review(tmp_path: Path) -> None:
    env = Env(tmp_path).call("Read", file_path=PLAN)
    out, rec = env.run()
    assert 'model "fable"' in json.loads(out)["reason"]
    assert rec["missing"] == ["fable"]
    assert rec["fable"] is False
    assert env.run()[0] == ""


def test_a_skill_edit_without_fable_is_asked_for_a_fable_review(tmp_path: Path) -> None:
    env = Env(tmp_path).edit(".claude/skills/affiliate-weekly/SKILL.md")
    env.call("Read", file_path="/p/skills/poteto-mode/playbooks/feature.md")
    assert "fable" in env.run()[1]["missing"]


def test_a_thread_on_fable_meets_the_fable_rule(tmp_path: Path) -> None:
    env = Env(tmp_path).call("Read", file_path=PLAN)
    env.model = "claude-fable-5-2"
    out, rec = env.run()
    assert out == ""
    assert rec["fable"] is True


def test_a_fable_subagent_meets_the_fable_rule(tmp_path: Path) -> None:
    env = Env(tmp_path).call("Read", file_path=PLAN)
    env.call("Agent", prompt="review the plan", model="fable")
    assert env.run()[0] == ""


def test_a_fable_subagent_transcript_meets_the_fable_rule(tmp_path: Path) -> None:
    env = Env(tmp_path).call("Read", file_path=PLAN)
    subs = tmp_path / "s" / "subagents"
    subs.mkdir(parents=True)
    env.model = "claude-fable-5-2"
    env.write(subs / "a.jsonl", [("Read", {"file_path": "/x/plan.md"})])
    env.model = "claude-opus-5-5"
    assert env.run()[0] == ""


def test_a_refused_fable_subagent_or_another_tool_does_not_count(
    tmp_path: Path,
) -> None:
    env = Env(tmp_path).call("Read", file_path=PLAN)
    env.call("Agent", prompt="review the plan", model="fable").fail()
    env.call("mcp__x__switch_model", model="claude-fable-5-2")
    env.call("Bash", command='echo \'{"model": "fable"}\'')
    assert env.run()[1]["missing"] == ["fable"]


def test_reading_the_skill_authoring_playbook_alone_does_not_ask_for_fable(
    tmp_path: Path,
) -> None:
    env = Env(tmp_path).edit("CLAUDE.md")
    env.call("Read", file_path="/p/skills/poteto-mode/playbooks/authoring-a-skill.md")
    assert "fable" not in env.run()[1]["missing"]


def test_other_work_never_asks_for_fable(tmp_path: Path) -> None:
    env = Env(tmp_path).edit()
    env.call("Read", file_path="/p/skills/poteto-mode/playbooks/feature.md")
    _, rec = env.run()
    assert "fable" not in rec["missing"]
    assert "fable_phase" not in rec["triggers"]


def test_repo_entry_skill_counts_from_a_folder_of_checkouts(tmp_path: Path) -> None:
    env = research(Env(tmp_path), 30).call("Skill", skill="affiliate-weekly")
    out, _ = env.run(cwd=tmp_path)
    assert out == ""


def test_repo_skill_read_counts_from_outside_any_repo(tmp_path: Path) -> None:
    env = research(Env(tmp_path), 30)
    env.call(
        "Read", file_path=str(env.cwd / ".claude/skills/affiliate-weekly/SKILL.md")
    )
    out, _ = env.run(cwd=tmp_path / "elsewhere")
    assert out == ""


def test_failed_and_session_plumbing_calls_are_not_work(tmp_path: Path) -> None:
    env = research(Env(tmp_path), pstack_usage.BUSY_CALLS - 1)
    for _ in range(10):
        env.call("Bash", command="false").fail()
        env.call("mcp__claude-code-remote__list_events")
    out, rec = env.run()
    assert out == "" and rec["calls"] == pstack_usage.BUSY_CALLS - 1


@pytest.mark.parametrize(
    ("command", "changed"),
    [
        ("git commit -qm x", True),
        ("cd repo && git commit -qm x", True),
        ("grep -n 'git commit' notes.txt", False),
        ('echo "run git commit later"', False),
        ("bash -c 'git commit -m a'", True),
        ('sh -c "git commit"', True),
        ("GIT_AUTHOR_NAME=x git commit", True),
        ("git -C dir commit", True),
        ("git -c a=b commit", True),
        ('grep "git commit" README.md', False),
        ("echo git commit", False),
        ('grep -c "git commit" README.md', False),
    ],
)
def test_only_a_real_git_commit_counts_as_a_change(command: str, changed: bool) -> None:
    found = pstack_usage.call_triggers("Bash", {"command": command}, True, "/repo")
    assert ("changed" in found) is changed


def test_goal_check_read_through_the_shell_counts(tmp_path: Path) -> None:
    env = Env(tmp_path).edit()
    env.call("Bash", command=f"git add {env.devkit}/skills/goal-check/SKILL.md")
    assert premerge(env) != ""
    env.call("Bash", command=f"cat {env.devkit}/skills/goal-check/SKILL.md")
    assert premerge(env) == ""


def test_goal_check_run_by_a_subagent_counts_at_its_own_call(tmp_path: Path) -> None:
    main = tmp_path / "m.jsonl"
    log = tmp_path / "m" / "subagents" / "a1.jsonl"
    log.parent.mkdir(parents=True)
    skill = {"skill": "devkit:goal-check"}
    read = {"type": "tool_use", "id": "r", "name": "Skill", "input": skill}
    log.write_text(json.dumps({"message": {"content": [read]}}))
    agent = {"type": "tool_use", "id": "g", "name": "Agent", "input": {}}
    edit = {"type": "tool_use", "id": "e", "name": "Read", "input": {"file_path": "/x"}}
    main.write_text(
        "\n".join(
            json.dumps({"message": {"content": [item]}})
            for item in (edit, {**agent, "agent_id": "a1"})
        )
    )
    names = [name for name, _, _ in pstack_usage.timeline(main)]
    assert names == ["Read", "Skill", "Agent"]
