"""Stdlib only and 3.9-safe, because the hook runs under the system python3.

`hook` (Stop) records which pstack skills and playbooks a session used, and
how big its change is. It prints nothing. `size` sorts the session's changes
into light, full and global (claude-devkit, which every project loads); run
`pstack_usage.py size` in a repository to see which one applies and why. A
session keeps the largest size it has reached, so merging does not drop it.
`premerge` holds a merge of a change that is not light until its reviews ran:
goal-check with a subagent after it that got its brief.md and a `Carry-over:` list, a
bug review (`/code-review` or `interrogate`) unless only prose changed, `interrogate`
for claude-devkit, and, when it changes text that steers sessions (CLAUDE.md, skills,
rules, and what the repository names in `settings_text` of its devkit.json), a
subagent with the questions of `settings-text.md` after the last such edit. It also
waits until the session opened a pstack playbook at any time, where pstack is
installed, unless GitHub shows that every file is one the repository's own runbooks
make (`runbook_files` in its devkit.json): on 2026-12-28 to 30 five of eight such
merges had opened poteto-mode and no playbook. It sees that the reviews ran since the
session's last merge, never their verdict. The size is
the pull request's own, and a session that changed nothing is not held.
While `rules/pr-flow.md` only asked for it, /code-review ran in none of the 4 merging
sessions whose records can show it (2026-12-17 to 24).
`report` lists the records.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Iterable
from fnmatch import fnmatch
from pathlib import Path
from typing import Any, Literal, NamedTuple, TypedDict

sys.path.append(
    str(Path(__file__).parent.parent / "plugins" / "coordinator-checks" / "scripts")
)
import carry_over  # noqa: E402
import deny_log
import merge_gate
from call_log import transcript_path

ALIASES = {"poteto-mode-auto": "poteto-mode"}
BUILTIN_SKILLS = frozenset(
    {"code-review", "simplify", "security-review", "run", "loop"}
)
SKILL_RE = re.compile(r"(?<![A-Za-z0-9-])([A-Za-z0-9-]+)/SKILL\.md")
PLAYBOOK_RE = re.compile(r"poteto-mode(?:-auto)?/playbooks/([a-z0-9-]+)\.md")
DEVKIT_REPO = "claude-devkit"
EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
CLOUD_DIR = Path("/mnt/project-files")
DEVKIT = Path(__file__).absolute().parent.parent
PROSE_SUFFIXES = (".md", ".mdx", ".txt")
COMMAND_START = r"(?:^|[;&|(\n])\s*"
GIT_COMMIT_RE = re.compile(
    COMMAND_START
    + r"""(?:\S*sh\s+(?:-\w+\s+)*-\w*c\s+['"]?)?"""
    + r"(?:\w+=\S*\s+)*git\s+(?:-[Cc]\s+\S+\s+)*commit\b"
)
GH_PR_RE = re.compile(COMMAND_START + r"gh\s+pr\s+(create|merge)\b")
GH_API_RE = re.compile(COMMAND_START + r"gh\s+api\s([^;&|\n]*)")
API_PULLS_RE = re.compile(
    r"""(?:^|\s)['"]?/?repos/[^/\s'"]+/[^/\s'"]+/pulls(/\d+/merge)?['"]?(?=\s|$)"""
)
MERGE_TEXT_RE = re.compile(r"/pulls/\S+/merge\b|\bpr\s+merge\b")
AUTO_MERGE_RE = re.compile(r"/pulls/\d+/ccr/auto_merge['\"]?(?=\s|$)")
INTERROGATE = "interrogate"
NO_PLAYBOOK = "figure-it-out"  # poteto-mode sends work no playbook fits there
API_FLAG_RE = re.compile(
    r"""(?:^|\s)(?:(?:-X|--method)[\s=]*['"]?([A-Za-z]+)"""
    r"""|(?:-[fF]|--field|--raw-field|--input)(?=[\s=]))"""
)

RAW = "Accept: application/vnd.github.raw+json"
LIGHT_MAX_FILES = 3
LIGHT_MAX_LINES = 40
ROOT_TEXT = ("CLAUDE.md", "*/CLAUDE.md", "AGENTS.md", "*/AGENTS.md")
FULL_PATHS = (".claude/*", ".github/*", *ROOT_TEXT)
SETTINGS_TEXT = (".claude/*.md", *ROOT_TEXT)
DEVKIT_TEXT = ("agents/*.md", "rules/*.md", "skills/*.md", "templates/*.md")
CONFIG = ".claude/devkit.json"
SETTINGS_BRIEF = "settings-text.md"
STEERING_NAME = re.compile(r"(?:CLAUDE|AGENTS|SKILL)\.md|\.claude/\S+\.md")
SHELL_EDIT = re.compile(
    rf"(?:>>?[ \t]*|\btee (?:-a )?|\bsed -i\b.*[ \t])\S*(?:{STEERING_NAME.pattern})"
)
LOCKFILES = ("*.lock", "*package-lock.json", "*pnpm-lock.yaml")
LINE_BYTES = 100
BASES = ("origin/HEAD", "origin/main", "origin/master")
TIERS = ("light", "full", "global")

Call = tuple[str, dict[str, Any], bool]
Tier = Literal["light", "full", "global"]


class Size(NamedTuple):
    tier: Tier
    reason: str


class Record(TypedDict):
    session_id: str
    updated: str
    branch: str
    size: str
    skills: list[str]
    playbooks: list[str]
    project_skills: list[str]
    builtins: list[str]
    triggers: list[str]


def plugin_cache() -> Path:
    return Path.home() / ".claude" / "plugins" / "cache"


def record_dir() -> Path:
    override = os.environ.get("PSTACK_USAGE_DIR")
    if override:
        return Path(override)
    if CLOUD_DIR.exists():
        return CLOUD_DIR / "pstack-usage"
    return Path.home() / ".claude" / "pstack-usage"


def pstack_skill_names(cache: Path) -> set[str]:
    """The skills of a pstack installed here or synced from the account."""
    installed = cache.glob("*/pstack/*/skills/*/SKILL.md")
    synced = cache.parent.glob("synced/*/pstack/skills/*/SKILL.md")
    return {p.parent.name for p in (*installed, *synced)}


def repo_root(path: Path) -> Path | None:
    for parent in (path, *path.parents):
        if (parent / ".git").exists():
            return parent
    return None


def skill_dirs(base: Path) -> set[str]:
    return {p.name for p in base.iterdir() if p.is_dir()} if base.is_dir() else set()


def project_skill_names(repos: list[Path], devkit: Path) -> set[str]:
    names = skill_dirs(devkit / "skills")
    for repo in repos:
        names |= skill_dirs(repo / ".claude" / "skills")
    return names


def git(repo: str | Path, *args: str) -> str | None:
    try:
        out = subprocess.run(  # noqa: S603
            ["git", "-C", str(repo), *args],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout if out.returncode == 0 else None


def git_branch(cwd: str) -> str:
    return (git(cwd, "rev-parse", "--abbrev-ref", "HEAD") or "").strip()


def line_count(path: Path) -> int:
    try:
        if path.stat().st_size > LIGHT_MAX_LINES * LINE_BYTES:
            return LIGHT_MAX_LINES + 1
        return len(path.read_bytes().splitlines())
    except OSError:
        return LIGHT_MAX_LINES + 1


def changed_files(repo: Path) -> dict[str, int] | None:
    """Changed lines per file since the branch left the default branch,
    uncommitted and untracked files included. None when there is no base."""
    base = next((b for b in BASES if git(repo, "rev-parse", "--verify", "-q", b)), "")
    fork = (git(repo, "merge-base", base, "HEAD") or "").strip() if base else ""
    numstat = (
        git(repo, "diff", "--numstat", "-z", "--no-renames", fork) if fork else None
    )
    untracked = git(repo, "ls-files", "--others", "--exclude-standard", "-z")
    if numstat is None or untracked is None:
        return None
    files: dict[str, int] = {}
    for line in filter(None, numstat.split("\0")):
        added, deleted, path = line.split("\t", 2)
        binary = not (added.isdigit() and deleted.isdigit())
        files[path] = LIGHT_MAX_LINES + 1 if binary else int(added) + int(deleted)
    for path in filter(None, untracked.split("\0")):
        files[path] = line_count(repo / path)
    return {p: 0 if matches(p, LOCKFILES) else n for p, n in files.items()}


def matches(path: str, globs: tuple[str, ...]) -> bool:
    return any(fnmatch(path, g) for g in globs)


def own_text(config: str, key: str = "settings_text") -> tuple[str, ...]:
    """The globs a repository's devkit.json lists: text later sessions follow, such
    as a rule table under docs/, or `runbook_files`."""
    try:
        globs = json.loads(config).get(key, [])
    except (ValueError, AttributeError):
        return ()
    return tuple(map(str, globs)) if isinstance(globs, list) else ()


def steers(path: str, devkit: bool, own: tuple[str, ...] = ()) -> bool:
    """Whether a file is text that later sessions follow."""
    return matches(path, SETTINGS_TEXT + own + (DEVKIT_TEXT if devkit else ()))


def steers_in(repo: Path, paths: Iterable[str]) -> bool:
    try:
        own = own_text((repo / CONFIG).read_text(encoding="utf-8"))
    except OSError:
        own = ()
    devkit = is_devkit(repo)
    return any(steers(path, devkit, own) for path in paths)


def edits_settings_text(call: Call, cwd: str, repos: frozenset[str]) -> bool:
    """Whether this call changed settings text of one of these repositories (any,
    when none is named). A shell command does not say which one it changed."""
    name, given, ok = call
    if not ok:
        return False
    if name == "Bash":
        command = str(given.get("command", ""))
        script = "write_text" in command and STEERING_NAME.search(command)
        return bool(script or SHELL_EDIT.search(command))
    target = edit_target(name, given, cwd)
    if target is None:
        return False
    path, repo = target
    origin = (git(repo, "remote", "get-url", "origin") or "").strip()
    origin = origin.removesuffix(".git")
    if repos and origin and origin.split("/")[-1] not in repos:
        return False
    return steers_in(repo, [str(path.relative_to(repo))])


def is_devkit(repo: Path) -> bool:
    try:
        manifest = json.loads((repo / ".claude-plugin" / "plugin.json").read_text())
    except (OSError, ValueError):
        return False
    return isinstance(manifest, dict) and manifest.get("name") == "devkit"


def size_of(name: str, files: dict[str, int], devkit: bool) -> Size:
    if devkit:
        return Size("global", "claude-devkit is loaded by every project")
    steering = sorted(p for p in files if matches(p, FULL_PATHS))
    if steering:
        return Size("full", f"{name}: {steering[0]} steers sessions or CI")
    lines = sum(files.values())
    counted = f"{name}: {len(files)} files, {lines} changed lines"
    if len(files) > LIGHT_MAX_FILES or lines > LIGHT_MAX_LINES:
        return Size("full", counted)
    return Size("light", counted)


def repo_size(repo: Path) -> Size:
    files = changed_files(repo)
    if files == {}:
        return Size("light", f"{repo.name}: no changes")
    devkit = is_devkit(repo)
    if files is None and not devkit:
        return Size("full", f"{repo.name}: no origin branch to measure against")
    return size_of(repo.name, files or {}, devkit)


def largest(sizes: list[Size]) -> Size:
    return max(sizes, key=lambda s: TIERS.index(s.tier))


def transcript_files(transcript: Path) -> list[Path]:
    subs = sorted((transcript.with_suffix("") / "subagents").glob("*.jsonl"))
    return [transcript, *subs]


def tool_calls(files: list[Path]) -> list[Call]:
    return [use[1:4] for use in tool_uses(files)]


def tool_uses(files: list[Path]) -> list[tuple[str, str, dict[str, Any], bool, str]]:
    """Each call's id, name, input, whether it succeeded, and when it was made."""
    uses: list[tuple[str, str, dict[str, Any], str]] = []
    failed: set[str] = set()
    for path in files:
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            message = obj.get("message") if isinstance(obj, dict) else None
            content = message.get("content") if isinstance(message, dict) else None
            if not isinstance(content, list):
                continue
            for item in content:
                if not isinstance(item, dict):
                    continue
                if item.get("type") == "tool_result" and item.get("is_error"):
                    failed.add(str(item.get("tool_use_id")))
                if item.get("type") == "tool_use":
                    tool_input = item.get("input")
                    name = item.get("name")
                    if isinstance(name, str) and isinstance(tool_input, dict):
                        when = str(obj.get("timestamp") or "")
                        uses.append((str(item.get("id")), name, tool_input, when))
    return [
        (use_id, name, tool_input, use_id not in failed, when)
        for use_id, name, tool_input, when in uses
    ]


def _add(items: list[str], value: str) -> None:
    if value not in items:
        items.append(value)


def _classify(raw: str, pstack: set[str], project: set[str], rec: Record) -> bool:
    name = ALIASES.get(raw, raw)
    if name in pstack:
        _add(rec["skills"], name)
    elif name in project:
        _add(rec["project_skills"], name)
    else:
        return False
    return True


def skill_repos(calls: list[Call], cwd: str) -> list[Path]:
    base = Path(cwd)
    found = [] if repo_root(base) else [p.parent for p in base.glob("*/.git")]
    for name, tool_input, _ in calls:
        path = str(tool_input.get("file_path", "")) if name == "Read" else ""
        if "/.claude/skills/" in path:
            repo = repo_root(Path(path).parent)
            if repo:
                found.append(repo)
    return found


def edited_repo(path: str, cwd: str) -> tuple[Path, Path] | None:
    target = Path(os.path.normpath(os.path.join(cwd, path)))
    if (Path.home() / ".claude") in (target, *target.parents):
        return None
    repo = repo_root(target.parent)
    return (target, repo) if repo else None


def edit_target(
    name: str, tool_input: dict[str, Any], cwd: str
) -> tuple[Path, Path] | None:
    path = tool_input.get("file_path") or tool_input.get("notebook_path")
    return edited_repo(str(path), cwd) if name in EDIT_TOOLS and path else None


def api_calls(command: str) -> list[tuple[str, str]]:
    found = []
    for args in GH_API_RE.findall(command.replace("\\\n", " ")):
        flags = API_FLAG_RE.findall(args)
        methods = [m.upper() for m in flags if m]
        found.append((args, methods[-1] if methods else ("POST" if flags else "GET")))
    return found


def pr_triggers(command: str) -> set[str]:
    found = {
        "pr_opened" if action == "create" else "pr_merged"
        for action in GH_PR_RE.findall(command.replace("\\\n", " "))
    }
    for args, method in api_calls(command):
        path = API_PULLS_RE.search(args)
        if not path:
            continue
        merge = bool(path.group(1))
        if method == ("PUT" if merge else "POST"):
            found.add("pr_merged" if merge else "pr_opened")
    return found


def call_triggers(
    name: str, tool_input: dict[str, Any], ok: bool, cwd: str
) -> set[str]:
    found = edit_target(name, tool_input, cwd)
    if found:
        return {"changed", "prose" if found[0].suffix in PROSE_SUFFIXES else "code"}
    triggers: set[str] = set()
    if name == "Bash":
        command = str(tool_input.get("command", ""))
        if GIT_COMMIT_RE.search(command):
            triggers.add("changed")
        if ok:
            triggers |= pr_triggers(command)
    if ok and name.endswith("create_pull_request"):
        triggers.add("pr_opened")
    if ok and name.endswith("merge_pull_request"):
        triggers.add("pr_merged")
    return triggers


def build_record(
    session_id: str,
    transcript: Path,
    cwd: str,
    cache: Path,
    devkit: Path,
    floor: Tier,
) -> Record:
    pstack = pstack_skill_names(cache) | set(ALIASES)
    files = transcript_files(transcript)
    calls = tool_calls(files)
    edits: list[tuple[Path, Path]] = []
    for name, tool_input, _ in calls:
        found = edit_target(name, tool_input, cwd)
        if found:
            edits.append(found)
    cwd_repo = repo_root(Path(cwd))
    repos = ([cwd_repo] if cwd_repo else []) + [repo for _, repo in edits]
    project = project_skill_names(repos + skill_repos(calls, cwd), devkit)
    branch = git_branch(str(cwd_repo or (edits[0][1] if edits else cwd)))
    rec = Record(
        session_id=session_id,
        updated=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        branch=branch,
        size=floor,
        skills=[],
        playbooks=[],
        project_skills=[],
        builtins=[],
        triggers=[],
    )
    triggers: set[str] = set()
    for name, tool_input, ok in calls:
        triggers |= call_triggers(name, tool_input, ok, cwd)
        if name == "Skill":
            given = str(tool_input.get("skill", ""))
            raw = given.removeprefix("pstack:").removeprefix("devkit:")
            filed = _classify(raw, pstack, project, rec)
            if not filed and ok and given in BUILTIN_SKILLS:
                _add(rec["builtins"], given)
        text = ""
        if name == "Read":
            text = str(tool_input.get("file_path", ""))
        elif name == "Bash":
            text = str(tool_input.get("command", ""))
        for playbook in PLAYBOOK_RE.findall(text) if ok else ():
            _add(rec["skills"], "poteto-mode")
            _add(rec["playbooks"], playbook)
        for raw in SKILL_RE.findall(text):
            _classify(raw, pstack, project, rec)
    sizes = [repo_size(repo) for repo in dict.fromkeys(repos)]
    edited = {
        git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
        or str(repo)
        for _, repo in edits
    }
    if len(edited) > 1:
        sizes.append(Size("full", f"edits in {len(edited)} repositories"))
    if not sizes and triggers & {"changed", "pr_opened", "pr_merged"}:
        sizes.append(Size("full", "changes in no repository the hook can find"))
    rec["size"] = largest([Size(floor, ""), *sizes]).tier
    if rec["size"] == "global" and any(is_devkit(repo) for _, repo in edits):
        triggers.add("global")
    rec["triggers"] = sorted(triggers)
    return rec


def read_record(
    payload: dict[str, Any],
    cache: Path,
    directory: Path,
    devkit: Path,
) -> tuple[Record, Path]:
    session_id = re.sub(r"[^A-Za-z0-9_-]", "_", str(payload["session_id"]))
    cwd = str(payload.get("cwd") or os.getcwd())
    transcript = transcript_path(payload)
    path = directory / f"{session_id}.json"
    old: dict[str, Any] = {}
    with contextlib.suppress(OSError, ValueError):
        loaded = json.loads(path.read_text(encoding="utf-8"))
        old = loaded if isinstance(loaded, dict) else {}
    floor = old.get("size")
    rec = build_record(
        session_id,
        transcript,
        cwd,
        cache,
        devkit,
        floor if floor in TIERS else "light",
    )
    return rec, path


def save(rec: Record, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(
        json.dumps(rec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    os.replace(tmp, path)


def run_hook(stdin_text: str, cache: Path, directory: Path, devkit: Path) -> str:
    rec, path = read_record(json.loads(stdin_text), cache, directory, devkit)
    save(rec, path)
    return ""


def merges(name: str, tool_input: dict[str, Any]) -> bool:
    command = str(tool_input.get("command", "")) if name == "Bash" else ""
    return "pr_merged" in call_triggers(name, tool_input, True, "") or any(
        method == "PUT" and AUTO_MERGE_RE.search(args)
        for args, method in api_calls(command)
    )


class Merge(NamedTuple):
    size: Size
    prose_only: bool
    settings_text: bool = False
    repos: frozenset[str] = frozenset()
    by_runbook: bool = False


def pr_merge(payload: dict[str, Any]) -> Merge | None:
    """The size of the pull request this call merges, read from GitHub. None when
    the call does not name it or GitHub cannot be asked."""
    tool_input = payload["tool_input"]
    cwd = str(payload.get("cwd") or "")
    try:
        if payload.get("tool_name") == "Bash":
            found = merge_gate.bash_targets(str(tool_input.get("command", "")), cwd)
        else:
            found = [(merge_gate.mcp_target(tool_input), cwd)]
        merged = []
        for target, where in found:
            owner, name, number = merge_gate.resolve(
                target, where, merge_gate.run_gh, merge_gate.run_git
            )
            query = f"repos/{owner}/{name}/pulls/{number}/files?per_page=100"
            jq = "[.[] | [.filename, .additions + .deletions]]"
            rows = json.loads(merge_gate.run_gh(["api", query, "--jq", jq], where))
            files = {p: 0 if matches(p, LOCKFILES) else n for p, n in rows}
            prose = bool(files) and all(p.endswith(PROSE_SUFFIXES) for p in files)
            devkit = name == DEVKIT_REPO
            try:
                config = merge_gate.run_gh(
                    ["api", f"repos/{owner}/{name}/contents/{CONFIG}", "-H", RAW], where
                )
            except (OSError, subprocess.SubprocessError):
                config = ""  # most repositories have none
            steering = any(steers(p, devkit, own_text(config)) for p in files)
            sized = size_of(name, files, devkit)
            made = own_text(config, "runbook_files")
            own = bool(files) and all(matches(p, made) for p in files)
            merged.append(Merge(sized, prose, steering, frozenset({name}), own))
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        return None
    if not merged:
        return None
    size = largest([m.size for m in merged])
    return Merge(
        size,
        all(m.prose_only for m in merged),
        any(m.settings_text for m in merged),
        frozenset().union(*(m.repos for m in merged)),
        all(m.by_runbook for m in merged),
    )


def merge_targets(name: str, tool_input: dict[str, Any]) -> set[merge_gate.Target]:
    """The pull requests a merge call names in full, or nothing when it leaves
    the repository or number of any of them out, hides one in a string, or also
    commits or pushes, which GitHub cannot show before the command runs."""
    if name == "Bash":
        command = str(tool_input.get("command", ""))
        targets = merge_gate.bash_targets(command, "")
        hidden = len(targets) != len(MERGE_TEXT_RE.findall(command))
        if hidden or re.search(r"\b(?:commit|push)\b", command):
            return set()
        found = {target for target, _ in targets}
    else:
        found = {merge_gate.mcp_target(tool_input)}
    named = all(owner and number.isdigit() for owner, _, number in found)
    return found if named else set()


def last_commit(target: merge_gate.Target) -> str:
    """When the pull request got its newest commit, as UTC to the second. "~",
    after every date, when GitHub does not say or lists only the first page."""
    owner, repo, number = target
    query = f"repos/{owner}/{repo}/pulls/{number}/commits?per_page=100"
    jq = "[.[].commit.committer.date]"
    try:
        dates = json.loads(merge_gate.run_gh(["api", query, "--jq", jq], ""))
        newest = max(str(date)[:19] for date in dates)
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        return "~"
    return newest if len(dates) < 100 else "~"


def calls_to_review(
    transcript: Path, cwd: str, merging: set[merge_gate.Target]
) -> list[Call] | None:
    """The main loop's calls that can hold the reviews of what this session
    changed: those since its last merge, or all of them when it changed nothing
    since. None when it changed nothing at all, such as a thread that only merges
    pull requests another session reviewed. An earlier call for the one pull
    request merged now was refused by GitHub, which a pipe hides from the exit
    code, so it is no merge unless that pull request got a commit after it."""

    def changed(call: Call) -> bool:
        return bool({"changed", "pr_opened"} & call_triggers(*call, cwd))

    uses = tool_uses([transcript])
    calls = [use[1:4] for use in uses]
    merges_at = [
        n for n, c in enumerate(calls) if "pr_merged" in call_triggers(*c, cwd)
    ]
    again = [n for n in merges_at if merge_targets(*calls[n][:2]) == merging]
    if len(merging) == 1 and again:
        changed_at = last_commit(*merging)
        refused = {n for n in again if changed_at < uses[n][4][: len(changed_at)]}
        merges_at = [n for n in merges_at if n not in refused]
    since = calls[merges_at[-1] + 1 :] if merges_at else calls
    if any(map(changed, since)):
        return since
    if any(map(changed, tool_calls(transcript_files(transcript)))):
        return calls
    return None


def loads(call: Call, skill: str) -> bool:
    name, tool_input, ok = call
    if name == "Skill":
        return ok and str(tool_input.get("skill", "")).split(":")[-1] == skill
    text = str(tool_input.get("file_path" if name == "Read" else "command", ""))
    return name in ("Read", "Bash") and f"/{skill}/SKILL.md" in text


def brief(call: Call) -> str:
    """The prompt of a subagent this call ran, or nothing."""
    name, given, ok = call
    return str(given.get("prompt") or "") if ok and name in ("Agent", "Task") else ""


def unread_settings_text(merge: Merge, calls: list[Call], cwd: str) -> bool:
    """Whether settings text changed after the last subagent that read it. The
    goal check's subagent does not double as that reader."""
    if not merge.settings_text:
        return False
    edits = [n for n, c in enumerate(calls) if edits_settings_text(c, cwd, merge.repos)]
    since = calls[edits[-1] + 1 :] if edits else calls
    return not any(
        SETTINGS_BRIEF in brief(c) and not carry_over.has_lessons(brief(c))
        for c in since
    )


def missing_reviews(
    merge: Merge, calls: list[Call], cwd: str, rec: Record, installed: bool
) -> list[str]:
    missing = []
    chosen = rec["playbooks"] or NO_PLAYBOOK in rec["skills"]
    needed = installed and merge.size.tier != "light" and not merge.by_runbook
    if needed and not chosen:
        missing.append(
            "a pstack playbook (read poteto-mode's SKILL.md, pick the playbook for "
            f"this work or `{NO_PLAYBOOK}` where none fits, read it, and do the steps "
            "of it that were left out; a repository whose runbooks make these files "
            "lists them under `runbook_files` in .claude/devkit.json)"
        )
    if unread_settings_text(merge, calls, cwd):
        missing.append(
            "a fresh subagent apart from the goal-check one, after the last edit, "
            "whose prompt names "
            f"{DEVKIT / 'skills' / 'pstack-route' / SETTINGS_BRIEF}, because this "
            "changes text later sessions follow: it reads the whole text around the "
            "change for doubles, contradictions and lost rules"
        )
    if merge.size.tier == "light":
        return missing
    loaded = next((n for n, c in enumerate(calls) if loads(c, "goal-check")), None)
    if loaded is None or not any(
        carry_over.is_goal_check(brief(c)) for c in calls[loaded:]
    ):
        missing.append(
            "`goal-check` (read its SKILL.md, then run the subagent it describes, "
            "with the path of its brief.md and the `Carry-over:` list in its prompt: "
            "what this work taught the "
            "next one, in bullets under that label)"
        )
    interrogated = any(loads(c, INTERROGATE) for c in calls)
    if merge.size.tier == "global":
        if not interrogated:
            missing.append(
                "pstack `interrogate` (read its SKILL.md in pstack's skills folder), "
                "because this merge reaches every project"
            )
    elif not (
        merge.prose_only or interrogated or any(loads(c, "code-review") for c in calls)
    ):
        missing.append("`/code-review` (Skill tool, `code-review`)")
    return missing


def run_premerge(stdin_text: str, cache: Path, directory: Path, devkit: Path) -> str:
    payload = json.loads(stdin_text)
    tool_input = payload.get("tool_input")
    tool_input = tool_input if isinstance(tool_input, dict) else {}
    name = str(payload.get("tool_name", ""))
    if payload.get("agent_id") or not merges(name, tool_input):
        return ""
    cwd = str(payload.get("cwd") or "")
    merging = merge_targets(name, tool_input)
    calls = calls_to_review(transcript_path(payload), cwd, merging)
    if calls is None:
        return ""
    merge = pr_merge(payload)
    rec, _ = read_record(payload, cache, directory, devkit)
    if merge is None:
        kinds = set(rec["triggers"])
        tier: Tier = "light" if rec["size"] == "light" else "full"
        if "global" in kinds:
            tier = "global"
        here = repo_root(Path(cwd)) if cwd else None
        merge = Merge(
            Size(tier, "what this session changed"),
            "prose" in kinds and "code" not in kinds,
            any(edits_settings_text(c, cwd, frozenset()) for c in calls)
            or bool(here and steers_in(here, changed_files(here) or {})),
        )
    missing = missing_reviews(
        merge, calls, cwd, rec, installed=bool(pstack_skill_names(cache))
    )
    if not missing:
        return ""
    reason = (
        f"This change is {merge.size.tier} ({merge.size.reason}), and these checks "
        "have not run (reviews count from this session's last merge): "
        + "; ".join(missing)
        + ". Run them on the PR, fix what they prove, then run the merge again."
    )
    output = {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": reason,
    }
    return json.dumps({"hookSpecificOutput": output}, ensure_ascii=False)


def report(directory: Path) -> str:
    records: list[dict[str, Any]] = []
    for path in directory.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            records.append(data)
    records.sort(key=lambda r: str(r.get("updated", "")), reverse=True)

    def cell(rec: dict[str, Any], key: str) -> str:
        value = rec.get(key) or "-"
        return ",".join(value) if isinstance(value, list) else str(value)

    header = ("updated", "branch", "size", "playbooks", "skills", "project", "builtins")
    keys = ("branch", "size", "playbooks", "skills", "project_skills", "builtins")
    rows = [
        (str(r.get("updated", ""))[:16].replace("T", " "), *(cell(r, k) for k in keys))
        for r in records
    ]
    table = [header, *rows]
    widths = [max(len(row[i]) for row in table) for i in range(len(header))]
    return "\n".join(
        "  ".join(row[i].ljust(widths[i]) for i in range(len(header))).rstrip()
        for row in table
    )


def retired(stdin_text: str, cache: Path, directory: Path, devkit: Path) -> str:
    """`nudge` was removed; hook lists loaded before the update still call it."""
    return ""


def main(argv: list[str]) -> int:
    command = argv[1] if len(argv) > 1 else ""
    hook = {"hook": run_hook, "premerge": run_premerge, "nudge": retired}.get(command)
    if command == "report":
        print(report(record_dir()))
    elif command == "size":
        repo = repo_root(Path(argv[2] if len(argv) > 2 else ".").absolute())
        size = repo_size(repo) if repo else None
        print(f"{size.tier}: {size.reason}" if size else "not a git repository")
    elif hook:
        try:
            stdin_text = sys.stdin.read()
            output = hook(stdin_text, plugin_cache(), record_dir(), DEVKIT)
            if output:
                deny_log.record("pstack_usage", stdin_text, output)
                print(output)
        except Exception as exc:  # noqa: BLE001
            print(f"pstack_usage: {exc!r}", file=sys.stderr)
    else:
        print(
            "usage: pstack_usage.py hook|premerge|report|size [path]",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
