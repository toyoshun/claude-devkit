import json
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import keep_awake
import pytest

ROOT = Path(__file__).resolve().parents[1]
FAKE = """#!{python}
import sys, time
open({log!r}, "a").write(" ".join(sys.argv[1:]) + "\\n")
time.sleep(60)
"""


@pytest.fixture
def calls(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls.log"
    script = bin_dir / "caffeinate"
    script.write_text(FAKE.format(python=sys.executable, log=str(log)))
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    yield log
    subprocess.run(["pkill", "-f", str(script)], check=False)


def wait_lines(log: Path, count: int) -> list[str]:
    lines: list[str] = []
    for _ in range(100):
        lines = log.read_text().splitlines() if log.exists() else []
        if len(lines) >= count:
            break
        time.sleep(0.05)
    return lines


def wait_gone(pid: int) -> bool:
    for _ in range(100):
        if not keep_awake.is_caffeinate(pid):
            return True
        time.sleep(0.05)
    return False


def run(command: str, directory: Path, **payload: object) -> None:
    keep_awake.run(command, {"session_id": "s1", **payload}, directory, 1800)


def test_turn_holds_then_grace_then_end(tmp_path: Path, calls: Path) -> None:
    state = tmp_path / "state"
    path = state / "s1"

    run("work", state)
    run("work", state)
    first = keep_awake.read_hold(path)
    assert first is not None
    assert wait_lines(calls, 1) == ["-ims -t 1200"]

    run("stop", state, background_tasks=[])
    second = keep_awake.read_hold(path)
    assert second is not None and second.pid != first.pid
    assert wait_gone(first.pid)
    assert wait_lines(calls, 2)[1] == "-ims -t 1800"

    run("end", state, reason="prompt_input_exit")
    assert sorted(state.iterdir()) == []
    assert wait_gone(second.pid)


def test_background_tasks_hold_longer(tmp_path: Path, calls: Path) -> None:
    task = {"id": "t1", "type": "shell", "status": "running"}
    run("stop", tmp_path, background_tasks=[task])
    assert wait_lines(calls, 1) == ["-ims -t 10800"]
    run("work", tmp_path)
    hold = keep_awake.read_hold(tmp_path / "s1")
    assert hold is not None and hold.seconds == 10800


def test_clear_keeps_the_hold(tmp_path: Path, calls: Path) -> None:
    run("stop", tmp_path)
    run("end", tmp_path, reason="clear")
    hold = keep_awake.read_hold(tmp_path / "s1")
    assert hold is not None and keep_awake.is_caffeinate(hold.pid)


def test_never_kills_a_process_that_is_not_caffeinate(tmp_path: Path) -> None:
    path = tmp_path / "s1"
    path.write_text(f"{os.getpid()} {time.time() + 600} 600")
    run("end", tmp_path, reason="other")
    assert not path.exists()


def test_does_nothing_without_caffeinate(tmp_path: Path) -> None:
    env = {**os.environ, "HOME": str(tmp_path), "PATH": "/nonexistent"}
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "keep_awake.py"), "work"],
        input=json.dumps({"session_id": "s1"}),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0 and result.stdout == ""
    assert not (tmp_path / ".claude").exists()


def test_hooks_wire_each_event() -> None:
    hooks = json.loads((ROOT / "hooks" / "devkit-hooks.json").read_text())["hooks"]
    wired = {
        event: command.rsplit(" ", 1)[1]
        for event, groups in hooks.items()
        for group in groups
        if "matcher" not in group
        for hook in group["hooks"]
        for command in [hook["command"]]
        if "keep_awake.py" in command
    }
    assert wired == {
        "UserPromptSubmit": "work",
        "PostToolUse": "work",
        "Stop": "stop",
        "StopFailure": "stop",
        "SessionEnd": "end",
    }
