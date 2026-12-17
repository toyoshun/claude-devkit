import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "coordinator-checks"
SCRIPT = PLUGIN / "scripts" / "coordinator_check.py"
POST = "mcp__hearthbot__post_message"
START = "mcp__hearthbot__start_thread"

OWNER = "ChatGPT をクラウドで使えるなら、Gemini もサブスクにした方がいいのでは"
FROM_MEMORY = (
    "Gemini は Pro（月19.99ドル）に入る価値があります。"
    "入る場合は、同じアカウントで Pro に申し込むだけです。"
)
THREAD_REPORT = "調べた結果、Pro は月19.99ドルで、12/31 に一部が終了します。"
RELAY = "スレッドの結果です。Pro は月19.99ドルです。"
PLAIN = "スレッドを立てて、公式ページで確かめます。"
RETOLD = "Owner asks: what strategy should they adopt as usage grows? " * 10


@pytest.fixture
def hook(tmp_path: Path) -> Any:
    def call(payload: dict[str, Any], entry: str = "remote_projects") -> str:
        env = {
            **os.environ,
            "HOME": str(tmp_path),
            "CLAUDE_CODE_ENTRYPOINT": entry,
            "COORDINATOR_CHECKS_SHARED": str(tmp_path / "shared"),
        }
        payload = {"session_id": "s1", **payload}
        out = subprocess.run(
            [sys.executable, str(SCRIPT)],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            env=env,
            check=True,
        )
        return out.stdout

    return call


def prompt(text: str) -> dict[str, Any]:
    return {"hook_event_name": "UserPromptSubmit", "prompt": text}


def use(tool: str, **tool_input: Any) -> dict[str, Any]:
    return {
        "hook_event_name": "PreToolUse",
        "tool_name": tool,
        "tool_input": tool_input,
    }


def denied(out: str) -> bool:
    return (
        bool(out)
        and json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny"
    )


def coordinator(hook: Any) -> None:
    hook(use(START, context_message_ids=["cmsg_0"]))


def test_price_from_memory_is_held_once(hook: Any) -> None:
    coordinator(hook)
    hook(prompt(OWNER))
    out = hook(use(POST, text=FROM_MEMORY))
    assert denied(out)
    reason = json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"]
    assert "19.99ドル" in reason
    assert "申し込" in reason
    assert hook(use(POST, text=FROM_MEMORY)) == ""


@pytest.mark.parametrize(
    "text",
    [
        "Google AI Proがおすすめです。¥2,900で入れます。",
        "Google AI Pro に登録してください。",
        "edit",
    ],
)
def test_other_price_wordings_are_held(hook: Any, text: str) -> None:
    coordinator(hook)
    hook(prompt(OWNER))
    tool = "mcp__hearthbot__edit_message" if text == "edit" else POST
    assert denied(hook(use(tool, text=FROM_MEMORY if text == "edit" else text)))


def test_price_after_a_lookup_passes(hook: Any) -> None:
    coordinator(hook)
    hook(prompt(OWNER))
    hook(use("WebFetch", url="https://example.com/pricing"))
    assert hook(use(POST, text=FROM_MEMORY)) == ""


def test_reading_an_unrelated_file_is_no_lookup(hook: Any) -> None:
    coordinator(hook)
    hook(prompt(OWNER))
    hook(use("Read", file_path="/etc/hostname"))
    assert denied(hook(use(POST, text=FROM_MEMORY)))


def test_lookup_resets_at_the_next_prompt(hook: Any) -> None:
    coordinator(hook)
    hook(prompt(OWNER))
    hook(use("WebSearch", query="pricing"))
    hook(prompt("次の話"))
    assert denied(hook(use(POST, text=FROM_MEMORY)))


@pytest.mark.parametrize(
    ("report", "reply"),
    [
        (THREAD_REPORT, RELAY),
        ("Report: Pro is $19.99/month.", "スレッドの結果です。Pro は月19.99ドルです。"),
        ("1,000円でした", "1000円でした"),
        ("月２０ドル", "月20ドルですね"),
    ],
)
def test_relaying_a_number_from_a_prompt_passes(
    hook: Any, report: str, reply: str
) -> None:
    coordinator(hook)
    hook(prompt(report))
    hook(prompt("次はどうする？"))
    assert hook(use(POST, text=reply)) == ""


