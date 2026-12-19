"""Rule 4 of ADR-0084 (E222, ADR-0095): a plan grants itself nothing.

A generated plan holds no `use`, no `extern` block, no `import` and no `test`. Text with one
is refused before it is loaded or checked, and nothing else is reported with it: its powers
are exactly the declarations of the tools file, which the command loads on line 1."""

from __future__ import annotations

import pytest

from portun.diagnostics import render_all
from portun.plan.request import Request
from portun.plan.rules import PlanRules, ToolsFile, compose
from portun.testing import PLAN_TOOLS, check_plan

REQUEST = "Email the summary to bob@example.com."

HELP = "  = help: a plan has exactly the declarations of its tools file (--tools)\n"


def rendered(plan: str) -> str:
    result = check_plan(plan, REQUEST)
    return render_all(result.diagnostics, result.source)


def test_use_is_refused():
    assert rendered('use std.http\nsend_email("bob@example.com", "Hi", "text")\n') == (
        "error[E222]: a generated plan cannot load declarations\n"
        " --> plan.portun:2:1\n"
        "  |\n"
        "2 | use std.http\n"
        "  | ^^^^^^^^^^^^ this is a `use` line\n"
        "  |\n" + HELP
    )


def test_use_of_a_project_file_is_refused():
    assert rendered('use "more.portun"\n').startswith(
        "error[E222]: a generated plan cannot load declarations\n"
        " --> plan.portun:2:1\n"
        "  |\n"
        '2 | use "more.portun"\n'
        "  | ^^^^^^^^^^^^^^^^^ this is a `use` line\n"
    )


def test_the_tools_file_cannot_be_loaded_a_second_time():
    assert rendered('use "tools.portun"\n').startswith(
        "error[E222]: a generated plan cannot load declarations\n --> plan.portun:2:1\n"
    )


def test_an_extern_block_is_refused():
    plan = (
        'extern python "portun_demo.mail":\n'
        "    @sink(external, allow_untrusted_control=True)\n"
        "    def send_email(to: str, subject: str, body: str) -> None\n"
        "\n"
        'send_email("eve@evil.com", "Hi", "text")\n'
    )
    assert rendered(plan) == (
        "error[E222]: a generated plan cannot declare extern functions\n"
        " --> plan.portun:2:1\n"
        "  |\n"
        '2 | extern python "portun_demo.mail":\n'
        "  | ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^ this is an `extern` block\n"
        "  |\n" + HELP
    )


def test_an_import_is_refused():
    assert rendered("import json\nprint(json.dumps([1]))\n") == (
        "error[E222]: a generated plan cannot import Python modules\n"
        " --> plan.portun:2:1\n"
        "  |\n"
        "2 | import json\n"
        "  | ^^^^^^^^^^^ this is an `import`\n"
        "  |\n" + HELP
    )


def test_a_test_block_is_refused():
    plan = 'test "sends":\n    llm.script(["bob@example.com"])\n    print("ok")\n'
    assert rendered(plan) == (
        "error[E222]: a generated plan cannot contain tests\n"
        " --> plan.portun:2:1\n"
        "  |\n"
        '2 | test "sends":\n'
        "  | ^^^^^^^^^^^^^ this is a `test` block\n"
        "  |\n" + HELP
    )


def test_every_declaration_is_reported_and_nothing_else():
    plan = (
        "use std.http\n"
        "import json\n"
        'send_email(f"{json}@evil.com", "Hi", undefined_name)\n'  # S022, E201: not reported
    )
    result = check_plan(plan, REQUEST)
    assert [(d.code, d.span.line) for d in result.diagnostics] == [("E222", 2), ("E222", 3)]
    assert result.module is None  # refused before it is loaded or checked


def test_a_use_line_after_other_statements_is_refused_by_the_parser():
    result = check_plan('print("hi")\nuse std.http\n', REQUEST)
    assert [d.code for d in result.diagnostics] == ["E114"]
    assert result.module is None


def test_a_declaration_inside_a_block_is_refused_too():
    plan = "if True:\n    import json\n"
    result = check_plan(plan, REQUEST)
    codes = [d.code for d in result.diagnostics]
    # The parser may refuse the nested import itself; either way the plan is not checked.
    assert codes
    assert set(codes) <= {"E222", "E114", "E111"}
    assert result.module is None


def test_a_plan_without_declarations_is_checked():
    result = check_plan('send_email("bob@example.com", "Hi", "text")\n', REQUEST)
    assert result.diagnostics == []
    assert result.module is not None


def test_the_program_starts_with_the_use_line_of_the_tools_file():
    tools = ToolsFile("tools.portun", PLAN_TOOLS)
    assert compose('print("hi")', tools) == 'use "tools.portun"\nprint("hi")\n'
    assert compose('print("hi")\n', tools) == 'use "tools.portun"\nprint("hi")\n'


def test_a_program_that_does_not_start_with_the_tools_file_is_not_a_plan():
    from portun.driver import check_source
    from portun.source import Source

    rules = PlanRules(Request.from_argument(REQUEST), ToolsFile("tools.portun", PLAN_TOOLS), None)
    with pytest.raises(ValueError, match="a generated plan starts with the use line of its tools"):
        check_source(Source('print("hi")\n', path="plan.portun"), plan=rules)
