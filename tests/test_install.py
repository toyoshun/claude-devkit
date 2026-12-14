import os
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RULES = (
    "pstack-principles.md",
    "pr-flow.md",
    "thread-budget.md",
    "usage-ladder.md",
    "rare-steps.md",
    "chrome-tabs.md",
)
RETIRED = ("api-keys.md", "owner-approvals.md", "mac-installs.md")
POTETO = "---\nname: poteto-mode\ndisable-model-invocation: true\n---\n\nbody\n"


def install(home: Path, *args: str) -> str:
    env = {**os.environ, "HOME": str(home), "PATH": "/usr/bin:/bin"}
    done = subprocess.run(
        ["bash", str(ROOT / "install.sh"), *args],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout


def fake_home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    skill = home / ".claude/plugins/cache/x/pstack/0.15.48/skills/poteto-mode"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(POTETO, encoding="utf-8")
    return home


def test_install_links_plugin_and_writes_rules(tmp_path: Path) -> None:
    home = fake_home(tmp_path)
    install(home)
    claude = home / ".claude"
    assert (claude / "skills/devkit").resolve() == ROOT
    auto = (claude / "skills/poteto-mode-auto/SKILL.md").read_text(encoding="utf-8")
    assert "name: poteto-mode-auto" in auto
    assert "disable-model-invocation" not in auto
    rules = claude / "rules"
    for rule in RULES:
        assert (rules / rule).read_bytes() == (ROOT / "rules" / rule).read_bytes()
    assert (rules / "pstack-models.md").is_file()
    assert not (rules / "pstack-codex.md").exists()


def test_rerun_keeps_own_model_rule_and_refreshes_principles(tmp_path: Path) -> None:
    home = fake_home(tmp_path)
    rules = home / ".claude/rules"
    rules.mkdir(parents=True)
    (rules / "pstack-models.md").write_text("mine\n", encoding="utf-8")
    for rule in RULES:
        (rules / rule).write_text("old\n", encoding="utf-8")
    install(home)
    install(home)
    assert (rules / "pstack-models.md").read_text(encoding="utf-8") == "mine\n"
    for rule in RULES:
        assert (rules / rule).read_text(encoding="utf-8") != "old\n"


def test_rerun_removes_retired_rule_copies_and_changes_nothing_more(
    tmp_path: Path,
) -> None:
    home = fake_home(tmp_path)
    rules = home / ".claude/rules"
    rules.mkdir(parents=True)
    for rule in RETIRED:
        (rules / rule).write_text("old\n", encoding="utf-8")
    install(home)
    first = {p.name: p.read_bytes() for p in rules.iterdir()}
    install(home)
    assert {p.name: p.read_bytes() for p in rules.iterdir()} == first
    assert not set(RETIRED) & set(first)
    shipped = {p.name for p in (ROOT / "rules").glob("*.md")}
    assert shipped - {"pstack-codex.md"} <= set(first)


def test_copy_mode_makes_a_real_directory(tmp_path: Path) -> None:
    home = fake_home(tmp_path)
    install(home)
    install(home, "--copy")
    dest = home / ".claude/skills/devkit"
    assert dest.is_dir() and not dest.is_symlink()
    assert (dest / ".claude-plugin/plugin.json").is_file()


def test_failed_pstack_install_is_retried_and_reported(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls.log"
    (bin_dir / "claude").write_text(f'#!/bin/sh\necho "$*" >> "{log}"\nexit 1\n')
    (bin_dir / "sleep").write_text("#!/bin/sh\nexit 0\n")
    for tool in ("claude", "sleep"):
        (bin_dir / tool).chmod(0o755)
    env = {**os.environ, "HOME": str(home), "PATH": f"{bin_dir}:/usr/bin:/bin"}
    out = subprocess.run(
        ["bash", str(ROOT / "install.sh")],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "pstack: install FAILED" in out
    assert "pstack: installed" not in out
    installs = [line for line in log.read_text().splitlines() if "install" in line]
    assert len(installs) == 3


def fake_claude(tmp_path: Path, script: str) -> dict[str, str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "claude").write_text("#!/bin/sh\n" + script)
    (bin_dir / "sleep").write_text(f'#!/bin/sh\necho "$1" >> "{tmp_path}/sleeps.log"\n')
    for tool in ("claude", "sleep"):
        (bin_dir / tool).chmod(0o755)
    return {
        **os.environ,
        "HOME": str(tmp_path / "home"),
        "PATH": f"{bin_dir}:/usr/bin:/bin",
    }


def run_pstack_install(
    env: dict[str, str], *args: str
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(ROOT / "scripts/install_pstack.sh"), *args],
        env=env,
        capture_output=True,
        text=True,
    )


def test_pstack_install_backs_off_until_files_appear(tmp_path: Path) -> None:
    skill = tmp_path / "home/.claude/plugins/cache/x/pstack/1.0.0/skills/poteto-mode"
    calls = tmp_path / "installs.log"
    env = fake_claude(
        tmp_path,
        f'case "$*" in *"plugin install"*)\n'
        f'  echo x >> "{calls}"\n'
        f'  [ "$(wc -l < "{calls}")" -ge 3 ] && mkdir -p "{skill}" \\\n'
        f'    && touch "{skill}/SKILL.md"\n'
        f"  exit 1;;\nesac\nexit 1\n",
    )
    done = run_pstack_install(env, "5")
    assert done.returncode == 0
    assert "pstack: installed" in done.stdout
    assert (tmp_path / "sleeps.log").read_text().split() == ["15", "45"]


def test_pstack_install_does_not_trust_a_zero_exit_code(tmp_path: Path) -> None:
    (tmp_path / "home").mkdir()
    env = fake_claude(tmp_path, "exit 0\n")
    done = run_pstack_install(env, "2")
    assert done.returncode == 1
    assert "pstack: install FAILED after 2 attempts" in done.stdout
    assert "pstack: installed" not in done.stdout


def test_session_start_retries_a_missing_pstack_in_the_background(
    tmp_path: Path,
) -> None:
    calls = tmp_path / "calls.log"
    env = fake_claude(tmp_path, f'echo "$*" >> "{calls}"\nexit 1\n')
    env["PSTACK_RETRY_BASE_SEC"] = "0"
    (tmp_path / "home").mkdir()
    bootstrap = ["bash", str(ROOT / "scripts/bootstrap.sh")]
    subprocess.run(bootstrap, env=env, check=True)
    log = tmp_path / "home/.claude/pstack-install.log"
    for _ in range(100):
        if "FAILED" in (log.read_text() if log.exists() else ""):
            break
        time.sleep(0.1)
    assert "pstack: install FAILED after 5 attempts" in log.read_text()
    subprocess.run(bootstrap, env=env, check=True)
    time.sleep(0.5)
    installs = [
        line for line in calls.read_text().splitlines() if "plugin install" in line
    ]
    assert len(installs) == 5


def test_setup_install_leaves_the_retry_to_session_start(tmp_path: Path) -> None:
    (tmp_path / "home").mkdir()
    env = fake_claude(tmp_path, "exit 1\n")
    subprocess.run(
        ["bash", str(ROOT / "install.sh")], env=env, check=True, capture_output=True
    )
    time.sleep(0.5)
    assert not (tmp_path / "home/.claude/pstack-install.lock").exists()


def test_an_unedited_older_default_model_rule_is_updated(tmp_path: Path) -> None:
    home = fake_home(tmp_path)
    rules = home / ".claude/rules"
    rules.mkdir(parents=True)
    old = ROOT / "tests" / "fixtures" / "pstack-models-xhigh.md"
    (rules / "pstack-models.md").write_bytes(old.read_bytes())
    install(home)
    new = (ROOT / "rules" / "pstack-models.md").read_bytes()
    assert (rules / "pstack-models.md").read_bytes() == new
