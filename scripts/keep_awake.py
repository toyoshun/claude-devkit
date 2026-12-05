"""Keep a Mac awake while Claude Code works on it, and only then.

A Remote Control or local session on the owner's Mac, and the Codex runs it
starts, stop when the Mac goes to idle sleep. These hooks hold a timed macOS
`caffeinate -ims -t` assertion per session, so every hold ends on its own even
when a hook never runs (an interrupt, a crash):

- `work` (UserPromptSubmit, PostToolUse): hold at least 20 minutes from now.
- `stop` (Stop, StopFailure): hold for DEVKIT_AWAKE_GRACE_MIN minutes
  (default 30), or 3 hours while the turn left background tasks running.
- `end` (SessionEnd): release, except on /clear and /resume, where the
  process and its background jobs live on.

The display still sleeps, and closing the lid still sleeps the Mac. Where
`caffeinate` is missing (Linux, cloud) every command does nothing.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, NamedTuple

WORK_SEC = 20 * 60
GRACE_MIN = 30
BACKGROUND_SEC = 3 * 60 * 60
KEEP_ON_END = {"clear", "resume"}


class Hold(NamedTuple):
    pid: int
    expires: float
    seconds: int


def is_caffeinate(pid: int) -> bool:
    result = subprocess.run(  # noqa: S603
        ["ps", "-o", "comm=", "-p", str(pid)],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    return os.path.basename(result.stdout.strip()) == "caffeinate"


def read_hold(path: Path) -> Hold | None:
    try:
        pid, expires, seconds = path.read_text(encoding="utf-8").split()
        hold = Hold(int(pid), float(expires), int(seconds))
    except (OSError, ValueError):
        return None
    return hold if is_caffeinate(hold.pid) else None


def release(path: Path) -> None:
    hold = read_hold(path)
    if hold:
        with contextlib.suppress(OSError):
            os.kill(hold.pid, signal.SIGTERM)
    with contextlib.suppress(OSError):
        path.unlink()


def hold_for(path: Path, seconds: int, exact: bool) -> None:
    now = time.time()
    current = read_hold(path)
    if (
        current
        and current.expires >= now + seconds / 2
        and (current.seconds == seconds or not exact)
    ):
        return
    release(path)
    child = subprocess.Popen(  # noqa: S603
        ["caffeinate", "-ims", "-t", str(seconds)],  # noqa: S607
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    path.write_text(f"{child.pid} {now + seconds} {seconds}", encoding="utf-8")


def run(command: str, payload: dict[str, Any], directory: Path, grace: int) -> None:
    session = Path(str(payload.get("session_id") or "")).name
    if not session:
        return
    path = directory / session
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / f"{session}.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        apply(command, payload, path, grace)


def apply(command: str, payload: dict[str, Any], path: Path, grace: int) -> None:
    if command == "work":
        hold_for(path, WORK_SEC, exact=False)
    elif command == "stop":
        busy = bool(payload.get("background_tasks"))
        hold_for(path, BACKGROUND_SEC if busy else grace, exact=True)
    elif command == "end" and payload.get("reason") not in KEEP_ON_END:
        release(path)
        with contextlib.suppress(OSError):
            path.with_name(f"{path.name}.lock").unlink()


def grace_seconds() -> int:
    try:
        minutes = int(os.environ.get("DEVKIT_AWAKE_GRACE_MIN", ""))
    except ValueError:
        minutes = GRACE_MIN
    return (minutes if minutes > 0 else GRACE_MIN) * 60


def main() -> int:
    try:
        if shutil.which("caffeinate") is None or len(sys.argv) != 2:
            return 0
        payload = json.loads(sys.stdin.read() or "{}")
        if isinstance(payload, dict):
            directory = Path.home() / ".claude" / "state" / "keep-awake"
            run(sys.argv[1], payload, directory, grace_seconds())
    except Exception:  # noqa: S110
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
