#!/usr/bin/env python3
"""Send one task to Gemini on the owner's Google AI Pro subscription.

    agy_run.py TASK.md OUT.md [--file TEXT ...] [--media VIDEO_OR_IMAGE ...]
               [--model gemini-4-neon-medium] [--tag WHAT_FOR]

TASK.md says what to answer. Each --file is added to the prompt in full. Each
--media is put in the folder Gemini works in, and it is told to open it once: two
of three runs that read a video's sound in half-second pieces died with a 400
(2027-01-02). A YouTube address cannot be watched, only a local file.

Runs Google's own unmodified `agy` CLI, which its terms allow from another tool
(antigravity.google/terms section 6, read 2027-01-02). Never the paid API: an API
key in the environment is dropped and paid overages stay off (settings.json).

The login is two files in /mnt/project-files/agy-login (AGY_LOGIN_DIR). Each run
copies them into a private home, and copies a renewed token back. One run at a time
uses the login; others wait. A project without that folder has no Gemini here: the
owner signs in once with `agy login --no-browser`.

Exit 0 when OUT is written, 1 when the run failed, 2 on bad arguments or no login,
4 at the subscription's usage limit. Each run adds a line to api-usage/agy.jsonl.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any

CLOUD_DIR = Path("/mnt/project-files")
INSTALLER = "https://antigravity.google/cli/install.sh"
TOKEN = "antigravity-oauth-token-unified"  # noqa: S105 (a file name)
# agy keeps an empty "-session" file beside the login; without it the copy counts
# as signed out.
LOGIN = (TOKEN, f"{TOKEN}-session")
SETTINGS = {"useG1Credits": False}
MODEL = "gemini-4-neon-medium"
TIMEOUT = 900
# agy cut the middle out of a 200,000-byte prompt and answered anyway (2027-01-02).
PROMPT_BYTES = 180_000
LOCK_STALE = TIMEOUT + 600  # longer than any run, install included
LOCK_WAIT = 3600
OVER = r"(?:reach|exceed|exhaust|hit)\w*"
QUOTA = r"(?:quota|(?:weekly|hourly|hour|usage) limit)"
LIMIT = re.compile(
    rf"RESOURCE_EXHAUSTED|\b429\b|{QUOTA}.{{0,40}}{OVER}|{OVER}.{{0,40}}{QUOTA}", re.I
)
# Anything of Google's in the environment could bill an account.
PAID = ("GEMINI_", "GOOGLE_", "CLOUDSDK_", "ANTIGRAVITY_")
ONCE = (
    "\n\nThe files to look at are in the working folder: {names}. Open each with "
    "read_file exactly once, the whole file in one call, never in parts. For a video, "
    "watch the picture and listen to the sound yourself; run no commands. If you "
    "cannot, answer only CANNOT OPEN and the reason."
)


class LimitError(RuntimeError):
    pass


def login_dir() -> Path:
    return Path(os.environ.get("AGY_LOGIN_DIR", CLOUD_DIR / "agy-login"))


def log_path() -> Path:
    override = os.environ.get("AGY_USAGE_LOG")
    return Path(override) if override else CLOUD_DIR / "api-usage" / "agy.jsonl"


def take_lock(lock: Path) -> str:
    """Wait for the login and return the mark that says the lock is ours."""
    mine = f"{os.uname().nodename}:{os.getpid()}:{time.time_ns()}"
    give_up = time.time() + LOCK_WAIT
    told = False
    while time.time() < give_up:
        try:
            with lock.open("x", encoding="utf-8") as f:
                f.write(mine)
            return mine
        except FileExistsError:
            if clear_stale(lock, mine):
                continue
        if not told:
            told = True
            print("agy_run: another run uses the login; waiting", file=sys.stderr)
        time.sleep(5)
    raise RuntimeError(f"another run held {lock} for {LOCK_WAIT} s")


def clear_stale(lock: Path, mine: str) -> bool:
    """Move a dead run's lock aside. If another run took it over in between, what was
    moved is that run's new lock, and it goes back."""
    aside = lock.with_name(f"{lock.name}.{mine.replace(':', '-')}")
    try:
        if time.time() - lock.stat().st_mtime <= LOCK_STALE:
            return False
        lock.rename(aside)
        if time.time() - aside.stat().st_mtime <= LOCK_STALE:
            aside.rename(lock)
            return False
        aside.unlink()
    except OSError:
        return False
    return True


