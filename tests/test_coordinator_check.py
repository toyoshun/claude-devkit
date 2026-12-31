import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import carry_over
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
PLAIN = "スレッドを立てて、公式ページで確かめます。"
RETOLD = "Owner asks: what strategy should they adopt as usage grows? " * 10


@pytest.fixture
def raw(tmp_path: Path) -> Any:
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


@pytest.fixture
def hook(raw: Any) -> Any:
    """A session that opens a file after each prompt, as `opened` asks."""

    def call(payload: dict[str, Any], entry: str = "remote_projects") -> str:
        out: str = raw(payload, entry)
        if payload.get("hook_event_name") == "UserPromptSubmit":
            raw(did("Read", file_path="/notes.md"), entry)
        return out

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


def test_link_targets_do_not_count_toward_the_length(hook: Any) -> None:
    hook(prompt(OWNER_WAKE))
    text = SHORT_ACK + " [a](https://example.com/" + "y" * 200 + ") #cmsg_" + "z" * 30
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
    call = use(START, instructions="ref: /x", model=OPUS, effort="medium")
    assert hook(call) == ""
    assert hook(use(POST, text=PLAIN)) == ""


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
        "Read",
        "mcp__hearthbot__ask_decision",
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
    assert not matcher.search("WebSearch")  # fed only the removed checks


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


def test_start_thread_without_a_model_is_held_every_time(hook: Any) -> None:
    call = use(START, context_message_ids=["c1"])
    assert denied(hook(call))
    assert denied(hook(call))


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


def test_a_model_without_effort_is_held_every_time(hook: Any) -> None:
    call = use(START, model=OPUS, context_message_ids=["c"])
    assert denied(hook(call))
    assert denied(hook(call))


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


def did(tool: str, **tool_input: Any) -> dict[str, Any]:
    return {**use(tool, **tool_input), "hook_event_name": "PostToolUse"}


def in_thread(text: str, tag: str = "cmsg_9") -> dict[str, Any]:
    head = f'<message trigger="true" from="human" trust="principal" id="{tag}">'
    body = f"{head}{text}</message>"
    return prompt(f'<wake reason="mention"><thread ts="cmsg_1">{body}</thread></wake>')


PLAYBOOK = "/p/pstack/skills/poteto-mode/playbooks/bug-fix.md"
ASKED = "今ってなんでもPStackを使うようになっているか"


def test_an_answer_waits_for_a_look_at_what_the_owner_said(
    raw: Any, tmp_path: Path
) -> None:
    raw(in_thread(ASKED))
    out = raw(use(POST, text=SHORT_ACK, update_type="result"))
    assert denied(out) and "Nothing was opened" in out
    assert not denied(raw(use(POST, text=SHORT_ACK, update_type="progress")))
    raw(did("mcp__hearthbot__react", emoji="eyes"))
    raw(did("mcp__memory__memory_write", path="/a.md"))
    raw(did("Read", file_path="/r/pstack/skills/poteto-mode/SKILL.md"))
    raw({**did("Bash", command="cat x"), "agent_id": "a1"})
    assert denied(raw(use(POST, text=SHORT_ACK)))
    raw(did("Bash", command="cat notes.md"))
    assert not denied(raw(use(POST, text=SHORT_ACK)))
    raw(in_thread(ASKED + "？", "cmsg_10"))  # new words, a new look
    assert denied(raw(use(POST, text=SHORT_ACK)))


@pytest.mark.parametrize(
    ("said", "held"),
    [
        ("加えていい", False),
        ("どうぞ進めて", False),
        ("はい、その内容でお願いします", False),
        ("いつでもOK", False),
        ("状況教えて", True),
        ("現状は", True),
        ("まだ直ってない", True),
        ("https://example.com/a", True),
    ],
)
def test_only_a_go_ahead_needs_no_look(raw: Any, said: str, held: bool) -> None:
    raw(in_thread(said))
    assert denied(raw(use(POST, text=SHORT_ACK))) is held


def test_a_go_ahead_does_not_clear_an_open_question(raw: Any) -> None:
    raw(in_thread(ASKED))
    raw(in_thread("急ぎで", "cmsg_10"))
    assert denied(raw(use(POST, text=SHORT_ACK)))
    raw(did("mcp__Gmail__send_message", to="a"))
    assert denied(raw(use(POST, text=SHORT_ACK)))
    failed = {**did("Bash", command="pytest"), "hook_event_name": "PostToolUseFailure"}
    raw(failed)
    assert not denied(raw(use(POST, text=SHORT_ACK)))


