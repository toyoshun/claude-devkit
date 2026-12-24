"""A rule that must hold is not left as text.

Text in an always-loaded file fades as a session grows, so each sentence of `rules/`
and of this repository's `CLAUDE.md` rules that says never, must or always is listed
here with the script that refuses a breach, or marked as a guideline with the reason
it may stay one. A new sentence fails until it is listed.
"""

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
GUIDE = "guideline: "
HOLDS = {
    "Never close or regroup tabs outside": GUIDE + "the extension refuses other groups",
    "Never ask the owner to review, approve or merge": "scripts/report_check.py",
    "Never call Codex directly": GUIDE + "how to reach a seat, nothing is lost",
    "never give a principle's name alone": GUIDE + "wording, read by goal-check",
    "never memory or intuition": "scripts/study_gate.py",
    "Never pass memory or intuition off": (
        "plugins/coordinator-checks/scripts/coordinator_check.py"
    ),
    "never-block-on-the-human": GUIDE + "a principle's name",
    "Never print, echo, log or read a key": "scripts/never_gate.py",
    "never as the owner's words retold": GUIDE + "auto mode refuses retold approval",
    "Never override macOS security": "scripts/install_gate.py",
    "never because the thread got long": GUIDE + "context_budget.py only reminds",
    "Never delete what you did not make": GUIDE + "auto mode judges each deletion",
    "never in the middle of a unit": GUIDE + "context_budget.py only reminds",
    "never the API": "scripts/gemini_run.py",
    "never enters the thread's context": GUIDE + "a reason, not a rule",
    "never held back or asked about twice": GUIDE + "a judgement about scope",
    "budget never stops": GUIDE + "no script stops a task",
    "on Opus, never Fable": "scripts/model_guard.py",
    "only when the owner must act in it": "scripts/never_gate.py",
    "Where any always-loaded rule conflicts": GUIDE + "says which text wins",
    "never edits review or test records": GUIDE + "about a tool a repository builds",
    "never a mirror, re-upload or look-alike": "scripts/install_gate.py",
    "must outlast the thread": GUIDE + "cleanup.py lists before it deletes",
    "so text must change": GUIDE + "a reason, not a rule",
    "must not grow that usage": GUIDE + "usage_tally.py reports it, after the fact",
    "A failing hook never stops": GUIDE + "each hook's own tests feed it bad input",
    "never the subscription": GUIDE + "no customer-facing system exists yet",
}


MUST = re.compile(r"\b(?:never|must|always)\b|\bdo not ever\b", re.I)


def must_sentences() -> list[str]:
    devkit = (ROOT / "CLAUDE.md").read_text("utf-8")
    texts = [p.read_text("utf-8") for p in sorted((ROOT / "rules").glob("*.md"))]
    texts.append(devkit.split("## Rules", 1)[1].split("\n## ", 1)[0])
    return [
        sentence.strip()
        for text in texts
        for sentence in re.split(r"(?<=[.!?])\s+|\n", text)
        if MUST.search(sentence)
    ]


def refuses_by_itself(script: str) -> bool:
    """Run by a hook and able to refuse, not a file someone may open or a note."""
    name = Path(script).name
    if name == "gemini_run.py":  # refuses the call it is itself asked to make
        return True
    places = [
        ROOT / "hooks" / "devkit-hooks.json",
        ROOT / "plugins" / "coordinator-checks" / "hooks" / "hooks.json",
    ]
    wired = any(name in place.read_text(encoding="utf-8") for place in places)
    return (
        wired
        and re.search(
            r'"deny"|return deny\(', (ROOT / script).read_text(encoding="utf-8")
        )
        is not None
    )


@pytest.mark.parametrize("sentence", must_sentences())
def test_each_must_sentence_names_what_holds_it(sentence: str) -> None:
    assert any(key in sentence for key in HOLDS), (
        "A new must-rule. If it must hold, build the check and list it in HOLDS (and "
        f"drop the text the check replaces); else say why it may fail: {sentence}"
    )


def test_every_listed_holder_runs_and_is_still_needed() -> None:
    text = "\n".join(must_sentences())
    for key, holder in HOLDS.items():
        assert key in text, f"stale entry: {key}"
        if not holder.startswith(GUIDE):
            assert refuses_by_itself(holder), f"{holder} cannot refuse"


def test_repeated_corrections_are_not_held_by_text_alone() -> None:
    table = (ROOT / "CLAUDE.md").read_text("utf-8").split("| Correction |", 1)[1]
    rows = [r for r in table.splitlines()[2:] if r.startswith("|")]
    assert rows
    for row in rows:
        named = re.findall(r"`(?:[\w/.-]*/)?(\w+\.py)\b", row.split("|")[2])
        assert named, f"held by text alone: {row}"
        for name in named:
            assert list(ROOT.rglob(name)), f"{name} does not exist: {row}"


def test_new_hooks_are_registered() -> None:
    hooks = json.dumps(json.loads((ROOT / "hooks/devkit-hooks.json").read_text()))
    for command in (
        'never_gate.py\\" pre-tool',
        'never_gate.py\\" stop',
        'report_check.py\\" pre-tool',
        'pstack_usage.py\\" premerge',
    ):
        assert command.replace('\\"', '\\"') in hooks, command
