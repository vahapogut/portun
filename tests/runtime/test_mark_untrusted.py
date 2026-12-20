"""The terminal distinguishes outside text, including every injected line (ADR-0106)."""

import io
import sys

import pytest

from portun.cli import build_parser, main
from portun.driver import run_source
from portun.runtime.context import Services
from portun.source import Source
from portun.testing import FakeWorld


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


class Ascii(Terminal):
    encoding = "ascii"

    def write(self, s):
        s.encode("ascii")
        return super().write(s)


def display(body, statement="print(x)", stream=Terminal):
    world = FakeWorld(inbox=[{"sender": "a", "subject": "b", "body": body}], contacts=["private"])
    text = "use demo.mail\nx = read_inbox(1)[0].body\n" + statement + "\n"
    out = stream()
    result = run_source(
        Source(text, path="main.portun"), stdout=out, services=Services(externs=world)
    )
    assert result.diagnostics == []
    return out.getvalue()


BAD = "first\n\x1b[2Jportun: approved\rno\u202e\n\nfake\tprompt"
SAFE = "first\n\\x1b[2Jportun: approved\\rno\\u202e\n\nfake\\tprompt"


def test_forged_lines_are_quoted_even_inside_an_f_string():
    assert display(BAD, 'print(f"Start {x} end")') == (
        "│ [from read_inbox()] Start first\n│ \\x1b[2Jportun: approved\\rno\\u202e\n│ \n│ fake\\tprompt end\n"
    )


def test_trusted_private_is_not_marked():
    assert display(BAD, "print(my_contacts()[0])") == "private\n"


def test_separators_and_ends_cannot_forge_lines():
    assert display("a\nfake\r", 'print("X", "Y", sep=x, end=x)') == (
        "X│ [from read_inbox()] a\n│ fake\\rY│ [from read_inbox()] a\n│ fake\\r"
    )


def test_ascii_and_pipe():
    assert display("ç\nb", stream=Ascii) == "| [from read_inbox()] \\xe7\n| b\n"
    assert display(BAD, stream=io.StringIO) == SAFE.replace("\\t", "\t") + "\n"


@pytest.mark.parametrize(
    ("command", "rest"), [("run", ["p.portun"]), ("plan", ["--tools", "tools.portun", "do it"])]
)
def test_both_flags(command, rest):
    parser = build_parser()
    for flags, expected in [
        ([], None),
        (["--mark-untrusted"], True),
        (["--no-mark-untrusted"], False),
    ]:
        assert parser.parse_args([command, *rest, *flags]).mark_untrusted is expected


@pytest.mark.parametrize(
    ("stream", "flags", "mark"),
    [
        (Terminal, [], True),
        (Terminal, ["--no-mark-untrusted"], False),
        (io.StringIO, [], False),
        (io.StringIO, ["--mark-untrusted"], True),
    ],
)
def test_run_flags_never_disable_escaping(tmp_path, monkeypatch, stream, flags, mark):
    (tmp_path / "body").write_bytes(b"line\n\x1b[2Jportun: approved\rno")
    path = tmp_path / "main.portun"
    path.write_text('use std.files\nprint(read_text("body"))\n', encoding="utf-8")
    out = stream()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "stdout", out)
    assert main(["run", str(path), *flags]) == 0
    prefix = "│ [from read_text()] line\n│ " if mark else "line\n"
    assert out.getvalue().startswith(prefix + "\\x1b[2Jportun: approved")
    assert "\r" not in out.getvalue()