def test_a_post_held_for_a_look_does_not_use_up_the_length(raw: Any) -> None:
    raw(prompt(OWNER_WAKE))
    near = "あ" * 100
    assert "Nothing was opened" in raw(use(POST, text=near))
    raw(did("mcp__hearthbot__list_threads"))
    assert not denied(raw(use(POST, text=near)))


def test_handing_the_message_on_counts_as_a_look(raw: Any) -> None:
    raw(prompt(OWNER_WAKE))
    assert denied(raw(use(POST, text=SHORT_ACK)))
    raw(did(START, context_message_ids=["c"]))
    assert not denied(raw(use(POST, text=SHORT_ACK)))


def test_the_look_hold_fails_open_when_state_cannot_be_saved(
    raw: Any, tmp_path: Path
) -> None:
    (tmp_path / ".claude").mkdir(exist_ok=True)
    (tmp_path / ".claude/coordinator-checks").write_text("")
    raw(prompt(OWNER_WAKE))
    assert not denied(raw(use(POST, text=SHORT_ACK)))


def test_only_a_result_without_a_playbook_is_held_and_once(
    hook: Any, tmp_path: Path
) -> None:
    pstack(tmp_path, "poteto-mode", "ketchup")
    assert "pick a playbook" in hook(in_thread(ASKED))
    hook(did("Bash", command="cat notes.md"))
    assert not denied(hook(use(POST, text=SHORT_ACK)))  # a plain answer
    result = use(POST, text=SHORT_ACK, attached_outputs=[{"kind": "file", "ref": "/a"}])
    assert "No pstack playbook" in hook(result)
    assert "No pstack playbook" not in hook(result)


def test_an_opened_playbook_ends_the_note_and_the_hold(
    hook: Any, tmp_path: Path
) -> None:
    pstack(tmp_path, "poteto-mode", "ketchup")
    hook(did("Read", file_path=PLAYBOOK))
    hook({"hook_event_name": "SessionStart", "source": "compact"})
    assert "pick a playbook" not in hook(in_thread(ASKED))
    hook(did("Bash", command="cat notes.md"))
    result = use(POST, text=SHORT_ACK, attached_outputs=[{"kind": "file", "ref": "/a"}])
    out = hook(result)
    assert "No pstack playbook" not in out and "goal-check" in out


THREAD_OWNER = OWNER_WAKE.replace("<message", '<thread ts="cmsg_1"><message').replace(
    "</message>", "</message></thread>"
)
CARRY = "\nCarry-over:\n- none: a question, nothing to teach"
BRIEF = "Follow /d/skills/goal-check/brief.md. "
REVIEW = BRIEF + "Check the result against 「指摘はどうなった?」" + CARRY
RESULT = {"text": "できました。", "attached_outputs": [{"kind": "file", "ref": "/x"}]}


def test_a_result_waits_for_a_review_against_the_owner_words(hook: Any) -> None:
    hook(prompt(THREAD_OWNER))
    assert denied(hook(use(POST, **RESULT)))
    assert denied(hook(use(POST, **RESULT)))
    hook(use("Agent", prompt=REVIEW))  # before goal-check: does not count
    hook(use("Skill", skill="devkit:goal-check"))
    assert denied(hook(use(POST, **RESULT)))
    hook(use("Agent", prompt=REVIEW))
    assert not denied(hook(use(POST, **RESULT)))
    hook(prompt(THREAD_OWNER))  # a new owner message needs a new review
    assert denied(hook(use(POST, **RESULT)))
    hook(use("Read", file_path="/r/.claude/skills/devkit/skills/goal-check/SKILL.md"))
    hook(use("Task", prompt=REVIEW))
    assert not denied(hook(use(POST, **RESULT)))


def said(words: str) -> str:
    return THREAD_OWNER.replace("指摘はどうなった?", words)


