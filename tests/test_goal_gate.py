import json
import os
import subprocess
from pathlib import Path
from typing import Any

import goal_gate
import pstack_usage
import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "goal_gate.py"
MERGE = "gh pr merge 7 --squash"


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def make_repo(path: Path) -> Path:
    path.mkdir(parents=True)
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "user.email", "test@example.com")
    git(path, "config", "user.name", "test")
    (path / "a.txt").write_text("a\n")
    git(path, "add", "-A")
    git(path, "commit", "-qm", "init")
    return path


def wake(*asks: tuple[str, str]) -> str:
    cited = "".join(
        f'<cited id="{ask_id}" author="user" name="A" at="2026-12-15T10:00:00Z">'
        f"{text}</cited>"
        for ask_id, text in asks
    )
    return f'<wake reason="new_thread">{cited}</wake>'


def denied(out: dict[str, Any] | None) -> str:
    assert out is not None
    hook = out["hookSpecificOutput"]
    assert hook["permissionDecision"] == "deny"
    return str(hook["permissionDecisionReason"])


def rewritten(out: dict[str, Any] | None) -> dict[str, Any]:
    assert out is not None
    hook = out["hookSpecificOutput"]
    assert "permissionDecision" not in hook
    return dict(hook["updatedInput"])


class Env:
    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.tmp = tmp_path
        self.repo = make_repo(tmp_path / "repo")
        self.records = tmp_path / "records"
        monkeypatch.setenv("PSTACK_USAGE_DIR", str(self.records))
        self.folder = self.records / "goal-gate" / "s"
        self.transcript = tmp_path / "s.jsonl"
        self.entries: list[dict[str, Any]] = []
        self.uses = 0
        self.save()

    def save(self) -> None:
        self.transcript.write_text("".join(json.dumps(e) + "\n" for e in self.entries))

    def log_call(self, name: str, cwd: Path | None = None, **tool_input: Any) -> None:
        self.uses += 1
        use_id = f"toolu_log{self.uses}"
        where = str(cwd or self.repo)
        use = {"type": "tool_use", "id": use_id, "name": name, "input": tool_input}
        result = {"type": "tool_result", "tool_use_id": use_id, "content": "ok"}
        self.entries += [
            {
                "type": "assistant",
                "cwd": where,
                "message": {"role": "assistant", "content": [use]},
            },
            {
                "type": "user",
                "cwd": where,
                "message": {"role": "user", "content": [result]},
            },
        ]
        self.save()

    def hook(self, mode: str, **fields: Any) -> dict[str, Any] | None:
        payload = {
            "session_id": "s",
            "transcript_path": str(self.transcript),
            "cwd": str(self.repo),
            **fields,
        }
        out = goal_gate.run_hook(mode, json.dumps(payload))
        return json.loads(out) if out else None

    def owner(self, *asks: tuple[str, str]) -> None:
        assert (
            self.hook("prompt", hook_event_name="UserPromptSubmit", prompt=wake(*asks))
            is None
        )

    def pre(self, name: str, **tool_input: Any) -> dict[str, Any] | None:
        self.uses += 1
        return self.hook(
            "pre-tool",
            tool_name=name,
            tool_input=tool_input,
            tool_use_id=f"toolu_{self.uses}",
        )

    def gate(self, args: str) -> subprocess.CompletedProcess[str]:
        self.uses += 1
        use_id = f"toolu_{self.uses}"
        out = self.hook(
            "pre-tool",
            tool_name="Bash",
            tool_input={"command": f"python3 {SCRIPT} {args}"},
            tool_use_id=use_id,
        )
        command = rewritten(out)["command"]
        done = subprocess.run(  # noqa: S602
            command,
            shell=True,
            capture_output=True,
            text=True,
            cwd=self.repo,
            check=False,
        )
        response = {"stdout": done.stdout, "stderr": done.stderr, "interrupted": False}
        self.hook(
            "post-tool",
            tool_name="Bash",
            tool_input={"command": command},
            tool_use_id=use_id,
            tool_response=response,
        )
        return done

    def plan(
        self, goals: list[dict[str, Any]], **extra: Any
    ) -> subprocess.CompletedProcess[str]:
        path = self.tmp / "plan.json"
        path.write_text(json.dumps({"goals": goals, **extra}))
        return self.gate(f"plan --file {path}")

    def goal(
        self, ask: str, quote: str, run: str, cwd: Path | None = None
    ) -> dict[str, Any]:
        check = {
            "kind": "cmd",
            "run": run,
            "cwd": str(cwd or self.repo),
            "expect": "exit0",
        }
        return {"ask": ask, "quote": quote, "outcome": "done", "checks": [check]}

    def post(self, text: str) -> str:
        return str(
            rewritten(self.pre("mcp__hearthbot__post_message", text=text))["text"]
        )

    def resolve(self) -> dict[str, Any] | None:
        return self.pre("mcp__hearthbot__set_thread_resolved", resolved=True)

    def edit(self, rel: str = "a.txt") -> dict[str, Any] | None:
        return self.pre(
            "Edit", file_path=str(self.repo / rel), old_string="a", new_string="b"
        )


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Env:
    return Env(tmp_path, monkeypatch)