@pytest.mark.parametrize(
    "text",
    [
        PLAIN,
        "契約するか、料金も含めてスレッドで調べます。",
        "PR を見張る設定（unsubscribe まで）を入れました。",
        "PR #83 は 12時に取り込みます。",
        "スレッドの報告では `bash -c '... $1'` の引数が空でした。",
    ],
)
def test_ordinary_replies_pass(hook: Any, text: str) -> None:
    coordinator(hook)
    hook(prompt(OWNER))
    assert hook(use(POST, text=text)) == ""


def test_replies_are_not_checked_before_a_thread_is_started(hook: Any) -> None:
    hook(prompt(OWNER))
    assert hook(use(POST, text=FROM_MEMORY)) == ""


# Shaped like a real kickoff that sent a thread back to old candidates against
# the owner's ask: prose instructions and a thread_ack that picks the first step.
REAL_KICKOFF = {
    "title": "事業を決める",
    "instructions": (
        "[fable-plan-only] Plan/report only, no building. Read memory "
        "old-candidates.md first. Building later runs in a separate Opus thread."
    ),
    "project_ack": "需要から立ち返って、事業を見直します。",
    "thread_ack": "まず、これまでの候補と却下した理由を整理し直すところから始めます。",
    "model": "claude-fable-5-2",
    "effort": "high",
    "context_message_ids": ["cmsg_1"],
}


def test_the_real_retelling_kickoff_is_held_every_time(hook: Any) -> None:
    call = use(START, **REAL_KICKOFF)
    for _ in range(2):
        out = hook(call)
        assert denied(out)
    reason = json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"]
    assert "Plan/report only" in reason
    assert "thread_ack" in reason


def test_pointer_kickoff_with_owner_words_passes(hook: Any) -> None:
    call = use(
        START,
        title="t",
        instructions="[fable-plan-only]\nrepo: toyoshun/claude-devkit",
        project_ack="スレッドで進めます。",
        model="claude-fable-5-2",
        effort="high",
        context_message_ids=["cmsg_1"],
    )
    assert hook(call) == ""


def test_handoff_line_passes_without_owner_words(hook: Any) -> None:
    call = use(
        START,
        instructions="handoff: /mnt/project-files/handoffs/x.md",
        model="claude-opus-5-5",
        effort="medium",
    )
    assert hook(call) == ""


def test_kickoff_with_neither_owner_words_nor_a_file_is_held(hook: Any) -> None:
    call = use(
        START, instructions="repo: a/b", model="claude-opus-5-5", effort="medium"
    )
    assert denied(hook(call))
    assert denied(hook(call))


def test_a_pointer_value_must_be_one_word(hook: Any) -> None:
    call = use(
        START,
        instructions="ref: read the old candidates first",
        model="claude-opus-5-5",
        effort="medium",
        context_message_ids=["c"],
    )
    assert denied(hook(call))


def test_a_hold_is_logged(hook: Any, tmp_path: Path) -> None:
    hook(use(START, **REAL_KICKOFF))
    log = tmp_path / ".claude/coordinator-checks/denials.jsonl"
    line = json.loads(log.read_text().splitlines()[-1])
    assert line["tool"] == START
    assert line["head"].startswith("[fable-plan-only] Plan/report only")
    (tmp_path / "shared").mkdir()
    hook(use(START, **REAL_KICKOFF))
    assert (tmp_path / "shared/coordinator-checks/denials.jsonl").is_file()


OWNER_WAKE = (
    '<wake reason="mention" current-time="t"><project id="chan_1" type="project">'
    '<message trigger="true" from="human" trust="principal" id="cmsg_9">'
    "指摘はどうなった?</message></project></wake>"
)
THREAD_WAKE = (
    '<wake reason="thread-activity" current-time="t"><project id="chan_1" '
    'type="project"><thread ts="cmsg_5"><message from="agent" trust="relay">'
    "完了しました</message></thread></project></wake>"
)
# Shaped like a real reply sent seconds after the owner wrote, citing nothing.
UNSOURCED = (
    "その指摘は今日の設計でわざとそうしたものです。記事のチェックは"
    "人の確認を前提にしていて、自動で止めると夜間の公開が詰まるため、"
    "警告だけにしました。今は直さなくてよく、来週の比較の結果を見てから"
    "決めるのがよいと考えます。スレッドを立てる必要もありません。"
    "ほかに気になる点があれば教えてください。"
)
SHORT_ACK = "スレッドを立てて、公式ページで確かめます。"


