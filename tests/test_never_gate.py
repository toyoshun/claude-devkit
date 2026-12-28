import json
from pathlib import Path
from typing import Any

import never_gate
import pytest

BUILT_IN = "mcp__remote-devices__Claude_Browser__"
CHROME = "mcp__claude-in-chrome__"
TRIGGER = "mcp__claude-code-remote__create_trigger"


def held(tool: str, **tool_input: Any) -> bool:
    out = never_gate.pre_tool({"tool_name": tool, "tool_input": tool_input})
    return bool(out) and (
        json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny"
    )


def test_the_built_in_browser_opens_only_local_pages() -> None:
    assert held(BUILT_IN + "navigate", url="https://www.youtube.com/watch?v=x")
    assert held(BUILT_IN + "navigate", url="example.com")
    assert held(
        BUILT_IN + "browser_batch",
        actions=[{"name": "navigate", "input": {"url": "https://a.example"}}],
    )
    assert held("mcp__Claude_Browser__navigate", url="https://a.example")
    assert not held(BUILT_IN + "navigate", url="http://localhost:3000/x")
    assert not held(BUILT_IN + "navigate", url="back")
    assert not held(BUILT_IN + "preview_start", name="dev")
    assert not held(CHROME + "navigate", url="https://a.example")


def test_a_repeating_schedule_needs_a_fresh_session() -> None:
    assert held(TRIGGER, cron_expression="0 9 * * *", prompt="x")
    assert held(TRIGGER, cron_expression="0 9 * * *", persistent_session_id="s")
    assert not held(
        TRIGGER, cron_expression="0 9 * * *", create_new_session_on_fire=True
    )
    assert not held(TRIGGER, run_once_at="2026-12-25T09:00:00Z")


@pytest.mark.parametrize(
    "command",
    [
        "echo $ANTHROPIC_API_KEY",
        'echo "key: ${GEMINI_API_KEY}"',
        "cd x && printf '%s' \"$GITHUB_TOKEN\"",
        "printenv ANTHROPIC_API_KEY",
        "env",
        "printenv; ls",
        "gh auth token",
        "cat .env",
        "cat <<E > a\nx\nE\ncat .env",
        "cat app/.env.local",
        "head -5 /srv/app/.env",
        "echo $AWS_SECRET_ACCESS_KEY",
        "env | sort",
        "env | grep -i key",
        "printenv | grep TOKEN | head -3",
        "cat .env | grep KEY",
        "grep API_KEY .env",
        "sed -n 1,5p .env",
        'echo "key: $ANTHROPIC_API_KEY" | cat',
        "gh auth status --show-token",
        "echo $GH_TOKEN | head -c 20",
        "echo ${API_KEY:0:8}",
        "base64 .env",
        "source .env; env | sort",
    ],
)
def test_a_command_that_prints_a_secret_is_refused(command: str) -> None:
    assert held("Bash", command=command)


@pytest.mark.parametrize(
    "command",
    [
        '[ -n "$ANTHROPIC_API_KEY" ] && echo set',
        "echo ${#ANTHROPIC_API_KEY}",
        'echo "${GEMINI_API_KEY:+set}"',
        'printf %s "$TOKEN" | gh secret set TOKEN',
        "env | cut -d= -f1",
        "env FOO=1 python3 x.py",
        "cat .env.example",
        "cut -d= -f1 .env",
        "echo $MAX_TOKENS",
        'curl -H "Authorization: Bearer $API_TOKEN" https://a.example',
        "cat scripts/token_budget.py",
        "echo env; ls",
        "git commit -m 'read the env'",
        "echo $TOKEN > /tmp/f",
        'echo "tokens used: $TOKEN_COUNT"',
        "echo $TOKEN_URL $PASSWORD_FILE",
        "cat .env.test",
        "cat .env.schema",
        "grep -n .env .gitignore",
        "grep -rn .env README.md",
        "env | grep PATH",
        "sed -i s/a/b/ .env",
        "env | sed 's/=.*//'",
        "env | grep -c KEY",
        "env | grep -i key | cut -d= -f1",
        "grep -q API_KEY .env && echo yes",
        "git commit -m 'tidy\nenv\n'",
        "T=$(gh auth token) ./x",
        'if [ -n "$X" ]; then set -e; fi',
        "cat > notes.md <<'E'\ncat .env\nenv\nE",
    ],
)
def test_ordinary_commands_pass(command: str) -> None:
    assert not held("Bash", command=command)


