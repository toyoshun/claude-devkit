"""Safety gate for software installs on a Mac.

The owner does not want to be asked before an install, only to have it checked.
PreToolUse hook on Bash, active only on macOS:
- An app or package going into the system (`installer -pkg`, an `.app` copied
  into /Applications) must pass `install_gate.py verify <path>` first: a valid
  code signature and Gatekeeper's approval (Apple's notarization and malware scan).
- An install from a source Claude must vet first (a shell script piped from the
  web, a third-party Homebrew tap, global pip, npm, cargo, gem and similar
  installs, sudo) is refused once with a checklist; the same command again passes.
- Every install that passes is logged to ~/.claude/devkit-installs.log.
Project-local dependencies (uv, a venv, npm without -g) are not touched.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import deny_log

HOME = Path(os.environ.get("HOME", "~")).expanduser()
STATE = HOME / ".claude" / "devkit-install-gate.json"
LOG = HOME / ".claude" / "devkit-installs.log"
RETRY_WINDOW = 30 * 60
SELF = Path(__file__).resolve()

PIPE_TO_SHELL = re.compile(
    r"\b(curl|wget)\b[^;&\n]*\|\s*(sudo\s+)?((ba|z|da)?sh|python3?|perl|ruby)\b"
    r"|\b(ba|z)?sh\s+(-c\s+)?\$\s*\(\s*(curl|wget)\b"
    r"|<\(\s*(curl|wget)\b"
)
VET_FIRST = [
    ("a script piped from the web into a shell", PIPE_TO_SHELL),
    ("a third-party Homebrew tap", re.compile(r"\bbrew\s+tap\s+(?!homebrew/)\S")),
    (
        "a formula from a third-party tap",
        re.compile(
            r"\bbrew\s+(install|reinstall)\b[^;&|\n]*\s(?!homebrew/)[\w.-]+/[\w.-]+/[\w.@+-]+"
        ),
    ),
    (
        "a system-wide pip install",
        re.compile(r"\bpip3?\s+install\b[^;&|\n]*(--user|--break-system-packages)\b"),
    ),
    (
        "a global npm/pnpm/bun install",
        re.compile(r"\b(npm|pnpm|bun)\s+(i|install|add)\b[^;&|\n]*\s(-g|--global)\b"),
    ),
    ("a global yarn install", re.compile(r"\byarn\s+global\s+add\b")),
    (
        "a tool install",
        re.compile(
            r"\b(pipx|cargo|gem|go|mas)\s+install\b|\buv\s+tool\s+install\b|\b(nvm|pyenv|rbenv|asdf|rustup)\s+install\b"
        ),
    ),
    ("sudo", re.compile(r"(^|[\s;&|(])sudo\s")),
]
BARE_PIP = re.compile(r"(^|[\s;&|(])(?<!uv )(pip3?|python3?\s+-m\s+pip)\s+install\b")
LOGGED = re.compile(
    r"\bbrew\s+(install|reinstall|upgrade)\b|\bsoftwareupdate\s+(-i|--install)\b|\bxcode-select\s+--install\b"
)
TO_APPLICATIONS = re.compile(r"\b(cp|mv|ditto|rsync)\b[^;&|]*\s\S*/Applications\b")
BYPASS = re.compile(
    r"--no-quarantine\b"
    r"|\bxattr\b[^;&|]*\s-\w*d\w*\s[^;&|]*com\.apple\.quarantine"
    r"|\bxattr\b[^;&|]*\s-\w*c"
    r"|\bspctl\s+--(master|global)-disable\b|\bspctl\s+--disable\b"
    r"|\bcsrutil\s+disable\b"
)
EXTRACT_TO_APPS = re.compile(
    r"\b(unzip|tar|ditto\s+-x|7z|bsdtar)\b[^;&|]*\s\S*/Applications\b"
)
HEREDOC = re.compile(r"<<-?\s*[\"']?(\w+)[\"']?")
SHELLS = {"sh", "bash", "zsh", "dash"}

CHECKLIST = (
    "Install gate: this is {what}. The owner wants installs checked, "
    "not asked about. Before running it, confirm and state in one line: "
    "(1) the source is the vendor's own (official site, docs or GitHub org; "
    "not a mirror, fork or look-alike name); (2) the download is HTTPS and, "
    "where the vendor publishes a checksum or signature, it matches; "
    "(3) the package is the well-known one (registry page, owner, downloads). "
    "If all hold, run the same command again and it will pass. If any fails, "
    "do not install; tell the owner what failed. Mention the install in your reply."
)
VERIFY_FIRST = (
    "Install gate: run `python3 {script} verify {paths}` first. It checks the "
    "code signature and Gatekeeper (Apple's notarization and malware scan). "
    "Install only if it passes; if it fails, do not install and tell the owner "
    "what failed."
)
EXTRACT_FIRST = (
    "Install gate: do not unpack an archive straight into Applications. Unpack it "
    "to a temporary folder, run `python3 {script} verify <the .app>`, then copy it."
)
NEVER = (
    "Install gate: this turns off a macOS safety check (the quarantine flag, "
    "Gatekeeper or SIP). The owner's rule forbids it: install without it, or "
    "tell the owner why the tool cannot run otherwise."
)


def strip_heredocs(command: str) -> str:
    kept: list[str] = []
    end = ""
    for line in command.split("\n"):
        if end:
            if line.strip() == end:
                end = ""
            continue
        kept.append(line)
        found = HEREDOC.search(line)
        if found:
            end = found.group(1)
    return "\n".join(kept)


def tokens(command: str) -> list[str]:
    lexer = shlex.shlex(strip_heredocs(command), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    return list(lexer)


def words(parts: list[str]) -> str:
    """The command's words, with quoted text dropped unless it is run by a shell."""
    kept = []
    for index, part in enumerate(parts):
        flag = index >= 2 and re.fullmatch(r"-\w*c\w*", parts[index - 1])
        shell = flag and parts[index - 2].rsplit("/", 1)[-1] in SHELLS
        if shell or (index >= 1 and parts[index - 1] == "eval"):
            kept.append(part)
        elif re.search(r"\s", part):
            kept.append("_")
        else:
            kept.append(part)
    return " ".join(kept)