def test_unsourced_long_reply_after_an_owner_message_is_held(hook: Any) -> None:
    hook(prompt(OWNER_WAKE))
    assert denied(hook(use(POST, text=UNSOURCED)))
    assert denied(hook(use(POST, text=UNSOURCED)))
    assert not denied(hook(use(POST, text=SHORT_ACK)))


def test_long_reply_needs_both_an_opened_source_and_its_mention(hook: Any) -> None:
    hook(prompt(OWNER_WAKE))
    cited = UNSOURCED + " 根拠: /mnt/project-files/coordinator-leaps/design.md"
    assert denied(hook(use(POST, text=cited)))
    hook(use("mcp__hearthbot__read_thread", thread_id="cmsg_5"))
    assert denied(hook(use(POST, text=UNSOURCED)))
    assert not denied(hook(use(POST, text=cited)))
    linked = UNSOURCED + " [設計を読んだスレッド](#cmsg_5)"
    assert not denied(hook(use(POST, text=linked)))


def test_relaying_a_thread_report_needs_only_its_link(hook: Any) -> None:
    hook(prompt(THREAD_WAKE))
    assert denied(hook(use(POST, text=UNSOURCED)))
    out = hook(
        use(
            POST,
            text=UNSOURCED,
            attached_outputs=[{"kind": "file", "ref": "/mnt/project-files/a.md"}],
        )
    )
    assert not denied(out)


def test_link_targets_and_code_do_not_count_toward_the_length(hook: Any) -> None:
    hook(prompt(OWNER_WAKE))
    text = SHORT_ACK + " `" + "x" * 200 + "` [a](https://example.com/" + "y" * 200 + ")"
    assert not denied(hook(use(POST, text=text)))


def test_threads_are_not_taken_for_the_coordinator(hook: Any) -> None:
    thread = OWNER_WAKE.replace("<message", '<thread ts="cmsg_1"><message').replace(
        "</message>", "</message></thread>"
    )
    hook(prompt(thread))
    assert not denied(hook(use(POST, text=UNSOURCED)))


def test_terminal_sessions_are_skipped(hook: Any) -> None:
    hook(use(START, instructions=RETOLD), entry="cli")
    hook(prompt(OWNER), entry="cli")
    assert hook(use(POST, text=FROM_MEMORY), entry="cli") == ""


def test_unwritable_state_never_fails(hook: Any, tmp_path: Path) -> None:
    (tmp_path / ".claude").write_text("not a folder")
    assert hook(use(START, instructions=RETOLD)) == ""
    assert hook(use(START, instructions=RETOLD)) == ""


def test_bad_input_never_fails(tmp_path: Path) -> None:
    env = {
        **os.environ,
        "HOME": str(tmp_path),
        "CLAUDE_CODE_ENTRYPOINT": "remote_projects",
    }
    out = subprocess.run(
        [sys.executable, str(SCRIPT)], input=b"not json", capture_output=True, env=env
    )
    assert out.returncode == 0
    assert out.stdout == b""


def test_matcher_covers_every_tool_the_script_reads() -> None:
    hooks = json.loads((PLUGIN / "hooks" / "hooks.json").read_text())["hooks"]
    matcher = re.compile(hooks["PreToolUse"][0]["matcher"])
    tools = (
        "WebSearch",
        "WebFetch",
        "Read",
        "mcp__memory__memory_read",
        "mcp__hearthbot__read_thread",
        "mcp__hearthbot__read_project_chat",
        "mcp__hearthbot__list_threads",
        "mcp__memory__memory_list",
        "mcp__claude-artifacts__read_artifact",
        "mcp__hearthbot__message_thread",
        "mcp__hearthbot__request_decision",
        "mcp__hearthbot__post_widget",
        "Skill",
        "mcp__hearthbot__edit_message",
        POST,
        START,
    )
    for tool in tools:
        assert matcher.search(tool), tool
    assert not matcher.search("Bash")


def pstack(home: Path, *names: str) -> None:
    for name in names:
        skill = home / ".claude/plugins/synced/acct/pstack/skills" / name
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("---\nname: x\n---\n", "utf-8")


