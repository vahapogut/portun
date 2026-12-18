"""Parsing of the §4.2 declarations: records, extern blocks, decorators and type qualifiers."""

from __future__ import annotations

import pytest

from portun import ast as A
from portun.errors import PortunSyntaxError
from portun.parser import parse
from portun.source import Source, Span

FLAGSHIP_HEADER = """\
record Email:
    sender: str
    subject: str
    body: private[str]

extern python "portun_demo.mail":
    @source(untrusted, private)
    def read_inbox(limit: int) -> list[Email]

    # comments and blank lines are allowed between signatures
    @source(private)
    def my_contacts() -> list[str]

    @sink(external, allow_untrusted_control=True)
    def send_email(to: dest[str], subject: str, body: str) -> None
"""


def parse_text(text: str) -> A.Module:
    return parse(Source(text, path="t.portun"))


def type_text(node: A.TypeExpr | None) -> str:
    if node is None:
        return "-"
    if not node.args:
        return node.name
    return f"{node.name}[{', '.join(type_text(arg) for arg in node.args)}]"


def test_record_declaration():
    record, _ = parse_text(FLAGSHIP_HEADER).body
    assert isinstance(record, A.RecordDef)
    assert record.name == "Email"
    assert record.name_span == Span(1, 8, 1, 13)
    assert [(f.name, type_text(f.annotation)) for f in record.fields] == [
        ("sender", "str"),
        ("subject", "str"),
        ("body", "private[str]"),
    ]
    assert record.fields[0].span == Span(2, 5, 2, 16)


def test_extern_block():
    _, block = parse_text(FLAGSHIP_HEADER).body
    assert isinstance(block, A.ExternBlock)
    assert block.module == "portun_demo.mail"
    assert block.module_span == Span(6, 15, 6, 33)
    names = [fn.name for fn in block.functions]
    assert names == ["read_inbox", "my_contacts", "send_email"]
    read_inbox, _, send_email = block.functions
    assert [(p.name, type_text(p.annotation)) for p in read_inbox.params] == [("limit", "int")]
    assert type_text(read_inbox.returns) == "list[Email]"
    assert [type_text(p.annotation) for p in send_email.params] == ["dest[str]", "str", "str"]
    assert type_text(send_email.returns) == "None"
    assert send_email.name_span == Span(15, 9, 15, 19)


def test_decorators():
    _, block = parse_text(FLAGSHIP_HEADER).body
    (source,) = block.functions[0].decorators
    assert source.name == "source"
    assert [a.id for a in source.args if isinstance(a, A.Name)] == ["untrusted", "private"]
    assert source.keywords == []
    assert source.span == Span(7, 5, 7, 32)
    (sink,) = block.functions[2].decorators
    assert sink.name == "sink"
    assert [a.id for a in sink.args if isinstance(a, A.Name)] == ["external"]
    ((keyword),) = sink.keywords
    assert keyword.name == "allow_untrusted_control"
    assert isinstance(keyword.value, A.Constant)
    assert keyword.value.value is True


def test_function_with_two_decorators_and_no_return_type():
    text = 'extern python "m":\n    @sink(external)\n    @source(untrusted)\n    def fetch(url: dest[str])\n'
    (block,) = parse_text(text).body
    (fn,) = block.functions
    assert [d.name for d in fn.decorators] == ["sink", "source"]
    assert fn.returns is None


def test_decorator_without_arguments_parses():
    text = 'extern python "m":\n    @source\n    def f() -> str\n'
    (block,) = parse_text(text).body
    (decorator,) = block.functions[0].decorators
    assert (decorator.name, decorator.args, decorator.keywords) == ("source", [], [])


def test_extern_parameter_defaults():
    text = (
        'extern python "m":\n    def f(a: int, b: int = 3, c: float = -1.5, d: str = "x") -> int\n'
    )
    (block,) = parse_text(text).body
    a, b, c, d = block.functions[0].params
    assert a.default is None
    assert isinstance(b.default, A.Constant)
    assert isinstance(c.default, A.UnaryOp)
    assert isinstance(d.default, A.Constant)


@pytest.mark.parametrize("default", ["1 + 2", "LIMIT", "[1]", 'f"{x}"', "-x", "not True"])
def test_extern_defaults_must_be_literals(default):
    text = f'extern python "m":\n    def f(a: int = {default}) -> int\n'
    with pytest.raises(PortunSyntaxError) as info:
        parse_text(text)
    diag = info.value.diagnostic
    assert diag.code == "E113"
    assert diag.message == "a default in an extern declaration must be a literal value"
    assert diag.help == ["the value written here is passed when a call leaves the argument out"]
    assert (diag.span.line, diag.span.col) == (2, 20)