def release(lock: Path, mine: str) -> None:
    try:
        if lock.read_text("utf-8") == mine:
            lock.unlink()
    except OSError as error:
        print(f"agy_run: lock not removed: {error}", file=sys.stderr)


def binary() -> str:
    """agy from PATH or an earlier run here, else from Google's installer, which
    checks the download's checksum."""
    home = Path(os.environ.get("AGY_BIN_DIR", Path.home() / ".cache" / "agy-run"))
    found = shutil.which("agy") or shutil.which("agy", path=str(home))
    if found:
        return found
    home.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(INSTALLER, timeout=60) as reply:  # noqa: S310
        script = reply.read()
    with tempfile.TemporaryDirectory() as scratch:
        done = subprocess.run(  # noqa: S603
            ["bash", "-s", "--", "-d", str(home)],  # noqa: S607
            input=script,
            env={**os.environ, "HOME": scratch},
            capture_output=True,
            timeout=300,
            check=False,
        )
    if done.returncode != 0 or not (home / "agy").is_file():
        raise RuntimeError(f"agy install failed: {done.stderr[-300:]!r}")
    return str(home / "agy")


def keep_login(renewed: Path, shared: Path) -> None:
    """Save the login agy renewed. A half written one is dropped, and one the shared
    folder refuses is kept on this machine."""
    try:
        data = renewed.read_bytes()
        json.loads(data)
    except (OSError, ValueError):
        return
    problem = ""
    for attempt in range(3):
        try:
            if shared.read_bytes() != data:
                part = shared.with_name(f"{shared.name}.new")
                part.touch(mode=0o600)
                part.write_bytes(data)
                part.replace(shared)
            return
        except OSError as caught:
            problem = str(caught)
            time.sleep(attempt)
    spare = Path.home() / ".cache" / "agy-run" / "login-not-saved"
    spare.parent.mkdir(parents=True, exist_ok=True)
    spare.touch(mode=0o600)
    spare.write_bytes(data)
    print(
        f"agy_run: renewed login not saved ({problem}), kept at {spare}",
        file=sys.stderr,
    )


def parse_result(stdout: str) -> dict[str, Any]:
    for line in reversed(stdout.splitlines()):
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("event") == "result":
            result = event.get("result")
            return result if isinstance(result, dict) else {}
    return {}


