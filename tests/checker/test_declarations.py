"""Declaration checks: E204-E213 (names, types, arity and sink declarations; SPEC §4.2, §9)."""

from __future__ import annotations

import pytest

from portun.declarations import SinkKind
from portun.driver import check_source
from portun.source import Source

M = 'extern python "m":\n'

CASES = [
    # (source, code, message, line, col)
    # E204: duplicate declarations
    (
        "record A:\n    x: int\nrecord A:\n    y: int\n",
        "E204",
        "record 'A' is already declared on line 1",
        3,
        8,
    ),
    (
        M
        + "    @source(trusted, public)\n    def f() -> int\n    @source(trusted, public)\n    def f() -> int\n",
        "E204",
        "extern function 'f' is already declared on line 3",
        5,
        9,
    ),
    ("record A:\n    x: int\n    x: str\n", "E204", "duplicate field 'x' in record 'A'", 3, 5),
    (
        "record f:\n    x: int\n" + M + "    @source(trusted, public)\n    def f() -> int\n",
        "E204",
        "'f' is already declared as a record on line 1",
        5,
        9,
    ),
    # E205: declared and reserved names cannot be rebound
    (
        M + "    @source(trusted, public)\n    def f() -> int\nf = 1\n",
        "E205",
        "'f' is an extern function and cannot be redefined",
        4,
        1,
    ),
    (
        "record A:\n    x: int\ndef A():\n    pass\n",
        "E205",
        "'A' is a record and cannot be redefined",
        3,
        5,
    ),
    ("llm = 1\n", "E205", "'llm' is a built-in namespace and cannot be redefined", 1, 1),
    (
        "def f(human):\n    return human\n",
        "E205",
        "'human' is a built-in namespace and cannot be redefined",
        1,
        7,
    ),
    (
        "for allowlist in []:\n    pass\n",
        "E205",
        "'allowlist' is a built-in namespace and cannot be redefined",
        1,
        5,
    ),
    ("x, llm = 1, 2\n", "E205", "'llm' is a built-in namespace and cannot be redefined", 1, 4),
    (
        "record len:\n    x: int\n",
        "E205",
        "'len' is a built-in name and cannot be used for a record",
        1,
        8,
    ),
    (
        "record str:\n    x: int\n",
        "E205",
        "'str' is a built-in name and cannot be used for a record",
        1,
        8,
    ),
    (
        M + "    def print(x: str) -> None\n",
        "E205",
        "'print' is a built-in name and cannot be used for an extern function",
        2,
        9,
    ),
    # E206: types
    ("record A:\n    x: strr\n", "E206", "unknown type 'strr'", 2, 8),
    (
        "def f() -> trusted[str]:\n    pass\n",
        "E206",
        "`trusted[...]` is only allowed on function parameters and record fields",
        1,
        12,
    ),
    (
        "def f(x: private[str]):\n    pass\n",
        "E206",
        "`private[...]` is only allowed on record fields, extern return types and the "
        "parameters of `@read_only` externs",
        1,
        10,
    ),
    (
        "def f(x: list[trusted[str]]):\n    pass\n",
        "E206",
        "`trusted[...]` must be the outermost type",
        1,
        15,
    ),
    (
        "record A:\n    x: list[private[str]]\n",
        "E206",
        "`private[...]` must be the outermost type",
        2,
        13,
    ),
    (
        "def f(x: dest[str]):\n    pass\n",
        "E206",
        "`dest[...]` is only allowed on a parameter of an `external` sink",
        1,
        10,
    ),
    (
        M + "    @source(trusted, public)\n    def f() -> dest[str]\n",
        "E206",
        "`dest[...]` is only allowed on a parameter of an `external` sink",
        3,
        16,
    ),
    (
        "def f(x: list[str, int]):\n    pass\n",
        "E206",
        "type 'list' takes 1 type argument, got 2",
        1,
        10,
    ),
    (
        "def f(x: dict[str]):\n    pass\n",
        "E206",
        "type 'dict' takes 2 type arguments, got 1",
        1,
        10,
    ),
    ("def f(x: str[int]):\n    pass\n", "E206", "type 'str' takes no type arguments", 1, 10),
    (
        "def f(x: trusted):\n    pass\n",
        "E206",
        "`trusted[...]` takes 1 type argument, got 0",
        1,
        10,
    ),
    (
        M + "    @source(trusted, public)\n    def f(x) -> int\n",
        "E206",
        "parameter 'x' of extern function 'f' needs a type",
        3,
        11,
    ),
    # E207: unknown record fields
    ("record A:\n    x: int\na = A(y=1)\n", "E207", "record 'A' has no field 'y'", 3, 7),
    # E208: wrong arguments in calls to records, extern functions and namespace functions
    ("record A:\n    x: int\na = A(1)\n", "E208", "record 'A' takes keyword arguments only", 3, 7),
    (
        "record A:\n    x: int\n    y: int\na = A(x=1)\n",
        "E208",
        "missing field 'y' for record 'A'",
        4,
        5,
    ),
    (
        M + "    @source(trusted, public)\n    def f(a: int, b: int) -> int\nf(1, 2, 3)\n",
        "E208",
        "f() takes 2 arguments but 3 were given",
        4,
        1,
    ),
    (
        M + "    @source(trusted, public)\n    def f(a: int, b: int = 1) -> int\nf()\n",
        "E208",
        "f() missing required argument 'a'",
        4,
        1,
    ),
    (
        M + "    @source(trusted, public)\n    def f(a: int) -> int\nf(1, a=2)\n",
        "E208",
        "f() got multiple values for argument 'a'",
        4,
        1,
    ),
    (
        M + "    @source(trusted, public)\n    def f(a: int) -> int\nf(b=2)\n",
        "E208",
        "f() got an unexpected keyword argument 'b'",
        4,
        1,
    ),
    ("llm.ask()\n", "E208", "llm.ask() missing required argument 'prompt'", 1, 1),
    ("human.approve('x')\n", "E208", "human.approve() missing required argument 'reason'", 1, 1),
    (
        "llm.extract('text', 'Email')\n",
        "E208",
        "llm.extract() needs a record type as its second argument",
        1,
        21,
    ),
    # E209: names that cannot be used as values
    (
        "record A:\n    x: int\nb = A\n",
        "E209",
        "record 'A' can only be called or passed to llm.extract()",
        3,
        5,
    ),
    (
        M + "    @source(trusted, public)\n    def f() -> int\ng = f\n",
        "E209",
        "extern function 'f' can only be called directly",
        4,
        5,
    ),
    (
        M + "    @source(trusted, public)\n    def f() -> int\nprint(f)\n",
        "E209",
        "extern function 'f' can only be called directly",
        4,
        7,
    ),
    (
        "x = llm\n",
        "E209",
        "'llm' can only be used to call its functions, for example `llm.ask(...)`",
        1,
        5,
    ),
    ("llm.chat('x')\n", "E209", "unknown function `llm.chat`", 1, 1),
    ("f = human.approve\n", "E209", "`human.approve` can only be called directly", 1, 5),
    # E211: calls to functions that are not declared
    ("sendmail('x')\n", "E211", "function 'sendmail' is not declared", 1, 1),
    # E212: decorators
    (
        M + "    @trusted\n    @source(trusted, public)\n    def f() -> int\n",
        "E212",
        "unknown decorator '@trusted'",
        2,
        6,
    ),
    (
        M + "    @source\n    def f() -> int\n",
        "E212",
        "@source needs its flags: trusted or untrusted, and public or private",
        2,
        6,
    ),
    (
        M + "    @source(safe)\n    def f() -> int\n",
        "E212",
        "unknown @source flag 'safe'",
        2,
        13,
    ),
    (
        M + "    @source(untrusted, untrusted, public)\n    def f() -> int\n",
        "E212",
        "duplicate @source flag 'untrusted'",
        2,
        24,
    ),
    (
        M + "    @source(untrusted, cache=True)\n    def f() -> int\n",
        "E212",
        "@source takes no options",
        2,
        24,
    ),
    (
        M + "    @source(untrusted, public)\n    @source(private)\n    def f() -> int\n",
        "E212",
        "duplicate decorator '@source'",
        3,
        6,
    ),
    (
        M + "    @sink\n    def f(x: str) -> None\n",
        "E212",
        "@sink needs a kind: local, external, public or dangerous",
        2,
        6,
    ),
    (
        M + "    @sink(remote)\n    def f(x: str) -> None\n",
        "E212",
        "unknown sink kind 'remote'",
        2,
        11,
    ),
    (
        M + "    @sink(local, public)\n    def f(x: str) -> None\n",
        "E212",
        "@sink takes one kind, got 2",
        2,
        18,
    ),
    # E213: sink declarations
    (
        M + "    @sink(external)\n    def f(x: str) -> None\n",
        "E213",
        "an `external` sink needs exactly one `dest[...]` parameter, found 0",
        3,
        9,
    ),
    (
        M + "    @sink(external)\n    def f(a: dest[str], b: dest[str]) -> None\n",
        "E213",
        "an `external` sink needs exactly one `dest[...]` parameter, found 2",
        3,
        9,
    ),
    (
        M + "    @sink(public)\n    def f(a: dest[str]) -> None\n",
        "E213",
        "`dest[...]` parameters are only allowed on `external` sinks",
        3,
        14,
    ),
    (
        M + "    def f(a: dest[str]) -> None\n",
        "E213",
        "`dest[...]` parameters are only allowed on `external` sinks",
        2,
        14,
    ),
    (
        M + "    @sink(dangerous, allow_untrusted_control=True)\n    def f(a: str) -> None\n",
        "E213",
        "a `dangerous` sink can never allow untrusted control",
        2,
        22,
    ),
    (
        M + "    @sink(dangerous, require_approval=False)\n    def f(a: str) -> None\n",
        "E213",
        "a `dangerous` sink always requires approval",
        2,
        22,
    ),
    (
        M + "    @sink(local, retries=3)\n    def f(a: str) -> None\n",
        "E213",
        "unknown sink option 'retries'",
        2,
        18,
    ),
    (
        M + "    @sink(local, require_approval=1)\n    def f(a: str) -> None\n",
        "E213",
        "sink option 'require_approval' must be True or False",
        2,
        35,
    ),
]