def test_qualified_parameter_types_on_functions():
    text = "def notify(to: trusted[str], items: list[str]) -> str:\n    return to\n"
    (fn,) = parse_text(text).body
    assert [type_text(p.annotation) for p in fn.params] == ["trusted[str]", "list[str]"]


def test_record_and_extern_stay_usable_as_names():
    body = parse_text("record = 1\nextern = record + 1\nprint(record, extern)\n").body
    assert [type(stmt).__name__ for stmt in body] == ["Assign", "Assign", "ExprStmt"]


CASES = [
    # (source, code, message, line, col)
    ("record Email\n    sender: str\n", "E110", "expected ':' after record name", 1, 13),
    (
        "record Email: sender: str\n",
        "E105",
        "expected an indented block after record on line 1",
        1,
        15,
    ),
    (
        "record Email:\nsender: str\n",
        "E105",
        "expected an indented block after record on line 1",
        2,
        1,
    ),
    (
        "record Email:\n    sender = 1\n",
        "E110",
        "expected ':' and a type after field name 'sender'",
        2,
        12,
    ),
    (
        "record Email:\n    pass\n",
        "E111",
        "expected a field (`name: type`) in record 'Email'",
        2,
        5,
    ),
    ("record Email:\n    sender: str = 'a'\n", "E111", "expected end of line, found '='", 2, 17),
    ("record 1:\n    a: int\n", "E110", "expected a record name after 'record'", 1, 8),
    (
        "if True:\n    record R:\n        a: int\n",
        "E114",
        "records can only be declared at the top level",
        2,
        5,
    ),
    (
        "def f():\n    record R:\n        a: int\n",
        "E114",
        "records can only be declared at the top level",
        2,
        5,
    ),
    (
        'extern "m":\n    def f() -> int\n',
        "E111",
        "only `extern python` and `extern mcp` blocks are supported",
        1,
        8,
    ),
    (
        "extern python m:\n    def f() -> int\n",
        "E111",
        "expected the Python module name as a string after `extern python`",
        1,
        15,
    ),
    (
        'extern python f"m":\n    def f() -> int\n',
        "E111",
        "expected the Python module name as a string after `extern python`",
        1,
        15,
    ),
    (
        'extern python "my-mod":\n    def f() -> int\n',
        "E111",
        "invalid Python module name 'my-mod'",
        1,
        15,
    ),
    (
        'extern python "m"\n    def f() -> int\n',
        "E110",
        "expected ':' after extern module name",
        1,
        18,
    ),
    (
        'extern python "m":\ndef f() -> int\n',
        "E105",
        "expected an indented block after extern on line 1",
        2,
        1,
    ),
    (
        'extern python "m":\n    x = 1\n',
        "E111",
        "only function signatures are allowed in an extern block",
        2,
        5,
    ),
    (
        'extern python "m":\n    def f() -> int:\n        return 1\n',
        "E111",
        "an extern function has no body; remove the ':'",
        2,
        19,
    ),
    (
        'extern python "m":\n    @source(untrusted)\n    x = 1\n',
        "E111",
        "expected 'def' after a decorator",
        3,
        5,
    ),
    (
        'extern python "m":\n    @source(untrusted) def f() -> int\n',
        "E111",
        "expected end of line after a decorator",
        2,
        24,
    ),
    (
        'extern python "m":\n    @(untrusted)\n    def f() -> int\n',
        "E110",
        "expected a decorator name after '@'",
        2,
        6,
    ),
    (
        'def f():\n    extern python "m":\n        def g() -> int\n',
        "E114",
        "extern blocks can only be declared at the top level",
        2,
        5,
    ),
    (
        "@source(untrusted)\ndef f():\n    pass\n",
        "E113",
        "decorators are only allowed inside `extern` blocks",
        1,
        1,
    ),
]


@pytest.mark.parametrize(("text", "code", "message", "line", "col"), CASES)
def test_declaration_syntax_error(text: str, code: str, message: str, line: int, col: int):
    with pytest.raises(PortunSyntaxError) as info:
        parse_text(text)
    diag = info.value.diagnostic
    assert (diag.code, diag.message, diag.span.line, diag.span.col) == (code, message, line, col)
