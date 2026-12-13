"""Snapshot of the rendered diagnostics for every security code (SPEC §9, Phase 2 acceptance).

To update after an intended change, run this file with ``PORTUN_UPDATE_SNAPSHOTS=1`` and review
the diff of ``tests/snapshots/security_diagnostics.txt``.
"""

from __future__ import annotations

import os
from pathlib import Path

from portun.diagnostics import render_all
from portun.driver import check_source
from portun.source import Source

TESTS = Path(__file__).resolve().parents[1]
SNAPSHOT = TESTS / "snapshots" / "security_diagnostics.txt"
CASES = [
    "l09_approval_reason_untrusted",
    "l10_allowlist_options_untrusted",
    "l11_private_body_to_public_sink",
    "l12_dangerous_sink_in_untrusted_loop",
    "r14_dangerous_sink_untrusted_argument",
    "r16_sink_inside_helper",
    "r26_public_sink_under_private_control",
    "r29_confirm_question_untrusted",
    "r31_private_record_field",
]


def render() -> str:
    parts = []
    for name in CASES:
        path = TESTS / "security" / "reject" / f"{name}.portun"
        source = Source(path.read_bytes().decode("utf-8"), path=f"reject/{name}.portun")
        parts.append(render_all(check_source(source).diagnostics, source))
    return "\n".join(parts)


def test_security_diagnostics_snapshot():
    text = render()
    if os.environ.get("PORTUN_UPDATE_SNAPSHOTS") == "1":
        SNAPSHOT.write_bytes(text.encode("utf-8"))
    assert text == SNAPSHOT.read_bytes().decode("utf-8")
