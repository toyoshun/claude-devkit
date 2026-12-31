import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AGENT = ROOT / "agents" / "goal-checker.md"
CHANGES = {"Edit", "Write", "NotebookEdit", "Agent", "Task", "Skill"}


def fields(path: Path) -> dict[str, str]:
    head = path.read_text().split("---")[1]
    return dict(re.findall(r"^(\w+): (.+)$", head, re.M))


def test_goal_checker_starts_light_and_cannot_edit() -> None:
    given = fields(AGENT)
    tools = {tool.strip() for tool in given["tools"].split(",")}
    assert given["omitClaudeMd"] == "true"
    assert {"Bash", "Read"} <= tools
    assert not tools & CHANGES


def test_goal_check_skill_names_the_agent_as_the_plugin_serves_it() -> None:
    plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())["name"]
    skill = (ROOT / "skills" / "goal-check" / "SKILL.md").read_text()
    assert f"`{plugin}:{fields(AGENT)['name']}`" in skill
