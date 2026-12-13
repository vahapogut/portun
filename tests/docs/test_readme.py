"""The README's diagnostic example is the real output of `portun check` (ADR-0025)."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_readme_shows_the_real_naive_flagship_diagnostic():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    snapshot = (ROOT / "tests" / "snapshots" / "naive_check.txt").read_text(encoding="utf-8")
    diagnostic = snapshot.split("\n\n", 1)[0] + "\n"
    assert f"```text\n{diagnostic}```" in readme
