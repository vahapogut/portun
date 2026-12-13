"""Every ```portun block in the docs runs, and its output or error matches the next block.

A ```portun block must be followed by an ```output block (the program's exact output) or an
```error block (the exact diagnostics, rendered for a file named ``example.portun``).
"""

from __future__ import annotations

import io
import re
from pathlib import Path

import pytest

from portun.diagnostics import render_all
from portun.driver import run_source
from portun.source import Source

DOCS = Path(__file__).resolve().parents[2] / "docs"
DOC_FILES = [DOCS / "value-semantics.md"]

FENCE = re.compile(r"^```(\w+)\n(.*?)^```\n", re.DOTALL | re.MULTILINE)


def examples() -> list[tuple[str, str, str, str]]:
    cases = []
    for doc in DOC_FILES:
        text = doc.read_bytes().decode("utf-8")
        blocks = list(FENCE.finditer(text))
        for i, block in enumerate(blocks):
            if block.group(1) != "portun":
                continue
            line = text.count("\n", 0, block.start()) + 1
            kind, expected = (blocks[i + 1].groups()) if i + 1 < len(blocks) else ("", "")
            cases.append((f"{doc.name}:{line}", block.group(2), kind, expected))
    return cases


EXAMPLES = examples()


def test_docs_have_examples():
    assert len(EXAMPLES) >= 10


@pytest.mark.parametrize(
    ("where", "program", "kind", "expected"), EXAMPLES, ids=[e[0] for e in EXAMPLES]
)
def test_doc_example(where: str, program: str, kind: str, expected: str):
    assert kind in ("output", "error"), f"{where}: a portun block needs an output or error block"
    source = Source(program, path="example.portun")
    out = io.StringIO()
    result = run_source(source, stdout=out)
    if kind == "output":
        assert result.diagnostics == []
        assert out.getvalue() == expected
    else:
        assert out.getvalue() == ""
        assert render_all(result.diagnostics, source) == expected
