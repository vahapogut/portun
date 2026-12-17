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

import re
from dataclasses import dataclass
from pathlib import Path

import pytest

from portun.cli import EXIT_OK, main
from portun.declarations import ExternInfo, check_declarations
from portun.errors import PortunSyntaxError
from portun.parser import parse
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
    Row("files", "portun.std.files", "read_text", "untrusted, private", "-", "path: trusted"),
    Row("files", "portun.std.files", "read_trusted_text", "trusted, private", "-", "path: trusted"),
    Row("files", "portun.std.files", "write_text", "-", "local", "path: trusted, text"),
    Row("http", "portun.std.http", "fetch", "untrusted, public", "external", "url: dest"),
    Row("http", "portun.std.http", "post", "untrusted, public", "external", "url: dest, data"),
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
    Row("shell", "portun.std.shell", "run", "untrusted, private", "dangerous", "cmd"),
]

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
    assert trusted == TRUSTED_RESULTS


def test_a_trusted_read_is_announced_by_its_name_and_a_comment():
    """``read_trusted_text`` must read as a claim in a review, and say when it holds."""
    text = (DEFS / "files.portun").read_text(encoding="utf-8")
    before = text[: text.index("def read_trusted_text")]
    comment = before[before.rindex("\n\n") :]
    assert "only the developer writes" in comment
    assert "never" in comment.lower()


def test_portun_init_writes_the_same_labels(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["init", "agent"]) == EXIT_OK
    capsys.readouterr()
    assert by_function(shipped_rows(tmp_path / "agent" / "defs")) == by_function(TABLE)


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


@pytest.mark.parametrize(("where", "text"), PROGRAMS, ids=[where for where, _ in PROGRAMS])
def test_no_program_trusts_a_shipped_result_more_than_its_definition(where: str, text: str):
    """An example is copied. One that declares ``read_text`` without ``untrusted`` teaches the
    hole that the shipped definition closed."""
    shipped = {(row.module, row.function): row for row in shipped_rows(DEFS)}
    try:
        declared = externs(text, where)
    except PortunSyntaxError:  # an example of a syntax error declares nothing
        return
    for info in declared:
        row = shipped.get((info.module, info.name))
        if row is None or row.result == "-" or info.returns is None:
            continue
        untrusted, private = result_label(info)
        if row.result.startswith("untrusted"):
            assert untrusted, f"{where}: {info.name} must be @source(untrusted, ...)"
        if row.result.endswith("private"):
            assert private, f"{where}: {info.name} must be private"