@pytest.mark.parametrize(("text", "code", "message", "line", "col"), CASES)
def test_declaration_error(text: str, code: str, message: str, line: int, col: int):
    diagnostics = check_source(Source(text, path="t.portun")).diagnostics
    found = [(d.code, d.message, d.span.line, d.span.col) for d in diagnostics]
    assert found == [(code, message, line, col)]


HELP_CASES = [
    ("record A:\n    x: strr\n", ["did you mean `str`?"]),
    ("record A:\n    sender: str\na = A(sendr='x')\n", ["did you mean `sender`?"]),
    ("llm.extrct('x', 'y')\n", ["did you mean `llm.extract`?"]),
    ("def send(x):\n    return x\nsnd('x')\n", ["did you mean `send`?"]),
    ("sendmail('x')\n", ["declare it in an `extern python` block or define it with `def`"]),
    (
        M + "    @source(safe)\n    def f() -> int\n",
        ["the flags are `trusted` or `untrusted`, and `public` or `private`"],
    ),
    (
        M + "    @sink(remote)\n    def f(x: str) -> None\n",
        ["the kinds are local, external, public and dangerous"],
    ),
    (
        M + "    @sink(local, retries=3)\n    def f(a: str) -> None\n",
        ["the options are allow_untrusted_control and require_approval"],
    ),
]


