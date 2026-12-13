"""`portun run` and `portun test` with ``[python] isolation = "process"`` (ADR-0061).

Without bubblewrap both refuse to start (fail closed). With it, the pure modules run in the
worker process; here the sandbox is replaced by a plain process, which this machine can run.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from portun.cli import EXIT_OK, EXIT_USAGE, main
from portun.runtime import isolation
from portun.testing import unsandboxed

CONFIG = '[python]\npure = ["json"]\nisolation = "process"\n'
PROGRAM = """\
import json

def encoded(x):
    return json.dumps(x)

print(encoded({"a": [1, 2]}))

test "json runs in the worker":
    assert encoded([1]) == "[1]"
"""
UNAVAILABLE = (
    'error: [python] isolation = "process" needs bubblewrap (bwrap) on Linux, '
    "and it is not available here\n"
)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "portun.toml").write_text(CONFIG, encoding="utf-8")
    (tmp_path / "main.portun").write_text(PROGRAM, encoding="utf-8")
    return tmp_path


@pytest.fixture
def no_bubblewrap(monkeypatch):
    def missing(platform: str | None = None) -> str:
        raise isolation.IsolationUnavailable(isolation.UNAVAILABLE)

    monkeypatch.setattr(isolation, "require_bubblewrap", missing)


@pytest.fixture
def plain_process(monkeypatch):
    monkeypatch.setattr(isolation, "require_bubblewrap", lambda platform=None: "bwrap")
    monkeypatch.setattr(isolation, "bubblewrap", unsandboxed)


@pytest.mark.usefixtures("no_bubblewrap")
@pytest.mark.parametrize("command", ["run", "test"])
def test_without_bubblewrap_nothing_runs(project: Path, command: str, capsys):
    assert main([command, str(project / "main.portun")]) == EXIT_USAGE
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == UNAVAILABLE


@pytest.mark.usefixtures("no_bubblewrap")
def test_check_needs_no_sandbox(project: Path, capsys):
    assert main(["check", str(project / "main.portun")]) == EXIT_OK


@pytest.mark.usefixtures("plain_process")
def test_run_uses_the_worker_process(project: Path, capsys):
    assert main(["run", str(project / "main.portun")]) == EXIT_OK
    assert capsys.readouterr().out == '{"a": [1, 2]}\n'


@pytest.mark.usefixtures("plain_process")
def test_tests_use_the_worker_process(project: Path, capsys):
    assert main(["test", str(project / "main.portun")]) == EXIT_OK
    assert "1 passed" in capsys.readouterr().out