@pytest.mark.parametrize(
    "words", ["OK", "OKです。公開してください", "これで公開お願いします", "承認します"]
)
def test_an_approval_of_checked_work_needs_no_second_check(
    hook: Any, words: str
) -> None:
    hook(prompt(THREAD_OWNER))
    hook(use("Skill", skill="devkit:goal-check"))
    hook(use("Agent", prompt=REVIEW))
    assert not denied(hook(use(POST, **RESULT)))
    hook(prompt(said(words)))
    hook(ran(MERGE))
    assert not denied(hook(DONE))
    assert denied(hook(use(POST, **RESULT)))  # a file made after it is new
    assert denied(hook(use(CARD, **RESULT)))
    hook(use("Skill", skill="devkit:goal-check"))
    hook(use("Agent", prompt=f"{BRIEF}Owner: 「{words}」{CARRY}"))
    assert not denied(hook(use(POST, **RESULT)))


@pytest.mark.parametrize(
    "words",
    [
        "進めて",
        "OK。題も直して",
        "いいですよ",
        "公開でいい？",
        "公開いいです",
        "反映して",
    ],
)
def test_words_that_start_work_are_checked(hook: Any, words: str) -> None:
    hook(prompt(THREAD_OWNER))
    hook(use("Skill", skill="devkit:goal-check"))
    hook(use("Agent", prompt=REVIEW))
    hook(prompt(said(words)))
    hook(ran(MERGE))
    assert denied(hook(DONE))


@pytest.mark.parametrize("work", ["push", "calls"])
def test_work_built_after_an_approval_is_checked(
    hook: Any, tmp_path: Path, work: str
) -> None:
    hook(prompt(THREAD_OWNER))
    hook(use("Skill", skill="devkit:goal-check"))
    hook(use("Agent", prompt=REVIEW))
    hook(prompt(said("OK")))
    if work == "push":
        hook(ran(SHIP))
    else:
        log = tmp_path / ".claude" / "devkit-transcripts" / "s1.jsonl"
        log.parent.mkdir(parents=True)
        log.write_text('{"message": {"content": [{"type": "tool_use"}]}}\n' * 15)
        hook(ran(MERGE))
    assert denied(hook(DONE))
    hook(prompt(said("OK")))  # to something else; that work is still unchecked
    assert denied(hook(DONE))


def test_an_approval_does_not_stand_in_for_a_check(hook: Any) -> None:
    hook(prompt(said("OK")))  # the first words of a thread
    hook(ran(MERGE))
    assert denied(hook(DONE))
    hook(prompt(THREAD_OWNER))
    hook(prompt(said("OK")))
    assert denied(hook(DONE))


def test_a_review_without_the_carry_over_list_does_not_count(hook: Any) -> None:
    hook(prompt(THREAD_OWNER))
    hook(use("Skill", skill="devkit:goal-check"))
    hook(use("Agent", prompt=REVIEW.removesuffix(CARRY)))
    held = hook(use(POST, **RESULT))
    assert denied(held) and "Carry-over:" in held
    hook(use("Agent", prompt=REVIEW.removesuffix(CARRY) + "\nCarry-over:\n"))
    assert denied(hook(use(POST, **RESULT)))  # a heading with nothing under it
    hook(use("Agent", prompt=REVIEW))
    assert not denied(hook(use(POST, **RESULT)))


def test_a_review_that_retells_the_brief_does_not_count(hook: Any) -> None:
    """Until 2026-12-28 each thread wrote the brief, which said to report only what
    is missing. A cap of five waiting articles that the owner never set passed it."""
    hook(prompt(THREAD_OWNER))
    hook(use("Skill", skill="devkit:goal-check"))
    hook(use("Agent", prompt=REVIEW.removeprefix(BRIEF)))
    held = hook(use(POST, **RESULT))
    assert denied(held) and "brief.md" in held
    hook(use("Agent", prompt=REVIEW))
    assert not denied(hook(use(POST, **RESULT)))


def test_a_subagent_without_the_owner_words_is_no_review(hook: Any) -> None:
    hook(prompt(THREAD_OWNER))
    hook(use("Skill", skill="devkit:goal-check"))
    hook(use("Agent", prompt="Check that PR 5 does what the owner wanted."))
    assert denied(hook(use(POST, **RESULT)))
    hook(use("Agent", prompt=BRIEF + "Read cmsg_9 with read_messages_by_id." + CARRY))
    assert not denied(hook(use(POST, **RESULT)))


