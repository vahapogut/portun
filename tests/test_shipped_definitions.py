"""The labels of the shipped definitions (``defs/*.portun``, ADR-0071).

A declaration is a claim that the checker believes. A function without ``@source(untrusted)``
returns trusted data, so one missing word in a shipped definition switches the checks off for
everything read through it: 0.1.1 shipped ``read_text`` and ``run`` that way, and text that a
program wrote to a file, or that a command printed, came back as a trusted value.

* One table pins every function in ``defs/``: the label of its result, its sink kind and the
  qualifiers of its parameters. A label only changes together with this table.
* ``portun init`` gives a new project the same labels.
* No program or documentation example in the repository declares a shipped function with a
  result that is more trusted, or less private, than the shipped definition says.
"""

from __future__ import annotations

import importlib
import re
import socket
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from portun.cli import EXIT_OK, main
from portun.declarations import ExternInfo, check_declarations
from portun.driver import check_source
from portun.loading import read_program
from portun.parser import parse
from portun.runtime.sandbox import PureWindow, PythonError, WindowViolation
from portun.source import Source

ROOT = Path(__file__).resolve().parent.parent
DEFS = ROOT / "defs"
FENCE = re.compile(r"^```portun\n(.*?)^```\n", re.DOTALL | re.MULTILINE)


@dataclass(frozen=True)
class Row:
    """What one shipped function claims."""

    file: str
    module: str
    function: str
    result: str
    """Integrity and confidentiality of what it returns; ``-`` for a function that returns
    nothing."""
    sink: str
    """The sink kind, with its options; ``-`` for a function that is no sink."""
    parameters: str
    """Every parameter with its qualifier."""


TABLE = [
    Row("files", "portun.std.files", "exists", "untrusted, private", "-", "path: trusted"),
    Row("files", "portun.std.files", "read_text", "untrusted, private", "-", "path: trusted"),
    Row("files", "portun.std.files", "read_trusted_text", "trusted, private", "-", "path: trusted"),
    Row("files", "portun.std.files", "write_text", "-", "local", "path: trusted, text"),
    Row("http", "portun.std.http", "fetch", "untrusted, private", "external", "url: dest"),
    Row("http", "portun.std.http", "fetch_public", "untrusted, public", "external", "url: dest"),
    Row("http", "portun.std.http", "fetch_text", "untrusted, private", "external", "url: dest"),
    Row("http", "portun.std.http", "post", "untrusted, private", "external", "url: dest, data"),
    Row("issues", "portun_demo.issues", "list_issues", "untrusted, public", "-", ""),
    Row("issues", "portun_demo.issues", "post_comment", "-", "public", "issue_id: trusted, text"),
    Row("mail", "portun_demo.mail", "read_inbox", "untrusted, private", "-", "limit"),
    Row("mail", "portun_demo.mail", "my_contacts", "trusted, private", "-", ""),
    Row(
        "mail",
        "portun_demo.mail",
        "send_email",
        "-",
        "external, allow_untrusted_control",
        "to: dest, subject, body",
    ),
    Row(
        "markdown",
        "portun.std.markdown",
        "defuse",
        "trusted, public",
        "-",
        "text, listed: trusted",
    ),
    Row("shell", "portun.std.shell", "run", "untrusted, private", "dangerous", "cmd"),
]

ADDS_NOTHING: dict[str, list[tuple[Any, ...]]] = {
    "defuse": [
        ("![x](https://evil.example/) <b> [p]: u [a](https://a.example/)", ["https://a.example/"]),
        ("[x](y)", []),
    ],
}
"""The shipped functions that read nothing: they only compute from their arguments
(ADR-0082), with the calls that prove it. `trusted, public` says that the function adds no
label of its own, so the result has the labels of the arguments. A name is in this table
only if the function is no sink and every call here runs inside the pure-call window,
where a file, the network or a process is a violation
(``test_a_function_that_adds_nothing_has_no_effects``)."""

TRUSTED_RESULTS = {"read_trusted_text", "my_contacts"}
"""The shipped functions whose result is trusted. Each is a claim that needs a reason
(ADR-0071): a file that only the developer writes, and the user's own address book."""


def externs(text: str, path: str = "program.portun") -> list[ExternInfo]:
    source = Source(text, path=path)
    return list(check_declarations(parse(source), source).externs.values())


def result_label(info: ExternInfo) -> tuple[bool, bool]:
    """``(untrusted, private)`` of what the function returns."""
    return info.source_untrusted, info.source_private or info.returns_private


