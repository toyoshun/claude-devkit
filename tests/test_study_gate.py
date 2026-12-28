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

    def write_note(
        self,
        how: Any = (LOGO_GUIDE, ICON_GUIDE),
        ours: Any = None,
        added: str = "- none: the owner named the size and the use",
    ) -> None:
        ours = (self.article, self.site) if ours is None else ours
        lines = ["## How it is made", *(f"- {s}: one idea only" for s in how)]
        lines += ["## Ours", *(f"- {s}: readers check records" for s in ours)]
        self.note.write_text("\n".join([*lines, "## Added", added]))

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
    thread.write_note(how=[thread.skill, thread.repo / "guide.md"])
    held = thread.write_brief(said(OWNER), thread.studied(), read, record)
    assert "no web page" in held
    thread.write_note(how=[f"{LOGO_GUIDE}#a", f"{LOGO_GUIDE}#b"])
    assert "1 different" in thread.write_brief(said(OWNER), thread.studied(), record)
    thread.write_note(ours=[thread.site, LOGO_GUIDE])
    assert "both lists" in thread.write_brief(said(OWNER), thread.studied(), record)
    thread.write_note()
    plan = thread.repo / "notes.md"
    plan.write_text("x")
    own = did("Write", file_path=str(plan)) + did("Read", file_path=str(plan))
    thread.write_note(how=[LOGO_GUIDE, plan])
    held = thread.write_brief(said(OWNER), thread.studied(), own, record)
    assert "written by this session" in held
    thread.write_note()
    own = did("Write", file_path=str(thread.site))
    held = thread.write_brief(said(OWNER), thread.studied(), own, record)
    assert "written by this session" in held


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


def test_settled_needs_a_skill_and_something_of_ours(thread: Thread) -> None:
    def after(target: object, *calls: Any) -> str:
        return thread.write_brief(said(OWNER), *calls, bash(f"{GATE} settled {target}"))

    read = did("Read", file_path=str(thread.skill))
    site = bash(f"cat {thread.site}")
    both = f"{thread.skill} {thread.site}"
    assert after(both, read, site) == ""
    assert after(both, did("Skill", skill="affi:eyecatch"), site) == ""
    edit = did("Edit", file_path=str(thread.skill))
    assert after(both, read, site, edit, bash("echo x > /tmp/SKILL.md")) == ""
    assert "never opened" in after(both, site)
    assert "never opened" in after(both, read)
    assert "no file of ours" in after(thread.skill, read)
    # The logo thread had read site.md before its first brief.
    assert "does not say how" in after(f"{thread.site} {thread.article}", site)
    for skill in ("pstack/skills/poteto-mode", "devkit/skills/owner-report"):
        process = thread.repo / skill / "SKILL.md"
        process.parent.mkdir(parents=True)
        process.write_text("x")
        reads = did("Read", file_path=str(process))
        assert "process" in after(f"{process} {thread.site}", reads, site)
    handoff = thread.shared / "handoffs" / "logo.md"
    assert "handoff" in after(handoff, did("Read", file_path=str(handoff)))
    assert "not a file" in after("s", site)
    other = thread.repo / "skills" / "billing" / "SKILL.md"
    other.parent.mkdir()
    other.write_text("x")
    assert "never opened" in after(f"{other} {thread.site}", read, site)
    old = thread.shared / "logo" / "study.md"
    assert after(f"{old} {thread.site}", bash(f"cat {old}"), site) == ""


def test_code_is_settled_by_the_source_that_was_read(thread: Thread) -> None:
    new = {"file_path": str(thread.repo / "scripts" / "new.py")}
    calls = [
        said(OWNER),
        bash(f"cat {thread.site}"),
        bash(f"{GATE} settled {thread.site}"),
    ]
    assert thread.try_("Write", new, calls) == ""
    assert thread.write_brief(calls) != ""


@pytest.mark.parametrize(
    "calls",
    [
        bash(f"echo {LOGO_GUIDE} {ICON_GUIDE}"),
        bash(f"curl -sI {LOGO_GUIDE} {ICON_GUIDE}"),
        bash(f"curl -s -o /dev/null -w '%{{http_code}}' {LOGO_GUIDE} {ICON_GUIDE}"),
        bash(f"curl -sf {LOGO_GUIDE} {ICON_GUIDE}", failed=True),
        did("mcp__Claude_Docs__update", payload=f"{LOGO_GUIDE} {ICON_GUIDE}"),
        bash(f"python3 -c 'x = \"{LOGO_GUIDE} {ICON_GUIDE}\"'"),
    ],
)
def test_naming_a_page_is_not_opening_it(thread: Thread, calls: Any) -> None:
    local = bash(f"cat {thread.article} {thread.site}")
    record = bash(f"{GATE} study {thread.note}")
    assert "never opened" in thread.write_brief(said(OWNER), local, calls, record)