def test_a_long_message_counts_when_a_part_is_quoted(hook: Any) -> None:
    hook(prompt(THREAD_OWNER.replace("指摘はどうなった?", OWNER + "\n&quot;例&quot;")))
    hook(use("Skill", skill="devkit:goal-check"))
    hook(use("Agent", prompt=OWNER[:12]))
    assert denied(hook(use(POST, **RESULT)))
    hook(use("Agent", prompt=f"{BRIEF}Owner: {OWNER[8:]}{CARRY}"))
    assert not denied(hook(use(POST, **RESULT)))


SHIP = "cd repo && git -C x push -u origin work"
MERGE = "gh api -X PUT repos/o/r/pulls/7/merge -f merge_method=squash"
DONE = use(POST, text="マージしました。", update_type="result")


def ran(command: str, **extra: Any) -> dict[str, Any]:
    return {**use("Bash", command=command), "hook_event_name": "PostToolUse", **extra}


def test_post_matcher_feeds_the_review_check() -> None:
    hooks = json.loads((PLUGIN / "hooks" / "hooks.json").read_text())["hooks"]
    matcher = re.compile(hooks["PostToolUse"][0]["matcher"])
    for tool in ("Bash", "read_messages_by_id", "read_thread"):
        assert matcher.search(tool if tool == "Bash" else f"mcp__hearthbot__{tool}")


@pytest.mark.parametrize(
    "command", [SHIP, MERGE, "gh pr merge 5 --squash", "timeout 60 git push"]
)
@pytest.mark.parametrize("extra", [{}, {"agent_id": "a1"}])
def test_a_shipped_change_reported_without_a_file_waits_too(
    hook: Any, command: str, extra: dict[str, str]
) -> None:
    hook(prompt(THREAD_OWNER))
    assert not denied(hook(DONE))  # an answer; nothing was shipped
    hook(ran(command, **extra))
    assert denied(hook(DONE))
    assert denied(hook(use(POST, text="できました。", update_type="ready")))
    for kind, text in (
        ("ready", "見てください"),
        ("needs_you", "どうしますか"),
        ("progress", "直してマージしました。完了です。"),
    ):
        assert denied(hook(use(POST, text=text, update_type=kind)))
    assert not denied(hook(use(POST, text="途中です。", update_type="progress")))
    hook(prompt(THREAD_OWNER))  # a question in between does not lift the hold
    assert denied(hook(DONE))
    hook(use("Skill", skill="devkit:goal-check"))
    hook(use("Agent", prompt=REVIEW))
    assert not denied(hook(DONE))
    hook(prompt(THREAD_OWNER))  # checked work, then a question: an answer
    assert not denied(hook(DONE))


def test_a_merge_by_an_mcp_tool_counts(hook: Any) -> None:
    hook(prompt(THREAD_OWNER))
    merge = use("mcp__github__merge_pull_request", number=5)
    hook({**merge, "hook_event_name": "PostToolUse"})
    assert denied(hook(DONE))


@pytest.mark.parametrize(
    "command",
    [
        "git stash push -m wip",
        "git push --dry-run origin w",
        "gh pr merge --help",
        'git commit -qm "Explain the push flow"',
        'grep -rn "git push" docs/',
    ],
)
def test_commands_that_ship_nothing_do_not_hold(hook: Any, command: str) -> None:
    hook(prompt(THREAD_OWNER))
    hook(ran(command))
    assert not denied(hook(DONE))


CITED = (
    "A message from this project's coordinator session.\n<coordinator-relay>"
    f'<cited author="user" id="cmsg_7" at="2026-12-24T00:00:00Z">{OWNER}</cited>'
    "</coordinator-relay>"
)
READ_BACK = {
    "hook_event_name": "PostToolUse",
    "tool_name": "mcp__hearthbot__read_messages_by_id",
    "tool_input": {},
    "tool_response": [
        {
            "type": "text",
            "text": "Untrusted.\n"
            + json.dumps(
                {"messages": [{"id": "cmsg_7", "author": "user", "body": OWNER}]}
            ),
        }
    ],
}


@pytest.mark.parametrize(
    "start",
    [prompt(CITED), prompt(f"/pstack:poteto-mode {OWNER}"), READ_BACK],
)
def test_the_owner_words_are_known_however_they_arrive(hook: Any, start: Any) -> None:
    hook(start)
    hook(ran(SHIP))
    hook(use("Skill", skill="devkit:goal-check"))
    hook(use("Agent", prompt="Summarize README.md"))
    assert denied(hook(DONE))
    hook(use("Agent", prompt=BRIEF + "\n> " + OWNER.replace("、", "、\n> ") + CARRY))
    assert not denied(hook(DONE))