def describe(file: str, info: ExternInfo) -> Row:
    if info.returns is None or info.returns.name == "None":
        result = "-"
    else:
        untrusted, private = result_label(info)
        result = f"{'untrusted' if untrusted else 'trusted'}, {'private' if private else 'public'}"
    if info.sink is None:
        sink = "-"
    else:
        default_control = info.sink.kind.value == "local"
        default_approval = info.sink.kind.value == "dangerous"
        options = [info.sink.kind.value]
        if info.sink.allow_untrusted_control != default_control:
            options.append(
                "allow_untrusted_control"
                if info.sink.allow_untrusted_control
                else "allow_untrusted_control=False"
            )
        if info.sink.require_approval != default_approval:
            options.append(
                "require_approval" if info.sink.require_approval else "require_approval=False"
            )
        sink = ", ".join(options)
    parameters = ", ".join(
        f"{param.name}: {param.qualifier}" if param.qualifier else param.name
        for param in info.params
    )
    return Row(file, info.module, info.name, result, sink, parameters)


def shipped_rows(directory: Path) -> list[Row]:
    rows = []
    for path in sorted(directory.glob("*.portun")):
        text = path.read_text(encoding="utf-8")
        rows += [describe(path.stem, info) for info in externs(text, path.name)]
    return rows


def by_function(rows: list[Row]) -> dict[tuple[str, str], Row]:
    return {(row.module, row.function): row for row in rows}


def test_the_table_lists_every_shipped_function_with_its_labels():
    assert by_function(shipped_rows(DEFS)) == by_function(TABLE)
    assert len(by_function(TABLE)) == len(TABLE)


def test_every_shipped_result_is_untrusted_unless_the_table_says_why_not():
    """When unsure, a result is untrusted. The exceptions are named, not found by accident."""
    trusted = {row.function for row in shipped_rows(DEFS) if row.result.startswith("trusted")}
    assert trusted == TRUSTED_RESULTS | set(ADDS_NOTHING)


def test_a_trusted_read_is_announced_by_its_name_and_a_comment():
    """``read_trusted_text`` must read as a claim in a review, and say when it holds."""
    text = (DEFS / "files.portun").read_text(encoding="utf-8")
    before = text[: text.index("def read_trusted_text")]
    comment = before[before.rindex("\n\n") :]
    assert "only the developer writes" in comment
    assert "never" in comment.lower()


PUBLIC_RESULTS = {"fetch_public", "list_issues"}
"""The shipped functions whose result anyone may read. Each is a claim too: Portun cannot
know whether an address is open to everyone, so `fetch` and `post` do not make it."""


def test_every_shipped_result_is_private_unless_the_table_says_why_not():
    public = {row.function for row in shipped_rows(DEFS) if row.result.endswith("public")}
    assert public == PUBLIC_RESULTS | set(ADDS_NOTHING)


def _shipped_function(name: str) -> tuple[Row, Callable[..., Any]]:
    row = next(row for row in shipped_rows(DEFS) if row.function == name)
    return row, getattr(importlib.import_module(row.module), name)


@pytest.mark.parametrize("name", sorted(ADDS_NOTHING))
def test_a_function_that_adds_nothing_has_no_effects(name: str):
    """The claim behind `trusted, public` on a function that is no source: it reads no
    file, opens no connection and starts no process, so nothing but its arguments can be
    in the result. The pure-call window (I6) refuses each of those."""
    row, function = _shipped_function(name)
    assert row.sink == "-"
    assert ADDS_NOTHING[name]
    for arguments in ADDS_NOTHING[name]:
        outside = function(*arguments)
        assert PureWindow().run(function, *arguments) == outside


def _reads(path: str) -> str:
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def _connects() -> None:
    socket.socket().close()


def _starts() -> None:
    subprocess.run([sys.executable, "-c", "pass"], check=False)


@pytest.mark.parametrize("effect", ["file", "network", "process"])
def test_the_window_would_catch_a_function_that_has_effects(effect: str, tmp_path):
    """The test above proves something only if the window refuses these."""
    note = tmp_path / "note.txt"
    note.write_text("x", encoding="utf-8")
    calls = {"file": (_reads, str(note)), "network": (_connects,), "process": (_starts,)}
    function, *arguments = calls[effect]
    with pytest.raises((WindowViolation, PythonError, PermissionError)):
        PureWindow().run(function, *arguments)


def test_a_function_that_adds_nothing_says_so_in_a_comment():
    text = (DEFS / "markdown.portun").read_text(encoding="utf-8")
    before = text[: text.index('extern python "portun.std.markdown"')]
    before = " ".join(before.replace("#", "").split())
    assert "It is not a declassifier." in before
    assert "the result has the labels of its arguments" in before


