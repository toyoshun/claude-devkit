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


def test_price_from_memory_is_held(hook: Any) -> None:
    hook(prompt(OWNER))
    out = hook(use(POST, text=FROM_MEMORY))
    assert denied(out)
    assert (
        "19.99ドル" in json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"]
    )


def test_price_after_a_lookup_passes(hook: Any) -> None:
    hook(prompt(OWNER))
    hook(use("WebFetch", url="https://example.com/pricing"))
    assert not denied(hook(use(POST, text=FROM_MEMORY)))


def test_lookup_resets_at_the_next_prompt(hook: Any) -> None:
    hook(prompt(OWNER))
    hook(use("WebSearch", query="pricing"))
    hook(prompt("次の話"))
    assert denied(hook(use(POST, text=FROM_MEMORY)))


def test_relaying_a_thread_report_passes(hook: Any) -> None:
    hook(prompt(THREAD_REPORT))
    assert not denied(hook(use(POST, text=RELAY)))


def test_plain_reply_passes(hook: Any) -> None:
    hook(prompt(OWNER))
    assert hook(use(POST, text=PLAIN)) == ""


def test_long_note_without_owner_words_is_held(hook: Any) -> None:
    assert denied(hook(use(START, title="t", instructions=RETOLD)))


def test_long_note_with_owner_words_passes(hook: Any) -> None:
    out = hook(use(START, instructions=RETOLD, context_message_ids=["cmsg_1"]))
    assert out == ""


def test_short_routing_note_passes(hook: Any) -> None:
    assert hook(use(START, instructions="Model Opus. Repo claude-devkit.")) == ""


def test_threads_with_devkit_hooks_are_skipped(hook: Any, tmp_path: Path) -> None:
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text('{"env": {"DEVKIT_HOOK": "1"}}')
    hook(prompt(OWNER))
    assert hook(use(POST, text=FROM_MEMORY)) == ""
    assert hook(use(START, instructions=RETOLD)) == ""


def test_terminal_sessions_are_skipped(hook: Any) -> None:
    hook(prompt(OWNER), entry="cli")
    assert hook(use(POST, text=FROM_MEMORY), entry="cli") == ""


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
    for tool in (
        "WebSearch",
        "WebFetch",
        "Read",
        POST,
        START,
        "mcp__hearthbot__read_thread",
    ):
        assert matcher.search(tool), tool
    assert not matcher.search("Bash")
