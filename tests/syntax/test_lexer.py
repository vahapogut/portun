"""Lexer: tokens, precise positions, INDENT/DEDENT, strings, f-strings and lexical errors."""

from __future__ import annotations

import pytest

from portun.errors import PortunSyntaxError
from portun.lexer import FStringField, FStringText, TokenKind, tokenize
from portun.source import Source, Span

K = TokenKind


def lex(text: str):
    return tokenize(Source(text, path="t.portun"))


def kinds(text: str) -> list[TokenKind]:
    return [t.kind for t in lex(text)]


def lex_error(text: str):
    with pytest.raises(PortunSyntaxError) as info:
        lex(text)
    return info.value.diagnostic


def test_simple_statement_tokens():
    toks = lex("x = 1 + 2.5\n")
    assert [(t.kind, t.text) for t in toks] == [
        (K.NAME, "x"),
        (K.OP, "="),
        (K.NUMBER, "1"),
        (K.OP, "+"),
        (K.NUMBER, "2.5"),
        (K.NEWLINE, "\n"),
        (K.EOF, ""),
    ]
    assert toks[2].value == 1
    assert toks[4].value == 2.5


def test_positions_are_one_based_with_exclusive_end():
    toks = lex("foo = bar\n")
    assert toks[0].span == Span(1, 1, 1, 4)
    assert toks[1].span == Span(1, 5, 1, 6)
    assert toks[2].span == Span(1, 7, 1, 10)


def test_indent_and_dedent_tokens():
    assert kinds("if x:\n    y\n    if z:\n        w\nv\n") == [
        K.NAME, K.NAME, K.OP, K.NEWLINE,
        K.INDENT, K.NAME, K.NEWLINE,
        K.NAME, K.NAME, K.OP, K.NEWLINE,
        K.INDENT, K.NAME, K.NEWLINE,
        K.DEDENT, K.DEDENT, K.NAME, K.NEWLINE,
        K.EOF,
    ]  # fmt: skip


def test_dedents_are_closed_at_end_of_file():
    assert kinds("if x:\n    if y:\n        z")[-4:] == [K.NEWLINE, K.DEDENT, K.DEDENT, K.EOF]


def test_blank_lines_and_comments_do_not_change_indentation():
    assert kinds("if x:\n\n    # note\n    y  # trailing\n\n") == [
        K.NAME, K.NAME, K.OP, K.NEWLINE, K.INDENT, K.NAME, K.NEWLINE, K.DEDENT, K.EOF,
    ]  # fmt: skip


def test_newlines_inside_brackets_are_ignored():
    assert kinds("f(1,\n  2)\n") == [
        K.NAME, K.OP, K.NUMBER, K.OP, K.NUMBER, K.OP, K.NEWLINE, K.EOF,
    ]  # fmt: skip


def test_backslash_joins_lines():
    assert kinds("x = 1 + \\\n    2\n") == [
        K.NAME, K.OP, K.NUMBER, K.OP, K.NUMBER, K.NEWLINE, K.EOF,
    ]  # fmt: skip


def test_string_escapes_are_decoded():
    (tok, *_) = lex(r'"a\n\t\\\"\x41\u00e9\'"' + "\n")
    assert tok.kind is K.STRING
    assert tok.value == "a\n\t\\\"A\u00e9'"


def test_raw_strings_keep_backslashes():
    (tok, *_) = lex(r'r"\d+\n"' + "\n")
    assert tok.value == "\\d+\\n"


def test_triple_quoted_string_spans_lines():
    toks = lex('s = """one\ntwo"""\nx\n')
    assert toks[2].value == "one\ntwo"
    assert toks[2].span == Span(1, 5, 2, 7)
    assert toks[4].span == Span(3, 1, 3, 2)


def test_fstring_parts_and_field_positions():
    (tok, *_) = lex('f"Hi {name}!"\n')
    assert tok.kind is K.FSTRING
    text1, field, text2 = tok.value
    assert text1 == FStringText("Hi ")
    assert isinstance(field, FStringField)
    assert (field.source, field.line, field.col) == ("name", 1, 7)
    assert text2 == FStringText("!")


def test_fstring_conversion_spec_and_doubled_braces():
    (tok, *_) = lex('f"{{{x!r:>5}}}"\n')
    open_brace, field, close_brace = tok.value
    assert open_brace == FStringText("{")
    assert (field.source, field.conversion, field.spec) == ("x", "r", ">5")
    assert close_brace == FStringText("}")


def test_fstring_field_may_contain_strings_and_brackets():
    (tok, *_) = lex("f\"{d['k']} {f(1, [2])}\"\n")
    fields = [p.source for p in tok.value if isinstance(p, FStringField)]
    assert fields == ["d['k']", "f(1, [2])"]


