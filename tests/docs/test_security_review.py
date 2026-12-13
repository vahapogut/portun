"""Every file, function and test that docs/security-review.md names still exists.

The review maps each invariant to the code that enforces it and the tests that check it; a
rename that leaves the review pointing at nothing would make it quietly wrong.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
REVIEW = ROOT / "docs" / "security-review.md"
REFERENCE = re.compile(r"`((?:src|tests)/[^`\s:]+)(?:::([A-Za-z_][A-Za-z0-9_.]*))?`")
INVARIANTS = [f"I{n}" for n in range(1, 10)]


def references() -> list[tuple[str, str | None]]:
    text = REVIEW.read_text(encoding="utf-8")
    return [(m.group(1), m.group(2)) for m in REFERENCE.finditer(text)]


def test_the_review_names_plenty_of_code_and_tests():
    found = references()
    assert len(found) > 60
    assert any(path.startswith("src/") for path, _ in found)
    assert any(path.startswith("tests/") for path, _ in found)


@pytest.mark.parametrize(("path", "name"), references(), ids=lambda part: str(part))
def test_every_reference_exists(path: str, name: str | None):
    target = ROOT / path
    assert target.exists(), path
    if name is None:
        return
    text = target.read_text(encoding="utf-8")
    *classes, function = name.split(".")
    for cls in classes:
        assert re.search(rf"^class {re.escape(cls)}\b", text, re.MULTILINE), f"{path}: {cls}"
    pattern = rf"^\s*(?:def|class) {re.escape(function)}\b"
    assert re.search(pattern, text, re.MULTILINE), f"{path}: {name}"


def test_every_invariant_has_a_section():
    headings = re.findall(r"^## (I\d):", REVIEW.read_text(encoding="utf-8"), re.MULTILINE)
    assert headings == INVARIANTS
