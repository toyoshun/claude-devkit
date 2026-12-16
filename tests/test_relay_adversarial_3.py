"""Adversarial repros (adv3). Each test asserts the behavior the intent requires."""

import json
from pathlib import Path

import pytest
from test_goal_gate import Env
from test_relay_check import opt_in


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Env:
    made = Env(tmp_path, monkeypatch)
    opt_in(made.repo)
    return made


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


def test_f1b_next_terminal_prompt(env: Env) -> None:
    text = (
        '<relay from="coordinator" session="x" reason="spawn">\n'
        "  <note>\n      fix the gate\n  </note>\n</relay>"
    )
    env.hook("prompt", prompt=text)
    print("STATUS1 ->", env.gate("status").stdout.splitlines()[0])
    env.hook("prompt", prompt="ok just edit a.txt")
    print("STATUS2 ->", env.gate("status").stdout.splitlines()[0])
