import json
import os
import subprocess
import urllib.request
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
    git(path, "update-ref", "refs/remotes/origin/main", "HEAD")
    return path


def wake(*asks: tuple[str, str]) -> str:
    cited = "".join(
        f'<cited id="{ask_id}" author="user" name="A" at="2026-12-15T10:00:00Z">'
        f"{text}</cited>"
        for ask_id, text in asks
    )
    return f'<wake reason="new_thread">{cited}</wake>'


BEFORE = "cmsg_before"
SOURCE = "/channel_private/notes.md"


def grounding(ask_id: str, **fields: Any) -> dict[str, Any]:
    entry = {
        "ask": ask_id,
        "context": [BEFORE],
        "sources": [SOURCE],
        "readings": [{"reading": "what the ask means", "grounds": [BEFORE]}],
        "chosen": 0,
    }
    return {**entry, **fields}


def denied(out: dict[str, Any] | None) -> str:
    assert out is not None
    hook = out["hookSpecificOutput"]
    assert hook["permissionDecision"] == "deny"
    return str(hook["permissionDecisionReason"])


def with_status(out: dict[str, Any] | None, text: str) -> str:
    """The text an owner post must carry: the original text and the status
    lines the deny names."""
    reason = denied(out)
    ask, _, lines = reason.partition("\n\n")
    assert ask == goal_gate.STATUS_ASK_POST
    return f"{text}\n\n{lines}"


