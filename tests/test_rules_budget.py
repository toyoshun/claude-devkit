from pathlib import Path

RULES = Path(__file__).parent.parent / "rules"
BUDGET = 32_000
HOW = (
    "Merge or remove a line (skills/learn/SKILL.md, step 4) or move text into a skill."
)


def test_always_loaded_rules_stay_within_budget() -> None:
    total = sum(len(path.read_bytes()) for path in RULES.glob("*.md"))
    assert total <= BUDGET, f"rules/ is {total} bytes, over {BUDGET}. {HOW}"
