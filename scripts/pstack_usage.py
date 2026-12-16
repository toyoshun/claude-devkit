"""Stdlib only and 3.9-safe, because the hook runs under the system python3.

The built-in RULES apply only to a change bigger than light. ENTRY_RULE asks
once for an entry from the pstack-route table when a session made such a change,
or changed nothing but ran BUSY_CALLS or more tool calls of real work (research
threads), without reading one. `size` sorts the session's
changes into light, full and global (claude-devkit, which every project loads),
and a light change only needs its real result checked and CI green. Run
`pstack_usage.py size` in a repository to see which one applies and why. A
session keeps the largest size it has reached, so merging does not drop it.

A repo adds its own rules in `.claude/devkit.json`:

    {"usage_rules": [{"edited": "content/*/article.md", "skill": "review",
                      "message": "Run the review skill."}]}

When the session edits a matching file and never reads `<skill>/SKILL.md`
(or runs the skill), the Stop hook asks once with `message`.
Repo rules apply at every size.

`"own_review": ["content/*"]` names paths that the repo's own review gate
covers (for example its reviewer seats and the owner's OK on articles). When
every changed file matches, goal-check is not asked for, before or at merge.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import sys
import time
from fnmatch import fnmatch
from pathlib import Path
from typing import Any, Literal, NamedTuple, TypedDict

from call_log import agent_links, transcript_path

ALIASES = {"poteto-mode-auto": "poteto-mode"}
SHELL_READ = re.compile(r"^\s*(?:cat|head|tail|less|sed\s+-n)\s")
SKILL_RE = re.compile(r"(?<![A-Za-z0-9-])([A-Za-z0-9-]+)/SKILL\.md")
PLAYBOOK_RE = re.compile(r"poteto-mode(?:-auto)?/playbooks/([a-z0-9-]+)\.md")
EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
CLOUD_DIR = Path("/mnt/project-files")
DEVKIT = Path(__file__).absolute().parent.parent
PROSE_SUFFIXES = (".md", ".mdx", ".txt")
ROUTER = "pstack-route"
ENTRY = "pstack"
ENTRY_SKILLS = frozenset(
    {"figure-it-out", "show-me-your-work", "how", "why", "teach", "recall", "architect"}
)
CHAIN_PLAYBOOKS = frozenset({"opening-a-pr"})
CHAIN_PROJECT_SKILLS = frozenset(
    {ROUTER, "goal-check", "learn", "converging-review", "owner-report"}
)
BUSY_CALLS = 15
BOOKKEEPING = (
    "mcp__hearthbot__",
    "mcp__memory__",
    "mcp__claude-code-remote__",
    "TodoWrite",
    "TaskCreate",
    "TaskUpdate",
    "TaskList",
    "TaskGet",
    "ToolSearch",
    "Skill",
)
REPO_KEY = "repo:"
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
AUTO_MERGE_RE = re.compile(r"/pulls/\d+/ccr/auto_merge['\"]?(?=\s|$)")
GOAL_CHECK = "goal-check"
INTERROGATE = "interrogate"
FABLE = "fable"
AGENT_TOOLS = ("Agent", "Task")
FABLE_PLAYBOOKS = frozenset({"multi-phase-plan"})
FABLE_SKILLS = frozenset({"architect"})
API_FLAG_RE = re.compile(
    r"""(?:^|\s)(?:(?:-X|--method)[\s=]*['"]?([A-Za-z]+)"""
    r"""|(?:-[fF]|--field|--raw-field|--input)(?=[\s=]))"""
)

LIGHT_MAX_FILES = 3
LIGHT_MAX_LINES = 40
FULL_PATHS = (".claude/*", ".github/*", "CLAUDE.md", "AGENTS.md", "*/CLAUDE.md")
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
    fable: bool
    calls: int
    triggers: list[str]
    missing: list[str]
    warned: list[str]
    nudged: list[str]


class Rule(NamedTuple):
    triggers: frozenset[str]
    key: str
    message: str


RULES: tuple[Rule, ...] = (
    Rule(
        frozenset({"pr_opened"}),
        "goal-check",
        "Read {devkit}/skills/goal-check/SKILL.md and have a fresh agent "
        "check the result against the owner's request before you report it.",
    ),
    Rule(
        frozenset({"code", "pr_opened"}),
        "no-comments",
        "Read {root}/skills/no-comments/SKILL.md "
        "and remove the comments the change added that it does not need.",
    ),
    *(
        Rule(
            frozenset({"global", pr}),
            INTERROGATE,
            "This change reaches every project. Read "
            "{root}/skills/interrogate/SKILL.md and run it on the diff, then fix "
            "what its reviewers prove.",
        )
        for pr in ("pr_opened", "pr_merged")
    ),
    Rule(
        frozenset({"prose", "pr_opened"}),
        "unslop",
        "Read {root}/skills/unslop/SKILL.md "
        "and remove AI tells from the docs and PR text.",
    ),
)


ENTRY_RULE = Rule(
    frozenset({"needs_entry"}),
    ENTRY,
    "This session did real work without reading an entry from the pstack-route "
    "table (a poteto-mode playbook such as investigation or feature, or a "
    "repository skill its rows name). Read {devkit}/skills/pstack-route/SKILL.md, "
    "read the entry it picks and follow it, and write the entry in the checklist "
    "header. Work that fits no row enters through poteto-mode: not fitting a "
    "row, or looking small, is never a reason to skip pstack. When the work was "
    "a read-only check that takes minutes, say so in one line and go on.",
)


FABLE_RULE = Rule(
    frozenset({"fable_phase"}),
    FABLE,
    "This session wrote a plan or changed a skill, and no Fable model took part. "
    "The owner's rule (rules/thread-budget.md) puts hard plans, overall designs "
    'and skill changes on Fable. Start a Fable subagent (Agent tool, model "fable") '
    "with the plan or the skill diff and its goal, have it review and improve the "
    "result, and apply what it finds. Say so in one line and go on instead when "
    "the plan is small and routine, when the skill change is upkeep (a dated "
    "finding, a typo, a stale fact fixed by a scheduled run), when a new Fable "
    "thread takes the phase over, or when Fable is over its usage limit.",
)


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
    return {p.parent.name for p in cache.glob("*/pstack/*/skills/*/SKILL.md")}


def newest_pstack(cache: Path) -> Path | None:
    versions = [p for p in cache.glob("*/pstack/*") if p.is_dir()]

    def key(p: Path) -> tuple[tuple[int, ...], str]:
        return tuple(int(n) for n in re.findall(r"\d+", p.name)), p.name

    return max(versions, key=key, default=None)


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


def repo_config(repo: Path, key: str) -> list[Any]:
    try:
        config = json.loads((repo / ".claude" / "devkit.json").read_text("utf-8"))
        entries = config[key]
    except (OSError, ValueError, KeyError, TypeError):
        return []
    return entries if isinstance(entries, list) else []


def own_review_covers(repos: list[Path]) -> bool:
    covered = False
    for repo in dict.fromkeys(repos):
        files = changed_files(repo)
        if files == {}:
            continue
        globs = tuple(g for g in repo_config(repo, "own_review") if isinstance(g, str))
        if not files or not globs or not all(matches(p, globs) for p in files):
            return False
        covered = True
    return covered


def repo_rules(edits: list[tuple[Path, Path]]) -> list[Rule]:
    rules: list[Rule] = []
    for target, repo in edits:
        entries = repo_config(repo, "usage_rules")
        rel = target.relative_to(repo).as_posix()
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            glob, skill, message = (
                entry.get(k) for k in ("edited", "skill", "message")
            )
            if not all(isinstance(v, str) and v for v in (glob, skill, message)):
                continue
            rule = Rule(
                frozenset({f"edited:{glob}"}),
                f"{REPO_KEY}{skill}",
                str(message),
            )
            if fnmatch(rel, str(glob)) and rule not in rules:
                rules.append(rule)
    return rules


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


def is_devkit(repo: Path) -> bool:
    try:
        manifest = json.loads((repo / ".claude-plugin" / "plugin.json").read_text())
    except (OSError, ValueError):
        return False
    return isinstance(manifest, dict) and manifest.get("name") == "devkit"


def repo_size(repo: Path) -> Size:
    files = changed_files(repo)
    if files == {}:
        return Size("light", f"{repo.name}: no changes")
    if is_devkit(repo):
        return Size("global", "claude-devkit is loaded by every project")
    if files is None:
        return Size("full", f"{repo.name}: no origin branch to measure against")
    steering = sorted(p for p in files if matches(p, FULL_PATHS))
    if steering:
        return Size("full", f"{repo.name}: {steering[0]} steers sessions or CI")
    lines = sum(files.values())
    counted = f"{repo.name}: {len(files)} files, {lines} changed lines"
    if len(files) > LIGHT_MAX_FILES or lines > LIGHT_MAX_LINES:
        return Size("full", counted)
    return Size("light", counted)


def largest(sizes: list[Size]) -> Size:
    return max(sizes, key=lambda s: TIERS.index(s.tier))


def transcript_files(transcript: Path) -> list[Path]:
    subs = sorted((transcript.with_suffix("") / "subagents").glob("*.jsonl"))
    return [transcript, *subs]


def tool_calls(files: list[Path]) -> list[Call]:
    return [(name, tool_input, ok) for _, name, tool_input, ok in tool_uses(files)]


def tool_uses(files: list[Path]) -> list[tuple[str, str, dict[str, Any], bool]]:
    uses: list[tuple[str, str, dict[str, Any]]] = []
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
                        uses.append((str(item.get("id")), name, tool_input))
    return [
        (use_id, name, tool_input, use_id not in failed)
        for use_id, name, tool_input in uses
    ]


def timeline(transcript: Path) -> list[Call]:
    """The main loop's calls, each Agent or Task call followed by its subagent's."""
    links = agent_links(transcript)
    calls: list[Call] = []
    for use_id, name, tool_input, ok in tool_uses([transcript]):
        log = links.get(use_id)
        calls.extend(tool_calls([log]) if log else [])
        calls.append((name, tool_input, ok))
    return calls


def used_fable(files: list[Path]) -> bool:
    for path in files:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            if FABLE not in line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            message = obj.get("message") if isinstance(obj, dict) else None
            model = message.get("model") if isinstance(message, dict) else None
            if isinstance(model, str) and FABLE in model:
                return True
    return False


def _add(items: list[str], value: str) -> None:
    if value not in items:
        items.append(value)


def _classify(raw: str, pstack: set[str], project: set[str], rec: Record) -> None:
    name = ALIASES.get(raw, raw)
    if name in pstack:
        _add(rec["skills"], name)
    elif name in project:
        _add(rec["project_skills"], name)


def work_calls(calls: list[Call]) -> int:
    return sum(1 for name, _, ok in calls if ok and not name.startswith(BOOKKEEPING))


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
    extra: list[Call],
    floor: Tier,
) -> tuple[Record, list[Rule]]:
    pstack = pstack_skill_names(cache) | set(ALIASES)
    files = transcript_files(transcript)
    calls = tool_calls(files) + extra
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
        fable=used_fable(files),
        calls=work_calls(tool_calls([transcript])),
        triggers=[],
        missing=[],
        warned=[],
        nudged=[],
    )
    own = repo_rules(edits)
    triggers: set[str] = {t for r in own for t in r.triggers}
    seen: set[str] = set()
    for name, tool_input, ok in calls:
        triggers |= call_triggers(name, tool_input, ok, cwd)
        if ok and name in AGENT_TOOLS and FABLE in str(tool_input.get("model", "")):
            rec["fable"] = True
        if name == "Skill":
            raw = str(tool_input.get("skill", ""))
            seen.add(raw.rpartition(":")[2])
            raw = raw.removeprefix("pstack:").removeprefix("devkit:")
            _classify(raw, pstack, project, rec)
        text = ""
        if name == "Read":
            text = str(tool_input.get("file_path", ""))
        elif name == "Bash":
            text = str(tool_input.get("command", ""))
        for playbook in PLAYBOOK_RE.findall(text):
            _add(rec["skills"], "poteto-mode")
            _add(rec["playbooks"], playbook)
        for raw in SKILL_RE.findall(text):
            seen.add(raw)
            _classify(raw, pstack, project, rec)
    if (
        FABLE_PLAYBOOKS & set(rec["playbooks"])
        or FABLE_SKILLS & set(rec["skills"])
        or any(target.name == "SKILL.md" for target, _ in edits)
    ):
        triggers.add("fable_phase")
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
    if "changed" in triggers:
        needs_entry = rec["size"] != "light"
    else:
        needs_entry = rec["calls"] >= BUSY_CALLS
    if needs_entry:
        triggers.add("needs_entry")
    chain = () if rec["size"] == "light" else RULES
    if own_review_covers(repos):
        chain = tuple(r for r in chain if r.key != GOAL_CHECK)
    rules = [ENTRY_RULE, *chain, FABLE_RULE, *own]
    for r in rules:
        if r.triggers <= triggers and not met(r.key, rec, seen):
            _add(rec["missing"], r.key)
    return rec, rules


