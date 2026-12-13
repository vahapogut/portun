"""examples/basics: golden output, and the same output when run by CPython (Phase 1)."""

from __future__ import annotations

import io
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

import pytest

from portun import FILE_EXTENSION
from portun.driver import run_source
from portun.source import Source

BASICS = Path(__file__).resolve().parents[2] / "examples" / "basics"
EXAMPLES = sorted(BASICS.glob(f"*{FILE_EXTENSION}"))

# These deliberately show where Portun differs from Python (ADR-0015).
PORTUN_ONLY = {"value_semantics"}


def expected_output(path: Path) -> str:
    return path.with_suffix(".expected").read_bytes().decode("utf-8")


def test_required_examples_exist():
    names = {path.stem for path in EXAMPLES}
    required = {"fizzbuzz", "fibonacci", "word_count", "strings", "nested_functions"}
    assert required <= names


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.stem)
def test_example_matches_golden_output(path: Path):
    out = io.StringIO()
    result = run_source(Source.from_file(path), stdout=out)
    assert result.diagnostics == []
    assert out.getvalue() == expected_output(path)


@pytest.mark.parametrize(
    "path", [p for p in EXAMPLES if p.stem not in PORTUN_ONLY], ids=lambda p: p.stem
)
def test_example_is_python_with_the_same_output(path: Path):
    completed = subprocess.run(
        [sys.executable, "-I", str(path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=60,
    )
    assert completed.stdout == expected_output(path)


def test_cli_runs_an_example():
    executable = shutil.which("portun", path=sysconfig.get_path("scripts"))
    if executable is None:
        pytest.skip("console script not installed")
    path = BASICS / f"fizzbuzz{FILE_EXTENSION}"
    completed = subprocess.run(
        [executable, "run", str(path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=60,
    )
    assert (completed.returncode, completed.stderr) == (0, "")
    assert completed.stdout == expected_output(path)
