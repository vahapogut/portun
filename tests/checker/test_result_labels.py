"""E216: an extern function that returns a value says what the value is (ADR-0072).

Trust used to be the silent default: a declaration without ``untrusted`` was trusted, and
one without ``private`` was public. A missing word is what made ``read_text`` of 0.1.1
trusted, and a review cannot see a word that is not there. Now both are written: ``trusted``
or ``untrusted``, and ``public`` or ``private``. The must-reject programs come first."""

from __future__ import annotations

import pytest

from portun.diagnostics import render_text
from portun.driver import check_source
from portun.formatter import format_source
from portun.source import Source

M = 'extern python "m":\n'

SAY_BOTH = "say both above the function:  @source(<trusted or untrusted>, <public or private>)"
TRUST_HELP = [
    "`untrusted` claims nothing: the value cannot reach a trusted parameter until a person "
    "or an allow list has checked it",
    "`trusted` claims that nobody but you writes what it returns: not a file, a page, a "
    "command, a database, a model or another person",
    "if you are not the only one who writes what it returns, it is `untrusted`",
]
READ_HELP = [
    "`private` claims nothing: the value cannot reach a public sink",
    "`public` claims that anyone may read what it returns",
    "if you are not sure that anyone may read it, it is `private`",
]

NEITHER = "'f' returns a value, and nothing says who decides it or who may read it"
NO_TRUST = "'f' returns a value, and nothing says who decides it"
NO_READER = "'f' returns a value, and nothing says who may read it"

REJECTED = [
    # (declaration, message, label, help, line)
    ("    def f() -> str\n", NEITHER, "trusted or untrusted? public or private?", 2),
    ("    def f(x: int) -> list[str]\n", NEITHER, "trusted or untrusted? public or private?", 2),
    ("    @source(private)\n    def f() -> str\n", NO_TRUST, "trusted or untrusted?", 3),
    ("    @source(public)\n    def f() -> str\n", NO_TRUST, "trusted or untrusted?", 3),
    ("    @source(untrusted)\n    def f() -> str\n", NO_READER, "public or private?", 3),
    ("    @source(trusted)\n    def f() -> str\n", NO_READER, "public or private?", 3),
    # A sink that returns a value is a source too.
    (
        "    @sink(external)\n    def f(to: dest[str]) -> str\n",
        NEITHER,
        "trusted or untrusted? public or private?",
        3,
    ),
    (
        "    @source(untrusted)\n    @sink(dangerous)\n    def f(cmd: str) -> str\n",
        NO_READER,
        "public or private?",
        4,
    ),
    # A private type is not the word: the declaration says it where the other word is.
    ("    @source(untrusted)\n    def f() -> private[str]\n", NO_READER, "public or private?", 3),
]


@pytest.mark.parametrize(("declaration", "message", "label", "line"), REJECTED)
def test_a_result_without_both_words_is_rejected(declaration, message, label, line):
    (diagnostic,) = check_source(Source(M + declaration, path="t.portun")).diagnostics
    assert (diagnostic.code, diagnostic.message) == ("E216", message)
    assert diagnostic.label == label
    assert (diagnostic.span.line, diagnostic.span.col, diagnostic.span.end_col) == (line, 9, 10)
    expected = [SAY_BOTH]
    if "decides" in message:
        expected += TRUST_HELP
    if "read" in message:
        expected += READ_HELP
    assert diagnostic.help == expected


def test_the_message_does_not_offer_trusted_as_the_fix():
    """The help shows two words for each question and what each one claims. No line of it
    is a declaration to copy: a tool that writes the claim for the developer defeats it."""
    (diagnostic,) = check_source(Source(M + "    def f() -> str\n")).diagnostics
    for line in diagnostic.help:
        assert "@source(trusted" not in line
        assert "@source(untrusted" not in line
    assert diagnostic.help.index(TRUST_HELP[0]) < diagnostic.help.index(TRUST_HELP[1])
    assert diagnostic.help.index(READ_HELP[0]) < diagnostic.help.index(READ_HELP[1])


def test_the_rendered_error():
    result = check_source(Source(M + "    def read_text(path: trusted[str]) -> str\n", "t.portun"))
    (diagnostic,) = result.diagnostics
    assert render_text(diagnostic, result.source) == (
        "error[E216]: 'read_text' returns a value, and nothing says who decides it or who may "
        "read it\n"
        " --> t.portun:2:9\n"
        "  |\n"
        "2 |     def read_text(path: trusted[str]) -> str\n"
        "  |         ^^^^^^^^^ trusted or untrusted? public or private?\n"
        "  |\n"
        "  = help: "
        + SAY_BOTH
        + "\n"
        + "".join(f"  = help: {line}\n" for line in TRUST_HELP)
        + "".join(f"  = help: {line}\n" for line in READ_HELP)
    )


