"""`portun explain <CODE>` prints docs/errors/<CODE>.md (SPEC §9, Phase 6)."""

from __future__ import annotations

from pathlib import Path

import pytest

from portun.cli import EXIT_OK, EXIT_USAGE, main
from portun.diagnostics import ERROR_CODES

ERRORS = Path(__file__).resolve().parent.parent / "docs" / "errors"


@pytest.mark.parametrize("code", ["S001", "E110", "R307"])
def test_explain_prints_the_page(code, capsys):
    assert main(["explain", code]) == EXIT_OK
    captured = capsys.readouterr()
    assert captured.out == (ERRORS / f"{code}.md").read_text(encoding="utf-8")
    assert captured.err == ""


def test_explain_accepts_lower_case(capsys):
    assert main(["explain", "s001"]) == EXIT_OK
    assert capsys.readouterr().out.startswith(f"# S001: {ERROR_CODES['S001']}\n")


def test_every_code_can_be_explained(capsys):
    for code in ERROR_CODES:
        assert main(["explain", code]) == EXIT_OK
    capsys.readouterr()


def test_an_unknown_code_is_a_usage_error(capsys):
    assert main(["explain", "S999"]) == EXIT_USAGE
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "error: unknown error code 'S999'\n"


def test_a_code_is_required(capsys):
    assert main(["explain"]) == EXIT_USAGE