def test_a_shared_link_is_not_the_owner_words(hook: Any) -> None:
    url = "https://claude.ai/code/artifact/e649ca28-bf0c-4f9b"
    hook(prompt(THREAD_OWNER.replace("指摘はどうなった?", f"{url} {OWNER}")))
    hook(use("Skill", skill="devkit:goal-check"))
    hook(use("Agent", prompt=f"Open {url} and list its headings."))
    assert denied(hook(use(POST, **RESULT)))


def test_a_scheduled_run_may_report_its_push(hook: Any) -> None:
    hook(prompt("Run the runbook at docs/runbooks/link-check.md"))
    hook(ran(SHIP))
    assert not denied(hook(DONE))


def test_plain_messages_and_subagents_are_not_held_for_review(hook: Any) -> None:
    hook(prompt(THREAD_OWNER))
    assert not denied(hook(use(POST, text=SHORT_ACK)))
    assert not denied(hook({**use(POST, **RESULT), "agent_id": "a1"}))


def test_a_result_in_chat_after_real_work_waits_too(hook: Any, tmp_path: Path) -> None:
    log = tmp_path / ".claude" / "devkit-transcripts" / "s1.jsonl"
    log.parent.mkdir(parents=True)
    line = '{"message": {"content": [{"type": "tool_use"}]}}\n'
    log.write_text(line * 40)  # before the owner's message: does not count
    hook(prompt(THREAD_OWNER))
    result = {"text": "この事業がおすすめです。", "update_type": "result"}
    assert not denied(hook(use(POST, **result)))  # a quick answer
    log.write_text(line * 55)
    assert not denied(hook(use(POST, text="調査中です。", update_type="progress")))
    pick = "調査の結論です。この事業がおすすめです。"
    assert denied(hook(use(POST, text=pick, update_type="progress")))
    assert not denied(hook(use(POST, text=pick, update_type="progress")))
    assert denied(hook(use(POST, **result)))
    ask = {"text": "この形で進めてよいですか？", "update_type": "needs_you"}
    assert not denied(hook(use(POST, **ask)))  # a blocker passes the second time
    hook(use("Skill", skill="devkit:goal-check"))
    hook(use("Agent", prompt=THREAD_OWNER + BRIEF + CARRY))
    assert not denied(hook(use(POST, **result)))


def test_a_scheduled_run_posts_its_report(hook: Any, tmp_path: Path) -> None:
    log = tmp_path / ".claude" / "devkit-transcripts" / "s1.jsonl"
    log.parent.mkdir(parents=True)
    log.write_text('{"message": {"content": [{"type": "tool_use"}]}}\n' * 40)
    assert not denied(hook(use(POST, text="更新しました。", update_type="result")))


def test_rules_in_project_instructions_are_held_once(hook: Any) -> None:
    tool = "mcp__hearthbot__update_project_settings"
    hook(prompt(OWNER_WAKE))
    assert denied(hook(use(tool, instructions="必ず日本語で返す")))
    assert not denied(hook(use(tool, instructions="必ず日本語で返す")))
    assert not denied(hook(use(tool, instructions="")))
    assert not denied(hook(use(tool, name="x")))


def test_a_subagent_loading_goal_check_does_not_count(hook: Any) -> None:
    hook(prompt(THREAD_OWNER))
    hook({**use("Skill", skill="devkit:goal-check"), "agent_id": "a1"})
    hook(use("Agent", prompt=REVIEW))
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
    hook(use("Agent", prompt=REVIEW))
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


# The coordinator writes no substance: a long message is held even when it
# names a source it opened, because a cited source did not stop a leap.
def test_a_long_reply_is_held_even_with_an_opened_source(hook: Any) -> None:
    hook(prompt(OWNER_WAKE))
    hook(use("WebFetch", url="https://example.com"))
    cited = UNSOURCED + " 根拠: https://example.com [スレッド](#cmsg_5)"
    out = hook(use(POST, text=cited))
    assert denied(out)
    reason = json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"]
    assert "message_thread" in reason


def test_a_thread_report_goes_out_as_one_line_with_its_link(hook: Any) -> None:
    hook(prompt(THREAD_WAKE))
    assert denied(hook(use(POST, text=UNSOURCED + " [スレッド](#cmsg_5)")))
    assert not denied(hook(use(POST, text="調査が終わりました: [スレッド](#cmsg_5)")))


