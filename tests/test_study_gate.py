import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest
import study_gate

RC = "mcp__hearthbot__start_remote_control"
OWNER = (
    '<wake reason="mention"><message from="human" trust="principal">'
    "ロゴとアイコンが必要です</message></wake>"
)
GATE = "python3 ~/.claude/skills/devkit/scripts/study_gate.py"
LOGO_GUIDE = "https://example.com/logo-design"
ICON_GUIDE = "https://example.org/icons"


def said(text: str) -> dict[str, Any]:
    return {"message": {"role": "user", "content": text}}


def queued(text: str) -> dict[str, Any]:
    return {"attachment": {"type": "queued_command", "prompt": text}}


def did(name: str, failed: bool = False, **tool_input: Any) -> list[dict[str, Any]]:
    did.count += 1  # type: ignore[attr-defined]
    use_id = f"u{did.count}"  # type: ignore[attr-defined]
    use = {"type": "tool_use", "id": use_id, "name": name, "input": tool_input}
    result = {"type": "tool_result", "tool_use_id": use_id, "is_error": failed}
    return [
        {"message": {"role": "assistant", "content": [use]}},
        {"message": {"role": "user", "content": [result]}},
    ]


did.count = 0  # type: ignore[attr-defined]


def bash(command: str, failed: bool = False) -> list[dict[str, Any]]:
    return did("Bash", failed, command=command)


def flat(rows: Any) -> list[dict[str, Any]]:
    return [rows] if isinstance(rows, dict) else [r for b in rows for r in flat(b)]


class Thread:
    """A project thread: a shared folder, a repository and a transcript."""

    def __init__(self, root: Path) -> None:
        self.shared = root / "shared"
        self.repo = root / "repo"
        self.log = root / "session.jsonl"
        (self.repo / ".git").mkdir(parents=True)
        self.article = self.repo / "articles" / "article.md"
        self.site = self.repo / "site.md"
        self.skill = self.repo / "skills" / "eyecatch" / "SKILL.md"
        for path in (self.article, self.site, self.skill):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("text")
        self.brief = self.shared / "logo" / "brief.md"
        self.note = self.shared / "logo" / "study.md"
        self.note.parent.mkdir(parents=True)
        self.write_note()

    def write_note(self, how: Any = (LOGO_GUIDE, ICON_GUIDE), ours: Any = None) -> None:
        ours = (self.article, self.site) if ours is None else ours
        lines = ["## How it is made", *(f"- {s}: one idea only" for s in how)]
        lines += ["## Ours", *(f"- {s}: readers check records" for s in ours)]
        self.note.write_text("\n".join(lines))

    def studied(self) -> list[dict[str, Any]]:
        return [
            *did("WebFetch", url=LOGO_GUIDE),
            *bash(f"curl -s {ICON_GUIDE} | head"),
            *did("Read", file_path=str(self.article)),
            *bash(f"cat {self.site}"),
        ]

    def try_(
        self, name: str, tool_input: dict[str, Any], *before: Any, **more: Any
    ) -> str:
        rows = flat(before)
        self.log.write_text("\n".join(json.dumps(r) for r in rows))
        return study_gate.pre_tool(
            {
                "session_id": "s1",
                "transcript_path": str(self.log),
                "cwd": str(self.repo),
                "tool_name": name,
                "tool_use_id": "now",
                "tool_input": tool_input,
                **more,
            }
        )

    def write_brief(self, *before: Any, **more: Any) -> str:
        return self.try_("Write", {"file_path": str(self.brief)}, *before, **more)


@pytest.fixture
def thread(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Thread:
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "remote_projects")
    monkeypatch.setattr(study_gate, "SHARED", tmp_path / "shared")
    return Thread(tmp_path)


def test_the_real_logo_brief_is_held(thread: Thread) -> None:
    held = thread.try_(
        "Bash",
        {"command": f"cd {thread.shared}/logo && cat > brief.md <<'E'\n# Logo's\nE"},
        said(OWNER),
        did("mcp__memory__memory_read", path="/channel_private/site-identity.md"),
        bash(f"cat {thread.site} | head -40"),
    )
    assert "nothing was studied" in held