def met(key: str, rec: Record, seen: set[str]) -> bool:
    kind, _, name = key.partition(":")
    if kind == "playbook":
        return name in rec["playbooks"]
    if key.startswith(REPO_KEY):
        return name in seen
    if key == FABLE:
        return rec["fable"]
    if key == ENTRY:
        return bool(
            set(rec["playbooks"]) - CHAIN_PLAYBOOKS
            or ENTRY_SKILLS & set(rec["skills"])
            or set(rec["project_skills"]) - CHAIN_PROJECT_SKILLS
        )
    return key in rec["skills"] or key in rec["project_skills"]


def instructions(
    head: str, keys: list[str], rules: list[Rule], devkit: Path, root: Path | None
) -> str:
    fill = {"root": str(root) if root else "<pstack>", "devkit": str(devkit)}
    lines = [head]
    for key in keys:
        r = next(r for r in rules if r.key == key)
        own = r.key.startswith(REPO_KEY)
        lines.append(f"- {r.message if own else r.message.format(**fill)}")
    return "\n".join(lines)


def read_record(
    payload: dict[str, Any],
    cache: Path,
    directory: Path,
    devkit: Path,
    extra: list[Call],
) -> tuple[Record, Path, list[Rule]]:
    session_id = re.sub(r"[^A-Za-z0-9_-]", "_", str(payload["session_id"]))
    cwd = str(payload.get("cwd") or os.getcwd())
    transcript = transcript_path(payload)
    path = directory / f"{session_id}.json"
    old: dict[str, Any] = {}
    with contextlib.suppress(OSError, ValueError):
        loaded = json.loads(path.read_text(encoding="utf-8"))
        old = loaded if isinstance(loaded, dict) else {}
    floor = old.get("size")
    rec, rules = build_record(
        session_id,
        transcript,
        cwd,
        cache,
        devkit,
        extra,
        floor if floor in TIERS else "light",
    )
    with contextlib.suppress(AttributeError, TypeError):
        rec["warned"] = list(old.get("warned", []))
        rec["nudged"] = list(old.get("nudged", []))
    return rec, path, rules


