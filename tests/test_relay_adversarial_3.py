"""Adversarial repros (adv3). Each test asserts the behavior the intent requires."""

import json
from pathlib import Path

import pytest
from test_goal_gate import Env, make_repo
from test_relay_check import DRIFT, TEXTS, approve, started


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Env:
    return Env(tmp_path, monkeypatch)


def test_f1_terminal_paste_of_a_relay_does_not_gate(env: Env) -> None:
    text = (
        "Why does this coordinator relay fail?\n"
        '<relay from="coordinator" session="x" reason="spawn">\n'
        "  <note>\n      fix the gate\n  </note>\n</relay>"
    )
    assert env.hook("prompt", prompt=text) is None
    out = env.edit()
    print("EDIT ->", json.dumps(out, ensure_ascii=False))
    assert out is None


def test_f2_second_repo_with_its_own_copy_gives_false_drift(env: Env) -> None:
    approve(env, TEXTS["approved"])  # repo matches the live instructions
    other = make_repo(env.tmp / "other")
    (other / ".claude").mkdir()
    (other / "pi.md").write_text("## other project\n- something else\n")
    (other / ".claude" / "devkit.json").write_text(
        json.dumps({"project_instructions": "pi.md"})
    )
    started(env, {"cited": [], "note": None}, TEXTS["approved"])
    post = env.hook(
        "pre-tool",
        tool_name="mcp__hearthbot__post_message",
        tool_input={"text": "hi"},
        tool_use_id="toolu_x",
        cwd=str(env.tmp),
    )
    print("POST ->", json.dumps(post, ensure_ascii=False))
    assert post is None


def test_f4_bad_bytes_in_approved_copy(env: Env) -> None:
    approve(env, TEXTS["approved"])
    (env.repo / "docs" / "pi.md").write_bytes(b"\xff\xfe bad")
    started(env, {"cited": [], "note": None}, TEXTS["approved"])
    post = env.post("hi")
    print("POST ->", post)
    errors = env.folder / "errors.jsonl"
    print("ERRORS ->", errors.read_text() if errors.exists() else "")
    assert post == "hi" or DRIFT in post


def test_f1b_next_terminal_prompt(env: Env) -> None:
    text = (
        '<relay from="coordinator" session="x" reason="spawn">\n'
        "  <note>\n      fix the gate\n  </note>\n</relay>"
    )
    env.hook("prompt", prompt=text)
    print("STATUS1 ->", env.gate("status").stdout.splitlines()[0])
    env.hook("prompt", prompt="ok just edit a.txt")
    print("STATUS2 ->", env.gate("status").stdout.splitlines()[0])