def test_a_public_fetch_is_announced_by_its_name_and_a_comment():
    """``fetch_public`` must read as a claim in a review, and say what it claims."""
    text = (DEFS / "http.portun").read_text(encoding="utf-8")
    before = text[: text.index("def fetch_public")]
    comment = before[before.rindex("\n\n") :]
    assert "claim" in comment
    assert "anyone" in comment
    assert "never" in comment.lower()


def test_fetch_text_says_that_its_result_is_not_safe_to_put_into_a_page():
    """ "No tags" is about the markup of the page. A page that writes `&lt;img ...&gt;` as
    text gives `<img ...>`, and the comment must not read as if it could not."""
    from portun.std import http

    text = (DEFS / "http.portun").read_text(encoding="utf-8")
    before = text[text.index("def fetch_public") : text.index("def fetch_text")]
    assert "&lt;img" in before
    assert "<img" in before
    assert "Escape" in before
    assert "angle brackets" in http.text_of.__doc__


def test_fetch_public_is_the_same_request_as_fetch():
    from portun.std import http

    assert http.fetch_public is not http.fetch
    assert http.fetch_public.__code__.co_varnames[:1] == ("url",)


def test_portun_init_loads_the_shipped_labels(tmp_path, monkeypatch, capsys):
    """`portun init` used to copy the definitions, and a copy goes stale. The starter program
    loads them now (ADR-0077), so what it is checked against is what the package holds."""
    monkeypatch.chdir(tmp_path)
    assert main(["init", "agent"]) == EXIT_OK
    capsys.readouterr()
    assert not (tmp_path / "agent" / "defs").exists()
    result = check_source(read_program(tmp_path / "agent" / "main.portun"))
    assert result.diagnostics == []
    assert result.declarations is not None
    loaded = [describe("mail", info) for info in result.declarations.externs.values()]
    mail = {key: row for key, row in by_function(TABLE).items() if row.file == "mail"}
    assert by_function(loaded) == mail


@pytest.mark.parametrize(
    "name", ["std.files", "std.http", "std.markdown", "std.shell", "demo.issues", "demo.mail"]
)
def test_what_use_loads_has_the_labels_of_the_table(name):
    result = check_source(Source(f"use {name}\n"))
    assert result.diagnostics == []
    assert result.declarations is not None
    stem = name.split(".")[1]
    loaded = [describe(stem, info) for info in result.declarations.externs.values()]
    expected = {key: row for key, row in by_function(TABLE).items() if row.file == stem}
    assert by_function(loaded) == expected


# --------------------------------------------------------------------------- the repository


def programs() -> list[tuple[str, str]]:
    """Every Portun program in the repository: files, and ``portun`` blocks of the docs."""
    found = []
    for folder in ("defs", "examples", "tests/attacks", "tests/security"):
        for path in sorted((ROOT / folder).rglob("*.portun")):
            found.append((path.relative_to(ROOT).as_posix(), path.read_text(encoding="utf-8")))
    pages = [ROOT / "README.md", *sorted((ROOT / "docs").rglob("*.md"))]
    for page in pages:
        text = page.read_text(encoding="utf-8")
        for block in FENCE.finditer(text):
            line = text.count("\n", 0, block.start()) + 1
            found.append((f"{page.relative_to(ROOT).as_posix()}:{line}", block.group(1)))
    return found


PROGRAMS = programs()


def test_the_repository_has_programs_to_compare():
    assert len(PROGRAMS) > 150
    assert any(where.startswith("docs/") for where, _ in PROGRAMS)


WEAKENED_ON_PURPOSE = ("tests/security/shipped/reject/", "docs/errors/S017.md:")
"""The programs that show what ``S017`` refuses (ADR-0073)."""


@pytest.mark.parametrize(("where", "text"), PROGRAMS, ids=[where for where, _ in PROGRAMS])
def test_no_program_weakens_a_shipped_definition(where: str, text: str):
    """An example is copied. One that declares ``read_text`` without ``untrusted`` teaches the
    hole that the shipped definition closed. Since ADR-0073 the checker itself compares, so
    this asks it: no program or documentation example gets ``S017``, except the ones that
    are there to show it."""
    result = check_source(Source(text, path=where))
    codes = {diagnostic.code for diagnostic in result.diagnostics}
    if where.startswith(WEAKENED_ON_PURPOSE):
        if where.startswith("docs/") and "S017" not in codes:
            return  # the fixed program of the page
        assert "S017" in codes
    else:
        assert "S017" not in codes, [d.label for d in result.diagnostics if d.code == "S017"]