def call(
    command: list[str], env: dict[str, str], timeout: int, cwd: Path, given: str = ""
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        command,
        input=given,
        cwd=cwd,
        env=env,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def ask(
    agy: str, env: dict[str, str], work: Path, model: str, prompt: str
) -> dict[str, Any]:
    # The prompt goes in on stdin: one argument holds at most 128 KB.
    message = {"event": "user", "message": {"content": prompt}}
    done = call(
        [agy, "--input-format", "stream-json", "--output-format", "stream-json"]
        + ["--model", model],
        env,
        TIMEOUT,
        work,
        json.dumps(message, ensure_ascii=False) + "\n",
    )
    result = parse_result(done.stdout)
    answer = result.get("response")
    if result.get("status") == "SUCCESS" and isinstance(answer, str) and answer.strip():
        if answer.strip().startswith("CANNOT OPEN"):
            raise RuntimeError(answer.strip()[:300])
        return result
    reason = str(result.get("error") or done.stderr.strip()[-300:] or "no answer")
    raise (LimitError if LIMIT.search(reason) else RuntimeError)(reason)


def left(agy: str, env: dict[str, str], work: Path) -> str:
    """What is left of the week and of the 5 hours, as agy prints it."""
    try:
        done = call([agy, "usage"], env, 60, work)
    except (OSError, subprocess.SubprocessError):
        return ""
    rows = [r for r in done.stdout.splitlines() if r.startswith("Gemini")]
    return "; ".join(" ".join(r.split()) for r in rows)


def run(prompt: str, media: list[Path], model: str) -> tuple[dict[str, Any], str]:
    shared = login_dir()
    lock = shared / "agy_run.lock"
    agy = binary()
    mine = take_lock(lock)
    try:
        with tempfile.TemporaryDirectory() as scratch:
            config = Path(scratch) / "home" / ".gemini" / "antigravity-cli"
            work = Path(scratch) / "work"
            config.mkdir(parents=True)
            work.mkdir()
            for name in LOGIN:
                (config / name).write_bytes((shared / name).read_bytes())
                (config / name).chmod(0o600)
            (config / "settings.json").write_text(json.dumps(SETTINGS), "utf-8")
            for path in media:
                shutil.copy(path, work / path.name)
            env = {k: v for k, v in os.environ.items() if not k.startswith(PAID)}
            env["HOME"] = str(Path(scratch) / "home")
            env["AGY_CLI_FORCE_FILE_TOKEN_STORAGE"] = "1"  # noqa: S105
            env["AGY_CLI_DISABLE_AUTO_UPDATE"] = "1"
            try:
                result = ask(agy, env, work, model, prompt)
                return result, left(agy, env, work)
            finally:
                keep_login(config / TOKEN, shared / TOKEN)
    finally:
        release(lock, mine)


def record(entry: dict[str, Any]) -> None:
    path = log_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError as error:
        print(f"agy_run: use not logged: {error}", file=sys.stderr)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("task", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--file", type=Path, action="append", default=[])
    parser.add_argument("--media", type=Path, action="append", default=[])
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--tag", default="")
    args = parser.parse_args(argv)
    missing = [str(p) for p in [args.task, *args.file, *args.media] if not p.is_file()]
    if missing:
        print(f"agy_run: no such file: {', '.join(missing)}", file=sys.stderr)
        return 2
    if not all((login_dir() / name).is_file() for name in LOGIN):
        print(f"agy_run: no Gemini login in {login_dir()}", file=sys.stderr)
        return 2
    names = [p.name for p in args.media]
    if len(set(names)) != len(names):
        print("agy_run: two --media files share a name", file=sys.stderr)
        return 2
    prompt = args.task.read_text("utf-8")
    for path in args.file:
        prompt += f"\n\n===== FILE: {path.name} =====\n{path.read_text('utf-8')}"
    if names:
        prompt += ONCE.format(names=", ".join(names))
    if len(prompt.encode()) > PROMPT_BYTES:
        print(
            f"agy_run: over {PROMPT_BYTES:,} bytes; agy would cut it", file=sys.stderr
        )
        return 2
    args.out.unlink(missing_ok=True)  # a failed run must not leave an older answer
    start = time.time()
    entry: dict[str, Any] = {
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "tag": args.tag,
        "task": args.task.name,
        "model": args.model,
    }
    code, error = 0, ""
    try:
        result, rest = run(prompt, args.media, args.model)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(str(result["response"]).strip() + "\n", "utf-8")
        entry |= {
            "tokens": (result.get("usage") or {}).get("total_tokens"),
            "left": rest,
        }
    except LimitError as caught:
        code, error = 4, f"usage limit: {caught}"
    except (RuntimeError, OSError, subprocess.SubprocessError) as caught:
        code, error = 1, str(caught)[:300]
    entry["seconds"] = round(time.time() - start)
    if error:
        entry["error"] = error
        print(f"agy_run: {error}", file=sys.stderr)
    record(entry)
    print(json.dumps(entry, ensure_ascii=False))
    return code


def stop(*_: object) -> None:
    raise SystemExit(1)


if __name__ == "__main__":
    # A stopped run still ends agy, saves the login and frees the lock.
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGHUP, stop)
    sys.exit(main(sys.argv[1:]))
