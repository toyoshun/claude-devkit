import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "settings_hooks.py"


def run(home: Path, root: Path = ROOT) -> dict[str, Any]:
    env = {**os.environ, "HOME": str(home)}
    subprocess.run([sys.executable, str(SCRIPT), str(root)], env=env, check=True)
    settings: dict[str, Any] = json.loads(
        (home / ".claude" / "settings.json").read_text()
    )
    return settings


def commands(settings: dict[str, Any], event: str) -> list[str]:
    return [h["command"] for g in settings["hooks"][event] for h in g["hooks"]]


def test_registers_every_devkit_hook_with_absolute_paths(tmp_path: Path) -> None:
    settings = run(tmp_path)
    source = json.loads((ROOT / "hooks" / "devkit-hooks.json").read_text())["hooks"]
    assert set(settings["hooks"]) == set(source)
    stop = commands(settings, "Stop")
    assert any(f"{ROOT}/scripts/pstack_usage.py" in c for c in stop)
    assert all("DEVKIT_HOOK=1" in c and "CLAUDE_PLUGIN_ROOT" not in c for c in stop)


def test_keeps_other_settings_and_is_idempotent(tmp_path: Path) -> None:
    claude = tmp_path / ".claude"
    claude.mkdir()
    own = {"hooks": [{"type": "command", "command": "echo mine"}]}
    (claude / "settings.json").write_text(
        json.dumps({"enabledPlugins": {"p@m": True}, "hooks": {"Stop": [own]}})
    )
    first = run(tmp_path)
    second = run(tmp_path)
    assert first == second
    assert first["enabledPlugins"] == {"p@m": True}
    assert commands(first, "Stop")[0] == "echo mine"
    assert sum("pstack_usage.py" in c for c in commands(first, "Stop")) == 1


def test_moved_checkout_replaces_old_entries(tmp_path: Path) -> None:
    run(tmp_path, ROOT)
    moved = tmp_path / "elsewhere"
    (moved / "hooks").mkdir(parents=True)
    (moved / "hooks" / "devkit-hooks.json").write_text(
        (ROOT / "hooks" / "devkit-hooks.json").read_text()
    )
    settings = run(tmp_path, moved)
    assert all(str(moved) in c for c in commands(settings, "Stop"))


def test_missing_script_makes_hook_a_no_op(tmp_path: Path) -> None:
    root = tmp_path / "devkit"
    (root / "hooks").mkdir(parents=True)
    (root / "hooks" / "devkit-hooks.json").write_text(
        (ROOT / "hooks" / "devkit-hooks.json").read_text()
    )
    command = commands(run(tmp_path, root), "PreToolUse")[0]
    done = subprocess.run(["sh", "-c", command], input="{}", text=True, check=False)
    assert done.returncode == 0


def test_mixed_user_group_keeps_user_hook_and_symlink(tmp_path: Path) -> None:
    claude = tmp_path / ".claude"
    claude.mkdir()
    real = tmp_path / "real-settings.json"
    mixed = {
        "hooks": [
            {"type": "command", "command": "echo 自分"},
            {"type": "command", "command": "DEVKIT_HOOK=1 old"},
        ]
    }
    real.write_text(json.dumps({"hooks": {"Stop": [mixed]}}))
    (claude / "settings.json").symlink_to(real)
    settings = run(tmp_path)
    assert (claude / "settings.json").is_symlink()
    stop = commands(settings, "Stop")
    assert stop[0] == "echo 自分" and "DEVKIT_HOOK=1 old" not in stop
    assert "自分" in real.read_text(encoding="utf-8")


def test_missing_checkout_makes_hooks_a_no_op(tmp_path: Path) -> None:
    gone = tmp_path / "gone"
    (gone / "hooks").mkdir(parents=True)
    (gone / "hooks" / "devkit-hooks.json").write_text(
        (ROOT / "hooks" / "devkit-hooks.json").read_text()
    )
    settings = run(tmp_path, gone)
    (gone / "hooks" / "devkit-hooks.json").unlink()
    (gone / "hooks").rmdir()
    gone.rmdir()
    command = commands(settings, "PreToolUse")[0]
    done = subprocess.run(["sh", "-c", command], input="{}", text=True, check=False)
    assert done.returncode == 0


def test_broken_settings_left_alone(tmp_path: Path) -> None:
    claude = tmp_path / ".claude"
    claude.mkdir()
    (claude / "settings.json").write_text("{not json")
    env = {**os.environ, "HOME": str(tmp_path)}
    subprocess.run([sys.executable, str(SCRIPT), str(ROOT)], env=env, check=True)
    assert (claude / "settings.json").read_text() == "{not json"


def test_plugin_hooks_only_bootstrap_until_settings_hold_devkit() -> None:
    plugin = json.loads((ROOT / "hooks" / "hooks.json").read_text())["hooks"]
    assert list(plugin) == ["SessionStart"]
    (command,) = [h["command"] for g in plugin["SessionStart"] for h in g["hooks"]]
    assert "DEVKIT_HOOK=1" in command and "bootstrap.sh" in command


def test_a_hook_removed_from_the_source_leaves_settings(tmp_path: Path) -> None:
    old = tmp_path / "old"
    (old / "hooks").mkdir(parents=True)
    source = json.loads((ROOT / "hooks" / "devkit-hooks.json").read_text())
    gone = {"type": "command", "command": "python3 ${CLAUDE_PLUGIN_ROOT}/scripts/x.py"}
    source["hooks"]["Stop"].append({"hooks": [gone]})
    (old / "hooks" / "devkit-hooks.json").write_text(json.dumps(source))
    assert any("x.py" in c for c in commands(run(tmp_path, old), "Stop"))
    assert not any("x.py" in c for c in commands(run(tmp_path, ROOT), "Stop"))