def test_a_note_whose_sources_were_opened_clears_it(thread: Thread) -> None:
    record = bash(f"{GATE} study {thread.note}")
    assert thread.write_brief(said(OWNER), thread.studied(), record) == ""


def test_the_record_may_lead_the_command_it_clears(thread: Thread) -> None:
    command = f"{GATE} study {thread.note} && echo x > {thread.brief}"
    assert thread.try_("Bash", {"command": command}, said(OWNER), thread.studied()) == (
        ""
    )


def test_a_shell_error_after_the_read_or_the_record_does_not_undo_it(
    thread: Thread,
) -> None:
    calls = [
        *did("WebFetch", url=LOGO_GUIDE),
        *did("WebFetch", url=ICON_GUIDE),
        *bash(f"cat {thread.article} {thread.site} | grep none", failed=True),
        *bash(f"{GATE} study {thread.note} && false", failed=True),
    ]
    assert thread.write_brief(said(OWNER), calls) == ""
    calls[-1]["message"]["content"][0]["content"] = "PreToolUse:Bash hook error: held"
    assert "nothing was studied" in thread.write_brief(said(OWNER), calls)


def test_an_ordinary_lookup_does_not_clear_it(thread: Thread) -> None:
    price = did("WebSearch", query="ロゴ作成 相場")
    assert thread.write_brief(said(OWNER), price, thread.studied()) != ""


@pytest.mark.parametrize("missing", ["page", "article", "failed", "search", "echoed"])
def test_a_source_never_opened_is_named(thread: Thread, missing: str) -> None:
    calls = {
        "page": thread.studied()[2:],
        "article": thread.studied()[:4] + bash(f"cat {thread.site}"),
        "failed": did("WebFetch", True, url=LOGO_GUIDE) + thread.studied()[2:],
        "search": did("WebSearch", query=LOGO_GUIDE) + thread.studied()[2:],
        "echoed": bash(f"cat > n <<'E'\n{LOGO_GUIDE}\nE") + thread.studied()[2:],
    }[missing]
    record = bash(f"{GATE} study {thread.note}")
    held = thread.write_brief(said(OWNER), calls, record)
    assert "never opened in this session" in held
    assert ("article.md" if missing == "article" else LOGO_GUIDE) in held


def test_a_thin_note_does_not_hold(thread: Thread) -> None:
    record = bash(f"{GATE} study {thread.note}")
    thread.write_note(ours=[thread.site])
    assert "Ours" in thread.write_brief(said(OWNER), thread.studied(), record)
    thread.write_note(how=[thread.skill, thread.site])
    read = did("Read", file_path=str(thread.skill))
    held = thread.write_brief(said(OWNER), thread.studied(), read, record)
    assert "no web page" in held


def test_a_subagents_finished_reads_count(thread: Thread) -> None:
    sub = thread.log.with_suffix("") / "subagents" / "agent-a1.jsonl"
    sub.parent.mkdir(parents=True)
    sub.write_text("\n".join(json.dumps(r) for r in thread.studied()))
    agent = did("Agent", prompt="collect")
    agent[1]["toolUseResult"] = {"agentId": "a1"}
    record = bash(f"{GATE} study {thread.note}")
    assert thread.write_brief(said(OWNER), agent, record) == ""
    sub.write_text(json.dumps(thread.studied()[0]))  # still running
    assert thread.write_brief(said(OWNER), agent, record) != ""