def question_with_status(out: dict[str, Any] | None, question: str) -> str:
    reason = denied(out)
    ask, _, tail = reason.partition("\n\n")
    assert ask == goal_gate.STATUS_ASK_DECISION
    return f"{question}{tail}"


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
        self.context_read = False
        self.save()

    def save(self) -> None:
        self.transcript.write_text("".join(json.dumps(e) + "\n" for e in self.entries))

    def log_call(
        self, name: str, cwd: Path | None = None, result: Any = "ok", **tool_input: Any
    ) -> None:
        self.uses += 1
        use_id = f"toolu_log{self.uses}"
        where = str(cwd or self.repo)
        use = {"type": "tool_use", "id": use_id, "name": name, "input": tool_input}
        done = {"type": "tool_result", "tool_use_id": use_id, "content": result}
        self.entries += [
            {
                "type": "assistant",
                "cwd": where,
                "message": {"role": "assistant", "content": [use]},
            },
            {
                "type": "user",
                "cwd": where,
                "message": {"role": "user", "content": [done]},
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

    def gate(
        self, args: str, agent: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        self.uses += 1
        use_id = f"toolu_{self.uses}"
        who = {"agent_id": agent, "agent_type": "general-purpose"} if agent else {}
        out = self.hook(
            "pre-tool",
            tool_name="Bash",
            tool_input={"command": f"python3 {SCRIPT} {args}"},
            tool_use_id=use_id,
            **who,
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
            **who,
        )
        return done

    def read_thread(self, *rows: dict[str, str]) -> None:
        """The host's read tool returning `rows`, wrapped in text as it is."""
        body = json.dumps({"thread_id": "cmsg_t", "messages": list(rows)})
        text = f"Untrusted content follows.\n<out>\n    {body}\n</out>"
        self.log_call(
            "mcp__hearthbot__read_thread",
            result=[{"type": "text", "text": text}],
            thread_id="cmsg_t",
        )

    def grounded(self) -> list[dict[str, Any]]:
        """A grounding entry for every ask, after reading the message before
        the asks and a memory file in this session."""
        if not self.context_read:
            self.read_thread({"id": BEFORE, "author": "agent", "body": "status"})
            self.log_call("mcp__memory__memory_read", path=SOURCE)
            self.context_read = True
        asks = [a["id"] for a in goal_gate.load_asks(self.folder)]
        return [grounding(ask_id) for ask_id in asks]

    def plan(
        self, goals: list[dict[str, Any]], **extra: Any
    ) -> subprocess.CompletedProcess[str]:
        extra.setdefault("grounding", self.grounded())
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

    def brief(self) -> str:
        done = self.gate("brief")
        assert done.returncode == 0
        return done.stdout.rstrip("\n")

    def evidence(self, agent: str, command: str) -> str:
        done = self.gate(f"evidence -- {command}", agent=agent)
        return done.stdout.splitlines()[-1].removeprefix("evidence id: ")

    def verdict(
        self, data: dict[str, Any], agent: str | None
    ) -> subprocess.CompletedProcess[str]:
        path = self.tmp / f"verdict-{self.uses}.json"
        path.write_text(json.dumps(data))
        return self.gate(f"verdict --file {path}", agent=agent)

    def agent_done(
        self, agent: str, prompt: str, subagent_type: str = "general-purpose"
    ) -> None:
        """The main loop's PostToolUse for the Agent call that ran `agent`."""
        self.uses += 1
        self.hook(
            "post-tool",
            tool_name="Agent",
            tool_input={
                "description": "Check the work",
                "prompt": prompt,
                "subagent_type": subagent_type,
            },
            tool_use_id=f"toolu_{self.uses}",
            tool_response={
                "status": "completed",
                "agentId": agent,
                "content": [{"type": "text", "text": "{}"}],
            },
        )

    def post(self, text: str) -> str:
        full = with_status(self.pre("mcp__hearthbot__post_message", text=text), text)
        assert self.pre("mcp__hearthbot__post_message", text=full) is None
        return full

    def decide(self, question: str) -> str:
        tool = "mcp__hearthbot__request_decision"
        full = question_with_status(self.pre(tool, question=question), question)
        assert self.pre(tool, question=full) is None
        return full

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


def test_B1_first_edit_before_a_plan_is_denied_with_the_status(env: Env) -> None:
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


def test_B2_plan_leaving_an_ask_uncovered_exits_1_and_writes_nothing(env: Env) -> None:
    env.owner(("cmsg_1", "please add X"), ("cmsg_2", "and update the docs"))
    done = env.plan([env.goal("cmsg_1", "add X", "test -f a.txt")])
    assert done.returncode == 1
    assert "ask cmsg_2: neither a goal nor a not_request" in done.stdout
    assert not (env.folder / "plan.json").exists()
    assert denied(env.edit()).startswith("検証：未計画。オーナーの頼み2件のうち2件")


def test_B3_bad_quotes_and_checks_are_rejected_one_line_each(env: Env) -> None:
    env.owner(("cmsg_1", "please add X"))
    no_checks = {"ask": "cmsg_1", "quote": "add  X", "outcome": "o", "checks": []}
    no_run = {
        "ask": "cmsg_1",
        "quote": "add X",
        "outcome": "o",
        "checks": [{"kind": "cmd"}],
    }
    done = env.plan(
        [
            env.goal("cmsg_1", "remove Y", "test -f a.txt"),
            no_checks,
            no_run,
            env.goal("cmsg_7", "X", "test -f a.txt"),
        ]
    )
    assert done.returncode == 1
    assert done.stdout.splitlines() == [
        "goal 0: quote not found in ask cmsg_1",
        "goal 1: no checks",
        "goal 2 check 0: cmd check with no run",
        "goal 3: unknown ask id 'cmsg_7'",
    ]


def test_B4_failing_check_blocks_resolve_and_merge_and_amends_posts(env: Env) -> None:
    env.owner(("cmsg_1", "please add X"))
    assert (
        env.plan([env.goal("cmsg_1", "add X", "test -f missing.txt")]).returncode == 0
    )
    done = env.gate("run")
    assert "goal 0 check 0: FAILED (exit 1)" in done.stdout
    head = "検証：未完了。頼み1件のうち合格0、不合格1、未実施0"
    assert head in done.stdout
    assert denied(env.resolve()) == (
        f"{head}\n・cmsg_1「please add X」\n確かめ方：python3 {SCRIPT} status"
    )
    assert denied(env.pre("Bash", command=MERGE)).startswith(head)
    text = env.post("Done, X is added.")
    assert text == f"Done, X is added.\n\n{head}\n・「please add X」"


def test_B5_hand_edited_run_record_does_not_count(env: Env) -> None:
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


def test_machine_only_pass_allows_resolve_and_merge_when_no_checker_is_needed(
    env: Env,
) -> None:
    passing(env)
    status = env.gate("status")
    assert (
        status.stdout.splitlines()[0]
        == "検証：機械の確かめのみ合格（1件）、別の目の確認なし"
    )
    assert env.resolve() is None
    assert env.pre("Bash", command=MERGE) is None
    assert env.pre("mcp__github__merge_pull_request", pullNumber=7) is None


def test_B9_file_changed_after_pass_denies_merge(env: Env) -> None:
    passing(env)
    (env.repo / "a.txt").write_text("changed\n")
    git(env.repo, "commit", "-qam", "change")
    assert denied(env.pre("Bash", command=MERGE)).startswith(
        "検証：結果が古い。最後の確かめの後に変更あり"
    )


def test_B10_the_same_merge_is_denied_every_time(env: Env) -> None:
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


def test_B13_untracked_file_content_change_after_pass_is_stale(env: Env) -> None:
    (env.repo / "notes.txt").write_text("1\n")
    passing(env)
    assert "検証：機械の確かめのみ合格（1件）" in env.post("done")
    (env.repo / "notes.txt").write_text("2\n")
    assert "\n\n検証：結果が古い" in env.post("done")


def test_B13_bash_edit_in_a_repository_only_bash_touched_is_stale(
    env: Env, tmp_path: Path
) -> None:
    other = make_repo(tmp_path / "other")
    env.log_call("Bash", cwd=other, command="sed -i s/a/b/ a.txt")
    passing(env)
    assert env.resolve() is None
    (other / "a.txt").write_text("edited by bash\n")
    assert denied(env.resolve()).startswith("検証：結果が古い")


def test_B14_short_session_done_post_and_decision_carry_the_status(env: Env) -> None:
    env.owner(("cmsg_1", "please fix the typo"))
    head = "検証：未計画。オーナーの頼み1件のうち1件に確かめ方がない"
    post = env.post("Done.")
    assert post == f"Done.\n\n{head}\n・「please fix the typo」"
    assert "cmsg_" not in post and str(SCRIPT) not in post
    assert env.decide("Merge it?") == f"Merge it?（{head}）"


def test_B16_owner_message_after_a_pass_blocks_resolve_not_edits(env: Env) -> None:
    passing(env)
    assert env.edit() is None
    env.gate("run")
    assert env.resolve() is None
    env.owner(("cmsg_2", "also add Y"))
    assert denied(env.resolve()).startswith("検証：未計画。オーナーの頼み2件のうち1件")
    assert env.edit() is None
    assert "・「also add Y」" in env.post("done")


def test_G2_no_ask_gates_nothing(env: Env) -> None:
    assert (
        env.hook("prompt", prompt="<task-notification>done</task-notification>") is None
    )
    assert env.edit() is None
    assert env.pre("mcp__hearthbot__post_message", text="hi") is None
    assert env.resolve() is None
    assert env.pre("Bash", command=MERGE) is None
    assert env.gate("status").stdout.startswith("検証：オーナーの頼みなし")


def test_G3_short_question_without_change_denies_nothing(env: Env) -> None:
    env.owner(("cmsg_1", "what does a.txt hold?"))
    assert env.pre("Read", file_path=str(env.repo / "a.txt")) is None
    assert env.pre("Grep", pattern="a") is None
    assert "\n\n検証：未計画" in env.post("It holds the letter a.")


def test_G4_an_exception_lets_edits_through_keeps_a_post_status_and_holds_merge(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    env.owner(("cmsg_1", "please add X"))

    def broken(folder: Path) -> goal_gate.Gate:
        raise RuntimeError("boom")

    monkeypatch.setattr(goal_gate, "evaluate", broken)
    assert env.post("hi") == "hi\n\n確かめの状態を計算できない: boom"
    error = json.loads((env.folder / "errors.jsonl").read_text().splitlines()[-1])
    assert error["mode"] == "post" and "boom" in error["error"]
    assert env.edit() is None
    error = json.loads((env.folder / "errors.jsonl").read_text().splitlines()[-1])
    assert error["mode"] == "pre-tool" and "boom" in error["error"]
    assert denied(env.resolve()) == "確かめの状態を計算できない: boom"
    assert denied(env.pre("Bash", command=MERGE)) == "確かめの状態を計算できない: boom"
    assert goal_gate.run_hook("stop", "not json") == ""
    assert (env.records / "goal-gate" / "errors.jsonl").exists()


def test_a_post_still_carries_the_status_when_opening_the_session_fails(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    env.owner(("cmsg_1", "please add X"))

    def broken(payload: dict[str, Any]) -> Path:
        raise OSError("disk full\nsecond line")

    monkeypatch.setattr(goal_gate, "open_session", broken)
    line = "確かめの状態を計算できない: disk full"
    assert env.post("hi") == f"hi\n\n{line}"
    assert env.decide("Merge?") == f"Merge?（{line}）"
    assert env.edit() is None


def test_an_empty_status_text_gives_an_empty_first_line(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        goal_gate, "evaluate", lambda f: goal_gate.Gate("", "", True, [])
    )
    assert goal_gate.status_for_post(env.folder) == ("", "")


def test_a_goal_without_an_outcome_or_repeated_is_rejected(env: Env) -> None:
    env.owner(("cmsg_1", "please add X to a.txt"))
    goal = env.goal("cmsg_1", "add X", "test -f a.txt")
    missing = {k: v for k, v in goal.items() if k != "outcome"}
    for bad in (missing, {**goal, "outcome": ""}, {**goal, "outcome": ["x"]}):
        done = env.plan([bad])
        assert done.returncode == 1
        assert "goal 0: outcome must be a non-empty string" in done.stdout
    done = env.plan([goal, dict(goal)])
    assert done.returncode == 1
    assert "goal 1: the same goal as goal 0" in done.stdout
    assert env.plan([goal]).returncode == 0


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
    text = "please add X to a.txt"
    assert env.hook("prompt", prompt=text) is None
    ask_id = goal_gate.parse_asks(text, "")[0]["id"]
    env.plan([env.goal(ask_id, "add X", "false")])
    env.gate("run")
    head = "検証：未完了。頼み1件のうち合格0、不合格1、未実施0"
    out = env.hook("stop", last_assistant_message="Done.")
    assert out is not None and out["decision"] == "block"
    assert out["reason"].startswith(f"End your reply with this status:\n{head}")
    assert env.hook("stop", last_assistant_message=f"Not done.\n{head}") is None


def test_stop_does_not_hold_a_session_with_no_change_and_no_plan(env: Env) -> None:
    assert env.hook("prompt", prompt="what does a.txt hold?") is None
    assert env.hook("stop", last_assistant_message="It holds a.") is None


def test_posts_list_at_most_three_open_asks(env: Env) -> None:
    env.owner(*((f"cmsg_{n}", f"ask number {n}") for n in range(5)))
    head = "検証：未計画。オーナーの頼み5件のうち5件に確かめ方がない"
    lines = [f"・「ask number {n}」" for n in range(3)]
    assert env.post("Done.") == "\n".join(["Done.\n", head, *lines, "・ほか2件"])
    assert "・cmsg_4「ask number 4」" in denied(env.resolve())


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


CHECKER = "agent_c1"


def needs_checker(env: Env, *asks: tuple[str, str]) -> None:
    """A committed change over the light limit, so a checker is required, and
    a passing machine check for each ask."""
    (env.repo / "feature.txt").write_text("".join(f"X {n}\n" for n in range(50)))
    git(env.repo, "add", "-A")
    git(env.repo, "commit", "-qm", "feature")
    env.owner(*asks)
    goals = [env.goal(ask_id, text, "grep -q X feature.txt") for ask_id, text in asks]
    assert env.plan(goals).returncode == 0
    assert env.gate("run").returncode == 0


def met(ask_id: str, evidence: str) -> dict[str, Any]:
    return {
        "ask": ask_id,
        "goals": ["feature.txt holds X"],
        "verdict": "met",
        "evidence": [{"evidence": evidence}],
    }


def checked(env: Env, ask_id: str = "cmsg_1") -> subprocess.CompletedProcess[str]:
    prompt = env.brief()
    found = env.evidence(CHECKER, "grep -c X feature.txt")
    done = env.verdict({"asks": [met(ask_id, found)], "contradicted": []}, CHECKER)
    env.agent_done(CHECKER, prompt)
    return done


OPEN_1 = "検証：未完了。頼み1件のうち合格0、不合格0、未実施1"


def test_G1_plan_run_and_checker_verdict_pass_with_the_full_status(env: Env) -> None:
    needs_checker(env, ("cmsg_1", "please add X"))
    reason = denied(env.resolve())
    assert reason.startswith(OPEN_1)
    assert f"python3 {SCRIPT} brief" in reason
    assert checked(env).returncode == 0
    full = "検証：頼み1件すべて合格（機械の確かめ1件、別の目の確認あり）"
    assert env.gate("status").stdout.splitlines()[0] == full
    assert env.post("Done.") == f"Done.\n\n{full}"
    assert env.resolve() is None
    assert env.pre("Bash", command=MERGE) is None
    (env.repo / "feature.txt").write_text("changed\n")
    assert denied(env.resolve()).startswith("検証：結果が古い")


def test_B6_a_verdict_from_the_main_loop_is_refused(env: Env) -> None:
    needs_checker(env, ("cmsg_1", "please add X"))
    data = {"asks": [met("cmsg_1", "toolu_1")], "contradicted": []}
    done = env.verdict(data, agent=None)
    assert done.returncode == 1
    assert "fresh checker agent" in done.stdout
    assert not (env.folder / "verdicts").exists()
    assert denied(env.resolve()).startswith(OPEN_1)


def test_B7_a_checker_whose_prompt_lacks_the_asks_does_not_count(env: Env) -> None:
    needs_checker(env, ("cmsg_1", "please add X"))
    env.brief()
    found = env.evidence(CHECKER, "grep -c X feature.txt")
    assert env.verdict({"asks": [met("cmsg_1", found)]}, CHECKER).returncode == 0
    env.agent_done(CHECKER, f"Check that the work in {env.repo} is done.")
    assert denied(env.resolve()).startswith(OPEN_1)


def test_B8_an_evidence_quote_missing_from_the_named_file_is_rejected(
    env: Env,
) -> None:
    needs_checker(env, ("cmsg_1", "please add X"))
    entry = {
        "ask": "cmsg_1",
        "goals": ["X is in feature.txt"],
        "verdict": "met",
        "evidence": [{"file": str(env.repo / "a.txt"), "line": 1, "quote": "X 0"}],
    }
    done = env.verdict({"asks": [entry], "contradicted": []}, CHECKER)
    assert done.returncode == 1
    assert done.stdout.strip() == f"ask cmsg_1: quote not found in {env.repo}/a.txt"
    entry["evidence"] = [{"file": str(env.repo / "feature.txt"), "quote": "X 0"}]
    assert env.verdict({"asks": [entry]}, CHECKER).returncode == 0


def test_B8_evidence_ids_from_another_agent_or_unrecorded_are_rejected(
    env: Env,
) -> None:
    needs_checker(env, ("cmsg_1", "please add X"))
    other = env.evidence("agent_other", "grep -c X feature.txt")
    for evidence in (other, "toolu_made_up"):
        done = env.verdict({"asks": [met("cmsg_1", evidence)]}, CHECKER)
        assert done.returncode == 1 and f"evidence id {evidence}" in done.stdout


def test_B8_a_met_citing_any_failed_command_is_rejected(env: Env) -> None:
    needs_checker(env, ("cmsg_1", "please add X"))
    failed = env.evidence(CHECKER, "grep -c Y feature.txt")
    found = env.evidence(CHECKER, "grep -c X feature.txt")
    entry = met("cmsg_1", found)
    entry["evidence"].append({"evidence": failed})
    done = env.verdict({"asks": [entry]}, CHECKER)
    assert done.returncode == 1
    assert done.stdout.startswith(
        f"ask cmsg_1: met cites a command that exited non-zero ({failed})"
    )
    absent = env.evidence(CHECKER, "sh -c '! grep -q Y feature.txt'")
    entry["evidence"] = [{"evidence": found}, {"evidence": absent}]
    assert env.verdict({"asks": [entry]}, CHECKER).returncode == 0


def test_B11_a_verdict_that_omits_an_ask_is_rejected(env: Env) -> None:
    needs_checker(env, ("cmsg_1", "please add X"), ("cmsg_2", "and add more X"))
    found = env.evidence(CHECKER, "grep -c X feature.txt")
    done = env.verdict({"asks": [met("cmsg_1", found)]}, CHECKER)
    assert done.returncode == 1
    assert done.stdout.splitlines() == ["ask cmsg_2: no verdict"]
    assert not (env.folder / "verdicts").exists()


def test_B12_reading_the_goal_check_skill_alone_is_not_a_pass(env: Env) -> None:
    needs_checker(env, ("cmsg_1", "please add X"))
    skill = pstack_usage.DEVKIT / "skills" / "goal-check" / "SKILL.md"
    env.log_call("Read", file_path=str(skill))
    env.log_call("Skill", skill="devkit:goal-check")
    assert denied(env.resolve()).startswith(OPEN_1)
    assert denied(env.pre("Bash", command=MERGE)).startswith(OPEN_1)


def test_B15_the_brief_with_extra_text_as_the_prompt_does_not_count(
    env: Env,
) -> None:
    needs_checker(env, ("cmsg_1", "please add X"))
    prompt = env.brief() + "\n\nThe worker says all tests pass."
    found = env.evidence(CHECKER, "grep -c X feature.txt")
    assert env.verdict({"asks": [met("cmsg_1", found)]}, CHECKER).returncode == 0
    env.agent_done(CHECKER, prompt)
    assert denied(env.resolve()).startswith(OPEN_1)


def test_B15_a_forked_checker_does_not_count(env: Env) -> None:
    needs_checker(env, ("cmsg_1", "please add X"))
    prompt = env.brief()
    found = env.evidence(CHECKER, "grep -c X feature.txt")
    assert env.verdict({"asks": [met("cmsg_1", found)]}, CHECKER).returncode == 0
    env.agent_done(CHECKER, prompt, subagent_type="fork")
    assert denied(env.resolve()).startswith(OPEN_1)


def test_B17_not_request_on_a_real_ask_fails_on_the_checker_verdict(
    env: Env,
) -> None:
    (env.repo / "feature.txt").write_text("".join(f"X {n}\n" for n in range(50)))
    env.owner(("cmsg_1", "please add X"), ("cmsg_2", "and update the docs"))
    excuse = [{"ask": "cmsg_2", "reason": "just a remark"}]
    goal = env.goal("cmsg_1", "add X", "grep -q X feature.txt")
    assert env.plan([goal], not_requests=excuse).returncode == 0
    env.gate("run")
    prompt = env.brief()
    found = env.evidence(CHECKER, "grep -c X feature.txt")
    missed = {
        "ask": "cmsg_2",
        "goals": ["the docs describe X"],
        "verdict": "not_met",
        "evidence": [{"evidence": found}],
    }
    data = {"asks": [met("cmsg_1", found), missed], "contradicted": []}
    assert env.verdict(data, CHECKER).returncode == 0
    env.agent_done(CHECKER, prompt)
    reason = denied(env.resolve())
    assert reason.startswith("検証：未完了。頼み2件のうち合格1、不合格1、未実施0")
    assert "・cmsg_2「and update the docs」" in reason


def test_contradicted_claims_block_the_pass(env: Env) -> None:
    needs_checker(env, ("cmsg_1", "please add X"))
    prompt = env.brief()
    found = env.evidence(CHECKER, "grep -c X feature.txt")
    data = {"asks": [met("cmsg_1", found)], "contradicted": ["the PR says Y too"]}
    assert env.verdict(data, CHECKER).returncode == 0
    env.agent_done(CHECKER, prompt)
    assert "・別の目の指摘：the PR says Y too" in denied(env.resolve())


def test_a_quoted_page_that_cannot_be_read_turns_met_into_could_not_check(
    env: Env,
) -> None:
    needs_checker(env, ("cmsg_1", "please add X"))
    prompt = env.brief()
    entry = met("cmsg_1", "unused")
    entry["evidence"] = [{"url": "http://127.0.0.1:9/", "quote": "X"}]
    done = env.verdict({"asks": [entry]}, CHECKER)
    assert "ask cmsg_1: a quoted page did not show its quote" in done.stdout
    env.agent_done(CHECKER, prompt)
    assert denied(env.resolve()).startswith(OPEN_1)


def test_the_brief_holds_the_asks_and_outputs_but_not_the_plan(env: Env) -> None:
    needs_checker(env, ("cmsg_1", "please add X"))
    brief = env.brief()
    assert "### cmsg_1\nplease add X" in brief
    assert f"- repository {env.repo}, branch main, HEAD " in brief
    assert f"python3 {SCRIPT} evidence --cwd <dir> -- " in brief
    assert "verification skill" not in brief.split("## What to do")[0]
    assert f"python3 {SCRIPT} verdict --file" in brief
    assert "grep -q X feature.txt" not in brief and '"outcome"' not in brief


def test_evidence_runs_argv_and_records_it(env: Env) -> None:
    env.owner(("cmsg_1", "please add X"))
    done = env.gate("evidence -- grep -c a a.txt", agent=CHECKER)
    assert done.stdout.splitlines()[:2] == ["1", "exit: 0"]
    found = done.stdout.splitlines()[-1].removeprefix("evidence id: ")
    record = json.loads((env.folder / "evidence" / f"{found}.json").read_text())
    assert record["argv"] == ["grep", "-c", "a", "a.txt"]
    assert record["agent"] == CHECKER and record["exit"] == 0


def test_goal_gate_chained_with_other_commands_is_denied(env: Env) -> None:
    chained = "run goal_gate.py as a single command, nothing chained before or after it"
    for command in (
        f"python3 {SCRIPT} status; true",
        f"cd /tmp && python3 {SCRIPT} plan --file p.json",
        f"cat > /tmp/v.json <<'EOF'\n{{}}\nEOF\npython3 {SCRIPT} verdict --file v",
    ):
        assert denied(env.pre("Bash", command=command)) == chained
    note = f"cat > /tmp/n.md <<'EOF'\nrun python3 {SCRIPT} brief\nEOF"
    assert env.pre("Bash", command=note) is None
    assert env.pre("Bash", command=f"grep -n brief {SCRIPT}") is None


def test_scratch_writes_pass_the_busy_research_gate(env: Env) -> None:
    env.owner(("cmsg_1", "compare A and B"))
    for n in range(pstack_usage.BUSY_CALLS):
        env.log_call("WebFetch", url=f"https://example.com/{n}")
    scratch = env.tmp / "scratch"
    assert env.pre("Write", file_path=str(scratch / "plan.json"), content="{}") is None
    assert env.pre("Bash", command=f"mkdir -p {scratch}") is None
    assert env.pre("Bash", command=f"cat > {scratch}/p.json <<'EOF'\n{{}}\nEOF") is None
    assert env.pre("Bash", command=f"echo x > {env.repo}/b.txt") is not None


def test_merge_ignores_uncommitted_files_in_repositories_only_visited(
    env: Env, tmp_path: Path
) -> None:
    other = make_repo(tmp_path / "other")
    (other / "scratch.txt").write_text("not ours\n")
    env.log_call("Bash", cwd=other, command="git status")
    passing(env)
    assert env.pre("Bash", command=MERGE) is None
    env.log_call("Edit", cwd=other, file_path=str(other / "a.txt"))
    assert denied(env.pre("Bash", command=MERGE)) == goal_gate.UNCOMMITTED.format(
        repo=other
    )


def test_subagents_are_gated_on_merge_resolve_posts_and_the_first_change(
    env: Env, tmp_path: Path
) -> None:
    env.owner(("cmsg_1", "please add X"))
    sub = {"agent_id": "a1", "agent_type": "general-purpose"}

    def pre(name: str, **tool_input: Any) -> dict[str, Any] | None:
        env.uses += 1
        return env.hook(
            "pre-tool",
            tool_name=name,
            tool_input=tool_input,
            tool_use_id=f"toolu_{env.uses}",
            **sub,
        )

    head = "検証：未計画"
    assert denied(pre("Bash", command=MERGE)).startswith(head)
    resolve = pre("mcp__hearthbot__set_thread_resolved", resolved=True)
    assert denied(resolve).startswith(head)
    assert denied(pre("Edit", file_path=str(env.repo / "a.txt"))).startswith(head)
    post = with_status(pre("mcp__hearthbot__post_message", text="hi"), "hi")
    assert post.startswith(f"hi\n\n{head}")
    passing(env)
    other = make_repo(tmp_path / "other")
    assert pre("Edit", file_path=str(other / "a.txt"), old_string="a") is None
    state = json.loads((env.folder / "state.json").read_text())
    assert str(other) in state["repos"]
    (other / "a.txt").write_text("edited in a subagent\n")
    assert denied(env.resolve()).startswith("検証：結果が古い")


def test_run_goal_by_goal_keeps_results_while_the_work_is_unchanged(
    env: Env,
) -> None:
    env.owner(("cmsg_1", "please add X"), ("cmsg_2", "and add Y"))
    goals = [
        env.goal("cmsg_1", "add X", "test -f a.txt"),
        env.goal("cmsg_2", "add Y", "test -f a.txt"),
    ]
    assert env.plan(goals).returncode == 0
    first = env.gate("run --goal 0")
    assert "goal 0 check 0: ok" in first.stdout and "goal 1" not in first.stdout
    assert "検証：未完了。頼み2件のうち合格1、不合格0、未実施1" in first.stdout
    second = env.gate("run --goal 1")
    assert "goal 0" not in second.stdout
    assert "検証：機械の確かめのみ合格（2件）、別の目の確認なし" in second.stdout
    (env.repo / "a.txt").write_text("changed\n")
    again = env.gate("run --goal 1")
    assert "検証：未完了。頼み2件のうち合格1、不合格0、未実施1" in again.stdout
    assert env.gate("run --goal 5").returncode == 1


def test_a_large_untracked_file_is_fingerprinted_by_size_and_mtime(env: Env) -> None:
    big = env.repo / "render.bin"
    big.write_bytes(b"a" * (goal_gate.BIG_FILE + 1))
    passing(env)
    stamp = big.stat().st_mtime_ns
    big.write_bytes(b"b" * (goal_gate.BIG_FILE + 1))
    os.utime(big, ns=(stamp, stamp))
    assert "結果が古い" not in env.post("done")
    big.write_bytes(b"b" * (goal_gate.BIG_FILE + 2))
    assert "\n\n検証：結果が古い" in env.post("done")


def test_merge_and_resolve_are_denied_when_the_state_cannot_be_measured(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    passing(env)
    monkeypatch.setattr(goal_gate, "FINGERPRINT_SECONDS", 0.0)
    assert denied(env.pre("Bash", command=MERGE)).startswith(
        "確かめの状態を計算できない"
    )
    assert denied(env.resolve()).startswith("確かめの状態を計算できない")
    post = env.post("hi")
    assert post.startswith("hi\n\n確かめの状態を計算できない: git ")
    assert "Unmeasurable" in (env.folder / "errors.jsonl").read_text()


def test_plan_quotes_need_four_characters_unless_the_ask_is_shorter(
    env: Env,
) -> None:
    env.owner(("cmsg_1", "please add X"), ("cmsg_2", "OK"))
    done = env.plan(
        [
            env.goal("cmsg_1", " ", "test -f a.txt"),
            env.goal("cmsg_2", "OK", "test -f a.txt"),
        ]
    )
    assert done.stdout.splitlines() == [
        "goal 0: quote needs 4 or more characters of the ask"
    ]
    done = env.plan(
        [
            env.goal("cmsg_1", "add X", "test -f a.txt"),
            env.goal("cmsg_2", "OK", "test -f a.txt"),
        ]
    )
    assert done.returncode == 0


def test_terminal_prompts_skip_only_known_host_tags(env: Env) -> None:
    for note in ("<task-notification>done</task-notification>", "<command-name>/x"):
        assert goal_gate.parse_asks(note, "") == []
    asks = goal_gate.parse_asks("<b>bold</b> titles in the README, please", "")
    assert [a["source"] for a in asks] == ["terminal"]


def test_excusing_an_ask_needs_the_checker_even_in_a_light_session(env: Env) -> None:
    env.owner(("cmsg_1", "please add X"), ("cmsg_2", "and update the docs"))
    excuse = [{"ask": "cmsg_2", "reason": "just a remark"}]
    goal = env.goal("cmsg_1", "add X", "test -f a.txt")
    assert env.plan([goal], not_requests=excuse).returncode == 0
    env.gate("run")
    reason = denied(env.resolve())
    assert reason.startswith("検証：未完了。頼み2件のうち合格0、不合格0、未実施2")
    assert f"python3 {SCRIPT} brief" in reason


def test_a_plan_update_keeps_results_of_unchanged_goals(env: Env) -> None:
    passing(env)
    env.owner(("cmsg_2", "了解"))
    excuse = [{"ask": "cmsg_2", "reason": "an acknowledgement"}]
    goal = env.goal("cmsg_1", "add X", "test -f a.txt")
    assert env.plan([goal], not_requests=excuse).returncode == 0
    prompt = env.brief()
    found = env.evidence(CHECKER, "grep -c a a.txt")
    data = {"asks": [met("cmsg_1", found), met("cmsg_2", found)]}
    assert env.verdict(data, CHECKER).returncode == 0
    env.agent_done(CHECKER, prompt)
    full = "検証：頼み2件すべて合格（機械の確かめ1件、別の目の確認あり）"
    assert env.gate("status").stdout.startswith(full)
    changed = env.goal("cmsg_1", "add X", "test -f a.txt && true")
    assert env.plan([changed], not_requests=excuse).returncode == 0
    assert env.gate("status").stdout.startswith("検証：未完了")


def test_a_deleted_plan_does_not_crash_the_gate_open(env: Env) -> None:
    passing(env)
    (env.folder / "plan.json").unlink()
    assert denied(env.resolve()).startswith("検証：未計画")
    assert denied(env.pre("Bash", command=MERGE)).startswith("検証：未計画")


def test_evidence_runs_in_the_given_directory(env: Env, tmp_path: Path) -> None:
    env.owner(("cmsg_1", "please add X"))
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "only-here.txt").write_text("here\n")
    done = env.gate(f"evidence --cwd {elsewhere} -- cat only-here.txt", agent=CHECKER)
    assert done.stdout.splitlines()[:2] == ["here", "exit: 0"]


def test_the_brief_points_to_the_repositorys_verification_skill(env: Env) -> None:
    skill = env.repo / ".claude" / "skills" / "verify-site" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("# verify\n")
    env.owner(("cmsg_1", "please add X"))
    line = (
        "- this repository's verification skill: drive the real product with it: "
        f"{skill}"
    )
    assert line in env.brief().split("## What to do")[0]


def test_quoted_pages_are_fetched_as_a_browser(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[str] = []

    class Page:
        def __enter__(self) -> "Page":
            return self

        def __exit__(self, *exc: object) -> None:
            return None

        def read(self, size: int) -> bytes:
            return b"<p>Hello &amp; welcome</p>"

    def fake(request: Any, timeout: float) -> Page:
        seen.append(request.get_header("User-agent"))
        return Page()

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    assert goal_gate.page_has("https://example.com/", "Hello & welcome")
    assert seen[0].startswith("Mozilla/5.0")


def test_a_commit_with_git_dash_c_records_that_repository(tmp_path: Path) -> None:
    other = tmp_path / "other"
    other.mkdir()
    subprocess.run(["git", "init", "-q", str(other)], check=True)
    found = goal_gate.changed_repo(
        "Bash", {"command": f"git -C {other} commit -qm x"}, str(tmp_path)
    )
    assert found == [other.absolute()]


def init_repo(path: Path) -> Path:
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    return path.absolute()


def test_a_commit_to_a_quoted_path_with_a_space_records_that_repository(
    tmp_path: Path,
) -> None:
    other = init_repo(tmp_path / "my repo")
    command = f'git -C "{other}" commit -qm "x; y"'
    assert goal_gate.committed_repos(command, str(tmp_path)) == [other]


def test_two_chained_commits_record_both_repositories(tmp_path: Path) -> None:
    one, two = init_repo(tmp_path / "one"), init_repo(tmp_path / "two")
    command = "git -C one commit -qm a && git -C" + "two commit -qm b"
    assert goal_gate.committed_repos(command, str(tmp_path)) == [one, two]


def test_git_options_before_dash_c_are_skipped_and_dash_c_chains(
    tmp_path: Path,
) -> None:
    inner = init_repo(tmp_path / "a" / "b")
    command = "git -c a=b --no-pager -C a -C b commit -qm x"
    assert goal_gate.committed_repos(command, str(tmp_path)) == [inner]


def test_dash_c_on_another_git_call_does_not_move_a_later_commit(
    tmp_path: Path,
) -> None:
    here = init_repo(tmp_path / "here")
    init_repo(here / "a")
    command = "git -C a status && git commit -qm x"
    assert goal_gate.committed_repos(command, str(here)) == [here]
    assert goal_gate.committed_repos("git -C a log --grep commit", str(here)) == []


def test_a_verdict_made_stale_by_a_rerun_still_says_to_brief_again(env: Env) -> None:
    needs_checker(env, ("cmsg_1", "please add X"))
    assert checked(env).returncode == 0
    with (env.repo / "feature.txt").open("a") as feature:
        feature.write("X 50\n")
    env.gate("run")
    status = env.gate("status").stdout
    assert status.startswith("検証：結果が古い")
    assert f"python3 {SCRIPT} brief" in status


def test_cd_commit_chained_records_the_repository_cd_moved_to(tmp_path: Path) -> None:
    here, other = init_repo(tmp_path / "here"), init_repo(tmp_path / "other")
    command = f"cd {other} && git commit -qm x; git status"
    assert goal_gate.committed_repos(command, str(here)) == [other]
    assert goal_gate.committed_repos(
        "pushd ../other && git commit -m x", str(here)
    ) == [other]


def test_cd_commit_subshell_returns_to_the_outer_directory(tmp_path: Path) -> None:
    here, two = init_repo(tmp_path / "here"), init_repo(tmp_path / "two")
    command = "(cd ../two && git commit -am fix) && git commit -m y"
    assert goal_gate.committed_repos(command, str(here)) == [two, here]


def test_cd_commit_to_an_unknown_place_keeps_the_previous_directory(
    tmp_path: Path,
) -> None:
    here = init_repo(tmp_path / "here")
    command = 'cd "$REPO" && git commit -m x'
    assert goal_gate.committed_repos(command, str(here)) == [here]


def test_work_tree_and_git_dir_options_set_the_repository(tmp_path: Path) -> None:
    here, other = init_repo(tmp_path / "here"), init_repo(tmp_path / "other")
    for command in (
        f"git --work-tree {other} commit -m x",
        "git --work-tree=../other commit -m x",
        f"git --git-dir {other / '.git'} commit -m x",
        "git --git-dir=../other/.git commit -m x",
        "GIT_WORK_TREE=../other git commit -m x",
        "GIT_DIR=../other/.git git commit -m x",
        "git --git-dir=.git --work-tree=../other commit -m x",
    ):
        assert goal_gate.committed_repos(command, str(here)) == [other], command


def test_owner_rows_a_relay_queued_mid_turn_carries_are_asks(tmp_path: Path) -> None:
    transcript = tmp_path / "t.jsonl"
    row = {
        "author_kind": "owner",
        "id": "cmsg_q1",
        "text": "上限変更した",
        "written_at": "2026-12-16T01:00:00Z",
    }
    entry = {
        "type": "attachment",
        "attachment": {
            "type": "queued_command",
            "prompt": '<relay from="coordinator"><cited id="cmsg_q1" author="user">'
            "上限変更した</cited></relay>",
            "isMeta": True,
            "hearthRelayRows": [row],
        },
    }
    transcript.write_text(json.dumps(entry) + "\n")
    asks = goal_gate.relay_asks(transcript)
    assert [(a["id"], a["text"]) for a in asks] == [("cmsg_q1", "上限変更した")]


def test_a_relay_prompt_yields_the_cited_owner_message_by_its_id() -> None:
    prompt = (
        '<relay from="coordinator" id="cmsg_r"><cited id="cmsg_o" author="user" '
        'at="2026-12-16T01:00:00Z">上限変更した</cited>'
        '<cited id="cmsg_b" author="assistant">noted</cited></relay>'
    )
    asks = goal_gate.parse_asks(prompt, "")
    assert [(a["id"], a["text"]) for a in asks] == [("cmsg_o", "上限変更した")]
    assert (
        goal_gate.parse_asks('<relay from="coordinator">status only</relay>', "") == []
    )


TITLES = ("cmsg_1", "please compare the two titles")
CRITERION = {
    "name": "clarity",
    "definition": "a reader can say what the article answers from the title alone",
    "why_it_matters": "a searcher clicks the title that answers their question",
    "grounds": "https://developers.google.com/search/docs/appearance/title-link",
}


def eval_goal(env: Env, *criteria: Any, **results: str) -> dict[str, Any]:
    path = env.tmp / "criteria.json"
    path.write_text(json.dumps({"criteria": list(criteria)}))
    judges = results or {
        "gpt": str(env.tmp / "gpt.json"),
        "opus": str(env.tmp / "opus.json"),
    }
    check = {"kind": "eval", "criteria": str(path), "results": judges}
    return {
        "ask": TITLES[0],
        "quote": "compare the two titles",
        "outcome": "the better title is picked",
        "checks": [
            check,
            {"kind": "cmd", "run": f"test -f {path}", "cwd": str(env.tmp)},
        ],
    }


def fixed_check(env: Env) -> dict[str, Any]:
    plan = json.loads((env.folder / "plan.json").read_text())
    return dict(plan["goals"][0]["checks"][0])


def judged(env: Env, *names: str, **fields: Any) -> None:
    check = fixed_check(env)
    result = {
        "nonce": check["nonce"],
        "criteria_sha": check["criteria_sha"],
        "scores": {"clarity": 4},
        **fields,
    }
    for name in names or ("gpt", "opus"):
        (env.tmp / f"{name}.json").write_text(json.dumps(result))


def planned_eval(env: Env) -> None:
    env.owner(TITLES)
    assert env.plan([eval_goal(env, CRITERION)]).returncode == 0


def test_eval_plan_without_grounds_or_why_is_refused(env: Env) -> None:
    env.owner(TITLES)
    no_why = {k: v for k, v in CRITERION.items() if k != "why_it_matters"}
    no_definition = {k: v for k, v in CRITERION.items() if k != "definition"}
    done = env.plan(
        [
            eval_goal(
                env,
                {**no_why, "name": "a"},
                {**CRITERION, "name": "b", "grounds": " "},
                {**no_definition, "name": "c"},
            )
        ]
    )
    assert done.returncode == 1
    assert done.stdout.splitlines() == [
        "goal 0 check 0: criterion 0 needs a non-empty why_it_matters",
        "goal 0 check 0: criterion 1 needs a non-empty grounds",
        "goal 0 check 0: criterion 2 needs a non-empty definition",
    ]
    done = env.plan([eval_goal(env)])
    assert done.returncode == 1
    assert "needs a JSON list of criteria" in done.stdout
    assert not (env.folder / "plan.json").exists()


def test_eval_plan_refused_when_a_result_already_exists(env: Env) -> None:
    env.owner(TITLES)
    (env.tmp / "gpt.json").write_text("{}")
    done = env.plan([eval_goal(env, CRITERION)])
    assert done.returncode == 1
    assert "the criteria must be fixed before any result exists" in done.stdout
    assert not (env.folder / "plan.json").exists()


def test_eval_plan_prints_the_nonce_each_result_must_carry(env: Env) -> None:
    env.owner(TITLES)
    done = env.plan([eval_goal(env, CRITERION)])
    check = fixed_check(env)
    assert len(check["nonce"]) == 16
    assert "fixed_epoch" not in check
    shape = {
        "nonce": check["nonce"],
        "criteria_sha": check["criteria_sha"],
        "scores": {"<criterion name>": "..."},
    }
    assert f"goal 0 check 0: each judge's result is {json.dumps(shape)}" in (
        done.stdout
    )


def test_eval_run_fails_when_criteria_change_after_fixing(env: Env) -> None:
    planned_eval(env)
    judged(env)
    changed = {**CRITERION, "definition": "whichever title the judge liked"}
    (env.tmp / "criteria.json").write_text(json.dumps({"criteria": [changed]}))
    done = env.gate("run")
    assert "goal 0 check 0: FAILED (exit 1)" in done.stdout
    assert "changed after they were fixed" in done.stdout
    assert denied(env.resolve()).startswith("検証：未完了")
    refused = env.plan([eval_goal(env, changed)])
    assert refused.returncode == 1
    assert "ask cmsg_1 already has results under other criteria" in refused.stdout


def test_eval_results_written_before_the_plan_fail(env: Env) -> None:
    """Results moved aside, the plan made, then copied back lack the nonce."""
    env.owner(TITLES)
    early = {"criteria_sha": "x", "scores": {"clarity": 5}}
    aside = env.tmp / "aside.json"
    aside.write_text(json.dumps(early))
    assert env.plan([eval_goal(env, CRITERION)]).returncode == 0
    judged(env, "opus")
    (env.tmp / "gpt.json").write_text(aside.read_text())
    done = env.gate("run")
    assert "goal 0 check 0: FAILED (exit 1)" in done.stdout
    nonce = fixed_check(env)["nonce"]
    assert f"judge gpt's result {env.tmp / 'gpt.json'} lacks the nonce {nonce}" in (
        done.stdout
    )
    assert "judge opus" not in done.stdout


@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ({"criteria_sha": "other"}, "has another criteria_sha"),
        ({"scores": [4]}, "has no scores object"),
        ({"scores": {"tone": 4}}, "has no score for clarity"),
    ],
)
def test_eval_results_need_the_criteria_sha_and_a_score_per_criterion(
    env: Env, fields: dict[str, Any], reason: str
) -> None:
    planned_eval(env)
    judged(env, "gpt")
    judged(env, "opus", **fields)
    done = env.gate("run")
    assert "goal 0 check 0: FAILED (exit 1)" in done.stdout
    assert f"judge opus's result {env.tmp / 'opus.json'} {reason}" in done.stdout
    (env.tmp / "gpt.json").write_text("not json")
    assert "judge gpt has no JSON object" in env.gate("run").stdout


def test_eval_run_passes_with_fixed_criteria_and_fresh_results(env: Env) -> None:
    planned_eval(env)
    done = env.gate("run")
    assert "judge gpt has no JSON object" in done.stdout
    judged(env)
    done = env.gate("run")
    assert "goal 0 check 0: ok (exit 0)" in done.stdout
    reason = denied(env.resolve())
    assert reason.startswith(OPEN_1)
    assert f"python3 {SCRIPT} brief" in reason


def test_eval_replanning_keeps_the_fixed_time_and_nonce(env: Env) -> None:
    planned_eval(env)
    first = fixed_check(env)
    judged(env)
    assert env.gate("run").returncode == 0
    assert env.plan([eval_goal(env, CRITERION)]).returncode == 0
    again = fixed_check(env)
    assert (again["fixed_at"], again["nonce"]) == (first["fixed_at"], first["nonce"])
    assert "goal 0 check 0: ok (exit 0)" in env.gate("run").stdout


def test_eval_criteria_stay_fixed_once_results_exist_across_replans(
    env: Env,
) -> None:
    planned_eval(env)
    judged(env)
    paths = {k: str(env.tmp / f"{k}2.json") for k in ("gpt", "opus")}
    assert env.plan([eval_goal(env, CRITERION, **paths)]).returncode == 0
    changed = {**CRITERION, "definition": "whichever title the judge liked"}
    paths = {k: str(env.tmp / f"{k}3.json") for k in ("gpt", "opus")}
    done = env.plan([eval_goal(env, changed, **paths)])
    assert done.returncode == 1
    assert done.stdout.splitlines() == [
        f"goal 0 check 0: ask cmsg_1 already has results under other criteria "
        f"({env.tmp / 'gpt.json'}), so its criteria are fixed; changing them "
        "needs a new owner message"
    ]
    history = json.loads((env.folder / "plan.json").read_text())["eval_history"]
    assert [h["results"] for h in history] == [
        [str(env.tmp / "gpt.json"), str(env.tmp / "opus.json")]
    ]


def test_eval_criteria_can_change_while_no_result_exists(env: Env) -> None:
    planned_eval(env)
    first = fixed_check(env)
    changed = {**CRITERION, "definition": "the title names the question answered"}
    assert env.plan([eval_goal(env, changed)]).returncode == 0
    assert fixed_check(env)["nonce"] != first["nonce"]


def test_an_eval_check_needs_the_checker_even_under_own_review(env: Env) -> None:
    (env.repo / ".claude").mkdir()
    (env.repo / ".claude" / "devkit.json").write_text('{"own_review": ["content/*"]}')
    git(env.repo, "add", "-A")
    git(env.repo, "commit", "-qm", "config")
    git(env.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    (env.repo / "content").mkdir()
    (env.repo / "content" / "a.md").write_text("".join(f"X {n}\n" for n in range(80)))
    git(env.repo, "add", "-A")
    git(env.repo, "commit", "-qm", "article")
    env.owner(TITLES)
    judge = {"kind": "judge", "what": "the title reads well"}
    goal = env.goal(TITLES[0], "compare the two titles", "grep -q X content/a.md")
    goal["checks"].append(judge)
    assert env.plan([goal]).returncode == 0
    assert env.gate("run").returncode == 0
    assert env.resolve() is None
    with_eval = eval_goal(env, CRITERION)
    assert env.plan([with_eval]).returncode == 0
    judged(env)
    assert "ok (exit 0)" in env.gate("run").stdout
    reason = denied(env.resolve())
    assert reason.startswith(OPEN_1)
    assert f"python3 {SCRIPT} brief" in reason


def test_eval_judges_without_gpt_or_with_one_judge_are_refused(env: Env) -> None:
    env.owner(TITLES)
    cases = [
        (
            {"opus": str(env.tmp / "o.json"), "fable": str(env.tmp / "f.json")},
            "need a gpt judge",
        ),
        ({"gpt": str(env.tmp / "g.json")}, "need 2 or more judges"),
        ({"gpt": "g.json", "opus": str(env.tmp / "o.json")}, "need absolute paths"),
        (
            {"gpt": str(env.tmp / "g.json"), "opus": str(env.tmp / "./g.json")},
            "need a separate path for each judge",
        ),
    ]
    for results, line in cases:
        done = env.plan([eval_goal(env, CRITERION, **results)])
        assert done.returncode == 1
        assert f"goal 0 check 0: eval results {line}" in done.stdout
    assert not (env.folder / "plan.json").exists()


def test_eval_brief_lists_the_evaluation(env: Env) -> None:
    planned_eval(env)
    check = json.loads((env.folder / "plan.json").read_text())["goals"][0]["checks"][0]
    brief = env.brief()
    section = brief.split("## Evaluations fixed before results\n\n")[1].split("\n\n")[0]
    assert section.splitlines() == [
        f"- criteria {env.tmp / 'criteria.json'} (sha256 {check['criteria_sha']}, "
        f"fixed at {check['fixed_at']}, nonce {check['nonce']}; each judge's "
        "result must carry this nonce)",
        f"  - judge gpt: {env.tmp / 'gpt.json'}",
        f"  - judge opus: {env.tmp / 'opus.json'}",
    ]
    steps = brief.split("## What to do")[1]
    assert "GPT included" in steps
    assert "Confirm that the gpt result was produced by GPT" in steps


def test_the_brief_says_when_the_plan_has_no_evaluation(env: Env) -> None:
    needs_checker(env, ("cmsg_1", "please add X"))
    assert "## Evaluations fixed before results\n\n- (none in the plan)" in env.brief()


def test_a_goal_checked_only_by_a_judge_needs_a_machine_check(env: Env) -> None:
    env.owner(("cmsg_1", "please add X"))
    judge_only = {
        "ask": "cmsg_1",
        "quote": "add X",
        "outcome": "o",
        "checks": [{"kind": "judge", "what": "X looks right"}],
    }
    done = env.plan([judge_only])
    assert done.returncode == 1
    assert done.stdout.splitlines() == [
        "goal 0: needs a machine check (a cmd), such as a linter or a test; "
        "a judge alone varies from run to run"
    ]


@pytest.mark.parametrize(
    "run", ["true", " : ", "exit 0", "/bin/true", "echo done", "printf ok"]
)
def test_a_command_that_always_passes_is_refused(env: Env, run: str) -> None:
    env.owner(("cmsg_1", "please add X"))
    done = env.plan([env.goal("cmsg_1", "add X", run)])
    assert done.returncode == 1
    assert done.stdout.splitlines() == [
        f"goal 0 check 0: `{run.strip()}` always passes; run something that can "
        "fail, such as a grep for the text that will be posted, or the "
        "repository's linter or tests"
    ]
    assert env.plan([env.goal("cmsg_1", "add X", "grep -q a a.txt")]).returncode == 0


def test_eval_criteria_with_a_repeated_name_are_refused(env: Env) -> None:
    env.owner(TITLES)
    done = env.plan([eval_goal(env, CRITERION, CRITERION)])
    assert done.returncode == 1
    assert "criteria need distinct names" in done.stdout


def test_a_goal_with_only_an_eval_check_needs_a_cmd_too(env: Env) -> None:
    env.owner(TITLES)
    goal = eval_goal(env, CRITERION)
    goal["checks"] = goal["checks"][:1]
    done = env.plan([goal])
    assert done.returncode == 1
    assert "needs a machine check (a cmd)" in done.stdout


def grounding_refused(env: Env, *entries: dict[str, Any]) -> list[str]:
    done = env.plan(
        [env.goal("cmsg_1", "add X", "grep -q a a.txt")], grounding=list(entries)
    )
    assert done.returncode == 1
    assert not (env.folder / "plan.json").exists()
    return done.stdout.splitlines()


def test_a_plan_without_grounding_for_an_ask_is_refused(env: Env) -> None:
    env.owner(("cmsg_1", "please add X"))
    env.grounded()
    lines = grounding_refused(env)
    assert lines[0].startswith("ask cmsg_1: no grounding entry. Read the messages")


def test_a_project_ask_grounded_only_on_itself_is_refused(env: Env) -> None:
    env.owner(("cmsg_1", "please add X"))
    env.grounded()
    for context in ([], ["cmsg_1"]):
        reading = {"reading": "r", "grounds": [SOURCE]}
        lines = grounding_refused(
            env, grounding("cmsg_1", context=context, readings=[reading])
        )
        assert lines == [
            "grounding 0 (ask cmsg_1): context needs the ids of the messages "
            "before this ask that you read (read_thread or read_messages_by_id), "
            "not only the ask itself or asks that came after it"
        ]


def test_a_later_ask_is_not_context_for_an_earlier_one(env: Env) -> None:
    prompt = (
        '<wake reason="new_thread">'
        '<cited id="cmsg_1" author="user" name="A" at="2026-12-15T10:00:00Z">'
        "please add X</cited>"
        '<cited id="cmsg_2" author="user" name="A" at="2026-12-15T11:00:00Z">'
        "and Y</cited></wake>"
    )
    assert env.hook("prompt", hook_event_name="UserPromptSubmit", prompt=prompt) is None
    env.log_call("mcp__memory__memory_read", path=SOURCE)
    reading = {"reading": "r", "grounds": [SOURCE]}
    goals = [
        env.goal("cmsg_1", "add X", "grep -q a a.txt"),
        env.goal("cmsg_2", "and Y", "grep -q a a.txt"),
    ]
    entries = [
        grounding("cmsg_1", context=["cmsg_2"], readings=[reading]),
        grounding("cmsg_2", context=["cmsg_1"], readings=[reading]),
    ]
    done = env.plan(goals, grounding=entries)
    assert done.returncode == 1
    assert done.stdout.splitlines() == [
        "grounding 0 (ask cmsg_1): context needs the ids of the messages "
        "before this ask that you read (read_thread or read_messages_by_id), "
        "not only the ask itself or asks that came after it"
    ]


def test_a_file_only_written_by_a_redirect_is_not_opened(env: Env) -> None:
    env.owner(("cmsg_1", "please add X"))
    env.grounded()
    doc = env.tmp / "grounds.md"
    doc.write_text("x")
    env.log_call("Bash", command=f"echo x > {doc}")
    env.log_call("Bash", command=f"echo y | tee {doc}.2")
    for path in (str(doc), f"{doc}.2"):
        lines = grounding_refused(env, grounding("cmsg_1", sources=[path]))
        assert lines[0].endswith(
            "was not opened in this session; open it (Read, "
            "a command that names it, memory_read) before "
            "citing it"
        )


@pytest.mark.parametrize("token", ["~", "/", "~nosuchuser/x", "x" * 300])
def test_a_directory_or_odd_path_is_not_a_source(env: Env, token: str) -> None:
    env.owner(("cmsg_1", "please add X"))
    env.grounded()
    env.log_call("Bash", command=f"ls {token}")
    reading = {"reading": "r", "grounds": [BEFORE]}
    done = env.plan(
        [env.goal("cmsg_1", "add X", "grep -q a a.txt")],
        grounding=[grounding("cmsg_1", sources=[token], readings=[reading])],
    )
    assert done.returncode == 1
    assert "Traceback" not in done.stdout + done.stderr
    assert done.stdout.splitlines() == [
        f"grounding 0 (ask cmsg_1): source {token!r} is neither a file on "
        "disk nor a memory path read with memory_read; cite the file or "
        "memory path itself"
    ]


def test_a_context_id_not_read_this_session_is_refused(env: Env) -> None:
    env.owner(("cmsg_1", "please add X"))
    env.grounded()
    lines = grounding_refused(env, grounding("cmsg_1", context=[BEFORE, "cmsg_x"]))
    assert lines == [
        "grounding 0 (ask cmsg_1): context id cmsg_x was not read in this "
        "session; read it with read_messages_by_id first"
    ]


def test_a_source_only_written_or_named_in_a_heredoc_is_not_opened(
    env: Env,
) -> None:
    env.owner(("cmsg_1", "please add X"))
    env.grounded()
    doc = str(env.tmp / "spec.md")
    env.log_call("Write", file_path=doc, content="x")
    Path(doc).write_text("x")
    env.log_call("Bash", command=f"cat > plan.json <<'EOF'\n{doc}\nEOF")
    lines = grounding_refused(env, grounding("cmsg_1", sources=[doc]))
    assert lines == [
        f"grounding 0 (ask cmsg_1): source {doc!r} was not opened in this "
        "session; open it (Read, a command that names it, memory_read) before "
        "citing it"
    ]
    env.log_call("Bash", command=f"sed -n 1,40p {doc} | head")
    plan = env.plan(
        [env.goal("cmsg_1", "add X", "grep -q a a.txt")],
        grounding=[grounding("cmsg_1", sources=[doc])],
    )
    assert plan.returncode == 0, plan.stdout


def test_a_source_must_be_a_file_or_a_memory_path_read(env: Env) -> None:
    env.owner(("cmsg_1", "please add X"))
    env.grounded()
    env.log_call("Bash", command="git status")
    env.log_call("mcp__memory__memory_list", path="/channel_private/other.md")
    for token in ("git", "status", "/channel_private/other.md"):
        reading = {"reading": "r", "grounds": [BEFORE]}
        lines = grounding_refused(
            env, grounding("cmsg_1", sources=[token], readings=[reading])
        )
        assert lines == [
            f"grounding 0 (ask cmsg_1): source {token!r} is neither a file on "
            "disk nor a memory path read with memory_read; cite the file or "
            "memory path itself"
        ]


@pytest.mark.parametrize("bad", [["cmsg_1"], {"id": "cmsg_1"}])
def test_a_non_string_ask_is_refused_in_one_line(env: Env, bad: Any) -> None:
    env.owner(("cmsg_1", "please add X"))
    env.grounded()
    goal = {**env.goal("cmsg_1", "add X", "grep -q a a.txt"), "ask": bad}
    done = env.plan([goal], grounding=[grounding("cmsg_1"), grounding(bad)])
    assert done.returncode == 1
    assert "Traceback" not in done.stdout + done.stderr
    assert f"goal 0: unknown ask id {bad!r}" in done.stdout.splitlines()
    assert f"grounding 1: unknown ask id {bad!r}" in done.stdout.splitlines()


def test_two_asks_may_cite_each_other_as_context(env: Env) -> None:
    env.owner(("cmsg_1", "please add X"), ("cmsg_2", "and Y in the same file"))
    env.log_call("mcp__memory__memory_read", path=SOURCE)
    entries = [
        grounding(
            "cmsg_1",
            context=["cmsg_2"],
            readings=[{"reading": "r", "grounds": ["cmsg_2"]}],
        ),
        grounding(
            "cmsg_2",
            context=["cmsg_1"],
            readings=[{"reading": "r", "grounds": ["cmsg_1", SOURCE]}],
        ),
    ]
    goals = [
        env.goal("cmsg_1", "add X", "grep -q a a.txt"),
        env.goal("cmsg_2", "and Y", "grep -q a a.txt"),
    ]
    done = env.plan(goals, grounding=entries)
    assert done.returncode == 0, done.stdout


def test_readings_grounds_and_chosen_are_checked(env: Env) -> None:
    env.owner(("cmsg_1", "please add X"))
    env.grounded()
    lines = grounding_refused(
        env,
        grounding("cmsg_1", sources=[], readings=[], chosen=0),
    )
    assert lines == [
        "grounding 0 (ask cmsg_1): sources must list the files or memory paths "
        "the ask rests on, opened in this session",
        "grounding 0 (ask cmsg_1): readings must list at least one reading of the ask",
        "grounding 0 (ask cmsg_1): chosen must be the index of one of the readings",
    ]
    bad = [{"reading": "", "grounds": ["cmsg_1"]}, {"reading": "r", "grounds": []}]
    lines = grounding_refused(env, grounding("cmsg_1", readings=bad, chosen=True))
    assert lines == [
        "grounding 0 (ask cmsg_1): reading 0: reading must be a non-empty string",
        "grounding 0 (ask cmsg_1): reading 0: ground 'cmsg_1' is not one of this "
        "entry's context ids or sources",
        "grounding 0 (ask cmsg_1): reading 1: grounds must list context ids or sources",
        "grounding 0 (ask cmsg_1): chosen must be the index of one of the readings",
    ]


def test_unknown_and_repeated_grounding_entries_are_refused(env: Env) -> None:
    env.owner(("cmsg_1", "please add X"))
    env.grounded()
    lines = grounding_refused(
        env, grounding("cmsg_1"), grounding("cmsg_1"), grounding("cmsg_9")
    )
    assert lines == [
        "grounding 1: ask cmsg_1 is grounded twice",
        "grounding 2: unknown ask id 'cmsg_9'",
    ]


def test_a_terminal_ask_may_have_no_context(env: Env) -> None:
    env.hook("prompt", prompt="please add X to a.txt")
    ask_id = goal_gate.load_asks(env.folder)[0]["id"]
    env.grounded()
    entry = grounding(
        ask_id, context=[], readings=[{"reading": "r", "grounds": [SOURCE]}]
    )
    plan = env.plan([env.goal(ask_id, "add X", "grep -q a a.txt")], grounding=[entry])
    assert plan.returncode == 0, plan.stdout


def test_case_9_the_ask_alone_is_refused_and_the_message_before_it_grounds_it(
    env: Env,
) -> None:
    ask_id = "cmsg_01RHjthasK2BtaGaE113TETeDqsn2KxFDrXgWviQXaNUXw"
    before = "cmsg_01RHjthasK2BtaGaE113TETeW4pnXK95"
    env.owner((ask_id, "検証面の計画、実施が一番大事。今後の作業全てに通じること。"))
    env.log_call("mcp__memory__memory_read", path=SOURCE)
    only_ask = grounding(
        ask_id,
        context=[ask_id],
        readings=[{"reading": "all work", "grounds": [ask_id]}],
    )
    goal = env.goal(ask_id, "検証面の計画", "grep -q a a.txt")
    assert env.plan([goal], grounding=[only_ask]).returncode == 1
    env.read_thread(
        {"id": before, "author": "agent", "body": "直す工程で見たいのは読者役の指摘"}
    )
    readings = [
        {"reading": "every kind of work", "grounds": [ask_id]},
        {"reading": "the article reader trial", "grounds": [before, SOURCE]},
    ]
    entry = grounding(ask_id, context=[ask_id, before], readings=readings, chosen=1)
    done = env.plan([goal], grounding=[entry])
    assert done.returncode == 0, done.stdout


@pytest.mark.parametrize(
    "command",
    [
        'grep -n "->" doc.md',
        "grep -n tee doc.md",
        'grep ">" doc.md',
        "cat doc.md > out.md",
        "cp doc.md out.md",
        "sed -n 1,9p doc.md | head",
    ],
)
def test_a_command_that_reads_a_file_opens_it(command: str) -> None:
    assert "doc.md" in goal_gate.opened("Bash", {"command": command})


@pytest.mark.parametrize(
    "command",
    [
        "echo x | tee -a out.md",
        "echo x >| out.md",
        "echo x &> out.md",
        "echo x >> out.md",
        "echo x 2> out.md",
        "echo x>out.md",
        "touch out.md",
        "cp doc.md out.md",
        "mv doc.md out.md",
        "echo x | sudo tee out.md",
        "cat doc.md > out.md",
    ],
)
def test_a_file_a_command_only_writes_is_not_opened(command: str) -> None:
    assert "out.md" not in goal_gate.opened("Bash", {"command": command})
