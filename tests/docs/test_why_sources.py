"""docs/why.md cites what it lists, and names the work closest to Portun.

The document places Portun next to other work on information flow for agents. Two papers
that are close to it were missing: "Language-Based Agent Control" (arXiv:2605.12863), where
a type checker refuses an agent's program before it runs, and "The LLMbda Calculus"
(arXiv:2602.20064), which proves noninterference for a calculus of agents. Without them the
section said that no existing approach refuses a program before it runs.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

WHY = Path(__file__).resolve().parents[2] / "docs" / "why.md"
CITED = re.compile(r"(?<![\w`])\[([A-Za-z][A-Za-z0-9-]*)\](?!\()")
LISTED = re.compile(r"^- \*\*\[([A-Za-z][A-Za-z0-9-]*)\]\*\*", re.MULTILINE)

CLOSE_WORK = {
    "LBAC": ("Language-Based Agent Control", "2605.12863"),
    "LLMbda": (
        "The LLMbda Calculus: AI Agents, Conversations, and Information Flow",
        "2602.20064",
    ),
}
"""The key of each work, its title and its arXiv identifier."""


def parts() -> tuple[str, str]:
    """The text of the document and its list of sources."""
    body, sources = WHY.read_bytes().decode("utf-8").split("\n## Sources\n")
    return body, sources


def section(number: int) -> str:
    body, _ = parts()
    return re.split(r"^## \d+\. ", body, flags=re.MULTILINE)[number]


def entries() -> dict[str, str]:
    """The text of every source, by its key."""
    _, sources = parts()
    found = re.split(r"^- \*\*\[", sources, flags=re.MULTILINE)[1:]
    return {entry.split("]", 1)[0]: " ".join(entry.split()) for entry in found}


def test_every_citation_has_a_source_and_every_source_is_cited():
    body, sources = parts()
    assert set(CITED.findall(body)) == set(LISTED.findall(sources))


def test_no_source_is_listed_twice():
    _, sources = parts()
    listed = LISTED.findall(sources)
    assert len(listed) == len(set(listed))


@pytest.mark.parametrize("key", list(CLOSE_WORK))
def test_the_close_work_is_listed_with_its_title_and_address(key: str):
    title, identifier = CLOSE_WORK[key]
    entry = entries()[key]
    assert f'"{title}"' in entry
    assert f"arXiv:{identifier}" in entry
    assert f"https://arxiv.org/abs/{identifier}" in entry


@pytest.mark.parametrize("key", list(CLOSE_WORK))
def test_the_close_work_is_discussed_where_the_approaches_are_compared(key: str):
    assert f"[{key}]" in section(4)


def test_the_comparison_does_not_say_that_nobody_else_checks_before_the_run():
    """[LBAC] refuses a program with a type checker before it runs, so the section cannot
    say that none of the other approaches does. It says what it has not reviewed."""
    text = " ".join(section(4).split())
    assert "None of these" not in text
    assert "does not claim to be the first" in text
    assert "not reviewed" in text


def test_the_sources_say_when_the_papers_were_read():
    _, sources = parts()
    assert "2026-12-16" in sources.split("\n- ")[0]