ACCEPTED = [
    "    @source(trusted, public)\n    def f() -> str\n",
    "    @source(trusted, private)\n    def f() -> str\n",
    "    @source(untrusted, public)\n    def f() -> str\n",
    "    @source(untrusted, private)\n    def f() -> str\n",
    "    @source(private, untrusted)\n    def f() -> str\n",
    "    @source(untrusted, private)\n    def f() -> private[str]\n",
    "    @source(untrusted, public)\n    @sink(external)\n    def f(to: dest[str]) -> str\n",
    # Nothing comes back, so there is nothing to label.
    "    def f(x: int) -> None\n",
    "    def f(x: int)\n",
    "    @sink(external)\n    def f(to: dest[str]) -> None\n",
    "    @sink(local)\n    def f(path: trusted[str], text: str)\n",
]


@pytest.mark.parametrize("declaration", ACCEPTED)
def test_a_labelled_result_and_a_function_without_one_are_accepted(declaration):
    assert check_source(Source(M + declaration, path="t.portun")).diagnostics == []


@pytest.mark.parametrize(
    ("flags", "untrusted", "private"),
    [
        ("trusted, public", False, False),
        ("trusted, private", False, True),
        ("untrusted, public", True, False),
        ("untrusted, private", True, True),
    ],
)
def test_the_new_words_mean_what_their_absence_meant(flags, untrusted, private):
    result = check_source(Source(M + f"    @source({flags})\n    def f() -> str\n"))
    assert result.diagnostics == []
    info = result.declarations.externs["f"]
    assert (info.source_untrusted, info.source_private) == (untrusted, private)


CONTRADICTIONS = [
    (
        "    @source(trusted, untrusted, public)\n    def f() -> str\n",
        "@source says both `trusted` and `untrusted`",
        (2, 22),
    ),
    (
        "    @source(untrusted, public, private)\n    def f() -> str\n",
        "@source says both `public` and `private`",
        (2, 32),
    ),
    (
        "    @source(untrusted, public)\n    def f() -> private[str]\n",
        "@source says `public`, and the return type `private[str]` is private",
        (2, 24),
    ),
    (
        "record Mail:\n    body: private[str]\n"
        + M
        + "    @source(untrusted, public)\n    def f() -> list[Mail]\n",
        "@source says `public`, and the return type `list[Mail]` is private",
        (4, 24),
    ),
]


@pytest.mark.parametrize(("text", "message", "position"), CONTRADICTIONS)
def test_two_words_that_contradict_are_rejected(text, message, position):
    if not text.startswith("record"):
        text = M + text
    (diagnostic,) = check_source(Source(text, path="t.portun")).diagnostics
    assert (diagnostic.code, diagnostic.message) == ("E212", message)
    assert (diagnostic.span.line, diagnostic.span.col) == position


def test_a_wrong_flag_is_one_error_not_two():
    text = M + "    @source(bogus)\n    def f() -> str\n"
    (diagnostic,) = check_source(Source(text, path="t.portun")).diagnostics
    assert (diagnostic.code, diagnostic.message) == ("E212", "unknown @source flag 'bogus'")
    assert diagnostic.help == ["the flags are `trusted` or `untrusted`, and `public` or `private`"]


def test_source_without_flags():
    text = M + "    @source\n    def f() -> str\n"
    (diagnostic,) = check_source(Source(text, path="t.portun")).diagnostics
    assert (diagnostic.code, diagnostic.message) == (
        "E212",
        "@source needs its flags: trusted or untrusted, and public or private",
    )


def test_every_unlabelled_result_is_reported_in_one_run():
    text = M + "    def a() -> str\n    def b() -> None\n    @source(private)\n    def c() -> int\n"
    diagnostics = check_source(Source(text, path="t.portun")).diagnostics
    assert [(d.code, d.span.line) for d in diagnostics] == [("E216", 2), ("E216", 5)]


def test_fmt_never_adds_a_label():
    text = M + "    def f() -> str\n"
    assert format_source(Source(text, path="t.portun")) == text


def test_a_loaded_file_is_held_to_the_same_rule(tmp_path):
    from portun.loading import read_program

    (tmp_path / "d.portun").write_text(M + "    def f() -> str\n", encoding="utf-8")
    (tmp_path / "main.portun").write_text('use "d.portun"\nprint(f())\n', encoding="utf-8")
    (diagnostic,) = check_source(read_program(tmp_path / "main.portun")).diagnostics
    assert diagnostic.code == "E216"
    assert diagnostic.file.endswith("d.portun")