def expand(path: str, cwd: str) -> Path:
    full = Path(os.path.expanduser(os.path.expandvars(path)))
    return (Path(cwd) / full).resolve()


def fingerprint(path: Path) -> str:
    stat = path.stat()
    return f"{stat.st_mtime_ns}:{stat.st_size}"


def load_state() -> dict[str, Any]:
    try:
        data = json.loads(STATE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(state: dict[str, Any]) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, indent=1), encoding="utf-8")


def log(kind: str, command: str, cwd: str) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    entry = {"time": stamp, "kind": kind, "cwd": cwd, "command": command}
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


def gated_paths(parts: list[str], text: str, command: str, cwd: str) -> list[Path]:
    found = [parts[i + 1] for i, p in enumerate(parts[:-1]) if p == "-pkg"]
    if "installer" not in parts:
        found = []
    if TO_APPLICATIONS.search(text) or TO_APPLICATIONS.search(command):
        found += [
            p
            for p in parts
            if p.rstrip("/").endswith(".app") and "/Applications/" not in p
        ]
    return [expand(p, cwd) for p in found]


def is_verified(path: Path, state: dict[str, Any]) -> bool:
    try:
        return bool(state.get("verified", {}).get(str(path)) == fingerprint(path))
    except OSError:
        return False


def deny(reason: str) -> str:
    decision = {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": reason,
    }
    return json.dumps({"hookSpecificOutput": decision})


def vet_reason(command: str) -> str | None:
    for what, pattern in VET_FIRST:
        if pattern.search(command):
            return what
    if BARE_PIP.search(command) and "venv" not in command:
        return "a pip install outside a virtual environment"
    return None


def is_self_verify(parts: list[str]) -> bool:
    return len(parts) > 2 and parts[1].endswith(SELF.name) and parts[2] == "verify"


def pre_tool(payload: dict[str, Any], platform: str = sys.platform) -> str:
    if platform != "darwin":
        return ""
    tool_input = payload.get("tool_input") or {}
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str):
        return ""
    try:
        parts = tokens(command)
    except ValueError:
        parts = command.split()
    if is_self_verify(parts):
        return ""
    text = words(parts)
    if BYPASS.search(text):
        return deny(NEVER)
    if EXTRACT_TO_APPS.search(text):
        return deny(EXTRACT_FIRST.format(script=SELF))
    cwd = str(payload.get("cwd") or os.getcwd())
    state = load_state()
    paths = gated_paths(parts, text, command, cwd)
    if paths:
        missing = [p for p in paths if not is_verified(p, state)]
        if missing:
            quoted = " ".join(shlex.quote(str(p)) for p in missing)
            return deny(VERIFY_FIRST.format(script=SELF, paths=quoted))
        log("verified", command, cwd)
        return ""
    what = vet_reason(text)
    if what:
        key = hashlib.sha256(command.encode("utf-8")).hexdigest()
        now = time.time()
        pending = {
            k: t
            for k, t in state.get("pending", {}).items()
            if now - float(t) <= RETRY_WINDOW
        }
        state["pending"] = pending
        if key not in pending:
            pending[key] = now
            save_state(state)
            return deny(CHECKLIST.format(what=what))
        del pending[key]
        save_state(state)
        log("vetted", command, cwd)
        return ""
    if LOGGED.search(text):
        log("official", command, cwd)
    return ""


def run(args: list[str]) -> tuple[bool, str]:
    try:
        done = subprocess.run(  # noqa: S603
            args, capture_output=True, text=True, timeout=300
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, repr(exc)
    return done.returncode == 0, (done.stdout + done.stderr).strip()


def checks_for(path: Path) -> list[list[str]]:
    target = str(path)
    if path.suffix in (".pkg", ".mpkg"):
        return [
            ["pkgutil", "--check-signature", target],
            ["spctl", "-a", "-vv", "-t", "install", target],
        ]
    return [
        ["codesign", "--verify", "--deep", "--strict", target],
        ["spctl", "-a", "-vv", "-t", "exec", target],
    ]


def verify(paths: list[str]) -> int:
    state = load_state()
    verified = state.setdefault("verified", {})
    failed = False
    for raw in paths:
        path = Path(raw).expanduser().resolve()
        if not path.exists():
            print(f"FAIL {path}: not found")
            failed = True
            continue
        results = [(args[0], *run(args)) for args in checks_for(path)]
        ok = all(passed for _, passed, _ in results)
        for name, passed, output in results:
            last = output.splitlines()[-1] if output else ""
            print(f"{'ok  ' if passed else 'FAIL'} {name} {path}: {last}")
        if ok:
            verified[str(path)] = fingerprint(path)
        else:
            failed = True
    save_state(state)
    return 1 if failed else 0


def main(argv: list[str]) -> int:
    if len(argv) > 2 and argv[1] == "verify":
        return verify(argv[2:])
    if len(argv) > 1 and argv[1] == "pre-tool":
        try:
            payload = json.loads(sys.stdin.read())
            output = pre_tool(payload)
            if output:
                deny_log.record("install_gate", payload, output)
                print(output)
        except Exception as exc:  # noqa: BLE001
            print(f"install_gate: {exc!r}", file=sys.stderr)
        return 0
    print("usage: install_gate.py pre-tool | verify <path>...", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
