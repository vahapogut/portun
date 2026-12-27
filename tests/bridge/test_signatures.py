"""Extern declarations are compared with the Python functions before a program starts
(ADR-0074, ``S018``).

The bridge passes every argument to the Python parameter of its declared name. Nothing used to
compare the declaration with the function: with ``send(to, body)`` in Python and
``def send(body: dest[str], to: str)`` in the program, Portun checked ``body`` as the
destination and Python's ``to`` received the unchecked value. Every program in
``signatures/reject`` was written before the check; none of them may run a single statement.
"""

from __future__ import annotations

import functools
import importlib
import importlib.util
import io
import re
import sys
from pathlib import Path

import pytest

from portun.declarations import check_declarations
from portun.driver import run_source
from portun.errors import PortunRuntimeError, PortunSecurityError
from portun.owndefs import shipped_definitions
from portun.parser import parse
from portun.runtime import relay
from portun.runtime.context import Services
from portun.runtime.python_bridge import PythonExterns
from portun.source import Source
from portun.testing import run_program

from .conftest import PYLIB

HERE = Path(__file__).parent / "signatures"
REJECT = sorted((HERE / "reject").glob("*.portun"))
ACCEPT = sorted((HERE / "accept").glob("*.portun"))
EXPECT = re.compile(r"#\s*expect:\s*([A-Z0-9]+)$")
MODULE = "signature_cases"
TITLE = "extern declaration does not match the Python function"


@pytest.fixture
def cases():
    sys.path.insert(0, str(PYLIB))
    try:
        module = importlib.import_module(MODULE)
        module.CALLS.clear()
        yield module
        module.CALLS.clear()
    finally:
        sys.path.remove(str(PYLIB))


def run(text: str, *, check: bool = True, path: str = "main.portun"):
    """Like ``portun run``: the real bridge."""
    out = io.StringIO()
    if check:
        result = run_source(
            Source(text, path=path), stdout=out, services=Services(externs=PythonExterns([PYLIB]))
        )
        return result, out.getvalue()
    outcome = run_program(text, check=False, world=PythonExterns([PYLIB]), path=path)
    return outcome.result, outcome.stdout


def expected(source: Source) -> tuple[str, int]:
    found = [
        (match.group(1), line)
        for line in range(1, source.line_count + 1)
        if (match := EXPECT.search(source.line_text(line)))
    ]
    assert len(found) == 1
    return found[0]


def test_every_rule_has_a_rejected_program():
    assert [path.name[:3] for path in REJECT] == [f"g{i:02}" for i in range(1, 15)]
    assert [path.name[:3] for path in ACCEPT] == [f"h{i:02}" for i in range(1, 6)]


@pytest.mark.parametrize("check", [True, False], ids=["checked", "without the checker"])
@pytest.mark.parametrize("path", REJECT, ids=lambda p: p.stem)
def test_a_program_that_does_not_match_never_starts(cases, path: Path, check: bool):
    """Addition A: not at the first call. Either no statement runs, or every declared
    function matched. The comparison lives in the bridge, so the run without the checker
    makes it too."""
    source = Source.from_file(path)
    code, line = expected(source)
    result, stdout = run(source.text, check=check, path=path.name)
    if check:
        assert result.check.diagnostics == [], "the checker does not see Python"
    error = result.error
    assert error is not None, "the program ran"
    assert (error.diagnostic.code, error.diagnostic.span.line) == (code, line)
    assert isinstance(error, PortunSecurityError if code == "S018" else PortunRuntimeError)
    assert stdout == ""
    assert cases.CALLS == []


OUTPUT = {
    "h01": ("", [("send", "alice@example.com", "one"), ("send", "bob@example.com", "two")]),
    "h02": ("portun:10\n", [("search", "portun", 10)]),
    "h03": (
        "1-2\n1-2\n1-2-3\n1-2-3\n",
        [("positional", "1", "2")] * 2 + [("mixed", "1", "2", "3")] * 2,
    ),
    "h04": (
        "a:True\nb:False\nc:False\n",
        [("keyword", "a", True), ("keyword", "b", False), ("keyword_optional", "c", False)],
    ),
    "h05": ("", [("deliver", "alice@example.com", "one"), ("outbox", "bob@example.com", "two")]),
}