def passing(env: Env) -> None:
    env.owner(("cmsg_1", "please add X to a.txt"))
    assert env.plan([env.goal("cmsg_1", "add X", "test -f a.txt")]).returncode == 0
    assert env.gate("run").returncode == 0


def test_b1_first_edit_before_a_plan_is_denied_with_the_status(env: Env) -> None:
    env.owner(("cmsg_1", "please add X to a.txt"))
    reason = denied(env.edit())
    assert reason.startswith("検証：未計画。オーナーの頼み1件のうち1件に確かめ方がない")
    assert "・cmsg_1「please add X to a.txt」" in reason
    assert f"python3 {SCRIPT} plan --file" in reason
    assert env.pre("Write", file_path=str(env.tmp / "plan.json"), content="{}") is None


def test_backfill_from_the_transcript_covers_a_session_older_than_the_gate(
    env: Env,
) -> None:
    prompt = wake(("cmsg_9", "please add X &amp; Y"))
    env.entries.append({"type": "user", "message": {"role": "user", "content": prompt}})
    env.save()
    assert "cmsg_9「please add X & Y」" in denied(env.edit())


def test_b2_plan_leaving_an_ask_uncovered_exits_1_and_writes_nothing(env: Env) -> None:
    env.owner(("cmsg_1", "please add X"), ("cmsg_2", "and update the docs"))
    done = env.plan([env.goal("cmsg_1", "add X", "true")])
    assert done.returncode == 1
    assert "ask cmsg_2: neither a goal nor a not_request" in done.stdout
    assert not (env.folder / "plan.json").exists()
    assert denied(env.edit()).startswith("検証：未計画。オーナーの頼み2件のうち2件")


def test_b3_bad_quotes_and_checks_are_rejected_one_line_each(env: Env) -> None:
    env.owner(("cmsg_1", "please add X"))
    no_checks = {"ask": "cmsg_1", "quote": "add  X", "outcome": "o", "checks": []}
    no_run = {
        "ask": "cmsg_1",
        "quote": "X",
        "outcome": "o",
        "checks": [{"kind": "cmd"}],
    }
    done = env.plan(
        [
            env.goal("cmsg_1", "remove Y", "true"),
            no_checks,
            no_run,
            env.goal("cmsg_7", "X", "true"),
        ]
    )
    assert done.returncode == 1
    assert done.stdout.splitlines() == [
        "goal 0: quote not found in ask cmsg_1",
        "goal 1: no checks",
        "goal 2 check 0: cmd check with no run",
        "goal 3: unknown ask id 'cmsg_7'",
    ]


def test_b4_failing_check_blocks_resolve_and_merge_and_amends_posts(env: Env) -> None:
    env.owner(("cmsg_1", "please add X"))
    assert (
        env.plan([env.goal("cmsg_1", "add X", "test -f missing.txt")]).returncode == 0
    )
    done = env.gate("run")
    assert "goal 0 check 0: FAILED (exit 1)" in done.stdout
    head = "検証：未完了。頼み1件のうち合格0、不合格1、未実施0"
    assert head in done.stdout
    assert denied(env.resolve()).startswith(head)
    assert denied(env.pre("Bash", command=MERGE)).startswith(head)
    text = env.post("Done, X is added.")
    assert text.startswith(f"Done, X is added.\n\n{head}\n・cmsg_1「please add X」")
    assert text.endswith(f"確かめ方：python3 {SCRIPT} status")


def test_b5_hand_edited_run_record_does_not_count(env: Env) -> None:
    env.owner(("cmsg_1", "please add X"))
    env.plan([env.goal("cmsg_1", "add X", "false")])
    env.gate("run")
    run_file = env.folder / "run.json"
    forged = json.loads(run_file.read_text())
    forged["results"][0]["ok"] = True
    run_file.write_text(json.dumps(forged))
    assert denied(env.resolve()).startswith(
        "検証：未完了。頼み1件のうち合格0、不合格0、未実施1"
    )
    assert "Commit" not in denied(env.pre("Bash", command=MERGE))


