"""`portun fmt`: the formatter (ADR-0063). It changes layout only, never meaning."""

from __future__ import annotations

import random
import re
from pathlib import Path

import pytest

from portun.errors import PortunSyntaxError
from portun.formatter import format_source, same_program
from portun.lexer import Lexer
from portun.lexer import TokenKind as T
from portun.source import Source

ROOT = Path(__file__).resolve().parent.parent
PROGRAMS = sorted(
    p
    for folder in ("examples", "tests/security", "tests/attacks", "defs", "src/portun/defs")
    if (ROOT / folder).is_dir()
    for p in (ROOT / folder).rglob("*.portun")
)


def fmt(text: str) -> str:
    return format_source(Source(text, path="t.portun"))


SPACING = [
    ("x=1+2*3\n", "x = 1 + 2 * 3\n"),
    ("f( a , b )\n", "f(a, b)\n"),
    ("d={'a':1,'b' :[1,2]}\n", "d = {'a': 1, 'b': [1, 2]}\n"),
    ("y = xs[ 1 : 2 ] + xs[::2] + xs[i+1:]\n", "y = xs[1:2] + xs[::2] + xs[i + 1:]\n"),
    ("def f(a,b = 1,c:int=2)->int:\n    return a\n", "def f(a, b=1, c: int = 2) -> int:\n    return a\n"),
    ("print(- x , not(y), -(1), x if-y else +z)\n", "print(-x, not (y), -(1), x if -y else +z)\n"),
    ("x = y**-1 - -2\n", "x = y ** -1 - -2\n"),
    ("a = b . c ( d ) [ 0 ]\n", "a = b.c(d)[0]\n"),
    ("a=1;b=2\n", "a = 1; b = 2\n"),
    ("t = (1 ,)\nu = ( )\n", "t = (1,)\nu = ()\n"),
    ("ok = a is not None and b not in c\n", "ok = a is not None and b not in c\n"),
    ("s = 'a  b'   'c'\n", "s = 'a  b' 'c'\n"),
    ("v = f(x = 1, y = -2)\n", "v = f(x=1, y=-2)\n"),
    ("w = [x*2 for x in xs if x>1]\n", "w = [x * 2 for x in xs if x > 1]\n"),
    ("if x : pass\n", "if x: pass\n"),
    ("r = 1 .real\n", "r = 1 .real\n"),
]  # fmt: skip


@pytest.mark.parametrize(("text", "formatted"), SPACING)
def test_spaces_between_tokens(text: str, formatted: str):
    assert fmt(text) == formatted


def test_decorators_records_and_externs():
    text = (
        "record  Email :\n  sender : str\n\n"
        'extern python "portun_demo.mail":\n'
        "  @source( untrusted , private )\n"
        "  def read_inbox(limit:int)->list[ Email ]\n"
    )
    assert fmt(text) == (
        "record Email:\n    sender: str\n\n"
        'extern python "portun_demo.mail":\n'
        "    @source(untrusted, private)\n"
        "    def read_inbox(limit: int) -> list[Email]\n"
    )


def test_indentation_becomes_four_spaces_per_level():
    text = "if x:\n  y = 1\n  if y:\n        z = 2\nelse:\n w = 3\n"
    assert fmt(text) == "if x:\n    y = 1\n    if y:\n        z = 2\nelse:\n    w = 3\n"


def test_comments_are_kept_and_follow_their_block():
    text = (
        "# header\n"
        "def f():\n"
        "  # inside\n"
        "  x = 1 # note\n"
        "  #no space after the hash\n"
        "  return x    #   spaced\n"
        "# after\n"
    )
    assert fmt(text) == (
        "# header\n"
        "def f():\n"
        "    # inside\n"
        "    x = 1  # note\n"
        "    #no space after the hash\n"
        "    return x  #   spaced\n"
        "# after\n"
    )


def test_a_comment_at_the_end_of_a_block_stays_in_the_block():
    text = "if x:\n  y = 1\n  # still inside\n\n# outside\nz = 2\n"
    assert fmt(text) == "if x:\n    y = 1\n    # still inside\n\n# outside\nz = 2\n"


