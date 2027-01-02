from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import agy_run
import pytest

OLD, NEW = '{"t": "old"}', '{"t": "new"}'

# Stands in for Google's CLI: records what it was given, renews the login, answers.
FAKE = """#!{python}
import json, os, pathlib, sys
config = pathlib.Path(os.environ["HOME"], ".gemini/antigravity-cli")
if sys.argv[1:] == ["usage"]:
    print("Gemini Models   Weekly Limit Remaining   97%")
    sys.exit()
seen = {{"argv": sys.argv[1:], "env": dict(os.environ), "stdin": sys.stdin.read(),
        "files": sorted(os.listdir(".")),
        "settings": json.loads((config / "settings.json").read_text()),
        "login": (config / "antigravity-oauth-token-unified").read_text()}}
pathlib.Path({seen!r}).write_text(json.dumps(seen))
(config / "antigravity-oauth-token-unified").write_text({renewed!r})
print(json.dumps({{"event": "init"}}))
print(json.dumps({{"event": "result", "result": {result!r}}}))
sys.exit({code})
"""


class Agy:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.login = root / "login"
        self.seen_file = root / "seen.json"

    def answers(
        self, result: dict[str, object], code: int = 0, renewed: str = '{"t": "new"}'
    ) -> None:
        path = self.root / "bin" / "agy"
        path.write_text(
            FAKE.format(
                python=sys.executable,
                seen=str(self.seen_file),
                result=result,
                renewed=renewed,
                code=code,
            )
        )
        path.chmod(0o755)

    def run(self, *extra: str) -> int:
        return agy_run.main(
            [str(self.root / "task.md"), str(self.root / "out.md"), *extra]
        )

    def seen(self) -> dict[str, object]:
        data: dict[str, object] = json.loads(self.seen_file.read_text())
        return data

    def token(self) -> str:
        return (self.login / agy_run.TOKEN).read_text()

    def log(self) -> dict[str, object]:
        data: dict[str, object] = json.loads((self.root / "log.jsonl").read_text())
        return data


@pytest.fixture
def agy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Agy:
    fake = Agy(tmp_path)
    for name in ("bin", "login"):
        (tmp_path / name).mkdir()
    (fake.login / agy_run.TOKEN).write_text(OLD)
    (fake.login / f"{agy_run.TOKEN}-session").write_text("")
    (tmp_path / "task.md").write_text("何時に始まるか")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("AGY_LOGIN_DIR", str(fake.login))
    monkeypatch.setenv("AGY_USAGE_LOG", str(tmp_path / "log.jsonl"))
    monkeypatch.setenv("GEMINI_API_KEY", "paid")
    fake.answers(
        {"status": "SUCCESS", "response": "9時", "usage": {"total_tokens": 12}}
    )
    return fake


def test_answer_is_written_and_the_renewed_login_kept(agy: Agy) -> None:
    (agy.root / "memo.md").write_text("9時開始")
    (agy.root / "v.mp4").write_bytes(b"video")
    memo, video = str(agy.root / "memo.md"), str(agy.root / "v.mp4")
    assert agy.run("--file", memo, "--media", video, "--tag", "t") == 0
    assert (agy.root / "out.md").read_text() == "9時\n"
    seen = agy.seen()
    assert seen["login"] == OLD
    assert agy.token() == NEW
    assert seen["files"] == ["v.mp4"]
    content = json.loads(str(seen["stdin"]))["message"]["content"]
    assert "何時に始まるか" in content and "9時開始" in content and "v.mp4" in content
    assert sorted(os.listdir(agy.login)) == [agy_run.TOKEN, f"{agy_run.TOKEN}-session"]
    assert agy.log()["tokens"] == 12 and "97%" in str(agy.log()["left"])


def test_nothing_paid_can_be_used(agy: Agy) -> None:
    agy.run()
    seen = agy.seen()
    assert seen["settings"] == {"useG1Credits": False}
    assert "GEMINI_API_KEY" not in dict(seen["env"])  # type: ignore[call-overload]


@pytest.mark.parametrize(
    ("error", "code"),
    [
        ("RESOURCE_EXHAUSTED (code 429): weekly limit reached", 4),
        ("You have exhausted your quota", 4),
        ("INVALID_ARGUMENT (code 400): input token limit exceeded", 1),
    ],
)
def test_a_failed_run_writes_no_answer_and_keeps_the_login(
    agy: Agy, error: str, code: int
) -> None:
    (agy.root / "out.md").write_text("an older answer")
    agy.answers({"status": "ERROR", "error": error}, code=1)
    assert agy.run() == code
    assert not (agy.root / "out.md").exists()
    assert agy.token() == NEW
    assert error in str(agy.log()["error"])


@pytest.mark.parametrize("answer", ["CANNOT OPEN: unsupported", "", None])
def test_no_answer_is_a_failure(agy: Agy, answer: object) -> None:
    agy.answers({"status": "SUCCESS", "response": answer, "usage": None})
    assert agy.run() == 1
    assert not (agy.root / "out.md").exists()


@pytest.mark.parametrize("broken", ["", '{"t": "ne'])
def test_a_broken_login_never_replaces_the_good_one(agy: Agy, broken: str) -> None:
    agy.answers({"status": "SUCCESS", "response": "9時"}, renewed=broken)
    agy.run()
    assert agy.token() == OLD


def test_no_login_means_no_gemini_here(agy: Agy) -> None:
    (agy.login / agy_run.TOKEN).unlink()
    assert agy.run() == 2


def test_a_prompt_agy_would_cut_is_refused(agy: Agy) -> None:
    (agy.root / "task.md").write_text("あ" * 70_000)
    assert agy.run() == 2
    assert not agy.seen_file.exists()


def test_a_lock_left_by_a_dead_run_is_taken_over(agy: Agy) -> None:
    lock = agy.login / "agy_run.lock"
    lock.write_text("gone")
    os.utime(lock, (1, 1))
    assert agy.run() == 0
    assert not lock.exists()


def test_a_login_the_folder_refuses_is_kept_here_with_the_answer(
    agy: Agy, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(agy.root / "home"))
    monkeypatch.setattr(time, "sleep", lambda _: None)
    (agy.login / f"{agy_run.TOKEN}.new").mkdir()
    assert agy.run() == 0
    assert (agy.root / "home/.cache/agy-run/login-not-saved").read_text() == NEW


def test_a_lock_taken_over_by_another_run_goes_back(
    agy: Agy, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = agy.login / "agy_run.lock"
    lock.write_text("dead")
    os.utime(lock, (1, 1))
    rename = Path.rename

    def other_run_first(path: Path, target: Path) -> Path:
        if path == lock and lock.read_text() == "dead":
            lock.write_text("another run")
        return rename(path, target)

    monkeypatch.setattr(Path, "rename", other_run_first)
    assert agy_run.clear_stale(lock, "mine") is False
    assert lock.read_text() == "another run"


def test_a_stopped_run_saves_the_login_and_frees_the_lock(agy: Agy) -> None:
    path = agy.root / "bin" / "agy"
    fake = path.read_text().replace(
        'print(json.dumps({"event": "init"}))', "import time; time.sleep(60)"
    )
    path.write_text(fake)
    command = [sys.executable, str(agy_run.__file__), str(agy.root / "task.md")]
    run = subprocess.Popen([*command, str(agy.root / "out.md")])
    while not agy.seen_file.exists():
        time.sleep(0.05)
    time.sleep(0.5)
    run.terminate()
    assert run.wait(20) == 1
    assert agy.token() == NEW
    assert sorted(os.listdir(agy.login)) == [agy_run.TOKEN, f"{agy_run.TOKEN}-session"]