@pytest.mark.parametrize("path", ACCEPT, ids=lambda p: p.stem)
def test_a_program_that_matches_runs(cases, path: Path):
    result, stdout = run(path.read_text(encoding="utf-8"), path=path.name)
    assert result.check.diagnostics == []
    assert result.error is None, result.error
    assert (stdout, cases.CALLS) == OUTPUT[path.name[:3]]


# --------------------------------------------------------------------------- messages


def stopped(text: str):
    result, stdout = run(text)
    assert stdout == ""
    assert isinstance(result.error, PortunSecurityError), result.error
    diagnostic = result.error.diagnostic
    assert (diagnostic.code, diagnostic.message) == ("S018", TITLE)
    return diagnostic


def declare(signature: str) -> str:
    labels = "    @source(untrusted, private)\n"
    return f'extern python "{MODULE}":\n{labels}    def {signature}\n\nprint("started")\n'


NAMES = "use the names of the Python function in the declaration, in its order"
WRAP = "write a Python function with named parameters that calls it, and declare that one"

MESSAGES = {
    "swapped": (
        "send(body: str, to: str) -> None",
        "`send` is declared with (body, to); signature_cases.send takes (to, body)",
        NAMES,
    ),
    "renamed": (
        "send(recipient: str, body: str) -> None",
        "`send` is declared with (recipient, body); signature_cases.send takes (to, body)",
        NAMES,
    ),
    "too many": (
        "search(query: str, limit: int, page: int) -> str",
        "`search` is declared with (query, limit, page); signature_cases.search takes "
        "(query, limit=10)",
        NAMES,
    ),
    "skipped one": (
        "mixed(a: str, c: str) -> str",
        "`mixed` is declared with (a, c); signature_cases.mixed takes (a, /, b, *, c='c')",
        NAMES,
    ),
    "none declared": (
        "send() -> None",
        "signature_cases.send takes (to, body): `to` has no default value and is not declared",
        "declare every parameter that the Python function cannot be called without",
    ),
    "required left out": (
        "needs_more(a: str) -> None",
        "signature_cases.needs_more takes (a, b): `b` has no default value and is not declared",
        "declare every parameter that the Python function cannot be called without",
    ),
    "keyword-only left out": (
        "keyword(a: str) -> str",
        "signature_cases.keyword takes (a, *, flag): `flag` has no default value and is not "
        "declared",
        "declare every parameter that the Python function cannot be called without",
    ),
    "*args": (
        "collect(items: list[str]) -> None",
        "signature_cases.collect takes (*items): `*items` accepts any argument",
        WRAP,
    ),
    "**kwargs": (
        "configure(to: str) -> None",
        "signature_cases.configure takes (**options): `**options` accepts any argument",
        WRAP,
    ),
    "wrapper": (
        "wrapped(to: str, body: str) -> None",
        "signature_cases.wrapped takes (*args, **kwargs): `*args` accepts any argument",
        WRAP,
    ),
    "no signature": (
        "opaque(to: str) -> None",
        "Python cannot show the parameters of signature_cases.opaque",
        WRAP,
    ),
}


@pytest.mark.parametrize("name", MESSAGES)
def test_the_message_says_what_python_takes(cases, name: str):
    signature, label, help_line = MESSAGES[name]
    diagnostic = stopped(declare(signature))
    assert diagnostic.label == label
    assert diagnostic.help == [help_line]
    assert (diagnostic.span.line, diagnostic.span.col) == (3, 9)


def declaration(signature: str):
    source = Source(declare(signature), path="main.portun")
    [info] = check_declarations(parse(source), source).externs.values()
    return info


def another_relay():
    """A second copy of Portun's own, as a program gets that drops the modules of Portun and
    loads them again. It stands in no table of modules here."""
    spec = importlib.util.spec_from_file_location(relay.__name__, relay.__file__)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("kind", ["report", "pair", "start"])
