import pytest
from blast_radius import problem

FILLED = (
    "## Why\nx\n\n## Blast Radius\nEvery session now loads rules/pr-flow.md "
    "and merges after its own checks.\n\n## Verification\nok\n"
)


def test_filled_section_passes() -> None:
    assert problem(FILLED) == ""


def test_crlf_body_passes() -> None:
    assert problem(FILLED.replace("\n", "\r\n")) == ""


def test_missing_section_fails() -> None:
    assert "no '## Blast Radius'" in problem("## Why\nx\n")


def test_placeholder_only_fails() -> None:
    body = "## Blast Radius\n<!-- what changes everywhere -->\nTBD\n\n## Verification\n"
    assert "empty" in problem(body)


def test_heading_case_and_level_pass() -> None:
    assert problem(FILLED.replace("## Blast Radius", "### Blast radius")) == ""


def test_section_at_end_passes() -> None:
    body = "## Blast Radius\nNew hook runs after every Bash call in all projects."
    assert problem(body) == ""


def test_prose_that_uses_none_passes() -> None:
    body = "## Blast Radius\nHooks: none changed."
    assert problem(body) == ""


def test_none_alone_fails() -> None:
    assert "empty" in problem("## Blast Radius\nNone.\n\n## Verification\n")


@pytest.mark.parametrize("text", ["x", "ok", "No.", "see above", "TBD", "n/a."])
def test_short_or_placeholder_text_fails(text: str) -> None:
    assert "empty" in problem(f"## Blast Radius\n{text}\n\n## Verification\n")


def test_comment_only_section_fails() -> None:
    body = "## Blast Radius\n<!-- Say what changes in every project. -->\n"
    assert "empty" in problem(body)