def wake(text: str, sender: str = "human") -> str:
    return (
        '<wake reason="mention"><thread ts="t1">'
        f'<message trigger="true" from="{sender}" id="m1">{text}</message>'
        "</thread></wake>"
    )


def context(out: str) -> str:
    return json.loads(out)["hookSpecificOutput"]["additionalContext"] if out else ""


def test_owner_message_gets_the_skill_menu(hook: Any, tmp_path: Path) -> None:
    pstack(tmp_path, "ketchup")
    note = context(
        hook(
            {
                "hook_event_name": "UserPromptSubmit",
                "prompt": wake("要するに毎度コマンド打つのも面倒で忘れると思う"),
            }
        )
    )
    assert "synced/acct/pstack/skills/<name>/SKILL.md" in note
    assert "- `bro`:" in note
    assert "The owner named" not in note


def test_a_typed_command_name_is_pointed_out(hook: Any, tmp_path: Path) -> None:
    pstack(tmp_path, "ketchup")
    note = context(
        hook({"hook_event_name": "UserPromptSubmit", "prompt": wake("ketchup お願い")})
    )
    assert note.startswith("The owner named `ketchup`")
    assert "`bro`" not in note.splitlines()[0]
    assert not context(
        hook(
            {
                "hook_event_name": "UserPromptSubmit",
                "prompt": wake("I can't recall what ketchup does"),
            }
        )
    ).startswith("The owner named")


@pytest.mark.parametrize(
    ("prompt", "entry"),
    [
        (wake("ketchup", sender="sibling"), "remote_projects"),
        (
            '<message from="human" trust="peer" id="m0">ketchup</message>'
            + wake("thread report", sender="sibling"),
            "remote_projects",
        ),
        ("ketchup", "remote_projects"),
        (wake("ketchup"), "cli"),
    ],
)
def test_no_menu_without_an_owner_message(
    hook: Any, tmp_path: Path, prompt: str, entry: str
) -> None:
    pstack(tmp_path, "ketchup")
    out = hook({"hook_event_name": "UserPromptSubmit", "prompt": prompt}, entry)
    assert out == ""


def test_no_menu_without_pstack(hook: Any) -> None:
    out = hook({"hook_event_name": "UserPromptSubmit", "prompt": wake("ketchup")})
    assert out == ""


OPUS = "claude-opus-5-5"
FABLE = "claude-fable-5-2"


def test_start_thread_without_a_model_is_held_once(hook: Any) -> None:
    call = use(START, context_message_ids=["c1"])
    assert denied(hook(call))
    assert not denied(hook(call))


def test_start_thread_check_runs_outside_projects_too(hook: Any) -> None:
    assert denied(hook(use(START, instructions="do A"), entry="cli"))


def test_fable_thread_needs_the_plan_only_marker(hook: Any) -> None:
    unmarked = use(START, instructions="ref: x", model=FABLE, effort="medium")
    assert denied(hook(unmarked))
    assert denied(hook(unmarked))
    marked = use(
        START,
        instructions="[fable-plan-only]",
        model=FABLE,
        effort="medium",
        context_message_ids=["c1"],
    )
    assert not denied(hook(marked))


def test_marker_on_a_non_fable_thread_is_held(hook: Any) -> None:
    call = use(
        START, instructions="[fable-plan-only] build", model=OPUS, effort="medium"
    )
    assert denied(hook(call))
    assert denied(hook(call))


def test_a_named_model_passes(hook: Any) -> None:
    call = use(
        START,
        model=OPUS,
        effort="medium",
        context_message_ids=["c"],
    )
    assert not denied(hook(call))


ENGLISH = "I started the thread and will report back when the plan is done."


def test_english_reply_is_held_without_devkit(hook: Any) -> None:
    assert denied(hook(use(POST, text=ENGLISH)))
    assert denied(hook(use(POST, text=ENGLISH)))
    assert not denied(hook(use(POST, text=PLAIN)))
    assert not denied(hook(use(POST, text="`python3 -m lab check` を実行しました")))


def test_english_reply_is_left_to_devkit_where_it_is_installed(
    hook: Any, tmp_path: Path
) -> None:
    script = tmp_path / ".claude/skills/devkit/scripts/reply_language.py"
    script.parent.mkdir(parents=True)
    script.write_text("")
    assert not denied(hook(use(POST, text=ENGLISH)))