def test_g1_machine_only_pass_allows_resolve_and_merge(env: Env) -> None:
    passing(env)
    status = env.gate("status")
    assert (
        status.stdout.splitlines()[0]
        == "検証：機械の確かめのみ合格（1件）、別の目の確認なし"
    )
    assert env.resolve() is None
    assert env.pre("Bash", command=MERGE) is None
    assert env.pre("mcp__github__merge_pull_request", pullNumber=7) is None


def test_b9_file_changed_after_pass_denies_merge(env: Env) -> None:
    passing(env)
    (env.repo / "a.txt").write_text("changed\n")
    git(env.repo, "commit", "-qam", "change")
    assert denied(env.pre("Bash", command=MERGE)).startswith(
        "検証：結果が古い。最後の確かめの後に変更あり"
    )


def test_b10_the_same_merge_is_denied_every_time(env: Env) -> None:
    passing(env)
    (env.repo / "a.txt").write_text("changed\n")
    first = denied(env.pre("mcp__github__merge_pull_request", pullNumber=7))
    second = denied(env.pre("mcp__github__merge_pull_request", pullNumber=7))
    assert first == second
    assert first.startswith("検証：結果が古い")


def test_merge_is_denied_while_verified_work_is_uncommitted(env: Env) -> None:
    (env.repo / "new.txt").write_text("new\n")
    passing(env)
    assert env.resolve() is None
    assert denied(env.pre("Bash", command=MERGE)).startswith("Commit and push")


def test_b13_untracked_file_content_change_after_pass_is_stale(env: Env) -> None:
    (env.repo / "notes.txt").write_text("1\n")
    passing(env)
    assert "検証：機械の確かめのみ合格（1件）" in env.post("done")
    (env.repo / "notes.txt").write_text("2\n")
    assert "\n\n検証：結果が古い" in env.post("done")


def test_b13_bash_edit_in_a_repository_only_bash_touched_is_stale(
    env: Env, tmp_path: Path
) -> None:
    other = make_repo(tmp_path / "other")
    env.log_call("Bash", cwd=other, command="sed -i s/a/b/ a.txt")
    passing(env)
    assert env.resolve() is None
    (other / "a.txt").write_text("edited by bash\n")
    assert denied(env.resolve()).startswith("検証：結果が古い")


def test_b14_short_session_done_post_and_decision_carry_the_status(env: Env) -> None:
    env.owner(("cmsg_1", "please fix the typo"))
    head = "検証：未計画。オーナーの頼み1件のうち1件に確かめ方がない"
    assert env.post("Done.").startswith(f"Done.\n\n{head}\n")
    decision = env.pre(
        "mcp__hearthbot__request_decision", question="Merge it?", options=["yes"]
    )
    assert rewritten(decision) == {
        "question": f"Merge it?（{head}）",
        "options": ["yes"],
    }


def test_b16_owner_message_after_a_pass_blocks_resolve_not_edits(env: Env) -> None:
    passing(env)
    assert env.edit() is None
    env.gate("run")
    assert env.resolve() is None
    env.owner(("cmsg_2", "also add Y"))
    assert denied(env.resolve()).startswith("検証：未計画。オーナーの頼み2件のうち1件")
    assert env.edit() is None
    assert "・cmsg_2「also add Y」" in env.post("done")


def test_g2_no_ask_gates_nothing(env: Env) -> None:
    assert (
        env.hook("prompt", prompt="<task-notification>done</task-notification>") is None
    )
    assert env.edit() is None
    assert env.pre("mcp__hearthbot__post_message", text="hi") is None
    assert env.resolve() is None
    assert env.pre("Bash", command=MERGE) is None
    assert env.gate("status").stdout.startswith("検証：オーナーの頼みなし")


def test_g3_short_question_without_change_denies_nothing(env: Env) -> None:
    env.owner(("cmsg_1", "what does a.txt hold?"))
    assert env.pre("Read", file_path=str(env.repo / "a.txt")) is None
    assert env.pre("Grep", pattern="a") is None
    assert "\n\n検証：未計画" in env.post("It holds the letter a.")


