"""Merge gate: a pull request merges only when CI on its head commit is green.

PreToolUse hook on Bash and on MCP merge tools. For each merge it finds (a REST
merge, turning on auto-merge, `gh pr merge`, an MCP merge tool) it reads the
check runs and commit statuses on the PR's head commit:
- any of them pending or failed: the merge is refused;
- none at all, or only skipped ones (CI that skips drafts, or a run that has
  not started yet): refused once, and the same merge again passes, for a
  repository that really runs no CI on the PR;
- a merge whose PR it cannot name (a shell variable, GraphQL, curl): refused
  once with the reason; the same command again passes.
When GitHub cannot be asked, the merge passes with a note: the merge call needs
the same API. The gate is a guard against a mistaken merge, not a sandbox.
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
from typing import Any, Callable

import deny_log

Runner = Callable[[list[str], str], str]
Target = tuple[str, str, str]

HOME = Path(os.environ.get("HOME", "~")).expanduser()
STATE = HOME / ".claude" / "devkit-merge-gate.json"
RETRY_WINDOW = 30 * 60
PASSING = {"success", "neutral", "skipped"}
API_PATH_RE = re.compile(
    r"repos/([^/\s'\"]+)/([^/\s'\"]+)/pulls/([^/\s'\"]+)/(merge|ccr/auto_merge)"
    r"(?![\w/])"
)
LOOSE_MERGE_RE = re.compile(r"/pulls/\S*(?:/merge|/auto_merge)\b")
PR_URL_RE = re.compile(r"github\.com/([\w.-]+)/([\w.-]+)/pull/(\d+)")
REMOTE_RE = re.compile(r"[:/]([\w.-]+)/([\w.-]+?)(?:\.git)?/?$")
REPO_RE = re.compile(r"^(?:[\w.-]+/)?([\w.-]+)/([\w.-]+)$")
MCP_MERGE_RE = re.compile(r"merge_pull_request|auto_merge")
HEREDOC_RE = re.compile(r"<<-?\s*['\"]?(\w+)['\"]?[^\n]*\n.*?^\s*\1\s*$", re.S | re.M)
ASSIGN_RE = re.compile(r"^[A-Za-z_]\w*=")
PREFIX_WORDS = {"command", "env", "time", "sudo", "nohup", "exec", "then", "do"}
PREFIX_WORDS |= {"if", "while", "until", "else", "elif", "!", "{", "xargs"}
SHELLS = {"bash", "sh", "zsh", "dash"}
SEPARATORS = set(";&|()\n")
PR_MERGE_VALUE_FLAGS = {
    "-R", "--repo", "-t", "--subject", "-b", "--body", "-F", "--body-file",
    "-A", "--author-email", "--match-head-commit",
}  # fmt: skip
PR_MERGE_NOT_MERGING = {"--disable-auto", "--help", "-h"}
UNKNOWN = ("?", "?", "?")


def run_gh(args: list[str], cwd: str) -> str:
    done = subprocess.run(  # noqa: S603
        ["gh", *args],  # noqa: S607
        cwd=cwd or None,
        capture_output=True,
        text=True,
        timeout=12,
        check=True,
    )
    return done.stdout


def run_git(args: list[str], cwd: str) -> str:
    done = subprocess.run(  # noqa: S603
        ["git", *args],  # noqa: S607
        cwd=cwd or None,
        capture_output=True,
        text=True,
        timeout=5,
        check=True,
    )
    return done.stdout.strip()


def split_words(text: str) -> list[str]:
    try:
        lexer = shlex.shlex(text, posix=True, punctuation_chars=";&|()\n")
        lexer.whitespace = " \t\r"
        lexer.whitespace_split = True
        lexer.commenters = ""
        return list(lexer)
    except ValueError:
        return text.replace("\n", " ; ").split()


def segments(command: str) -> list[list[str]]:
    text = HEREDOC_RE.sub("", command.replace("\\\n", " "))
    parts: list[list[str]] = [[]]
    for word in split_words(text):
        if word and set(word) <= SEPARATORS:
            parts.append([])
        else:
            parts[-1].append(word)
    return [p for p in parts if p]


def strip_prefix(words: list[str], env: dict[str, str]) -> list[str]:
    while words:
        head = words[0]
        if ASSIGN_RE.match(head):
            name, _, value = head.partition("=")
            env[name] = value
        elif head not in PREFIX_WORDS:
            break
        words = words[1:]
    return words


def api_method(words: list[str]) -> str:
    method = ""
    for i, word in enumerate(words):
        if word in ("-X", "--method") and i + 1 < len(words):
            method = words[i + 1].upper()
        elif word.startswith("--method="):
            method = word.split("=", 1)[1].upper()
        elif word.startswith("-X") and len(word) > 2:
            method = word[2:].upper()
    return method


def without_repo_flag(
    words: list[str], env: dict[str, str]
) -> tuple[str, str, list[str]]:
    value = env.get("GH_REPO", "")
    rest: list[str] = []
    skip = False
    for i, word in enumerate(words):
        if skip:
            skip = False
        elif word in ("-R", "--repo"):
            value = words[i + 1] if i + 1 < len(words) else ""
            skip = True
        elif word.startswith("--repo="):
            value = word.split("=", 1)[1]
        else:
            rest.append(word)
    match = REPO_RE.match(value)
    owner, repo = (match.group(1), match.group(2)) if match else ("", "")
    return owner, repo, rest


def api_targets(args: list[str], owner: str, repo: str) -> list[Target]:
    if any("mergePullRequest" in w or "enablePullRequestAutoMerge" in w for w in args):
        return [UNKNOWN]
    if api_method(args) != "PUT":
        return []
    found = []
    for word in args:
        match = API_PATH_RE.search(word)
        if not match:
            if "$" in word and LOOSE_MERGE_RE.search(word):
                found.append(UNKNOWN)
            continue
        o, r, n, _ = match.groups()
        if "{" in o or "{" in r:
            o, r = owner, repo
        found.append(UNKNOWN if "$" in o + r + n or not n.isdigit() else (o, r, n))
    return found


def pr_merge_target(args: list[str], owner: str, repo: str) -> list[Target]:
    if any(w in PR_MERGE_NOT_MERGING for w in args):
        return []
    refs = [
        w
        for i, w in enumerate(args)
        if not w.startswith("-") and (i == 0 or args[i - 1] not in PR_MERGE_VALUE_FLAGS)
    ]
    ref = refs[0].lstrip("#") if refs else ""
    url = PR_URL_RE.search(ref)
    if url:
        return [(url.group(1), url.group(2), url.group(3))]
    if "$" in ref:
        return [UNKNOWN]
    if ref and not ref.isdigit():
        return [(owner, repo, "@" + ref)]
    return [(owner, repo, ref)]


def gh_targets(words: list[str], env: dict[str, str]) -> list[Target]:
    """Merges in one `gh ...` call. Owner/repo "" means the current repository,
    number "" the current branch's PR, "@name" the PR of branch name, and
    UNKNOWN a merge the gate cannot name."""
    if "--help" in words or "-h" in words:
        return []
    owner, repo, rest = without_repo_flag(words[1:], env)
    if rest[:1] == ["api"]:
        return api_targets(rest[1:], owner, repo)
    if rest[:2] == ["pr", "merge"]:
        return pr_merge_target(rest[2:], owner, repo)
    return []


def bash_targets(command: str, cwd: str) -> list[tuple[Target, str]]:
    """Each merge in a shell command with the directory it runs in."""
    found: list[tuple[Target, str]] = []
    for words in segments(command):
        env: dict[str, str] = {}
        words = strip_prefix(words, env)
        if not words:
            continue
        name = os.path.basename(words[0])
        if name == "cd" and len(words) > 1 and "$" not in words[1]:
            cwd = os.path.join(cwd, os.path.expanduser(words[1]))
        elif name in SHELLS and "-c" in words[1:-1]:
            found += bash_targets(words[words.index("-c") + 1], cwd)
        elif name == "gh" or (name.startswith("$(") and "gh" in name):
            found += [(t, cwd) for t in gh_targets(words, env)]
        elif name == "curl" and any(
            API_PATH_RE.search(w) or "mergePullRequest" in w for w in words
        ):
            found.append((UNKNOWN, cwd))
    return found


def mcp_target(tool_input: dict[str, Any]) -> Target:
    keys = ("pullNumber", "pull_number", "number", "pr_number")
    number = next((tool_input[k] for k in keys if tool_input.get(k)), "")
    owner = str(tool_input.get("owner", ""))
    if not owner or not str(number).isdigit():
        return UNKNOWN
    return owner, str(tool_input.get("repo", "")), str(number)


def resolve(target: Target, cwd: str, run: Runner, git: Runner) -> Target:
    owner, repo, number = target
    if not owner:
        url = git(["remote", "get-url", "origin"], cwd)
        match = REMOTE_RE.search(url)
        if not match:
            raise ValueError(f"cannot read owner/repo from remote {url!r}")
        owner, repo = match.groups()
    if not number.isdigit():
        branch = number[1:] if number else git(["branch", "--show-current"], cwd)
        query = f"repos/{owner}/{repo}/pulls?head={owner}:{branch}&state=open"
        number = run(["api", query, "--jq", ".[0].number"], cwd).strip()
        if not number.isdigit():
            raise ValueError(f"no open PR for branch {branch!r}")
    return owner, repo, number


def ci_state(target: Target, cwd: str, run: Runner) -> tuple[list[str], bool, str]:
    """(failed or pending checks, whether any check passed, head sha)."""
    owner, repo, number = target
    base = f"repos/{owner}/{repo}"
    sha = run(["api", f"{base}/pulls/{number}", "--jq", ".head.sha"], cwd).strip()
    runs = json.loads(
        run(
            [
                "api",
                f"{base}/commits/{sha}/check-runs?per_page=100",
                "--jq",
                "[.check_runs[] | {name, status, conclusion}]",
            ],
            cwd,
        )
        or "[]"
    )
    statuses = json.loads(
        run(
            [
                "api",
                f"{base}/commits/{sha}/status",
                "--jq",
                "[.statuses[] | {name: .context, state}]",
            ],
            cwd,
        )
        or "[]"
    )
    bad, passed = [], False
    for check in runs:
        if check.get("status") != "completed":
            bad.append(f"{check.get('name')} still running")
        elif check.get("conclusion") not in PASSING:
            bad.append(f"{check.get('name')} {check.get('conclusion')}")
        elif check.get("conclusion") == "success":
            passed = True
    for status in statuses:
        if status.get("state") != "success":
            bad.append(f"{status.get('name')} {status.get('state')}")
        else:
            passed = True
    return bad, passed, sha


def held_before(key: str, now: float) -> bool:
    """True when this key was refused once within the window; records it if not."""
    try:
        seen = json.loads(STATE.read_text())
    except (OSError, ValueError):
        seen = {}
    seen = {k: t for k, t in seen.items() if now - t < RETRY_WINDOW}
    if key in seen:
        return True
    seen[key] = now
    try:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(seen))
    except OSError:
        return True
    return False


def deny(reason: str) -> str:
    return json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": f"merge_gate: {reason}",
            }
        }
    )


def pre_tool(
    payload: dict[str, Any],
    run: Runner = run_gh,
    git: Runner = run_git,
    now: float | None = None,
) -> str:
    now = time.time() if now is None else now
    name = str(payload.get("tool_name", ""))
    tool_input = payload.get("tool_input")
    tool_input = tool_input if isinstance(tool_input, dict) else {}
    cwd = str(payload.get("cwd", "")) or os.getcwd()
    if name == "Bash":
        command = str(tool_input.get("command", ""))
        targets = bash_targets(command, cwd)
    elif name.startswith("mcp__") and MCP_MERGE_RE.search(name):
        command = name + json.dumps(tool_input, sort_keys=True)
        targets = [(mcp_target(tool_input), cwd)]
    else:
        return ""
    red, unproven, notes = [], [], []
    for target, where in targets:
        if target == UNKNOWN:
            unproven.append("a merge whose PR the gate cannot name")
            continue
        try:
            full = resolve(target, where, run, git)
            bad, passed, sha = ci_state(full, where, run)
        except Exception as exc:  # noqa: BLE001
            notes.append(f"could not read CI for {target} ({exc!r})")
            continue
        label = f"{full[0]}/{full[1]}#{full[2]}"
        if bad:
            red.append(f"{label}: {', '.join(bad[:8])}")
        elif not passed:
            unproven.append(f"{label} has no passing check on {sha[:7]}")
    if red:
        return deny(
            f"CI on the PR's head commit is not green, so the merge is refused "
            f"({'; '.join(red)}). Fix the failure or wait for the run, then "
            "merge again."
        )
    if unproven:
        key = hashlib.sha256(command.encode()).hexdigest()[:16]
        if not held_before(key, now):
            return deny(
                f"{'; '.join(unproven)}. CI may not have started yet (a PR just "
                "pushed or marked ready) or may skip this PR: wait for CI and "
                "merge again. Write the PR number as a literal in a REST call "
                "so the gate can read it. If the repository runs no CI on this "
                "PR, run the same command again and it passes."
            )
    if notes:
        return json.dumps(
            {"systemMessage": f"merge_gate: {'; '.join(notes)}; not held."}
        )
    return ""


def main(argv: list[str]) -> int:
    if len(argv) > 1 and argv[1] == "pre-tool":
        try:
            payload = json.loads(sys.stdin.read())
            output = pre_tool(payload)
            if output:
                deny_log.record("merge_gate", payload, output)
                print(output)
        except Exception as exc:  # noqa: BLE001
            print(f"merge_gate: {exc!r}", file=sys.stderr)
        return 0
    print("usage: merge_gate.py pre-tool", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
