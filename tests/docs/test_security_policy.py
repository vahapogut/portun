"""SECURITY.md agrees with what Portun enforces about private data in control flow.

The policy listed "implicit leaks of private data through control flow" as out of scope,
because "v0.1 tracks only integrity there". That was the first plan. Since ADR-0035 the
checker and the runtime track confidentiality in control flow as well: a ``public`` sink
that is called only because private data allowed it is ``S002``. Such a leak breaks I2, and
a report about it is a report of a vulnerability.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from portun.driver import check_source
from portun.source import Source

ROOT = Path(__file__).resolve().parents[2]
REJECTED = ROOT / "tests" / "security" / "reject"

PRIVATE_CONTROL_FLOW = {
    "r26_public_sink_under_private_control": "public sink called under private control flow",
    "r27_private_implicit_flow_to_public_sink": "private value reaches a public sink",
    "r57_assert_on_private_data_then_public_sink": "public sink called under private control flow",
}
"""Programs that leak private data through control flow only, and what the checker says."""


def section(title: str) -> str:
    """The text of one section of the policy, on one line."""
    policy = (ROOT / "SECURITY.md").read_bytes().decode("utf-8")
    [found] = [
        part for part in re.split(r"^## ", policy, flags=re.MULTILINE) if part.startswith(title)
    ]
    return " ".join(found.split())


def items(title: str) -> list[str]:
    """The list items of one section of the policy."""
    return re.split(r" - (?=\S)", section(title))[1:]


def test_private_data_in_control_flow_is_not_out_of_scope():
    assert "only integrity" not in section("Out of scope")
    for item in items("Out of scope"):
        assert not ("private" in item and "control flow" in item), item


def test_a_public_sink_under_private_control_flow_counts_as_a_vulnerability():
    [sink_rules] = [item for item in items("What counts as a vulnerability") if "(I2)" in item]
    assert "only because private data allowed it" in sink_rules


def test_what_a_runtime_error_reveals_stays_out_of_scope():
    """The limit that is left (tests/security/test_known_limits.py): only ``assert`` is
    tracked as a decision to stop."""
    [side_channels] = [item for item in items("Out of scope") if "side channels" in item]
    assert "runtime error" in side_channels


@pytest.mark.parametrize("name", list(PRIVATE_CONTROL_FLOW))
def test_the_checker_refuses_a_leak_of_private_data_through_control_flow(name: str):
    """What the policy relies on. If one of these is accepted one day, the policy is wrong
    again (ADR-0035 allows relaxing the rule, as a documented change)."""
    path = REJECTED / f"{name}.portun"
    errors = check_source(Source(path.read_text(encoding="utf-8"), path=path.name)).errors
    assert [(error.code, error.message) for error in errors] == [
        ("S002", PRIVATE_CONTROL_FLOW[name])
    ]