@pytest.mark.parametrize(
    ("text", "value"),
    [
        *[("42", 42), ("1_000", 1000), ("0x1F", 31), ("0b101", 5), ("0o17", 15), ("0", 0)],
        *[("3.25", 3.25), (".5", 0.5), ("1e3", 1000.0), ("2.5E-1", 0.25), ("1.", 1.0)],
    ],
)
def test_number_literals(text: str, value: float):
    (tok, *_) = lex(text + "\n")
    assert tok.kind is K.NUMBER
    assert tok.value == value
    assert type(tok.value) is type(value)


def test_multi_character_operators_use_longest_match():
    ops = [t.text for t in lex("a ** b // c == d != e <= f >= g += 1 -> h ...\n") if t.kind is K.OP]
    assert ops == ["**", "//", "==", "!=", "<=", ">=", "+=", "->", "..."]


def test_keywords_are_name_tokens():
    toks = lex("if not x:\n    pass\n")
    assert [(t.kind, t.text) for t in toks[:3]] == [(K.NAME, "if"), (K.NAME, "not"), (K.NAME, "x")]


def test_missing_final_newline_still_ends_the_line():
    assert kinds("x") == [K.NAME, K.NEWLINE, K.EOF]


# ------------------------------------------------------------------ lexical errors


def test_error_invalid_character():
    diag = lex_error("x = 5 $ 3\n")
    assert (diag.code, diag.message) == ("E101", "invalid character '$' (U+0024)")
    assert diag.span == Span(1, 7, 1, 8)


def test_error_unterminated_string():
    diag = lex_error('name = "Ada\nprint(name)\n')
    assert (diag.code, diag.message) == ("E102", "unterminated string literal")
    assert diag.span == Span(1, 8, 1, 12)


def test_error_unterminated_triple_quoted_string():
    diag = lex_error('s = """never closed\n')
    assert (diag.code, diag.message) == ("E102", "unterminated triple-quoted string literal")


def test_error_invalid_escape_sequence():
    diag = lex_error(r'p = "\d+"' + "\n")
    assert (diag.code, diag.message) == ("E103", "invalid escape sequence '\\d'")
    assert diag.span == Span(1, 6, 1, 8)
    assert diag.help == ["write '\\\\d' for a backslash, or use a raw string: r\"...\""]


def test_error_tab_in_indentation():
    diag = lex_error("if x:\n\ty\n")
    assert (diag.code, diag.message) == ("E105", "indentation contains a tab; use spaces")


def test_error_unindent_does_not_match():
    diag = lex_error("if x:\n    y\n  z\n")
    assert (diag.code, diag.message) == (
        "E105",
        "unindent does not match any outer indentation level",
    )
    assert diag.span.line == 3


def test_error_leading_zero_in_integer():
    diag = lex_error("x = 007\n")
    assert (diag.code, diag.message) == (
        "E104",
        "leading zeros in decimal integer literals are not permitted",
    )


def test_error_integer_literal_with_too_many_digits():
    """Python refuses to convert more than 4300 decimal digits; that is E104, not a crash."""
    diag = lex_error("x = " + "9" * 5000 + "\n")
    assert (diag.code, diag.message, diag.help) == (
        "E104",
        "integer literal has too many digits (at most 4300)",
        ["compute large numbers instead, for example 10 ** 5000"],
    )
    assert diag.span == Span(1, 5, 1, 5005)


def test_hexadecimal_literals_have_no_digit_limit():
    (token, *_) = [t for t in lex("x = 0x" + "f" * 5000 + "\n") if t.kind is TokenKind.NUMBER]
    assert token.value == 16**5000 - 1


def test_error_number_followed_by_letters():
    diag = lex_error("x = 12abc\n")
    assert (diag.code, diag.message) == ("E104", "invalid number literal '12abc'")


def test_error_mismatched_brackets():
    diag = lex_error("print(len([1, 2)\n")
    assert (diag.code, diag.message) == ("E106", "closing ')' does not match opening '['")


def test_error_unmatched_closing_bracket():
    diag = lex_error("x = 1)\n")
    assert (diag.code, diag.message) == ("E106", "unmatched ')'")
    assert diag.span == Span(1, 6, 1, 7)


def test_error_open_bracket_at_end_of_file():
    diag = lex_error("total = sum([1, 2, 3]\n")
    assert (diag.code, diag.message) == ("E106", "'(' was never closed")
    assert diag.span == Span(1, 12, 1, 13)


def test_error_fstring_empty_expression():
    diag = lex_error('f"value: {}"\n')
    assert (diag.code, diag.message) == ("E115", "f-string: empty expression not allowed")


def test_error_fstring_single_closing_brace():
    diag = lex_error('f"oops }"\n')
    assert (diag.code, diag.message) == ("E115", "f-string: single '}' is not allowed")


def test_error_bytes_literal_not_supported():
    diag = lex_error('data = b"raw"\n')
    assert (diag.code, diag.message) == ("E113", "bytes literals are not supported in Portun")