def save(rec: Record, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(
        json.dumps(rec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    os.replace(tmp, path)


def run_hook(stdin_text: str, cache: Path, directory: Path, devkit: Path) -> str:
    payload = json.loads(stdin_text)
    rec, path, rules = read_record(payload, cache, directory, devkit, [])
    fresh = [k for k in rec["missing"] if k not in rec["warned"]]
    blocking = bool(fresh) and not payload.get("stop_hook_active")
    if blocking:
        rec["warned"] += fresh
    save(rec, path)
    if not blocking:
        return ""
    reason = instructions(
        "Before you stop, do the following.",
        fresh,
        rules,
        devkit,
        newest_pstack(cache),
    )
    return json.dumps({"decision": "block", "reason": reason}, ensure_ascii=False)


def merges(name: str, tool_input: dict[str, Any]) -> bool:
    command = str(tool_input.get("command", "")) if name == "Bash" else ""
    return "pr_merged" in call_triggers(name, tool_input, True, "") or any(
        method == "PUT" and AUTO_MERGE_RE.search(args)
        for args, method in api_calls(command)
    )


def last_change_and_goal_check(calls: list[Call], cwd: str) -> tuple[int, int]:
    last_change = last_check = -1
    for n, (name, tool_input, ok) in enumerate(calls):
        if "changed" in call_triggers(name, tool_input, ok, cwd):
            last_change = n
        skill = str(tool_input.get("skill", "")) if name == "Skill" else ""
        path = str(tool_input.get("file_path", "")) if name == "Read" else ""
        command = str(tool_input.get("command", "")) if name == "Bash" else ""
        read = f"{GOAL_CHECK}/SKILL.md"
        shell = bool(SHELL_READ.search(command)) and read in command
        if skill.endswith(GOAL_CHECK) or path.endswith(read) or shell:
            last_check = n
    return last_change, last_check


def run_premerge(stdin_text: str, cache: Path, directory: Path, devkit: Path) -> str:
    payload = json.loads(stdin_text)
    tool_input = payload.get("tool_input")
    tool_input = tool_input if isinstance(tool_input, dict) else {}
    if payload.get("agent_id") or not merges(
        str(payload.get("tool_name", "")), tool_input
    ):
        return ""
    cwd = str(payload.get("cwd") or os.getcwd())
    calls = timeline(transcript_path(payload))
    last_change, last_check = last_change_and_goal_check(calls, cwd)
    repo = repo_root(Path(cwd))
    rec, path, _ = read_record(payload, cache, directory, devkit, [])
    if rec["size"] == "light":
        return ""
    if last_check > last_change or (repo and own_review_covers([repo])):
        if "global" not in rec["triggers"] or INTERROGATE in rec["skills"]:
            return ""
        key = f"{INTERROGATE}:merge"
        reason = (
            "pstack: this merge reaches every project and interrogate has not "
            "run. Read its SKILL.md in pstack's skills folder, run it on the "
            "PR, fix what its reviewers prove, then run the merge again."
        )
    else:
        key = f"{GOAL_CHECK}:merge:{last_change}"
        reason = (
            f"pstack: before this merge, read {devkit}/skills/{GOAL_CHECK}/SKILL.md "
            "and have a fresh agent check the PR as it stands now against the "
            "owner's request. Then run the merge again."
        )
    if key in rec["nudged"]:
        return ""
    rec["nudged"].append(key)
    save(rec, path)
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

    header = ("updated", "branch", "size", "playbooks", "skills", "project", "missing")
    keys = ("branch", "size", "playbooks", "skills", "project_skills", "missing")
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
            output = hook(sys.stdin.read(), plugin_cache(), record_dir(), DEVKIT)
            if output:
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