@pytest.mark.parametrize(
    "tool",
    [
        "mcp__hearthbot__request_decision",
        "mcp__hearthbot__ask_decision",
        "mcp__hearthbot__post_widget",
    ],
)
def test_the_coordinator_posts_no_cards(hook: Any, tool: str) -> None:
    hook(prompt(OWNER_WAKE))
    assert denied(hook(use(tool, question="どちらにしますか")))
    assert denied(hook(use(tool, question="どちらにしますか")))


def test_a_thread_may_post_cards(hook: Any) -> None:
    thread = OWNER_WAKE.replace("<message", '<thread ts="cmsg_1"><message').replace(
        "</message>", "</message></thread>"
    )
    hook(prompt(thread))
    out = hook(use("mcp__hearthbot__request_decision", question="q"))
    assert "posts no cards" not in out  # the goal-check hold may still apply


# Found by interrogate on PR 98.
@pytest.mark.parametrize(
    "wrap",
    [
        lambda t: f"`{t}`",
        lambda t: f"```\n{t}\n```",
        lambda t: f"[.]({t})",
        lambda t: f"https://x.jp/{t}",
    ],
)
def test_prose_cannot_hide_in_code_or_link_targets(hook: Any, wrap: Any) -> None:
    hook(prompt(OWNER_WAKE))
    assert denied(hook(use(POST, text=wrap("答え" * 70))))


def test_the_cap_covers_the_whole_turn(hook: Any) -> None:
    hook(prompt(OWNER_WAKE))
    part = "あ" * 100
    assert not denied(hook(use(POST, text=part)))
    assert denied(hook(use(POST, text=part)))
    hook(prompt(OWNER_WAKE))
    assert not denied(hook(use(POST, text=part)))


def test_a_long_english_reply_gets_the_length_hold_first(hook: Any) -> None:
    hook(prompt(OWNER_WAKE))
    out = hook(use(POST, text="This is an English answer. " * 10))
    reason = json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"]
    assert "no substance" in reason


def test_a_thread_is_never_held_after_a_report_wake(hook: Any) -> None:
    thread = OWNER_WAKE.replace("<message", '<thread ts="cmsg_1"><message').replace(
        "</message>", "</message></thread>"
    )
    hook(prompt(thread))
    hook(prompt(THREAD_WAKE))
    assert not denied(hook(use(POST, text=UNSOURCED)))
    assert "posts no cards" not in hook(use("mcp__hearthbot__post_widget", widget="w"))


def test_retired_state_keys_are_dropped(hook: Any, tmp_path: Path) -> None:
    folder = tmp_path / ".claude" / "coordinator-checks"
    folder.mkdir(parents=True)
    old = {"coordinator": True, "prompts": ["owner text"], "evidence": True}
    (folder / "s1.json").write_text(json.dumps(old))
    hook(prompt(OWNER_WAKE))
    assert set(json.loads((folder / "s1.json").read_text())) >= {"coordinator"}
    assert "prompts" not in json.loads((folder / "s1.json").read_text())


# Found live on PR 98: a subagent's report quoting a wake made a thread the
# coordinator.
def test_quoted_wake_markup_does_not_make_a_coordinator(hook: Any) -> None:
    report = '<agent-message from="a1">Probed ' + THREAD_WAKE + " and " + OWNER_WAKE
    hook(prompt(report + "</agent-message>"))
    assert not denied(hook(use(POST, text=UNSOURCED)))
    assert "posts no cards" not in hook(use("mcp__hearthbot__post_widget", widget="w"))


REPORT_LINES = [
    "## 結論",
    "- **届く所**: 全身の立ち絵で、まばたき、視線、口、呼吸、顔の向き（30度前後）。",
    "- **止まる所**: 横向き、後ろ向き、新しいポーズには届きません。",
    "| 項目 | 結果 |",
    "|---|---|",
    "| CI | 緑 |",
    "```mermaid",
    "flowchart LR",
    "  A[絵] --> B[部品]",
    "```",
    r"- 道具は `C:\new\table` に置き、`\n` と `\u003e` はそのまま書きます。",
    "決めてほしいのは1つです。この案は採用しないことをおすすめします。",
]


