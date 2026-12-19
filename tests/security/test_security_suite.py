"""The static security suite (SPEC §6.6, Phase 2 acceptance).

``reject/*.portun`` must be rejected. Every expected diagnostic is marked on its line with a
comment such as ``# expect: S001`` (several codes are separated by commas), and the checker
must report exactly those codes on exactly those lines. ``l01``-``l13`` are the 13 laundering
attempts listed in §6.6. ``accept/*.portun`` are useful programs that must pass unchanged.
``p*`` cases go through Python objects of a pure test module (§8.2).
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import pytest

from portun.allowlists import in_memory
from portun.driver import check_source
from portun.source import Source

HERE = Path(__file__).parent
REJECT = sorted((HERE / "reject").glob("*.portun"))
ACCEPT = sorted((HERE / "accept").glob("*.portun"))
EXPECT = re.compile(r"#\s*expect:\s*([A-Z0-9, ]+)$")
PURE = ("portun_test_labels",)
"""The pure module some programs import (tests/bridge/pylib)."""
ALLOWLISTS = in_memory({"contacts": ["alice@example.com", "bob@example.com"]})
"""The named lists of ``[allowlists]`` that some programs read (ADR-0090)."""


def expected(source: Source) -> Counter[tuple[str, int]]:
    found: Counter[tuple[str, int]] = Counter()
    for line in range(1, source.line_count + 1):
        match = EXPECT.search(source.line_text(line))
        if match:
            for code in match.group(1).split(","):
                found[(code.strip(), line)] += 1
    return found


def test_suite_size_meets_the_phase_2_acceptance_criteria():
    assert len(REJECT) >= 25
    assert len(ACCEPT) >= 15
    laundering = [p for p in REJECT if re.match(r"l\d\d_", p.name)]
    assert [p.name[:3] for p in laundering] == [f"l{i:02}" for i in range(1, 14)]


@pytest.mark.parametrize("path", REJECT, ids=lambda p: p.stem)
def test_rejected(path: Path):
    source = Source.from_file(path)
    want = expected(source)
    assert want, "a reject case needs at least one `# expect:` marker"
    result = check_source(source, pure_modules=PURE, allowlists=ALLOWLISTS)
    got = Counter((d.code, d.span.line) for d in result.diagnostics)
    assert got == want, "\n".join(d.message for d in result.diagnostics)


@pytest.mark.parametrize("path", ACCEPT, ids=lambda p: p.stem)
def test_accepted(path: Path):
    result = check_source(Source.from_file(path), pure_modules=PURE, allowlists=ALLOWLISTS)
    assert [(d.code, d.span.line, d.message) for d in result.diagnostics] == []