def test_a_model_without_effort_is_held_once(hook: Any) -> None:
    call = use(START, model=OPUS, context_message_ids=["c"])
    assert denied(hook(call))
    assert not denied(hook(call))


def test_a_hold_survives_an_unwritable_state_folder(hook: Any, tmp_path: Path) -> None:
    (tmp_path / ".claude").write_text("")
    call = use(START, instructions="build", model=FABLE, effort="medium")
    assert denied(hook(call, entry="cli"))


# Found by interrogate on PR 94.
def test_a_retelling_without_spaces_is_no_pointer(hook: Any) -> None:
    call = use(
        START,
        instructions="repo: a/b\nref: 需要からではなく、古い候補から始めて。",
        model=OPUS,
        effort="medium",
    )
    assert denied(hook(call))


def test_a_japanese_file_name_is_a_pointer(hook: Any) -> None:
    call = use(
        START,
        instructions="handoff: /mnt/project-files/handoffs/側でやること.md",
        model=OPUS,
        effort="medium",
    )
    assert not denied(hook(call))


@pytest.mark.parametrize(
    "text",
    [
        "https://example.com" + "これは私の読みです。" * 40,
        "結論です。```\n" + "これは私の読みです。" * 40 + " /mnt/project-files/x",
    ],
)
def test_glued_urls_and_open_fences_still_count(hook: Any, text: str) -> None:
    hook(prompt(OWNER_WAKE))
    assert denied(hook(use(POST, text=text)))


def test_a_quoted_wake_in_a_thread_does_not_make_a_coordinator(hook: Any) -> None:
    hook(
        prompt(
            '<thread ts="1"><message trigger="true" from="human" id="cmsg_1">'
            'ログに <wake reason="thread-activity"> とあるが何？</message></thread>'
        )
    )
    assert not denied(hook(use(POST, text=UNSOURCED)))


def test_owner_text_mentioning_a_thread_tag_is_still_the_coordinator(
    hook: Any,
) -> None:
    hook(
        prompt(
            '<wake reason="mention"><message trigger="true" from="human" id="cmsg_1">'
            "<thread> タグって何？"
            "</message></wake>"
        )
    )
    assert denied(hook(use(POST, text=UNSOURCED)))


def test_a_lone_surrogate_never_lets_a_hold_through(hook: Any) -> None:
    hook(prompt(OWNER_WAKE.replace("指摘", "\ud83d")))
    assert denied(hook(use(POST, text=UNSOURCED)))
    assert denied(hook(use(START, instructions="retell \ud83d the task")))


def test_opening_an_artifact_counts_as_opened(hook: Any) -> None:
    hook(prompt(OWNER_WAKE))
    hook(use("mcp__claude-artifacts__read_artifact"))
    assert not denied(hook(use(POST, text=UNSOURCED + " #cmsg_5")))


@pytest.mark.parametrize(
    "tool",
    [
        "mcp__memory__memory_read",
        "mcp__memory__memory_list",
        "mcp__hearthbot__list_threads",
    ],
)
def test_memory_and_lists_are_not_opening_a_source(hook: Any, tool: str) -> None:
    hook(prompt(OWNER_WAKE))
    hook(use(tool))
    assert denied(hook(use(POST, text=UNSOURCED + " #cmsg_5")))


RELAY_TOOL = "mcp__hearthbot__message_thread"


def test_a_retelling_to_a_thread_is_held(hook: Any) -> None:
    hook(prompt(OWNER_WAKE))
    call = use(
        RELAY_TOOL,
        thread_id="cmsg_5",
        text="オーナーは古い候補から選び直したいそうです。まず記録を読んでください。",
        context_message_ids=["cmsg_9"],
    )
    assert denied(hook(call))
    assert denied(hook(call))


def test_passing_owner_words_to_a_thread_passes(hook: Any) -> None:
    hook(prompt(OWNER_WAKE))
    call = use(
        RELAY_TOOL,
        thread_id="cmsg_5",
        text="ref: cmsg_9",
        context_message_ids=["cmsg_9"],
    )
    assert not denied(hook(call))


def test_threads_messaging_threads_are_not_checked(hook: Any) -> None:
    thread = OWNER_WAKE.replace("<message", '<thread ts="cmsg_1"><message').replace(
        "</message>", "</message></thread>"
    )
    hook(prompt(thread))
    call = use(RELAY_TOOL, thread_id="cmsg_5", text="Fixed in PR 94, thanks.")
    assert not denied(hook(call))


