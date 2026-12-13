"""Text rendering of diagnostics (SPEC §9) and source handling."""

from __future__ import annotations

import pytest

from portun.diagnostics import Diagnostic, render_text
from portun.source import Source, Span

NAIVE_LINE = (
    '        send_email(req.sender, "Your invoice", f"Invoice {req.invoice_id} is attached.")'
)


def test_renders_rust_style_snippet_with_label_notes_and_help():
    source = Source("\n" * 27 + NAIVE_LINE + "\n", path="examples/invoice_agent/naive.portun")
    diag = Diagnostic(
        code="S001",
        message="untrusted value reaches a trusted parameter",
        file=source.path,
        span=Span(28, 20, 28, 30),
        label="parameter `to: dest[str]` requires a trusted value",
        help=["check it against a trusted list:  allowlist.match(req.sender, contacts)"],
    )
    assert render_text(diag, source) == (
        "error[S001]: untrusted value reaches a trusted parameter\n"
        "  --> examples/invoice_agent/naive.portun:28:20\n"
        "   |\n"
        f"28 | {NAIVE_LINE}\n"
        "   |                    ^^^^^^^^^^ parameter `to: dest[str]` requires a trusted value\n"
        "   |\n"
        "   = help: check it against a trusted list:  allowlist.match(req.sender, contacts)\n"
    )


def test_single_digit_line_uses_narrow_gutter_and_no_trailing_pipe_without_notes():
    source = Source("x = 1\nif x > 1\n    pass\n", path="t.portun")
    diag = Diagnostic(
        code="E110",
        message="expected ':' after if condition",
        file=source.path,
        span=Span(2, 9, 2, 10),
        label="expected ':'",
    )
    assert render_text(diag, source) == (
        "error[E110]: expected ':' after if condition\n"
        " --> t.portun:2:9\n"
        "  |\n"
        "2 | if x > 1\n"
        "  |         ^ expected ':'\n"
    )


def test_multi_line_span_underlines_to_end_of_first_line():
    source = Source("call(1,\n     2)\n", path="t.portun")
    diag = Diagnostic(code="R303", message="m", file=source.path, span=Span(1, 1, 2, 8))
    assert render_text(diag, source).splitlines()[4] == "  | ^^^^^^^"


def test_notes_are_rendered_before_help():
    source = Source("x\n", path="t.portun")
    diag = Diagnostic(
        code="R302",
        message="name 'x' is not defined",
        file=source.path,
        span=Span(1, 1, 1, 2),
        notes=["in `f` (called at line 3)"],
        help=["define it first"],
    )
    assert render_text(diag, source).splitlines()[-2:] == [
        "  = note: in `f` (called at line 3)",
        "  = help: define it first",
    ]


def test_unknown_error_code_is_rejected():
    with pytest.raises(ValueError, match="unknown diagnostic code"):
        Diagnostic(code="X999", message="m", file="f", span=Span(1, 1, 1, 2))


def test_source_normalizes_line_endings_and_uses_forward_slashes():
    source = Source("a\r\nb\rc\n", path="dir\\sub\\file.portun")
    assert source.text == "a\nb\nc\n"
    assert source.line_text(2) == "b"
    assert source.path == "dir/sub/file.portun"


def test_source_from_file_strips_utf8_bom(tmp_path):
    path = tmp_path / "bom.portun"
    path.write_bytes(b"\xef\xbb\xbfprint(1)\n")
    assert Source.from_file(path).text == "print(1)\n"