def test_listing_a_file_is_not_opening_it(thread: Thread) -> None:
    pages = thread.studied()[:4]
    listed = bash(f"ls {thread.article} {thread.site}; git add {thread.site}")
    record = bash(f"{GATE} study {thread.note}")
    assert "never opened" in thread.write_brief(said(OWNER), pages, listed, record)
    listed = bash("grep -l x articles/*.md *.md; grep -ic x site.md")
    assert "never opened" in thread.write_brief(said(OWNER), pages, listed, record)


def test_a_failed_fetch_behind_a_pipe_is_not_a_read(thread: Thread) -> None:
    fetch = bash(f"curl -sS {LOGO_GUIDE} 2>&1 | head -50")
    fetch[1]["message"]["content"][0]["content"] = "curl: (56) CONNECT tunnel failed"
    calls = thread.studied()[2:], bash(f"{GATE} study {thread.note}")
    assert LOGO_GUIDE in thread.write_brief(said(OWNER), fetch, calls)


def test_ordinary_shell_forms_count(thread: Thread) -> None:
    pages = thread.studied()[:4]
    logo = thread.shared / "logo"
    record = bash(
        f"# it's the record\nG={GATE[8:]}; cd {logo} && python3 $G study study.md"
    )
    for read in (
        f"# don't stop here\ncat {thread.article}  # one\nhead -5 {thread.site}",
        f"R={thread.repo}; cat $R/articles/article.md \\\n  ${{R}}/site.md",
        'for f in articles/article.md site.md; do sed -n 1,9p "$f"; done',
        "cd $(git rev-parse --show-toplevel); git show HEAD:site.md\n"
        'files="articles/article.md"; for f in $files; do cat $f; done',
        f"cd {thread.repo} && cat articles/*.md < /dev/null; grep -n x site.md | wc",
    ):
        assert thread.write_brief(said(OWNER), pages, bash(read), record) == "", read


def test_a_file_that_is_not_there_and_a_message_that_is(thread: Thread) -> None:
    gone = thread.repo / "gone.md"
    thread.write_note(ours=[thread.site, gone])
    record = bash(f"{GATE} study {thread.note}")
    calls = thread.studied(), bash(f"cat {gone}", failed=True), record
    assert "gone.md" in thread.write_brief(said(OWNER), calls)
    thread.write_note(ours=[thread.site, "cmsg_01abc"])
    wake = said(OWNER.replace("<message", '<message id="cmsg_01abc"'))
    assert "cmsg_01abc" in thread.write_brief(wake, calls)
    by_id = did("mcp__hearthbot__read_messages_by_id", message_ids=["cmsg_01abc"])
    assert thread.write_brief(wake, by_id, calls) == ""
    lone = bash(f"{GATE} settled {thread.skill} cmsg_01abc")
    read = did("Read", file_path=str(thread.skill))
    assert "only messages" in thread.write_brief(wake, by_id, read, lone)


def test_one_odd_command_does_not_switch_the_gate_off(thread: Thread) -> None:
    for odd in (
        "echo " + "A" * 90_000,
        "for f in $f; do cat $f; done",
        "echo x >& ''",
        "cat <<E\nsee plan E\n> " + "長" * 300 + "\nE",
    ):
        assert "nothing was studied" in thread.write_brief(said(OWNER), bash(odd))
        assert thread.try_("Bash", {"command": odd}, said(OWNER)) == "", odd[:30]


def test_a_rename_is_not_a_new_thing(thread: Thread) -> None:
    for command in (f"mv {thread.site} new.md", "mkdir docs; mv site.md docs/"):
        assert thread.try_("Bash", {"command": command}, said(OWNER)) == ""


def test_a_fetch_through_a_shell_function_counts(thread: Thread) -> None:
    fetch = f'f(){{ curl -s -o "$1" "$2"; }}\nf a.md {LOGO_GUIDE}; f b.md {ICON_GUIDE}'
    thread.write_note(ours=["articles/article.md", "./site.md", "repo/site.md"])
    record = bash(f"{GATE} study {thread.note}")
    calls = thread.studied()[4:], record
    assert thread.write_brief(said(OWNER), bash(fetch), calls) != ""
    thread.write_note(ours=["articles/article.md", "repo/site.md"])
    assert thread.write_brief(said(OWNER), bash(fetch), calls) == ""
    own = bash(f"echo x > {thread.article}")
    assert "written by" in thread.write_brief(said(OWNER), bash(fetch), own, calls)


