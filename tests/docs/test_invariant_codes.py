"""The documents agree on which error code reports which invariant.

docs/security-review.md once named ``S003`` under I2 and ``S002`` under I3. Nothing noticed,
because every code and every invariant in it exists. The table of invariants in
docs/threat-model.md is the reference here; the titles of the codes in
:data:`portun.diagnostics.ERROR_CODES` tie it to what the checker reports.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from portun.diagnostics import ERROR_CODES

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
CODE = re.compile(r"`(S\d{3})`")
ROW = re.compile(r"^\| (I\d) \| (.*) \| (.*?) ?\|$", re.MULTILINE)
INVARIANTS = [f"I{n}" for n in range(1, 10)]

SINK_RULES = {
    "I1": ("S001", "trusted parameter"),
    "I2": ("S002", "public sink"),
    "I3": ("S003", "untrusted control flow"),
}
"""The three rules of a sink call: the invariant, its code, and words from the code's title."""


def read(name: str) -> str:
    return (DOCS / name).read_bytes().decode("utf-8")


def rows() -> dict[str, tuple[str, list[str]]]:
    """The table of invariants: for each one its rule and the codes that report it."""
    found = {m.group(1): (m.group(2), CODE.findall(m.group(3))) for m in ROW.finditer(TABLE)}
    assert list(found) == INVARIANTS
    return found


def codes() -> dict[str, list[str]]:
    return {invariant: listed for invariant, (_, listed) in rows().items()}


def review_sections() -> dict[str, str]:
    """The section of each invariant in the security review."""
    parts = re.split(r"^## ", read("security-review.md"), flags=re.MULTILINE)
    return {part[:2]: part for part in parts if re.match(r"I\d:", part)}


TABLE = read("threat-model.md")


def test_the_table_names_the_code_of_each_sink_rule():
    table = codes()
    for invariant, (code, words) in SINK_RULES.items():
        assert words in ERROR_CODES[code], code
        assert table[invariant] == [code], invariant


def test_every_code_in_the_table_exists_and_belongs_to_one_invariant():
    listed = [code for found in codes().values() for code in found]
    assert listed
    assert len(listed) == len(set(listed))
    for code in listed:
        assert code in ERROR_CODES, code


def test_the_specification_names_the_same_codes():
    spec = dict(re.findall(r"^- \*\*(I\d)\*\* \(`(S\d{3})`\)", read("spec.md"), re.MULTILINE))
    assert spec == {invariant: code for invariant, (code, _) in SINK_RULES.items()}


@pytest.mark.parametrize("invariant", INVARIANTS)
def test_the_security_review_names_the_codes_of_each_invariant(invariant: str):
    named = set(CODE.findall(review_sections()[invariant]))
    assert set(codes()[invariant]) <= named, invariant


@pytest.mark.parametrize("invariant", INVARIANTS)
def test_the_security_review_names_a_sink_rule_only_under_its_invariant(invariant: str):
    """``S001`` to ``S003`` each belong to one invariant, and the review names one of them
    only in that invariant's section. (Other codes are named where they help: ``S011``
    under I7, as the error that Python code cannot swallow.)"""
    named = set(CODE.findall(review_sections()[invariant]))
    own = {SINK_RULES[invariant][0]} if invariant in SINK_RULES else set()
    assert named & {code for code, _ in SINK_RULES.values()} == own, invariant


@pytest.mark.parametrize("invariant", list(SINK_RULES))
def test_the_page_of_a_sink_rule_names_its_invariant(invariant: str):
    code, _ = SINK_RULES[invariant]
    page = (DOCS / "errors" / f"{code}.md").read_bytes().decode("utf-8")
    assert re.findall(r"invariant (I\d)", page) == [invariant]


def test_the_table_says_that_local_sinks_accept_untrusted_control_by_default():
    """I3 has an exception that is easy to miss: a ``local`` sink is declared with
    ``allow_untrusted_control=True`` unless the declaration says otherwise. The rule in the
    table must not read as if every sink refused untrusted control flow."""
    rule, _ = rows()["I3"]
    assert "`local`" in rule
    assert "`allow_untrusted_control=True`" in rule