@pytest.mark.parametrize(("text", "expected"), HELP_CASES)
def test_declaration_help(text: str, expected: list[str]):
    (diag,) = check_source(Source(text, path="t.portun")).diagnostics
    assert diag.help == expected


VALID = """\
record Email:
    sender: str
    subject: str
    body: private[str]

record Summary:
    lines: list[str]
    counts: dict[str, int]
    pair: tuple[str, int]
    anything: any
    first: Email

extern python "office.mail":
    @source(untrusted, private)
    def read_inbox(limit: int = 10) -> list[Email]

    @source(trusted, private)
    def my_contacts() -> private[list[str]]

    @sink(external, allow_untrusted_control=True)
    def send_email(to: dest[str], subject: str, body: str) -> None

    @sink(dangerous)
    @source(trusted, public)
    def run(cmd: str) -> str

    @sink(local, require_approval=True)
    def log(text: str)

    @sink(external)
    @source(untrusted, public)
    def fetch(url: dest[str]) -> str

def notify(to: trusted[str], items: list[str] = []) -> None:
    send_email(to, "Update", str(len(items)))

record_count = 0
record = "a name, not a declaration"
contacts = my_contacts()
for email in read_inbox():
    req = llm.extract(email.body, Email, instructions="find the sender")
    req2 = llm.extract(data=email.body, record_type=Email)
    answer = llm.ask(f"Summarize: {email.body}", model=None)
    to = allowlist.match(req.sender, contacts, ignore_case=True)
    ok = human.confirm(question="Send?", show=email.subject)
    approved = human.approve(req.sender, reason="reply to the sender")
    copy = Email(sender="a", subject="b", body="c")
"""


