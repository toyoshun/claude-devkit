import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "tool_check.py"
GATE = (
    "import json, sys\n"
    "event = json.load(sys.stdin)\n"
    "if 'secret' in json.dumps(event['tool_input']):\n"
    "    print('no secrets', file=sys.stderr)\n"
    "    sys.exit(2)\n"
)


def make_repo(folder: Path, tools: str) -> Path:
    (folder / ".git").mkdir(parents=True)
    (folder / "gate.py").write_text(GATE)
    config = {"tool_checks": [{"tools": tools, "run": [sys.executable, "gate.py"]}]}
    (folder / ".claude").mkdir()
    (folder / ".claude" / "devkit.json").write_text(json.dumps(config))
    return folder


def run(
    cwd: Path, tool: str, text: str, remote: str = "true"
) -> subprocess.CompletedProcess[str]:
    event = {"tool_name": tool, "tool_input": {"text": text}}
    return subprocess.run(
        [sys.executable, str(SCRIPT)],
        cwd=cwd,
        input=json.dumps(event),
        capture_output=True,
        text=True,
        env={"PATH": "/usr/bin:/bin", "CLAUDE_CODE_REMOTE": remote},
    )


def test_a_repo_check_holds_from_the_folder_above_the_repo(tmp_path: Path) -> None:
    # claude.ai project threads start in the folder holding every repository.
    make_repo(tmp_path / "site", "^mcp__hearthbot__post_message$")
    done = run(tmp_path, "mcp__hearthbot__post_message", "a secret")
    assert done.returncode == 2
    assert "[site] no secrets" in done.stderr


def test_a_check_runs_only_for_its_tools(tmp_path: Path) -> None:
    make_repo(tmp_path / "site", "^Bash$")
    assert run(tmp_path, "mcp__hearthbot__post_message", "a secret").returncode == 0
    assert run(tmp_path, "Bash", "a secret").returncode == 2


def test_a_passing_call_and_a_repo_without_checks_go_ahead(tmp_path: Path) -> None:
    make_repo(tmp_path / "site", ".*")
    (tmp_path / "other" / ".git").mkdir(parents=True)
    assert run(tmp_path, "Bash", "hello").returncode == 0


def test_a_broken_config_lets_the_call_through(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "site", ".*")
    (repo / ".claude" / "devkit.json").write_text("{not json")
    assert run(tmp_path, "Bash", "a secret").returncode == 0


def test_the_working_folder_itself_can_be_the_repo(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "site", ".*")
    assert run(repo, "Bash", "a secret").returncode == 2


def test_a_broken_neighbour_does_not_cancel_a_hold(tmp_path: Path) -> None:
    make_repo(tmp_path / "a-site", ".*")
    other = make_repo(tmp_path / "b-other", ".*")
    (other / ".claude" / "devkit.json").write_text(
        json.dumps({"tool_checks": [{"tools": "(", "run": ["x"]}]})
    )
    missing = make_repo(tmp_path / "c-missing", ".*")
    (missing / ".claude" / "devkit.json").write_text(
        json.dumps({"tool_checks": [{"tools": ".*", "run": ["/no/such/cmd"]}]})
    )
    assert run(tmp_path, "Bash", "a secret").returncode == 2
    for bad in [[], ["python3", 1], None]:
        (other / ".claude" / "devkit.json").write_text(
            json.dumps({"tool_checks": [{"tools": ".*", "run": bad}, {"tools": ".*"}]})
        )
        assert run(tmp_path, "Bash", "a secret").returncode == 2, bad


def test_outside_the_cloud_child_repos_are_not_trusted(tmp_path: Path) -> None:
    # A Mac folder of clones: a cloned repo's devkit.json must not run.
    make_repo(tmp_path / "cloned", ".*")
    assert run(tmp_path, "Bash", "a secret", remote="").returncode == 0
    assert run(tmp_path / "cloned", "Bash", "a secret", remote="").returncode == 2
