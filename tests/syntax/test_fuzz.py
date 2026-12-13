"""Fuzzing the front end (SPEC Phase 7): any input either parses or ends with an E1xx error.

No input may crash the lexer or the parser with a Python exception. Programs that parse go on
through the whole check (resolver, declarations, label checker), which may report errors but
must not crash either. Three kinds of input: arbitrary text, sequences of Portun tokens, and
small edits of the shipped example programs.
"""

from __future__ import annotations

import os
from pathlib import Path

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from portun.driver import check_source
from portun.errors import PortunSyntaxError
from portun.lexer import KEYWORDS
from portun.parser import parse
from portun.source import Source

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = sorted(
    p.read_text(encoding="utf-8")
    for pattern in ("examples/**/*.portun", "defs/*.portun", "tests/security/**/*.portun")
    for p in ROOT.glob(pattern)
)

FUZZ = settings(
    # PORTUN_FUZZ_EXAMPLES=20000 for a longer run; failures are kept in .hypothesis/.
    max_examples=int(os.environ.get("PORTUN_FUZZ_EXAMPLES", "300")),
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)

WORDS = [
    *sorted(KEYWORDS),
    "x",
    "y",
    "f",
    "record",
    "extern",
    "python",
    "test",
    "trusted",
    "dest",
    "private",
    "llm",
    "human",
    "allowlist",
    "print",
    "@source",
    "@sink",
    "untrusted",
    "dangerous",
]
SYMBOLS = [
    *"()[]{}:,.;=+-*/%<>!@~&|^\\#'\"`$?",
    "**",
    "//",
    "==",
    "!=",
    "<=",
    ">=",
    "->",
    "+=",
    "-=",
    ":=",
    "...",
]
PIECES = [
    *WORDS,
    *SYMBOLS,
    "0",
    "1_000",
    "0x1F",
    "1.5e3",
    "1e",
    "08",
    '"text"',
    "'a\\nb'",
    '"\\q"',
    '"""doc"""',
    'f"{x}"',
    "f'{x!r:>{y}}'",
    'f"{',
    "f'}'",
    'b"x"',
    "\n",
    "\n    ",
    "\n        ",
    "\t",
    " ",
    "\r\n",
    "\\\n",
    "\x00",
    "é",
    "‮",
]

tokens = st.lists(st.sampled_from(PIECES), max_size=60).map(" ".join)
glued = st.lists(st.sampled_from(PIECES), max_size=60).map("".join)


def front_end(text: str) -> None:
    """The property: a syntax error is E1xx, and a parsed program checks without crashing."""
    source = Source(text, path="fuzz.portun")
    try:
        parse(source)
    except PortunSyntaxError as error:
        code = error.diagnostic.code
        if not code.startswith("E1"):
            raise AssertionError(f"syntax error with code {code}") from error
        return
    result = check_source(source, pure_modules=("json", "math", "re"))
    for diag in result.diagnostics:
        if diag.code[:1] not in ("E", "S"):
            raise AssertionError(f"unexpected diagnostic {diag.code}")


@FUZZ
@given(st.text(max_size=300))
def test_arbitrary_text(text: str):
    front_end(text)


@FUZZ
@given(tokens)
def test_token_sequences(text: str):
    front_end(text)


@FUZZ
@given(glued)
def test_glued_token_sequences(text: str):
    front_end(text)


@st.composite
def edited_examples(draw: st.DrawFn) -> str:
    text = draw(st.sampled_from(EXAMPLES))
    for _ in range(draw(st.integers(1, 4))):
        start = draw(st.integers(0, len(text)))
        end = draw(st.integers(start, min(len(text), start + 20)))
        insert = draw(st.sampled_from(["", *PIECES]))
        text = text[:start] + insert + text[end:]
    return text


@FUZZ
@given(edited_examples())
def test_edited_examples(text: str):
    front_end(text)


def test_the_examples_themselves_pass_the_property():
    assert len(EXAMPLES) > 20
    for text in EXAMPLES:
        front_end(text)
