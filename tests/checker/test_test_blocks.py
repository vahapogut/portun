"""Test blocks (SPEC §4.2, Phase 6, ADR-0058): parsing, checking and the test-only scripts.

``llm.script`` and ``human.script`` replace the model and the person with fixed answers, so
they may only appear inside a ``test`` block (``E214``), and their answers must be literal
values (``E208``): a test cannot launder a label through the fake model or the fake person.
"""

from __future__ import annotations

import pytest

from portun.diagnostics import Diagnostic
from portun.driver import check_source
from portun.errors import PortunSyntaxError
from portun.parser import parse
from portun.source import Source

MAIL = """\
record Email:
    sender: str
    subject: str
    body: str

record Reply:
    to: str

extern python "portun_demo.mail":
    @source(untrusted, private)
    def read_inbox(limit: int) -> list[Email]

    @sink(external, allow_untrusted_control=True)
    def send_email(to: dest[str], subject: str, body: str) -> None
"""


def check(text: str) -> list[Diagnostic]:
    return check_source(Source(MAIL + text, path="t.portun")).diagnostics


def found(text: str) -> list[tuple[str, int, str]]:
    offset = MAIL.count("\n")
    return [(d.code, d.span.line - offset, d.message) for d in check(text)]


# ---------------------------------------------------------------------- syntax


@pytest.mark.parametrize(
    ("text", "code", "message", "line", "col"),
    [
        ('test "a"\n    pass\n', "E110", "expected ':' after test name", 1, 9),
        (
            'def f():\n    test "a":\n        pass\n',
            "E114",
            "tests can only be declared at the top level",
            2,
            5,
        ),
        (
            'if True:\n    test "a":\n        pass\n',
            "E114",
            "tests can only be declared at the top level",
            2,
            5,
        ),
        ('test "":\n    pass\n', "E111", "a test needs a name", 1, 6),
        ('test "a":\n    return 1\n', "E114", "'return' outside function", 2, 5),
        ('test "a":\npass\n', "E105", "expected an indented block after test on line 1", 2, 1),
    ],
)
def test_test_block_syntax_errors(text: str, code: str, message: str, line: int, col: int):
    with pytest.raises(PortunSyntaxError) as info:
        parse(Source(text, path="t.portun"))
    diag = info.value.diagnostic
    assert (diag.code, diag.message, diag.span.line, diag.span.col) == (code, message, line, col)


def test_test_is_still_an_ordinary_name():
    module = parse(Source("test = 1\nprint(test)\ntest += 1\n", path="t.portun"))
    assert len(module.body) == 3


def test_a_program_with_tests_keeps_its_main_code_apart():
    result = check_source(
        Source(
            'x = 1\nprint(x)\n\ntest "one":\n    assert x == 1\n\ntest "two":\n    pass\n',
            path="t.portun",
        )
    )
    assert result.diagnostics == []
    assert [type(s).__name__ for s in result.module.body] == ["Assign", "ExprStmt"]
    assert [case.name for case in result.tests] == ["one", "two"]
    assert [case.span.line for case in result.tests] == [4, 7]


# ---------------------------------------------------------------------- checking


def test_duplicate_test_names_are_rejected():
    assert found('test "a":\n    pass\n\ntest "a":\n    pass\n') == [
        ("E204", 4, f"test 'a' is already declared on line {MAIL.count(chr(10)) + 1}")
    ]


def test_scripts_outside_a_test_are_rejected():
    text = """\
llm.script(["alice@example.com"])

def helper():
    llm.script(["bob@example.com"])
    human.script([True])

test "scripts belong in the test itself":
    helper()
"""
    assert found(text) == [
        ("E214", 1, "`llm.script` can only be used in a test"),
        ("E214", 4, "`llm.script` can only be used in a test"),
        ("E214", 5, "`human.script` can only be used in a test"),
    ]
    diag = check(text)[0]
    assert diag.help == ['script the answers inside a `test "...":` block']


def test_script_answers_must_be_literal_values():
    text = """\
test "answers must be literals":
    email = read_inbox(1)[0]
    llm.script([email.body])
    llm.script(["a", 1, -2.5, None, True, [1, "b"], ("c", 3), {"to": "x"}, Reply(to="y")])
    llm.script([f"plain"])
    llm.script([f"{email.body}"])
    answers = ["x"]
    llm.script(answers)
    answer = "approved"
    human.script([answer == "approved"])
    human.script(["yes"])
    human.script([True, False])
    llm.script([Reply(to=email.sender)])
"""
    llm_message = "the answers to llm.script() must be a list of literal values"
    human_message = "human.script() takes a list of booleans or literal index or value answers"
    assert found(text) == [
        ("E208", 3, llm_message),
        ("E208", 6, llm_message),
        ("E208", 8, llm_message),
        ("E208", 10, human_message),
        ("E208", 11, human_message),
        ("E208", 13, llm_message),
    ]


def test_test_only_functions_are_not_suggested_for_typos():
    diags = check("llm.akk('hello')\n")
    assert [(d.code, d.help) for d in diags] == [("E209", ["did you mean `llm.ask`?"])]


def test_untrusted_flows_inside_tests_are_rejected():
    text = """\
test "a test cannot send untrusted data":
    email = read_inbox(1)[0]
    send_email(email.sender, "Hello", "Hi")
"""
    assert [(code, line) for code, line, _ in found(text)] == [("S001", 3)]


def test_a_name_defined_only_by_main_code_is_explained_in_tests():
    text = """\
for email in read_inbox(1):
    LAST = "seen"

def last():
    return LAST

test "uses a name that only the main code defines":
    print(last())
"""
    diags = check(text)
    assert [(d.code, d.message) for d in diags] == [("E201", "name 'LAST' is not defined")]
    assert diags[0].help[-1] == (
        "before test 'uses a name that only the main code defines', only the definitions and "
        "assignments at the top level run"
    )