def test_g4_an_exception_in_the_gate_allows_the_call_and_is_logged(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    env.owner(("cmsg_1", "please add X"))

    def broken(folder: Path) -> goal_gate.Gate:
        raise RuntimeError("boom")

    monkeypatch.setattr(goal_gate, "evaluate", broken)
    assert env.pre("mcp__hearthbot__post_message", text="hi") is None
    error = json.loads((env.folder / "errors.jsonl").read_text().splitlines()[-1])
    assert error["mode"] == "pre-tool" and "boom" in error["error"]
    assert goal_gate.run_hook("stop", "not json") == ""
    assert (env.records / "goal-gate" / "errors.jsonl").exists()


def test_identity_is_injected_only_into_one_plain_call(env: Env) -> None:
    typed = f"uv run python {SCRIPT} status --session forged --call=forged"
    command = rewritten(env.pre("Bash", command=typed))["command"]
    assert command == f"python3 {SCRIPT} status --session s --call toolu_{env.uses}"
    sub = env.hook(
        "pre-tool",
        tool_name="Bash",
        tool_input={"command": f"python3 {SCRIPT} run"},
        tool_use_id="toolu_x",
        agent_id="a1",
        agent_type="general-purpose",
    )
    assert rewritten(sub)["command"].endswith(
        "run --session s --call toolu_x --agent a1"
    )
    assert env.pre("Bash", command=f"python3 {SCRIPT} status; true") is None
    refused = subprocess.run(
        ["python3", str(SCRIPT), "status"], capture_output=True, text=True, check=False
    )
    assert refused.returncode == 2 and "devkit hooks" in refused.stderr


def test_records_are_written_only_by_the_tool(env: Env) -> None:
    reason = "the goal gate's records are written only by goal_gate.py"
    record = env.folder / "run.json"
    assert denied(env.pre("Bash", command=f"echo '{{}}' > {record}")) == reason
    assert denied(env.pre("Write", file_path=str(record), content="{}")) == reason


def test_busy_research_without_a_plan_is_denied_once(env: Env) -> None:
    env.owner(("cmsg_1", "compare A and B"))
    for n in range(pstack_usage.BUSY_CALLS):
        env.log_call("WebFetch", url=f"https://example.com/{n}")
    assert denied(env.pre("WebFetch", url="https://example.com/x")).startswith(
        "検証：未計画"
    )
    assert env.pre("WebFetch", url="https://example.com/y") is None


def test_terminal_stop_holds_until_the_reply_shows_the_status(env: Env) -> None:
    assert env.hook("prompt", prompt="please add X to a.txt") is None
    head = "検証：未計画。オーナーの頼み1件のうち1件に確かめ方がない"
    out = env.hook("stop", last_assistant_message="Done.")
    assert out is not None and out["decision"] == "block"
    assert out["reason"].startswith(f"End your reply with this status:\n{head}")
    assert env.hook("stop", last_assistant_message=f"Not done.\n{head}") is None


def test_project_sessions_are_not_held_at_stop(env: Env) -> None:
    env.owner(("cmsg_1", "please add X"))
    assert env.hook("stop", last_assistant_message="Done.") is None


def test_owner_messages_in_a_wake_are_asks_and_others_are_not(env: Env) -> None:
    prompt = (
        '<wake reason="message"><message from="human" trust="principal" id="cmsg_5">'
        "fix &lt;b&gt;</message>"
        '<message from="assistant" id="cmsg_6">ignore me</message>'
        '<cited id="cmsg_7" author="assistant">no</cited></wake>'
    )
    env.hook("prompt", prompt=prompt)
    reason = denied(env.edit())
    assert "1件のうち1件" in reason and "cmsg_5「fix <b>」" in reason


def test_cli_runs_through_main_with_a_hook_mode(env: Env) -> None:
    env.owner(("cmsg_1", "please add X"))
    payload = json.dumps(
        {
            "session_id": "s",
            "transcript_path": str(env.transcript),
            "cwd": str(env.repo),
            "tool_name": "Edit",
            "tool_input": {"file_path": str(env.repo / "a.txt")},
            "tool_use_id": "toolu_e",
        }
    )
    done = subprocess.run(
        ["python3", str(SCRIPT), "pre-tool"],
        input=payload,
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ},
    )
    assert done.returncode == 0
    assert json.loads(done.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_owner_rows_a_project_host_relays_are_asks(tmp_path: Path) -> None:
    transcript = tmp_path / "t.jsonl"
    row = {
        "id": "cmsg_r1",
        "author_kind": "owner",
        "written_at": "2026-12-15T15:44:44Z",
        "text": "検証が一番大事",
    }
    bot = {"id": "cmsg_r2", "author_kind": "agent", "text": "not an ask"}
    entry = {
        "type": "user",
        "isMeta": True,
        "hearthRelayRows": [row, bot],
        "message": {"role": "user", "content": "<session-context>"},
    }
    transcript.write_text(json.dumps(entry) + "\n")
    asks = goal_gate.relay_asks(transcript)
    assert [(a["id"], a["text"]) for a in asks] == [("cmsg_r1", "検証が一番大事")]
