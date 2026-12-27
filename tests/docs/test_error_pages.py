"""`docs/errors/<CODE>.md`: one page per diagnostic code (SPEC §9, Phase 6).

Every page explains the code, shows a bad example with the exact error, a fixed example, and
the reasoning. The code blocks themselves run in test_doc_examples.py.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from portun.diagnostics import ERROR_CODES

ERRORS = Path(__file__).resolve().parents[2] / "docs" / "errors"
FENCE = re.compile(r"^```(\w+)\n(.*?)^```\n", re.DOTALL | re.MULTILINE)
NOT_RUNNABLE = {"R315", "R319", "S028"}
"""Codes whose example cannot run here: a broken audit log file, a failing real model, a Python
that refuses audit hooks."""
PLAN_CODES = {"E222", "S022", "S023", "R321"}
"""Codes of generated plans (ADR-0084): the example is a tools file, a request and a plan."""


def page(code: str) -> str:
    return (ERRORS / f"{code}.md").read_bytes().decode("utf-8")


def section(text: str, heading: str) -> str:
    start = text.index(f"\n## {heading}\n")
    end = text.find("\n## ", start + 1)
    return text[start : end if end != -1 else len(text)]


def test_every_code_has_a_page_and_every_page_a_code():
    assert {p.stem for p in ERRORS.glob("*.md")} == set(ERROR_CODES)


def test_the_language_reference_lists_every_code_with_the_title_of_its_page():
    """Section 13 of docs/spec.md says "Every code": its table links each page once."""
    spec = (ERRORS.parent / "spec.md").read_bytes().decode("utf-8")
    table = section(spec, "13. Diagnostics")
    listed = dict(re.findall(r"\[`([ESR]\d{3})`\]\(errors/\1\.md\) \| ([^|]+?) (?=\|)", table))
    titles = {code: page(code).splitlines()[0].split(": ", 1)[1] for code in ERROR_CODES}
    assert listed == titles


@pytest.mark.parametrize("code", sorted(ERROR_CODES))
def test_error_page_structure(code: str):
    text = page(code)
    assert text.startswith(f"# {code}: {ERROR_CODES[code]}\n\n")
    assert "\r" not in text
    assert text.endswith("\n")
    assert not text.endswith("\n\n")
    assert re.findall(r"^## (.+)$", text, re.MULTILINE) == ["Example", "Fix", "Why"]
    intro = text.split("\n## ", 1)[0].split("\n\n", 1)[1].strip()
    assert intro, "the page needs an explanation before the example"
    assert section(text, "Why").split("\n", 3)[-1].strip(), "the page needs the reasoning"

    example = [kind for kind, _ in FENCE.findall(section(text, "Example"))]
    results = [body for kind, body in FENCE.findall(section(text, "Example")) if kind != "portun"]
    if code in NOT_RUNNABLE:
        assert "text" in example
    elif code in PLAN_CODES:
        assert example[:4] == ["portun", "request", "portun", "error"]
    else:
        assert example[:2] in (["portun", "error"], ["portun", "text"])
    assert any(f"error[{code}]" in body for body in results), "show the exact error"

    fix = [kind for kind, _ in FENCE.findall(section(text, "Fix"))]
    if code in PLAN_CODES:
        assert fix[:3] in (["request", "portun", "output"], ["request", "portun", "text"]), (
            "show a fixed plan"
        )
    elif code not in NOT_RUNNABLE:
        assert fix[:2] in (["portun", "output"], ["portun", "text"]), "show a fixed program"


@pytest.mark.parametrize("code", ["E225", "S026", "R324"])
def test_operator_diagnostic_with_its_configuration(code, tmp_path):
    from portun.config import load_config
    from portun.diagnostics import render_all
    from portun.driver import check_source, run_source
    from portun.runtime.context import Services
    from portun.source import Source

    _, config = FENCE.findall(page(code))[0]
    path = tmp_path / "portun.toml"
    path.write_text(config, encoding="utf-8")
    operator = load_config(path).operator
    (_, program), (_, diagnostic) = FENCE.findall(section(page(code), "Example"))
    source = Source(program, "example.portun")
    result = run_source(source, services=Services(operator=operator))
    assert render_all(result.diagnostics, source) == diagnostic
    _, fixed = FENCE.findall(section(page(code), "Fix"))[0]
    assert not check_source(Source(fixed), operator=operator).errors