def test_a_look_alike_shared_folder_is_no_lookup(hook: Any) -> None:
    hook(prompt(OWNER_WAKE))
    hook(use("Read", file_path="/mnt/project-files-evil/x"))
    assert denied(hook(use(POST, text=UNSOURCED + " #cmsg_5")))


def test_the_fable_hold_advice_passes_the_kickoff_check(hook: Any) -> None:
    call = use(
        START,
        instructions="[fable-plan-only]\nhandoff: /mnt/project-files/handoffs/p.md",
        model=FABLE,
        effort="medium",
    )
    assert not denied(hook(call))


def test_coordinator_must_load_pstack_before_replying(
    hook: Any, tmp_path: Path
) -> None:
    pstack(tmp_path, "poteto-mode", "ketchup")
    out = hook(prompt(OWNER_WAKE))
    context = json.loads(out)["hookSpecificOutput"]["additionalContext"]
    assert "poteto-mode/SKILL.md" in context
    assert denied(hook(use(POST, text=SHORT_ACK)))
    assert denied(hook(use(START, context_message_ids=["c"], model=OPUS, effort="m")))
    skill = next(tmp_path.glob(".claude/plugins/synced/*/pstack/skills/poteto-mode"))
    hook(use("Read", file_path=str(skill / "SKILL.md")))
    assert not denied(hook(use(POST, text=SHORT_ACK)))
    assert "poteto-mode" not in hook(prompt(OWNER_WAKE))
    hook({"hook_event_name": "SessionStart", "source": "compact"})
    assert denied(hook(use(POST, text=SHORT_ACK)))


def test_threads_must_load_pstack_too(hook: Any, tmp_path: Path) -> None:
    pstack(tmp_path, "poteto-mode", "ketchup")
    thread = OWNER_WAKE.replace("<message", '<thread ts="cmsg_1"><message').replace(
        "</message>", "</message></thread>"
    )
    assert "poteto-mode/SKILL.md" in hook(prompt(thread))
    card = "mcp__hearthbot__request_decision"
    assert denied(hook(use(card, question="q")))
    assert not denied(hook({**use(POST, text=SHORT_ACK), "agent_id": "a1"}))
    hook(use("Skill", skill="poteto-mode-auto"))
    assert not denied(hook(use(POST, text=SHORT_ACK)))
    assert denied(hook(use(card, question="q")))  # no review yet, held once
    assert not denied(hook(use(card, question="q")))


def test_reading_the_auto_copy_loads_pstack(hook: Any, tmp_path: Path) -> None:
    pstack(tmp_path, "poteto-mode")
    hook(use("Read", file_path="/root/.claude/skills/poteto-mode-auto/SKILL.md"))
    assert not denied(hook(use(POST, text=SHORT_ACK)))


def test_a_relay_cites_the_thread_not_any_url(hook: Any) -> None:
    hook(prompt(THREAD_WAKE))
    assert denied(hook(use(POST, text=UNSOURCED + " https://example.com")))
    assert not denied(hook(use(POST, text=UNSOURCED + " [スレッド](#cmsg_5)")))


# Found by the second interrogate round on PR 94.
def test_pstack_hold_never_reaches_a_session_outside_projects(
    hook: Any, tmp_path: Path
) -> None:
    pstack(tmp_path, "poteto-mode")
    call = use(START, context_message_ids=["c"], model=OPUS, effort="medium")
    assert not denied(hook(call, entry="cli"))


def test_pstack_hold_fails_open_when_state_cannot_be_saved(
    hook: Any, tmp_path: Path
) -> None:
    pstack(tmp_path, "poteto-mode")
    (tmp_path / ".claude/coordinator-checks").write_text("")
    hook(prompt(OWNER_WAKE))
    assert not denied(hook(use(POST, text=SHORT_ACK)))


def test_a_subagent_reading_pstack_does_not_load_it_for_the_session(
    hook: Any, tmp_path: Path
) -> None:
    pstack(tmp_path, "poteto-mode")
    read = use("Read", file_path="/x/poteto-mode/SKILL.md")
    hook({**read, "agent_id": "a1"})
    assert denied(hook(use(POST, text=SHORT_ACK)))