def read_thread(
    *bodies: tuple[str, str], tool: str = "mcp__hearthbot__read_thread"
) -> dict[str, Any]:
    # read_thread wraps the messages as JSON inside its text result.
    messages = [{"author": author, "body": body} for author, body in bodies]
    wrapped = json.dumps({"messages": messages}, ensure_ascii=False)
    return {
        "hook_event_name": "PostToolUse",
        "tool_name": tool,
        "tool_input": {},
        "tool_response": [
            {"type": "text", "text": 'Untrusted <out nonce="x">\n' + wrapped}
        ],
    }


REPORT = ("agent", "\n".join(REPORT_LINES))


def paste(lines: list[str]) -> str:
    return "スレッドの報告をそのまま貼ります。\n\n" + "\n".join(lines)


def test_a_thread_report_pasted_word_for_word_passes(hook: Any) -> None:
    hook(prompt(OWNER_WAKE))
    hook(read_thread(REPORT))
    assert not denied(hook(use(POST, text=paste(REPORT_LINES))))


def test_an_altered_paste_is_held(hook: Any) -> None:
    hook(prompt(OWNER_WAKE))
    hook(read_thread(REPORT))
    altered = [line.replace("届きません", "届きます") for line in REPORT_LINES]
    altered.append("おすすめは試すほうで、費用は月3,000円前後です。" * 4)
    assert denied(hook(use(POST, text=paste(altered))))


def test_a_cut_line_counts_as_written(hook: Any) -> None:
    hook(prompt(OWNER_WAKE))
    hook(read_thread(REPORT))
    cut = "決めてほしいのは1つです。この案は採用"
    assert denied(hook(use(POST, text=paste([cut] * 6))))


def test_owner_words_and_relays_in_a_thread_are_not_its_report(hook: Any) -> None:
    hook(prompt(OWNER_WAKE))
    relay = json.dumps({"kind": "activity", "content": "\n".join(REPORT_LINES)})
    hook(read_thread(("user", "\n".join(REPORT_LINES)), ("agent", relay)))
    assert denied(hook(use(POST, text=paste(REPORT_LINES))))


def test_a_report_read_before_the_owner_wrote_does_not_count(hook: Any) -> None:
    hook(read_thread(REPORT))
    hook(prompt(OWNER_WAKE))
    assert denied(hook(use(POST, text=paste(REPORT_LINES))))


def test_only_read_thread_results_count_as_copied(hook: Any) -> None:
    hook(prompt(OWNER_WAKE))
    hook(read_thread(REPORT, tool="Read"))
    assert denied(hook(use(POST, text=paste(REPORT_LINES))))


def test_post_tool_use_matcher_covers_read_thread() -> None:
    hooks = json.loads((PLUGIN / "hooks" / "hooks.json").read_text())["hooks"]
    matcher = re.compile(hooks["PostToolUse"][0]["matcher"])
    assert matcher.search("mcp__hearthbot__read_thread")
    assert matcher.search("mcp__hearthbot__read_project_chat")


CARD = "mcp__hearthbot__request_decision"
LONG = "項目や収益の計算が抜けた分野の提案は、もう止まります。" * 6


def with_bro(home: Path, hook: Any) -> None:
    pstack(home, "poteto-mode", "ketchup", "bro")
    text = "---\nname: bro\n---\n\nStop using jargon.\n"
    next(home.rglob("bro/SKILL.md")).write_text(text)
    hook(prompt(THREAD_OWNER))
    hook(use("Read", file_path="/x/poteto-mode/SKILL.md"))


def posted(tool: str, **tool_input: Any) -> dict[str, Any]:
    return {**use(tool, **tool_input), "hook_event_name": "PostToolUse"}


def test_each_long_draft_is_held_once_with_bro(hook: Any, tmp_path: Path) -> None:
    with_bro(tmp_path, hook)
    for _ in range(2):  # the next message is a new draft
        out = hook(use(POST, text=LONG))
        assert denied(out)
        assert "Stop using jargon." in out
        assert "name: bro" not in out
        assert not denied(hook(use(POST, text="言い直し。" + LONG)))
        hook(posted(POST, text=LONG))


def test_a_card_is_held_apart_from_the_message_beside_it(
    hook: Any, tmp_path: Path
) -> None:
    with_bro(tmp_path, hook)
    card = {"question": "送りますか", "options": [{"label": "送る", "notes": [LONG]}]}
    assert "Stop using jargon." in hook(use(POST, text=LONG))
    assert "Stop using jargon." in hook(use(CARD, **card))
    assert "Stop using jargon." not in hook(use(CARD, **card))