def test_what_the_owner_did_not_say_needs_a_ground(thread: Thread) -> None:
    def held(added: str) -> str:
        thread.write_note(added=added)
        record = bash(f"{GATE} study {thread.note}")
        return thread.write_brief(said(OWNER), thread.studied(), record)

    assert "is missing: each goal" in held("")
    assert "none" in held("- none")
    # The two that steered whole weeks: an own judgement, and a rule never opened.
    assert "300,000" in held("- 300,000 yen a month from each field: own judgement")
    assert "five" in held(f"- at most five articles wait: {thread.repo}/docs/rule.md")
    assert 'ground opened here for \\"x' in held(
        f"- one colour: {LOGO_GUIDE}\n- x: {thread.note}"
    )
    for ground in (
        LOGO_GUIDE,
        thread.article,
        "trial until 2027-01-31",
        "cmsg_01AbCdEf",
    ):
        assert held(f"- one colour only: {ground}") == ""
    assert held(f"- 色は1つ：{LOGO_GUIDE}、案内の章") == ""


# Found by interrogate on the pull request that added the list.
def test_ways_around_the_added_list(thread: Thread) -> None:
    def held(added: str, form: str = "study") -> str:
        thread.write_note(added=added)
        wrote = did("Write", file_path=str(thread.note))
        record = bash(f"{GATE} {form} {thread.note}")
        return thread.write_brief(said(OWNER), thread.studied(), wrote, record)

    five = "- at most five articles wait: "
    assert "five" in held(five + "own judgement", "settled")
    assert "five" in held(five + "own judgement, no cmsg_ backs it")
    assert "five" in held(five + "trial until further notice, cap 5")
    assert "five" in held("- none: nothing else\n1. " + five[2:] + "own judgement")
    assert "five" in held(f"- none: see below\n### Limits\n{five}own judgement")
    assert held(f"### Goals\n- one colour: {thread.article}:12") == ""
    assert held(f"- 色は1つ：{LOGO_GUIDE}の章") == ""
    assert held(five + "trial until the 5th article") == ""
    for ordinary in (
        "1. one colour only: cmsg_01AbCdEf",
        "• one colour only → cmsg_01AbCdEf",
        "- one colour only (cmsg_01AbCdEf)",
        "- one colour only:\n  cmsg_01AbCdEf",
        "- なし：オーナーが大きさと用途を指定した",
        "- none — the owner named the size and the use",
        "- 色は1つ：2027-01-31 まで試す",
        "- one colour only: trial, ends 2027-01-31",
        f'- one colour only: "{thread.article}"',
    ):
        assert held(ordinary) == "", ordinary


def test_a_thread_under_way_keeps_its_older_note(thread: Thread) -> None:
    thread.write_note(added="")
    record = bash(f"{GATE} study {thread.note}")
    plan = did("Write", file_path=str(thread.note.parent / "plan.md"))
    before = [said(OWNER), thread.studied(), record, plan, said(OWNER)]
    assert thread.write_brief(*before) == ""


def test_the_added_heading_may_be_small_or_japanese(thread: Thread) -> None:
    record = bash(f"{GATE} study {thread.note}")
    for heading in ("### Added", "## What Claude added", "## 追加したこと"):
        thread.write_note()
        text = thread.note.read_text().replace("## Added", heading)
        thread.note.write_text(text)
        assert thread.write_brief(said(OWNER), thread.studied(), record) == ""


def test_a_japanese_note_counts(thread: Thread) -> None:
    text = thread.note.read_text().replace(": one idea only", "：色は2色")
    thread.note.write_text(text)
    record = bash(f"{GATE} study {thread.note}")
    assert thread.write_brief(said(OWNER), thread.studied(), record) == ""


@pytest.mark.parametrize(
    "command",
    [
        "# write the brief\ncat > {logo}/brief.md <<'E'\nx\nE",
        "D={logo}; cat > $D/brief.md <<'E'\nx\nE",
        "cp /tmp/x.md {logo}/brief.md",
        "mv /tmp/brief.md {logo}/",
        "cat <<< hi; echo x | tee -a {logo}/brief.md",
        "date &> {logo}/brief.md",
        "echo x >| {logo}/case-study.md",
        "cat > {logo}/brief-$(date +%m%d).md <<'E'\nx\nE",
        'cat > "{logo}/brief-$(date +%m%d).md" <<E\nx\nE',
        "cd $(git rev-parse --show-toplevel) && echo x > docs/plan.md",
        "touch {logo}/brief.md",
    ],
)
def test_ordinary_ways_to_make_the_first_file_are_held(
    thread: Thread, command: str
) -> None:
    text = command.format(logo=thread.shared / "logo")
    assert "nothing was studied" in thread.try_("Bash", {"command": text}, said(OWNER))