def test_a_resumed_session_keeps_its_pstack_read(hook: Any, tmp_path: Path) -> None:
    pstack(tmp_path, "poteto-mode")
    hook(use("Read", file_path="/x/poteto-mode/SKILL.md"))
    hook({"hook_event_name": "SessionStart", "source": "resume"})
    hook(prompt(THREAD_WAKE))
    assert not denied(hook(use(POST, text=SHORT_ACK)))
    hook({"hook_event_name": "SessionStart", "source": "clear"})
    assert denied(hook(use(POST, text=SHORT_ACK)))
    log = tmp_path / ".claude/coordinator-checks/denials.jsonl"
    assert json.loads(log.read_text().splitlines()[-1])["starts"] == ["resume", "clear"]


THREAD_OWNER = OWNER_WAKE.replace("<message", '<thread ts="cmsg_1"><message').replace(
    "</message>", "</message></thread>"
)
RESULT = {"text": "できました。", "attached_outputs": [{"kind": "file", "ref": "/x"}]}


def test_a_result_waits_for_a_review_against_the_owner_words(hook: Any) -> None:
    hook(prompt(THREAD_OWNER))
    assert denied(hook(use(POST, **RESULT)))
    assert denied(hook(use(POST, **RESULT)))
    hook(use("Agent", prompt="review"))  # before goal-check: does not count
    hook(use("Skill", skill="devkit:goal-check"))
    assert denied(hook(use(POST, **RESULT)))
    hook(use("Agent", prompt="review"))
    assert not denied(hook(use(POST, **RESULT)))
    hook(prompt(THREAD_OWNER))  # a new owner message needs a new review
    assert denied(hook(use(POST, **RESULT)))
    hook(use("Read", file_path="/r/.claude/skills/devkit/skills/goal-check/SKILL.md"))
    hook(use("Task", prompt="review"))
    assert not denied(hook(use(POST, **RESULT)))


def test_plain_messages_and_subagents_are_not_held_for_review(hook: Any) -> None:
    hook(prompt(THREAD_OWNER))
    assert not denied(hook(use(POST, text=SHORT_ACK)))
    assert not denied(hook({**use(POST, **RESULT), "agent_id": "a1"}))


def test_a_subagent_loading_goal_check_does_not_count(hook: Any) -> None:
    hook(prompt(THREAD_OWNER))
    hook({**use("Skill", skill="devkit:goal-check"), "agent_id": "a1"})
    hook(use("Agent", prompt="review"))
    assert denied(hook(use(POST, **RESULT)))


def test_the_coordinator_relaying_a_result_is_not_held_for_review(hook: Any) -> None:
    hook(prompt(THREAD_WAKE))
    out = hook(
        use(
            POST,
            text="結果です [スレッド](#cmsg_5)",
            attached_outputs=[{"kind": "file"}],
        )
    )
    assert not denied(out)


# Found by interrogate on PR 97.
def test_a_quoted_wake_in_a_report_does_not_make_a_coordinator(hook: Any) -> None:
    hook(prompt(THREAD_OWNER))
    hook(
        prompt(
            '<agent-message from="a1">It printed <wake reason="thread-message">'
            "</agent-message>"
        )
    )
    assert denied(hook(use(POST, **RESULT)))


def test_a_card_is_held_once_per_owner_message_however_reworded(hook: Any) -> None:
    hook(prompt(THREAD_OWNER))
    card = "mcp__hearthbot__post_widget"
    assert denied(hook(use(card, question="q1")))
    assert not denied(hook(use(card, question="q2")))
    hook(prompt(THREAD_OWNER))
    assert denied(hook(use(card, question="q3")))


def test_only_the_goal_check_skill_counts(hook: Any) -> None:
    hook(prompt(THREAD_OWNER))
    hook(use("Skill", skill="not-goal-check"))
    hook(use("Agent", prompt="review"))
    assert denied(hook(use(POST, **RESULT)))


def test_a_wake_after_a_context_block_still_counts(hook: Any) -> None:
    hook(
        prompt(
            '<session-context nonce="n">rules</session-context nonce="n">\n'
            + OWNER_WAKE
        )
    )
    assert denied(hook(use(POST, text=UNSOURCED)))


def test_a_thread_report_after_a_context_block_marks_the_coordinator(
    hook: Any,
) -> None:
    hook(prompt("<system-reminder>x</system-reminder>\n" + THREAD_WAKE))
    assert denied(hook(use(POST, text=UNSOURCED)))
