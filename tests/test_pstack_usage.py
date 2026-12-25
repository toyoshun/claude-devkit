import json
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
            when = f"2026-12-25T00:{n:02}:30.500Z"
            lines.append(json.dumps({"timestamp": when, "message": message}))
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


def test_an_edit_is_recorded_and_nothing_is_printed(tmp_path: Path) -> None:
    env = Env(tmp_path).edit()
    out, rec = env.run()
    assert out == ""
    assert rec["triggers"] == ["changed", "code"]
    assert (
        pstack_usage.run_hook(env.payload(), env.cache, env.records, env.devkit) == ""
    )


def test_read_only_session_never_blocks(tmp_path: Path) -> None:
    env = Env(tmp_path).call("Read", file_path="/etc/hosts")
    env.call("Edit", file_path="/elsewhere/x.py")
    out, rec = env.run()
    assert out == ""
    assert rec["triggers"] == []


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


def test_project_skill_and_prose_trigger(tmp_path: Path) -> None:
    env = Env(tmp_path).edit("content/a/article.md")
    env.call("Read", file_path=".claude/skills/affiliate-weekly/SKILL.md")
    env.call("Read", file_path=".claude/skills/unknown/SKILL.md")
    _, rec = env.run()
    assert rec["project_skills"] == ["affiliate-weekly"]
    assert rec["skills"] == [] and rec["triggers"] == ["changed", "prose"]


def test_devkit_own_skill_is_recorded_as_project_skill(tmp_path: Path) -> None:
    env = Env(tmp_path).edit()
    env.call("Read", file_path="/h/.claude/skills/devkit/skills/pstack-route/SKILL.md")
    env.call("Skill", skill="devkit:pstack-route")
    _, rec = env.run()
    assert rec["project_skills"] == ["pstack-route"]


def test_builtin_skill_call_is_recorded(tmp_path: Path) -> None:
    env = Env(tmp_path).edit().call("Skill", skill="code-review")
    _, rec = env.run()
    assert rec["builtins"] == ["code-review"]
    assert rec["skills"] == [] and rec["project_skills"] == []


def test_reading_a_file_named_like_a_builtin_is_not_a_builtin(tmp_path: Path) -> None:
    env = Env(tmp_path).edit()
    env.call("Read", file_path="/x/skills/code-review/SKILL.md")
    env.call("Bash", command="cat /x/skills/simplify/SKILL.md")
    _, rec = env.run()
    assert rec["builtins"] == []


def test_project_skill_named_like_a_builtin_stays_a_project_skill(
    tmp_path: Path,
) -> None:
    env = Env(tmp_path).edit()
    (env.cwd / ".claude" / "skills" / "simplify").mkdir()
    env.call("Skill", skill="simplify")
    _, rec = env.run()
    assert rec["project_skills"] == ["simplify"] and rec["builtins"] == []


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


def test_report_lists_newest_first(tmp_path: Path) -> None:
    env = Env(tmp_path).edit()
    env.run()
    (env.records / "old.json").write_text(
        json.dumps({"updated": "2020-01-02T03:04:05Z", "branch": "old"})
    )
    lines = pstack_usage.report(env.records).splitlines()
    assert lines[0].split()[0] == "updated" and lines[0].split()[-1] == "builtins"
    assert "full" in lines[1] and lines[2].startswith("2020-01-02 03:04  old")


def test_report_shows_builtins_column(tmp_path: Path) -> None:
    env = Env(tmp_path).edit().call("Skill", skill="code-review")
    env.run()
    lines = pstack_usage.report(env.records).splitlines()
    assert lines[1].split()[-1] == "code-review"


def test_record_dir_prefers_env(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setenv("PSTACK_USAGE_DIR", str(tmp_path))
    assert pstack_usage.record_dir() == tmp_path


def test_gh_pr_create_in_bash_counts_as_pr_opened(tmp_path: Path) -> None:
    env = Env(tmp_path).edit().call("Read", file_path=FEATURE)
    env.call("Bash", command="git push -u origin b && gh pr create --title t")
    _, rec = env.run()
    assert "pr_opened" in rec["triggers"]


def test_gh_pr_merge_in_bash_counts_as_pr_merged(tmp_path: Path) -> None:
    env = Env(tmp_path).edit().call("Read", file_path=FEATURE)
    env.call("Bash", command="gh pr merge 120 --merge --delete-branch")
    _, rec = env.run()
    assert "pr_merged" in rec["triggers"]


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


def test_refused_pr_commands_do_not_count(tmp_path: Path) -> None:
    env = Env(tmp_path).edit().call("Read", file_path=FEATURE)
    env.call("Bash", command="gh pr create --title t").fail()
    env.call("Bash", command="gh pr merge 120 --merge").fail()
    env.call("Bash", command="gh api repos/o/r/pulls -f title=t").fail()
    env.call("Bash", command="gh api -X PUT repos/o/r/pulls/1/merge").fail()
    env.call("mcp__github__merge_pull_request").fail()
    _, rec = env.run()
    assert rec["triggers"] == ["changed", "code"]


def test_long_commands_in_the_transcript_stay_fast(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.call("Bash", command="echo " + "x" * 50_000)
    start = time.monotonic()
    env.run()
    assert time.monotonic() - start < 5


MERGE = "gh api -X PUT repos/o/r/pulls/7/merge -f merge_method=squash"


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


def test_failed_or_prefixed_builtin_call_is_not_recorded(tmp_path: Path) -> None:
    env = Env(tmp_path).edit()
    env.call("Skill", skill="run").fail()
    env.call("Skill", skill="devkit:loop")
    _, rec = env.run()
    assert rec["builtins"] == []
