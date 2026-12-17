from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def isolated_records(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Keep every test, and every hook a test starts, out of the real records."""
    records = tmp_path_factory.mktemp("records")
    monkeypatch.setenv("PSTACK_USAGE_DIR", str(records))
    return records
