"""``portun run --approvals command`` (ADR-0089)."""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

import pytest

from portun.cli import EXIT_FAILURE, EXIT_OK, EXIT_USAGE, main
from portun.source import display_path

from .conftest import FAKE, received

APPROVE = 'x = human.approve("rm -rf build", reason="Run this?")\nprint("approved")\n'


def project(tmp_path: Path, mode: str, *, env: tuple[str, ...] = ("FAKE_APPROVER_LOG",)) -> Path:
    (tmp_path / "portun.toml").write_text(
        f"[approvals]\ncommand = '{sys.executable}'\nargs = ['{FAKE}', '{mode}']\n"
        f"env = {json.dumps(list(env))}\ntimeout = 30\n",
        encoding="utf-8",
    )
    program = tmp_path / "main.portun"
    program.write_text(APPROVE, encoding="utf-8")
    return program


@pytest.fixture
def logged(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_APPROVER_LOG", str(tmp_path / "approver.jsonl"))
    return tmp_path


def run(program: Path) -> int:
    log = program.parent / "audit.jsonl"
    return main(["run", "--approvals", "command", "--audit-log", str(log), str(program)])


def audit(program: Path) -> list[dict]:
    path = program.parent / "audit.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_the_command_answers_the_approval(logged, capsys):
    program = project(logged, "yes")
    assert run(program) == EXIT_OK
    assert capsys.readouterr().out == "approved\n"
    [entry] = audit(program)
    answer = entry["answer"]
    assert (entry["decision"], answer["answer"]) == ("approved", "yes")
    assert answer["by"] == f"command {sys.executable}"
    assert re.fullmatch(r"[0-9a-f]{32}", answer["id"])
    [record] = received(logged)
    assert record["request"]["id"] == answer["id"]
    digest = hashlib.sha256(program.read_bytes()).hexdigest()
    assert record["request"]["program"] == {"path": "main.portun", "sha256": digest}


def test_a_no_from_the_command_stops_the_program(logged, capsys):
    program = project(logged, "no")
    assert run(program) == EXIT_FAILURE
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "error[R314]: approval denied" in captured.err
    assert audit(program)[0]["answer"]["answer"] == "no"


def test_an_unusable_answer_is_denied_with_the_reason(logged, capsys):
    program = project(logged, "bad-json")
    assert run(program) == EXIT_FAILURE
    err = capsys.readouterr().err
    assert "error[R314]: approval denied" in err
    assert "= help: denied because the approval command's answer is not valid JSON" in err
    assert audit(program)[0]["answer"]["problem"] == (
        "the approval command's answer is not valid JSON"
    )


def test_without_an_approvals_section_the_mode_is_a_usage_error(tmp_path, capsys):
    program = tmp_path / "main.portun"
    program.write_text(APPROVE, encoding="utf-8")
    assert run(program) == EXIT_USAGE
    captured = capsys.readouterr()
    assert captured.out == ""
    assert (
        captured.err == "error: --approvals command needs an [approvals] section in portun.toml\n"
    )


def test_a_command_that_is_not_found_is_a_usage_error(tmp_path, capsys):
    (tmp_path / "portun.toml").write_text(
        '[approvals]\ncommand = "portun-no-such-approver"\n', encoding="utf-8"
    )
    program = tmp_path / "main.portun"
    program.write_text(APPROVE, encoding="utf-8")
    assert run(program) == EXIT_USAGE
    config = display_path((tmp_path / "portun.toml").resolve())
    assert capsys.readouterr().err == (
        f"error: {config}: [approvals] command 'portun-no-such-approver' was not found; a name "
        "is looked up in the absolute folders of PATH, a path from the folder of portun.toml\n"
    )
    assert not (tmp_path / "audit.jsonl").exists()


def test_a_missing_environment_variable_is_a_usage_error(logged, capsys, monkeypatch):
    monkeypatch.delenv("PORTUN_TEST_APPROVER_TOKEN", raising=False)
    program = project(logged, "yes", env=("FAKE_APPROVER_LOG", "PORTUN_TEST_APPROVER_TOKEN"))
    assert run(program) == EXIT_USAGE
    config = display_path((logged / "portun.toml").resolve())
    assert capsys.readouterr().err == (
        f"error: {config}: [approvals] env names 'PORTUN_TEST_APPROVER_TOKEN', which is not "
        "set in the environment\n"
    )
    assert received(logged) == []


def test_a_program_that_asks_nothing_never_starts_the_command(logged, capsys):
    program = project(logged, "yes")
    program.write_text('print("no questions")\n', encoding="utf-8")
    assert run(program) == EXIT_OK
    assert capsys.readouterr().out == "no questions\n"
    assert received(logged) == []


def test_the_other_modes_ignore_the_section(logged, capsys):
    program = project(logged, "yes")
    log = str(logged / "audit.jsonl")
    assert main(["run", "--approvals", "deny", "--audit-log", log, str(program)]) == EXIT_FAILURE
    assert received(logged) == []
    assert audit(program)[0]["answer"] == {"answer": "no", "by": "deny"}
