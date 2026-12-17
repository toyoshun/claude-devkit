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
        env = {**os.environ, "HOME": str(tmp_path), "CLAUDE_CODE_ENTRYPOINT": entry}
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
    hook(use(START, instructions="Model Opus.", context_message_ids=["cmsg_0"]))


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


def test_long_note_without_owner_words_is_held_once(hook: Any) -> None:
    call = use(
        START, title="t", instructions=RETOLD, model="claude-opus-5-5", effort="medium"
    )
    assert denied(hook(call))
    assert hook(call) == ""


def test_long_note_with_owner_words_passes(hook: Any) -> None:
    out = hook(
        use(
            START,
            instructions=RETOLD,
            model="claude-opus-5-5",
            effort="medium",
            context_message_ids=["cmsg_1"],
        )
    )
    assert out == ""


def test_short_routing_note_passes(hook: Any) -> None:
    assert (
        hook(
            use(
                START,
                instructions="Repo claude-devkit.",
                model="claude-opus-5-5",
                effort="medium",
            )
        )
        == ""
    )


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
    call = use(START, instructions="do A", context_message_ids=["c1"])
    assert denied(hook(call))
    assert not denied(hook(call))


def test_start_thread_check_runs_outside_projects_too(hook: Any) -> None:
    assert denied(hook(use(START, instructions="do A"), entry="cli"))


def test_fable_thread_needs_the_plan_only_marker(hook: Any) -> None:
    unmarked = use(START, instructions="build it", model=FABLE, effort="medium")
    assert denied(hook(unmarked))
    assert denied(hook(unmarked))
    marked = use(
        START,
        instructions="[fable-plan-only] write the plan",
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
        instructions="run it",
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
    call = use(START, instructions="run it", model=OPUS, context_message_ids=["c"])
    assert denied(hook(call))
    assert not denied(hook(call))


def test_a_hold_survives_an_unwritable_state_folder(hook: Any, tmp_path: Path) -> None:
    (tmp_path / ".claude").write_text("")
    call = use(START, instructions="build", model=FABLE, effort="medium")
    assert denied(hook(call, entry="cli"))
