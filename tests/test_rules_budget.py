from pathlib import Path

ROOT = Path(__file__).parent.parent
RULES = ROOT / "rules"
BUDGET = 22_400
# Skills had no ceiling until 2026-12-25. affi-lab's, with a cap per file but none on
# the total, grew 10% in the three days before, while these rules shrank under theirs.
# 70,000 since 2026-12-28 for a new area: checking what Claude added to the owner's
# words (goal-check/brief.md, settings-text.md point 8).
SKILLS_BUDGET = 70_000
CLAUDE_BUDGET = 4_100
HOW = (
    "A rule edit is meant to be net zero: merge a line or move text into a skill "
    "(pstack `correct`: a check before text)."
)


def test_always_loaded_rules_stay_within_budget() -> None:
    total = sum(len(path.read_bytes()) for path in RULES.glob("*.md"))
    assert total <= BUDGET, f"rules/ is {total} bytes, over {BUDGET}. {HOW}"


def test_skills_stay_within_budget() -> None:
    total = sum(len(path.read_bytes()) for path in ROOT.glob("skills/**/*.md"))
    assert total <= SKILLS_BUDGET, (
        f"skills/ is {total} bytes, over {SKILLS_BUDGET}. {HOW}"
    )


def test_claude_md_stays_within_budget() -> None:
    size = len((ROOT / "CLAUDE.md").read_bytes())
    assert size <= CLAUDE_BUDGET, f"CLAUDE.md is {size} bytes. {HOW}"
