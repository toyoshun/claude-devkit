"""A rule that must hold is not left as text.

Text in an always-loaded file fades as a session grows, so each line of `rules/`
that says "never" is listed here with the script that holds it, or marked as a
guideline with the reason it may stay one. A new line fails until it is listed.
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
    "never because the thread got long": "scripts/context_budget.py",
    "Never delete what you did not make": GUIDE + "auto mode judges each deletion",
    "never in the middle of a unit": "scripts/context_budget.py",
    "never the API": "scripts/gemini_run.py",
    "never enters the thread's context": GUIDE + "a reason, not a rule",
    "never held back or asked about twice": GUIDE + "a judgement about scope",
    "budget never stops": GUIDE + "no script stops a task",
    "on Opus, never Fable": "scripts/model_guard.py",
    "never the subscription": GUIDE + "no customer-facing system exists yet",
}


def never_lines() -> list[str]:
    return [
        line
        for path in sorted((ROOT / "rules").glob("*.md"))
        for line in path.read_text(encoding="utf-8").splitlines()
        if re.search(r"\bnever\b", line, re.I)
    ]


def runs_by_itself(script: str) -> bool:
    """A hook, a CI step or a script that refuses, not a file someone may open."""
    name = Path(script).name
    if name == "gemini_run.py":  # refuses the call it is itself asked to make
        return True
    places = [
        ROOT / "hooks" / "devkit-hooks.json",
        ROOT / "plugins" / "coordinator-checks" / "hooks" / "hooks.json",
        *(ROOT / ".github" / "workflows").glob("*.yml"),
    ]
    return any(name in place.read_text(encoding="utf-8") for place in places)


@pytest.mark.parametrize("line", never_lines())
def test_each_never_line_names_what_holds_it(line: str) -> None:
    assert any(key in line for key in HOLDS), (
        "A new 'never' line. If it must hold, build the check and list it in HOLDS "
        f"(and drop the text the check replaces); else say why it may fail: {line}"
    )


def test_every_listed_holder_runs_and_is_still_needed() -> None:
    text = "\n".join(never_lines())
    for key, holder in HOLDS.items():
        assert key in text, f"stale entry: {key}"
        if not holder.startswith(GUIDE):
            assert runs_by_itself(holder), f"{holder} is not run by a hook or CI"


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
