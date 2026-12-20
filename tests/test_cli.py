"""`portun run`: check first, then execute (invariant I9, ADR-0017)."""

from __future__ import annotations

import argparse
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from portun import cli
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


PROJECT_PROGRAM = """\
import portun_test_cli_pure as p

extern python "portun_test_cli_ext":
    @sink(local)
    @source(trusted, public)
    def save(text: str) -> int

print(p.double(save("x")))
"""


def make_project(tmp_path: Path, pure: str = '["portun_test_cli_pure"]') -> Path:
    (tmp_path / "portun.toml").write_text(f"[python]\npure = {pure}\n", encoding="utf-8")
    (tmp_path / "portun_test_cli_pure.py").write_text(
        "def double(x):\n    return 2 * x\n", encoding="utf-8"
    )
    (tmp_path / "portun_test_cli_ext.py").write_text(
        "def save(text):\n    return 21\n", encoding="utf-8"
    )
    return write(tmp_path, PROJECT_PROGRAM, "main.portun")


def test_run_uses_extern_and_pure_modules_from_portun_toml(tmp_path, capsys):
    program = make_project(tmp_path)
    argv = ["run", "--audit-log", str(tmp_path / "a.jsonl"), str(program)]
    assert main(argv) == EXIT_OK
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == ("42\n", "")
    entry, result = audit_entries(tmp_path / "a.jsonl")
    assert (result["event"], result["function"], result["decision"]) == (
        "result",
        "save",
        "succeeded",
    )
    assert result["call_id"] == entry["call_id"]
    assert (entry["event"], entry["function"]) == ("sink", "save")


def test_check_and_run_take_pure_modules_from_the_same_config(tmp_path, capsys):
    program = make_project(tmp_path, pure="[]")
    assert main(["check", str(program)]) == EXIT_FAILURE
    assert "error[S010]: Python module 'portun_test_cli_pure' is not declared" in (
        capsys.readouterr().out
    )
    assert main(["run", "--audit-log", str(tmp_path / "a.jsonl"), str(program)]) == EXIT_FAILURE
    assert "error[S010]" in capsys.readouterr().err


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
    assert options == {
        "-h",
        "--help",
        "--audit-log",
        "--audit-content",
        "--approvals",
        "--mark-untrusted",
        "--no-mark-untrusted",
        "--llm-fixture",
        "--verbose",
        "--set",
    }


@pytest.mark.parametrize("flag", ["--no-check", "--skip-check", "--unsafe"])
def test_skip_flags_are_rejected(tmp_path, flag, capsys):
    path = write(tmp_path, "print(1)\n")
    assert main(["run", flag, str(path)]) == EXIT_USAGE
    assert capsys.readouterr().out == ""


# ---------------------------------------------------------------------- Phase 3 run options

DECLASSIFY = (
    'to = allowlist.match("bob@example.com", ["alice@example.com", "bob@example.com"])\nprint(to)\n'
)
APPROVE = 'x = human.approve("rm -rf /", reason="Run this?")\nprint("approved")\n'


def audit_entries(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_run_writes_the_audit_log_where_asked(tmp_path, capsys):
    program = write(tmp_path, DECLASSIFY)
    log = tmp_path / "logs.jsonl"
    assert main(["run", "--audit-log", str(log), str(program)]) == EXIT_OK
    assert capsys.readouterr().out == "bob@example.com\n"
    [entry] = audit_entries(log)
    assert (entry["event"], entry["function"], entry["decision"]) == (
        "declassify",
        "allowlist.match",
        "allowed",
    )
    assert entry["values"] == {"value": "'bob@example.com'"}


def test_run_writes_the_audit_log_next_to_the_program_by_default(tmp_path, capsys):
    program = write(tmp_path, DECLASSIFY)
    assert main(["run", str(program)]) == EXIT_OK
    assert len(audit_entries(tmp_path / "audit.jsonl")) == 1


def test_run_uses_the_audit_log_from_portun_toml(tmp_path, capsys):
    (tmp_path / "portun.toml").write_text('[audit]\nlog = "agent-audit.jsonl"\n', encoding="utf-8")
    sub = tmp_path / "src"
    sub.mkdir()
    program = write(sub, DECLASSIFY)
    assert main(["run", str(program)]) == EXIT_OK
    assert len(audit_entries(tmp_path / "agent-audit.jsonl")) == 1
    assert not (sub / "audit.jsonl").exists()


def test_run_audit_content_writes_full_values(tmp_path, capsys):
    long = "x" * 80
    program = write(tmp_path, f'print(allowlist.match("{long}", ["{long}"]))\n')
    log = tmp_path / "audit.jsonl"
    assert main(["run", "--audit-log", str(log), "--audit-content", str(program)]) == EXIT_OK
    assert audit_entries(log)[0]["values"]["value"] == repr(long)


def test_run_with_approvals_deny_stops_at_the_first_approval(tmp_path, capsys):
    program = write(tmp_path, APPROVE)
    log = tmp_path / "audit.jsonl"
    argv = ["run", "--approvals", "deny", "--audit-log", str(log), str(program)]
    assert main(argv) == EXIT_FAILURE
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "error[R314]: approval denied" in captured.err
    [entry] = audit_entries(log)
    assert (entry["function"], entry["decision"]) == ("human.approve", "denied")


def test_interactive_approvals_deny_without_a_terminal(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("y\n"))  # not a terminal: never read
    program = write(tmp_path, APPROVE)
    assert main(["run", "--audit-log", str(tmp_path / "a.jsonl"), str(program)]) == EXIT_FAILURE
    err = capsys.readouterr().err
    assert "Run this?" in err
    assert "denied: there is no terminal to ask" in err
    assert "error[R314]: approval denied" in err


def test_interactive_approvals_ask_on_a_terminal(tmp_path, capsys, monkeypatch):
    class Terminal(io.StringIO):
        def isatty(self):
            return True

    monkeypatch.setattr("sys.stdin", Terminal("yes\n"))
    program = write(tmp_path, APPROVE)
    argv = [
        "run",
        "--approvals",
        "interactive",
        "--audit-log",
        str(tmp_path / "a.jsonl"),
        str(program),
    ]
    assert main(argv) == EXIT_OK
    captured = capsys.readouterr()
    assert captured.out == "approved\n"
    assert "allow? [y/N]" in captured.err


def test_run_rejects_an_unknown_approval_mode(tmp_path, capsys):
    program = write(tmp_path, "print(1)\n")
    assert main(["run", "--approvals", "always", str(program)]) == EXIT_USAGE
    assert capsys.readouterr().out == ""


def test_run_stops_when_the_audit_log_cannot_be_written(tmp_path, capsys):
    program = write(tmp_path, DECLASSIFY)
    assert main(["run", "--audit-log", str(tmp_path), str(program)]) == EXIT_FAILURE
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "error[R315]: cannot write the audit log" in captured.err


def test_the_cli_never_loads_the_unchecked_test_runner():
    code = "import sys, portun.cli, portun.__main__; print('portun.testing' in sys.modules)"
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == "False"
    cli_source = Path(cli.__file__).read_text(encoding="utf-8")
    assert "testing" not in cli_source
    assert "run_unchecked" not in cli_source


@pytest.mark.parametrize("flag", ["--mark-untrusted", "--no-mark-untrusted"])
def test_marking_flags_never_skip_the_checker(tmp_path, flag, capsys):
    path = write(
        tmp_path,
        'use demo.mail\nprint("must not run")\nsend_email(read_inbox(1)[0].sender, "s", "b")\n',
    )
    assert main(["run", flag, str(path)]) == EXIT_FAILURE
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "error[S001]" in captured.err
