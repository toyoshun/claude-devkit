"""Adversarial repros (not part of the change)."""

import json
from pathlib import Path

import pytest
from test_goal_gate import MERGE, Env
from test_relay_check import TEXTS, approve, started


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Env:
    return Env(tmp_path, monkeypatch)


def cp932_copy(env: Env) -> None:
    approve(env, "")
    (env.repo / "docs" / "pi.md").write_bytes(TEXTS["approved"].encode("cp932"))


def committed_copy(env: Env, bad: bool) -> None:
    from test_goal_gate import git

    approve(env, TEXTS["approved"])
    if bad:
        (env.repo / "docs" / "pi.md").write_bytes(TEXTS["approved"].encode("cp932"))
    git(env.repo, "add", "-A")
    git(env.repo, "commit", "-qm", "config")
    git(env.repo, "update-ref", "refs/remotes/origin/main", "HEAD")


@pytest.mark.parametrize("bad", [False, True])
def test_R1a_bad_approved_copy_blocks_merge_of_a_passing_session(
    env: Env, bad: bool
) -> None:
    committed_copy(env, bad)
    started(env, {"cited": ["o1"], "note": None}, TEXTS["approved"])
    planned = env.plan([env.goal("cmsg_o1", "words of o1", "test -f a.txt")])
    print("bad=%s plan rc=%s err=%r" % (bad, planned.returncode, planned.stderr[-200:]))
    ran = env.gate("run")
    print("bad=%s run rc=%s err=%r" % (bad, ran.returncode, ran.stderr[-200:]))
    print(
        "bad=%s merge: %s"
        % (bad, json.dumps(env.pre("Bash", command=MERGE), ensure_ascii=False))
    )
    print("bad=%s resolve: %s" % (bad, json.dumps(env.resolve(), ensure_ascii=False)))


@pytest.mark.parametrize("bad", [False, True])
def test_R1c_bad_approved_copy_lets_an_unplanned_ask_edit_and_commit(
    env: Env, bad: bool
) -> None:
    committed_copy(env, bad)
    started(env, {"cited": ["o1"], "note": None}, TEXTS["approved"])
    print("bad=%s edit: %s" % (bad, json.dumps(env.edit(), ensure_ascii=False)[:160]))
    print(
        "bad=%s commit: %s"
        % (
            bad,
            json.dumps(
                env.pre("Bash", command="git commit -qam x"), ensure_ascii=False
            )[:160],
        )
    )


@pytest.mark.parametrize("bad", [False, True])
def test_R1d_bad_approved_copy_lets_a_note_only_start_edit(env: Env, bad: bool) -> None:
    committed_copy(env, bad)
    started(env, {"cited": [], "note": "do X"}, TEXTS["approved"])
    print(
        "bad=%s C1 edit: %s" % (bad, json.dumps(env.edit(), ensure_ascii=False)[:160])
    )


def test_R2_bom_in_approved_copy_reports_drift_for_identical_text(env: Env) -> None:
    approve(env, "")
    (env.repo / "docs" / "pi.md").write_text(TEXTS["approved"], encoding="utf-8-sig")
    started(env, {"cited": [], "note": None}, TEXTS["approved"])
    out = env.pre("mcp__hearthbot__post_message", text="hi")
    print("post:", json.dumps(out, ensure_ascii=False))
    assert out is None