def test_a_blank_line_after_a_leading_comment_in_a_block_is_kept():
    text = "def f():\n    # first\n\n    x = 1\n"
    assert fmt(text) == text


def test_blank_lines():
    text = "\n\nx = 1\n\n\n\n\ny = 2\ndef f():\n\n    a = 1\n\n\n\n    return a\n\n\n"
    assert fmt(text) == "x = 1\n\n\ny = 2\ndef f():\n    a = 1\n\n    return a\n"


def test_a_final_newline_is_added_and_trailing_spaces_removed():
    assert fmt("x = 1   \ny = 2") == "x = 1\ny = 2\n"


def test_an_empty_file_stays_empty():
    assert fmt("") == ""
    assert fmt("\n\n") == ""


def test_a_file_of_comments():
    assert fmt("# one\n\n\n\n# two   \n") == "# one\n\n\n# two\n"


def test_continuation_lines_keep_their_relative_indentation():
    text = "if x:\n  items = [\n      1,  # one\n\n      # two\n      2,\n  ]\n"
    assert fmt(text) == (
        "if x:\n    items = [\n        1,  # one\n        # two\n        2,\n    ]\n"
    )


def test_backslash_continuations_are_kept():
    assert fmt("x = 1 + \\\n    2\n") == "x = 1 + \\\n    2\n"


def test_strings_are_never_changed():
    text = 's = """first\n   keep   this  \n"""\nt = f"{x:>4}"  \nu = r\'\\d\'\n'
    assert fmt(text) == 's = """first\n   keep   this  \n"""\nt = f"{x:>4}"\nu = r\'\\d\'\n'


def test_crlf_line_endings_become_lf():
    assert fmt("x=1\r\ny=2\r\n") == "x = 1\ny = 2\n"


def test_a_syntax_error_is_reported_not_formatted():
    with pytest.raises(PortunSyntaxError):
        fmt("x = (1,\n")


@pytest.mark.parametrize("path", PROGRAMS, ids=lambda p: str(p.relative_to(ROOT)))
def test_every_shipped_program_keeps_its_meaning_and_is_stable(path: Path):
    source = Source.from_file(path)
    once = format_source(source)
    assert same_program(source, Source(once, path=source.path))
    assert format_source(Source(once, path=source.path)) == once


@pytest.mark.parametrize(
    "path",
    sorted((ROOT / "examples").rglob("*.portun")),
    ids=lambda p: str(p.relative_to(ROOT)),
)
def test_the_examples_are_formatted(path: Path):
    source = Source.from_file(path)
    assert format_source(source) == source.text


def respace(source: Source, rng: random.Random) -> str:
    """The same tokens, comments and line breaks, with random spaces between tokens on a line."""
    starts = [0] + [m.end() for m in re.finditer("\n", source.text)]
    tokens = [
        t for t in Lexer(source).tokens() if t.kind not in (T.NEWLINE, T.INDENT, T.DEDENT, T.EOF)
    ]
    out: list[str] = []
    end = 0
    previous = None
    for tok in tokens:
        start = starts[tok.span.line - 1] + tok.span.col - 1
        if previous is not None and previous.span.end_line == tok.span.line:
            word = re.compile(r"[\w'\"]")
            glued = word.match(previous.text[-1:] or " ") and word.match(tok.text[:1] or " ")
            number_dot = previous.kind is T.NUMBER and tok.text == "."
            out.append(" " * rng.randint(1 if glued or number_dot else 0, 3))
        else:
            out.append(source.text[end:start])
        end = starts[tok.span.end_line - 1] + tok.span.end_col - 1
        out.append(source.text[start:end])
        previous = tok
    out.append(source.text[end:])
    return "".join(out)


@pytest.mark.parametrize("path", PROGRAMS, ids=lambda p: str(p.relative_to(ROOT)))
def test_spaces_between_tokens_do_not_change_the_result(path: Path):
    source = Source.from_file(path)
    expected = format_source(source)
    rng = random.Random(str(path.relative_to(ROOT)))  # noqa: S311 - reproducible test inputs
    for _ in range(3):
        changed = Source(respace(source, rng), path=source.path)
        assert same_program(source, changed)
        assert format_source(changed) == expected
