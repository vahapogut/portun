"""`portun run`: check first, then execute (invariant I9, ADR-0017)."""

from __future__ import annotations

import argparse
from pathlib import Path

import pytest

from portun.cli import EXIT_FAILURE, EXIT_OK, EXIT_USAGE, build_parser, main


def write(tmp_path: Path, text: str, name: str = "prog.portun") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_run_prints_program_output(tmp_path, capsys):
    path = write(tmp_path, "for i in range(3):\n    print(i * i)\n")
    assert main(["run", str(path)]) == EXIT_OK
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == ("0\n1\n4\n", "")


def test_run_refuses_a_program_with_check_errors_before_running_any_of_it(tmp_path, capsys):
    path = write(tmp_path, "print('side effect')\nprint(undefined_name)\n")
    assert main(["run", str(path)]) == EXIT_FAILURE
    captured = capsys.readouterr()
    assert captured.out == ""  # I9: nothing ran
    assert "error[E201]: name 'undefined_name' is not defined" in captured.err
    assert captured.err.endswith("error: 1 error found; prog.portun was not run\n")


def test_run_refuses_imports_statically(tmp_path, capsys):
    path = write(tmp_path, "print('before')\nimport os\n")
    assert main(["run", str(path)]) == EXIT_FAILURE
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "error[S010]" in captured.err


def test_run_reports_syntax_errors_with_a_snippet(tmp_path, capsys):
    path = write(tmp_path, "if x > 1\n    pass\n", name="bad.portun")
    assert main(["run", str(path)]) == EXIT_FAILURE
    err = capsys.readouterr().err
    assert "error[E110]: expected ':' after if condition" in err
    assert "1 | if x > 1\n" in err
    assert err.endswith("error: 1 error found; bad.portun was not run\n")


def test_run_counts_several_check_errors(tmp_path, capsys):
    path = write(tmp_path, "print(a)\nprint(b)\n")
    assert main(["run", str(path)]) == EXIT_FAILURE
    assert capsys.readouterr().err.endswith("error: 2 errors found; prog.portun was not run\n")


def test_runtime_error_stops_the_program_after_earlier_output(tmp_path, capsys):
    path = write(tmp_path, "print('start')\nx = 1 / 0\nprint('never')\n")
    assert main(["run", str(path)]) == EXIT_FAILURE
    captured = capsys.readouterr()
    assert captured.out == "start\n"
    assert "error[R306]: division by zero" in captured.err
    assert "was not run" not in captured.err


def test_missing_file_is_a_usage_error(tmp_path, capsys):
    assert main(["run", str(tmp_path / "missing.portun")]) == EXIT_USAGE
    assert "error: cannot read" in capsys.readouterr().err


def test_run_needs_a_file(capsys):
    assert main(["run"]) == EXIT_USAGE


def _run_parser() -> argparse.ArgumentParser:
    parser = build_parser()
    for action in parser._actions:  # argparse has no public API for sub-parsers
        if isinstance(action, argparse._SubParsersAction):
            return action.choices["run"]
    raise AssertionError("no run command")


def test_run_has_no_option_to_skip_the_check():
    options = {opt for action in _run_parser()._actions for opt in action.option_strings}
    assert options == {"-h", "--help"}


@pytest.mark.parametrize("flag", ["--no-check", "--skip-check", "--unsafe"])
def test_skip_flags_are_rejected(tmp_path, flag, capsys):
    path = write(tmp_path, "print(1)\n")
    assert main(["run", flag, str(path)]) == EXIT_USAGE
    assert capsys.readouterr().out == ""