def test_settled_needs_a_file_that_was_read_and_says_how(thread: Thread) -> None:
    def after(target: object, *calls: Any) -> str:
        return thread.write_brief(said(OWNER), *calls, bash(f"{GATE} settled {target}"))

    read = did("Read", file_path=str(thread.skill))
    assert after(thread.skill, read) == ""
    assert "was not read" in after(thread.skill)
    poteto = "/x/pstack/skills/poteto-mode/SKILL.md"
    assert "process" in after(poteto, did("Read", file_path=poteto))
    handoff = thread.shared / "handoffs" / "logo.md"
    assert "handoff" in after(handoff, did("Read", file_path=str(handoff)))
    own = thread.repo / "plan.md"
    own.write_text("draw it")
    made = did("Write", file_path=str(own)) + did("Read", file_path=str(own))
    assert "written by this session" in after(own, made)


def test_a_new_topic_is_held_though_an_earlier_one_was_studied(thread: Thread) -> None:
    """The logo was asked for in a thread that was already at work on the design."""
    design = [
        said(OWNER),
        did("Read", file_path=str(thread.skill)),
        bash(f"{GATE} settled {thread.skill}"),
        did("Write", file_path=str(thread.shared / "design" / "layout.md")),
        said(OWNER),
    ]
    assert thread.write_brief(design) != ""
    more = {"file_path": str(thread.shared / "design" / "layout-2.md")}
    assert thread.try_("Write", more, design) == ""


def test_a_hand_off_to_the_mac(thread: Thread) -> None:
    ask = {"instructions": "Draw three directions with Codex"}
    assert "handed to the Mac" in thread.try_(RC, ask, said(OWNER))
    chore = bash(f'{GATE} chore "copy a file"')
    assert thread.try_(RC, ask, said(OWNER), chore) == ""
    assert "chore" in thread.write_brief(said(OWNER), chore)
    begun = [
        said(OWNER),
        did("Read", file_path=str(thread.skill)),
        bash(f"{GATE} settled {thread.skill}"),
        did("Write", file_path=str(thread.shared / "nurse-logo" / "brief.md")),
        said(OWNER),
    ]
    assert thread.try_(RC, ask, begun) != ""
    ask = {"instructions": "Read ~/dev/nurse-logo/brief.md and draw it"}
    assert thread.try_(RC, ask, begun) == ""


def test_what_is_never_held(thread: Thread) -> None:
    ask = said(OWNER)
    scheduled = said('<wake reason="trigger">run the weekly job</wake>')
    quoted = said(f'<agent-message from="a">{OWNER}</agent-message>')
    assert thread.write_brief(scheduled) == ""
    assert thread.write_brief(quoted) == ""
    assert thread.write_brief(ask, agent_id="a1") == ""
    for name, tool_input in (
        ("Edit", {"file_path": str(thread.site)}),
        ("Write", {"file_path": str(thread.site)}),
        ("Write", {"file_path": str(thread.shared / "logo" / "study-2.md")}),
        ("Write", {"file_path": str(thread.shared / "handoffs" / "next.md")}),
        ("Write", {"file_path": str(thread.shared.parent / "scratch.md")}),
        ("Bash", {"command": f"cat {thread.site} > /dev/null 2>&1"}),
        ("Bash", {"command": f"echo done >> {thread.site}"}),
        ("mcp__claude-artifacts__publish_files", {"base_version": "1", "files": []}),
        ("mcp__Claude_Docs__batch", {"container": {"kind": "project", "id": "d1"}}),
        ("mcp__hearthbot__post_message", {"text": "> 結果"}),
    ):
        assert thread.try_(name, tool_input, ask) == "", (name, tool_input)


def test_only_project_threads(thread: Thread, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "cli")
    assert thread.write_brief(said(OWNER)) == ""


def test_creating_tools_and_mid_turn_messages(thread: Thread) -> None:
    create = {"container": {"kind": "project", "create": {}}}
    for name in ("mcp__Claude_Docs__batch", "mcp__Canva__create-design"):
        assert thread.try_(name, create, queued(OWNER)) != ""


def test_a_crash_lets_the_call_through(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO("not json"))
    assert study_gate.main(["study_gate.py", "pre-tool"]) == 0
    assert capsys.readouterr().out == ""