def test_valid_declarations_have_no_errors():
    assert check_source(Source(VALID, path="valid.portun")).diagnostics == []


def test_declarations_are_collected():
    result = check_source(Source(VALID, path="valid.portun"))
    decls = result.declarations
    assert decls is not None
    assert list(decls.records) == ["Email", "Summary"]
    email = decls.records["Email"]
    assert [(f.name, f.private) for f in email.fields.values()] == [
        ("sender", False),
        ("subject", False),
        ("body", True),
    ]
    read_inbox = decls.externs["read_inbox"]
    assert read_inbox.module == "office.mail"
    assert (read_inbox.source_untrusted, read_inbox.source_private) == (True, True)
    assert read_inbox.sink is None
    send = decls.externs["send_email"]
    assert send.sink is not None
    assert (send.sink.kind, send.sink.allow_untrusted_control) == (SinkKind.EXTERNAL, True)
    assert [p.name for p in send.params if p.requires_trusted] == ["to"]
    assert [p.qualifier for p in send.params] == ["dest", None, None]
    run = decls.externs["run"].sink
    assert run is not None
    assert (run.kind, run.allow_untrusted_control, run.require_approval) == (
        SinkKind.DANGEROUS,
        False,
        True,
    )
    assert all(p.requires_trusted for p in decls.externs["run"].params)
    log = decls.externs["log"].sink
    assert log is not None
    assert (log.allow_untrusted_control, log.require_approval) == (True, True)
    assert decls.externs["my_contacts"].returns_private is True
    fetch = decls.externs["fetch"]
    assert fetch.sink is not None
    assert fetch.source_untrusted is True


@pytest.mark.parametrize(
    ("kind", "allowed"),
    [("local", True), ("external", False), ("public", False), ("dangerous", False)],
)
def test_sink_control_defaults(kind: str, allowed: bool):
    param = "to: dest[str]" if kind == "external" else "x: str"
    text = f"{M}    @sink({kind})\n    def f({param}) -> None\n"
    result = check_source(Source(text, path="t.portun"))
    assert result.diagnostics == []
    assert result.declarations is not None
    sink = result.declarations.externs["f"].sink
    assert sink is not None
    assert sink.allow_untrusted_control is allowed
    assert sink.require_approval is (kind == "dangerous")


def test_errors_from_several_stages_are_all_reported():
    text = "llm = 1\nrecord A:\n    x: strr\nundefined_function()\n"
    codes = [d.code for d in check_source(Source(text, path="t.portun")).diagnostics]
    assert codes == ["E205", "E206", "E211"]


def test_an_unknown_decorator_names_those_of_a_python_extern():
    text = M + "    @cached\n    def f()\n"
    [diagnostic] = check_source(Source(text, path="t.portun")).diagnostics
    assert (diagnostic.code, diagnostic.message) == ("E212", "unknown decorator '@cached'")
    assert diagnostic.help == ["use @read_only, @sink(...) or @source(...)"]