def test_reading_an_env_file_is_refused() -> None:
    assert held("Read", file_path="/r/.env")
    assert held("Read", file_path="/r/.env.production.local")
    assert not held("Read", file_path="/r/.env.schema")
    assert not held("Read", file_path="/r/.env.example")
    assert not held("Read", file_path="/r/environment.py")


def log(path: Path, calls: list[tuple[str, dict[str, Any], bool]]) -> str:
    lines: list[dict[str, Any]] = []
    for n, (name, given, ok) in enumerate(calls):
        use = {"type": "tool_use", "id": f"t{n}", "name": name, "input": given}
        lines.append({"message": {"content": [use]}})
        if not ok:
            result = {"type": "tool_result", "tool_use_id": f"t{n}", "is_error": True}
            lines.append({"message": {"content": [result]}})
    path.write_text("\n".join(json.dumps(line) for line in lines))
    return str(path)


@pytest.mark.parametrize(
    ("calls", "blocked"),
    [
        ([("tabs_context_mcp", {}, True)], False),
        ([("tabs_context_mcp", {"createIfEmpty": True}, True)], True),
        ([("tabs_context_mcp", {"createIfEmpty": True}, False)], False),
        ([("navigate", {"url": "https://a.example"}, True)], True),
        ([("navigate", {"url": "https://a.example", "tabId": 1}, True)], False),
        (
            [
                ("tabs_context_mcp", {"createIfEmpty": True}, True),
                ("tabs_create_mcp", {}, True),
                ("tabs_close_mcp", {"tabId": 1}, True),
            ],
            True,
        ),
        (
            [
                ("tabs_context_mcp", {"createIfEmpty": True}, True),
                ("tabs_close_mcp", {"tabId": 1}, False),
            ],
            False,
        ),
    ],
)
def test_a_turn_ends_with_the_owners_chrome_clean(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    calls: list[tuple[str, dict[str, Any], bool]],
    blocked: bool,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    path = log(tmp_path / "s.jsonl", [(CHROME + n, i, ok) for n, i, ok in calls])
    payload = {"session_id": "s", "transcript_path": path}
    out = never_gate.stop(payload)
    assert bool(out) is blocked
    if blocked:
        assert json.loads(out)["decision"] == "block"
        assert never_gate.stop({**payload, "stop_hook_active": True}) == ""
        assert never_gate.stop(payload) == ""  # the next turn cannot reach it


STARTED = '"text":"Async agent launched successfully.\\nagentId: a1 (internal)"'
NOW = ("update_progress_checklist", {"text": "x\n\n✱ write"}, True)
DONE = ("update_progress_checklist", {"text": "x\n\n✓ write"}, True)
END = "no_reply_needed"


@pytest.mark.parametrize(
    ("calls", "tail", "refused"),
    [
        ([NOW], "", True),
        ([DONE], "", False),
        ([("react", {}, True)], "", False),
        ([NOW, (END, {}, False)], "", False),  # sent again after the refusal
        ([NOW, (END, {}, True)], "", True),  # a later turn is asked again
        ([NOW, (*DONE[:2], False)], "", True),  # the failed update never showed
        ([NOW], STARTED, False),
        (
            [NOW],
            STARTED + '\n<agent-message from=\\"a1\\">',
            True,
        ),
        ([NOW], STARTED.replace('"', '\\"'), True),  # a command quoting a start
    ],
)
def test_a_turn_does_not_end_quietly_with_a_step_in_progress(
    tmp_path: Path,
    calls: list[tuple[str, dict[str, Any], bool]],
    tail: str,
    refused: bool,
) -> None:
    bot = "mcp__hearthbot__"
    path = log(tmp_path / "s.jsonl", [(bot + n, i, ok) for n, i, ok in calls])
    with Path(path).open("a", encoding="utf-8") as file:
        file.write("\n" + tail + "\n")
    payload = {
        "tool_name": bot + END,
        "tool_input": {},
        "transcript_path": path,
    }
    assert bool(never_gate.pre_tool(payload)) is refused