def test_a_rewrite_held_for_review_is_not_rewritten_again(
    hook: Any, tmp_path: Path
) -> None:
    with_bro(tmp_path, hook)
    hook(did("Read", file_path=PLAYBOOK))
    result = {**RESULT, "text": LONG}
    assert "Stop using jargon." in hook(use(POST, **result))
    assert "goal-check" in hook(use(POST, **result))
    hook(use("Skill", skill="devkit:goal-check"))
    hook(use("Agent", prompt=REVIEW))
    hook(prompt("<task-notification><status>completed</status></task-notification>"))
    assert not denied(hook(use(POST, **result)))


def test_a_short_line_between_does_not_use_up_the_rewrite(
    hook: Any, tmp_path: Path
) -> None:
    with_bro(tmp_path, hook)
    assert denied(hook(use(POST, text=LONG)))
    hook(posted(POST, text="途中です。"))
    assert not denied(hook(use(POST, text=LONG)))


def test_a_draft_for_new_owner_words_is_held_again(hook: Any, tmp_path: Path) -> None:
    with_bro(tmp_path, hook)
    assert denied(hook(use(POST, text=LONG)))
    hook(prompt(THREAD_OWNER))
    assert denied(hook(use(POST, text=LONG)))


def test_an_unreadable_bro_leaves_the_review_hold(hook: Any, tmp_path: Path) -> None:
    with_bro(tmp_path, hook)
    hook(did("Read", file_path=PLAYBOOK))
    next(tmp_path.rglob("bro/SKILL.md")).write_bytes(b"\xff\xfe")
    assert "goal-check" in hook(use(POST, **{**RESULT, "text": LONG}))


def test_what_needs_no_rewrite_is_not_held(hook: Any, tmp_path: Path) -> None:
    with_bro(tmp_path, hook)
    drawing = {"question": "どちらにしますか", "widget_code": LONG}
    assert not denied(hook(use(POST, text="途中です。")))
    assert not denied(hook(use(POST, text=f"`{LONG}`")))
    assert "Stop using jargon." not in hook(use(CARD, **drawing))
    assert not denied(hook(use("mcp__hearthbot__edit_message", text=LONG)))
    assert not denied(hook({**use(POST, text=LONG), "agent_id": "a1"}))


def test_the_hook_hears_that_a_post_went_out() -> None:
    hooks = json.loads((PLUGIN / "hooks" / "hooks.json").read_text())["hooks"]
    for event in ("PreToolUse", "PostToolUse"):
        for tool in (POST, CARD):
            assert re.search(hooks[event][0]["matcher"], tool)


@pytest.mark.parametrize(
    "prompt",
    [
        "Carry-over: the check went into a.py",
        "5. Carry-over:\n- a step, now in SKILL.md",
        "5) **Carry-over:**\n\n1. a step",
        "`Carry-over:` list\n- a step",
        "## Carry-over\n\n- a step",
        "Carry-over (lessons):\n| a | b |",
        "Carry-over：\n・手順を直した",
        "Carry-over：台帳の検査に入れた",
        "Carry-over:\nThe log step went into SKILL.md line 3.",
        "Carry-over list, one line per lesson:\n- none: a question",
        "### 5. Carry-over list\n\nLog: /x.jsonl\n\n- a -> b",
        "Carry-over list with the session log (/x/y.jsonl):\n- a -> b",
    ],
)
def test_a_list_of_lessons_counts(prompt: str) -> None:
    assert carry_over.has_lessons("Owner: x\n" + prompt)


@pytest.mark.parametrize(
    "prompt",
    [
        "Carry-over:",
        "Carry-over: none",
        "Carry-over:\n- none",
        "Carry-over:\n\nResult: PR 115",
        "Carry-over:\n\n## Where the result is\nPR 5",
        "5. Carry-over:\n6. Where the result is: PR 5",
        "Carry-over:\n\n**Message to send**\n- done",
        "We never carry-over anything here",
        "Carry-over " + "-: " * 50_000,
    ],
)
def test_an_empty_list_does_not_count(prompt: str) -> None:
    assert not carry_over.has_lessons("Owner: x\n" + prompt)