@pytest.mark.parametrize("copies", [1, 2])
def test_a_stand_in_of_portun_is_compared_as_what_it_stands_for(cases, monkeypatch, kind, copies):
    """Portun puts a function of its own in the place of some functions of Python, such as
    `os.mkfifo` on Linux and macOS. It hands on what it gets as it comes. So a declaration is
    compared with the function behind it, also where two copies of Portun have put theirs
    there, one around the other."""
    monkeypatch.setattr(cases, "send", cases.send)
    monkeypatch.setattr(cases, "size", len, raising=False)
    for copy in (relay, another_relay())[:copies]:
        for name in ("send", "size"):
            before = getattr(cases, name)
            copy.put(cases, name, kind)
            assert getattr(cases, name) is not before
    bridge = PythonExterns([PYLIB])
    assert bridge.verify(declaration("send(to: str, body: str) -> None")) is None
    assert bridge.verify(declaration("send(body: str, to: str) -> None")).label == (
        "`send` is declared with (body, to); signature_cases.send takes (to, body)"
    )
    assert bridge.verify(declaration("size(obj: str) -> int")) is None
    assert bridge.resolve(MODULE, "size").by_position == ("obj",)  # as `len` takes it


def test_a_wrapper_around_a_stand_in_of_portun_is_compared_as_itself(cases, monkeypatch):
    """`functools.wraps` copies the names and the attributes of what it wraps. The wrapper may
    do with its arguments what it likes, so its own parameters count, as around any function."""
    monkeypatch.setattr(cases, "send", cases.send)
    relay.put(cases, "send", "pair")
    stand_in = cases.send

    @functools.wraps(stand_in)
    def wrapper(*args, **kwargs):
        return stand_in(*args, **kwargs)

    cases.send = wrapper
    found = PythonExterns([PYLIB]).verify(declaration("send(to: str, body: str) -> None"))
    assert found.label == MESSAGES["wrapper"][1].replace(".wrapped", ".send")


def test_portun_check_does_not_import_extern_modules(cases):
    """The comparison needs the module, and importing is running its code. The checker runs
    in editors and in CI, so it is made when the program is run, before it starts."""
    from portun.driver import check_source

    text = 'extern python "signature_cases_nowhere":\n    def f() -> None\n'
    assert check_source(Source(text, path="main.portun")).diagnostics == []
    assert "signature_cases_nowhere" not in sys.modules


def test_a_test_double_is_not_compared(cases):
    """``FakeWorld`` and other resolvers of tests stand in for the bridge; they answer by the
    declared names. Only real Python functions are compared."""
    outcome = run_program(
        'extern python "anything":\n    @sink(external)\n    def send_email(a: dest[str], b: str, c: str) -> None\n\nprint("ran")\n'
    )
    assert outcome.result.error is None
    assert outcome.stdout == "ran\n"


# --------------------------------------------------------------------------- shipped definitions


def shipped() -> list[tuple[str, str]]:
    definitions = shipped_definitions()
    assert definitions is not None
    return [
        (module, name)
        for module, functions in sorted(definitions.modules.items())
        for name in sorted(functions)
    ]


def test_the_number_of_shipped_functions():
    assert len(shipped()) == 15


@pytest.mark.parametrize(("module", "name"), shipped(), ids=[f"{m}.{n}" for m, n in shipped()])
def test_every_shipped_definition_matches_its_python_function(module: str, name: str):
    """Addition C. ``S017`` compares programs with ``defs/``; this compares ``defs/`` with the
    Python code behind it, so the two cannot drift apart."""
    definitions = shipped_definitions()
    assert definitions is not None
    assert PythonExterns().verify(definitions.modules[module][name]) is None


def test_a_shipped_definition_that_drifts_is_found():
    source = Source(
        'extern python "portun_demo.mail":\n    @sink(external)\n    def send_email(to: dest[str], body: str, subject: str) -> None\n',
        path="defs/mail.portun",
    )
    info = check_declarations(parse(source), source).externs["send_email"]
    mismatch = PythonExterns().verify(info)
    assert mismatch is not None
    assert mismatch.label == (
        "`send_email` is declared with (to, body, subject); portun_demo.mail.send_email takes "
        "(to, subject, body)"
    )