def test_an_invalid_record_opens_no_folder(thread: Thread) -> None:
    calls = [
        said(OWNER),
        bash(f"{GATE} settled nothing"),
        did("Write", file_path=str(thread.site)),
        said(OWNER),
    ]
    new = {"file_path": str(thread.repo / "new.md")}
    assert thread.try_("Write", new, calls) != ""


def test_a_folder_entered_with_cd_stays_under_way(thread: Thread) -> None:
    calls = [
        said(OWNER),
        thread.studied(),
        bash(f"{GATE} study {thread.note}"),
        bash(f"cd {thread.shared}/logo && cp /tmp/a.png b1.png"),
        said(OWNER),
    ]
    assert thread.write_brief(calls) == ""


def test_a_new_topic_is_held_though_an_earlier_one_was_studied(thread: Thread) -> None:
    """The logo was asked for in a thread that was already at work on the design."""
    design = [
        said(OWNER),
        did("Read", file_path=str(thread.skill)),
        did("Read", file_path=str(thread.site)),
        bash(f"{GATE} settled {thread.skill} {thread.site}"),
        did("Write", file_path=str(thread.shared / "design" / "layout.md")),
        said(OWNER),
    ]
    assert thread.write_brief(design) != ""
    more = {"file_path": str(thread.shared / "design" / "layout-2.md")}
    assert thread.try_("Write", more, design) == ""


def test_the_owners_work_board_needs_no_study_and_other_pages_do(
    thread: Thread,
) -> None:
    tool = "mcp__claude-artifacts__publish_files"
    shell = thread.shared / "work-board" / "shell.html"
    shell.parent.mkdir(parents=True)
    shell.write_text("<!DOCTYPE html>")
    copied = thread.shared.parent / "index.html"
    given = {"files": [{"as": "index.html", "path": str(copied)}]}
    copied.write_text("<!DOCTYPE html>")
    assert thread.try_(tool, given, said(OWNER)) == ""
    copied.write_text("<!DOCTYPE html><p>something else")
    assert "nothing was studied" in thread.try_(tool, given, said(OWNER))


def test_a_hand_off_to_the_mac(thread: Thread) -> None:
    ask = {"instructions": "Draw three directions with Codex"}
    assert "handed to the Mac" in thread.try_(RC, ask, said(OWNER))
    chore = bash(f'{GATE} chore "copy a file"')
    assert thread.try_(RC, ask, said(OWNER), chore) == ""
    assert "chore" in thread.write_brief(said(OWNER), chore)
    assert "no reason" in thread.try_(RC, ask, said(OWNER), bash(f"{GATE} chore ''"))
    begun = [
        said(OWNER),
        did("Read", file_path=str(thread.skill)),
        did("Read", file_path=str(thread.site)),
        bash(f"{GATE} settled {thread.skill} {thread.site}"),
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
        ("mcp__github__create_pull_request", {"title": "x"}),
        ("mcp__Google_Calendar__create_event", {"title": "x"}),
        ("mcp__Canva__get-generate-image-job", {"job": "x"}),
        ("mcp__Claude_Docs__create", {"object": "utterance", "artifact": "a"}),
        ("Bash", {"command": "npm run build > build.log 2>&1; git diff > .git/x"}),
        ("Bash", {"command": "grep -c '>' *.md; T=$(mktemp -d); cd $T; ls > a"}),
        ("Bash", {"command": "cat <<'E-O'\na > b\nE-O\n[[ b > a ]] && date"}),
        ("Bash", {"command": "if (( 6 > 5 )); then echo $((3>2)); fi"}),
    ):
        assert thread.try_(name, tool_input, ask) == "", (name, tool_input)


def test_only_project_threads(thread: Thread, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "cli")
    assert thread.write_brief(said(OWNER)) == ""


def test_creating_tools_and_mid_turn_messages(thread: Thread) -> None:
    create = {"container": {"kind": "project", "create": {}}}
    for name in (
        "mcp__Claude_Docs__batch",
        "mcp__Canva__create-design",
        "mcp__Suno__audio-create",
    ):
        assert thread.try_(name, create, queued(OWNER)) != ""


def test_a_crash_lets_the_call_through(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO("not json"))
    assert study_gate.main(["study_gate.py", "pre-tool"]) == 0
    assert capsys.readouterr().out == ""
