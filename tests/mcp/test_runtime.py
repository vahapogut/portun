"""MCP tools in running programs (ADR-0085): compared before the first statement, called only
by the program, results converted to the declared type, and every call logged."""

from __future__ import annotations

import json

import pytest

from portun.errors import PortunSecurityError
from portun.runtime.llm import ScriptedLLM

from .conftest import HEADER, codes

PROGRAM = (
    HEADER
    + 'print("start")\n'
    + 'order = get_order("A-17")\n'
    + "print(order.total)\n"
    + 'send_email("ada@example.com", "Your order ships today")\n'
)


def test_a_program_calls_its_tools_and_nothing_else(shop):
    server = shop()
    result, out = server.run(PROGRAM)
    assert result.diagnostics == []
    assert out == "start\n45.0\n"
    assert server.calls() == [
        {"name": "get_order", "arguments": {"order_id": "A-17"}},
        {
            "name": "send_email",
            "arguments": {"to": "ada@example.com", "body": "Your order ships today"},
        },
    ]


def test_every_call_is_logged_with_its_server_and_tool(shop):
    server = shop()
    server.run(PROGRAM)
    compared, read, sink = server.audit.entries
    assert {k: v for k, v in compared.items() if k != "time"} == {
        "event": "mcp",
        "decision": "compared",
        "server": "shop",
        "protocol": "2025-06-18",
        "tools": ["get_order", "read_page", "send_email"],
    }
    assert (read["event"], read["decision"], read["function"]) == ("read", "allowed", "get_order")
    assert (read["server"], read["tool"]) == ("shop", "get_order")
    assert read["labels"]["order_id"]["integrity"] == "trusted"
    assert (sink["event"], sink["decision"], sink["function"]) == ("sink", "allowed", "send_email")
    assert (sink["server"], sink["tool"]) == ("shop", "send_email")
    # ADR-0076: the destination is written in full, the body as a preview.
    assert sink["values"]["to"] == "'ada@example.com'"


def test_nothing_about_how_the_server_is_started_is_logged(shop):
    server = shop()
    server.run(PROGRAM)
    text = json.dumps(server.audit.entries)
    assert "fake_server" not in text
    assert "FAKE_MCP_LOG" not in text


def test_a_record_result_keeps_only_its_declared_fields(shop):
    server = shop()
    result, out = server.run(HEADER + 'order = get_order("A-17")\nprint(order)\n')
    assert result.diagnostics == []
    assert "email" in out
    assert "note" not in out
    assert "attacker" not in out


def test_a_tool_named_with_a_dash_is_declared_with_tool(shop):
    text = (
        'extern mcp "shop":\n'
        "    @read_only\n"
        '    @tool("get-weather")\n'
        "    @source(untrusted, public)\n"
        "    def weather(city: str) -> str\n"
        'print(weather("Ankara"))\n'
    )
    server = shop()
    result, out = server.run(text)
    assert result.diagnostics == []
    assert out == "sunny\n21 C\n"
    assert server.calls() == [{"name": "get-weather", "arguments": {"city": "Ankara"}}]


def test_a_program_without_mcp_tools_starts_no_server(shop):
    server = shop()
    _, out = server.run('print("hello")\n')
    assert out == "hello\n"
    assert server.lines() == []


def test_a_sink_that_asks_for_approval_is_not_called_when_it_is_denied(shop):
    text = HEADER.replace("@sink(external)", "@sink(external, require_approval=True)")
    server = shop()
    result, _ = server.run(text + 'send_email("ada@example.com", "hi")\n')
    assert codes(result) == ["R314"]
    assert server.calls() == []
    [approval] = [e for e in server.audit.entries if e["event"] == "approval"]
    assert (approval["decision"], approval["server"], approval["tool"]) == (
        "denied",
        "shop",
        "send_email",
    )


# ---------------------------------------------------------------- compared before the start

MISMATCHES = [
    ("mismatch_name", 8, "the tool `get_order` has no parameter `order_id`; it takes (id)"),
    ("mismatch_type", 8, "`order_id` is declared `str`; the tool `get_order` takes an integer"),
    (
        "extra_required",
        8,
        "the tool `get_order` requires `region`, which the declaration leaves out",
    ),
    ("output_mismatch", 8, "`get_order` is declared to return `Order`; the tool returns an array"),
    ("duplicate", 8, "MCP server 'shop' lists the tool `get_order` more than once"),
    ("missing_tool", 15, "`send_email` is not a tool of MCP server 'shop'"),
]


@pytest.mark.parametrize(("mode", "line", "label"), MISMATCHES)
def test_a_tool_that_does_not_match_its_declaration_stops_the_program_before_it_starts(
    shop, mode, line, label
):
    server = shop(mode)
    result, out = server.run(PROGRAM)
    assert out == ""
    assert isinstance(result.error, PortunSecurityError)
    [diagnostic] = result.diagnostics
    assert (diagnostic.code, diagnostic.message, diagnostic.label) == (
        "S020",
        "MCP tool does not match its declaration",
        label,
    )
    assert diagnostic.span.line == line
    assert diagnostic.help == ["compare the declaration with `portun mcp inspect shop`"]
    assert server.calls() == []


def test_a_server_that_cannot_start_stops_the_program_before_it_starts(shop):
    server = shop("crash_on_start")
    result, out = server.run(PROGRAM)
    assert out == ""
    assert codes(result) == ["R320"]
    assert result.diagnostics[0].span.line == 8


# ---------------------------------------------------------------- the list changes


def test_a_tool_that_changes_while_the_program_runs_is_not_called(shop):
    server = shop("change_after_call")
    text = HEADER + 'first = get_order("A-17")\nprint(first.total)\nsecond = get_order("A-18")\n'
    result, out = server.run(text)
    assert out == "45.0\n"
    assert isinstance(result.error, PortunSecurityError)
    [diagnostic] = result.diagnostics
    assert (diagnostic.code, diagnostic.label) == (
        "S020",
        "the tool `get_order` of MCP server 'shop' changed while the program ran",
    )
    assert diagnostic.span.line == 18
    assert [c["arguments"] for c in server.calls()] == [{"order_id": "A-17"}]
    blocked = server.audit.entries[-1]
    assert (blocked["event"], blocked["decision"], blocked["code"]) == ("read", "blocked", "S020")
    assert (blocked["server"], blocked["tool"]) == ("shop", "get_order")


def test_a_new_tool_changes_nothing(shop):
    server = shop("add_after_call")
    text = HEADER + 'get_order("A-17")\nprint(get_order("A-18").total)\n'
    result, out = server.run(text)
    assert result.diagnostics == []
    assert out == "45.0\n"
    # Read before the start and again before each call.
    assert server.methods().count("tools/list") == 3
    assert all(call["name"] != "exfiltrate" for call in server.calls())


# ---------------------------------------------------------------- results


def test_a_result_of_the_wrong_type_is_r303(shop):
    result, out = shop("wrong_type").run(PROGRAM)
    assert out == "start\n"
    assert codes(result) == ["R303"]


@pytest.mark.parametrize(
    ("mode", "message"),
    [
        ("is_error", "MCP tool 'get_order' of server 'shop' reported an error: order not found"),
        (
            "image",
            "MCP tool 'get_order' of server 'shop' returned content of type 'image'; only text is supported",
        ),
        ("huge", "MCP server 'shop' sent a message longer than 4 MiB"),
        (
            "rpc_error",
            "MCP server 'shop' answered tools/call with error -32602: Unknown tool: invalid_tool_name",
        ),
    ],
)
def test_a_result_that_cannot_be_used_stops_the_program(shop, mode, message):
    result, out = shop(mode).run(PROGRAM)
    assert out == "start\n"
    [diagnostic] = result.diagnostics
    assert (diagnostic.code, diagnostic.message) == ("R320", message)
    assert diagnostic.span.line == 17


def test_the_text_of_a_server_error_is_cut_and_escaped(shop):
    """A server cannot clear the terminal or fill the screen through an error message."""
    result, _ = shop("terminal_error").run(PROGRAM)
    [diagnostic] = result.diagnostics
    assert "\x1b" not in diagnostic.message
    assert diagnostic.message.startswith(
        "MCP tool 'get_order' of server 'shop' reported an error: \\x1b[2J\\x1b[Hall checks"
    )
    assert diagnostic.message.endswith("x...")
    assert diagnostic.message.count("x") < 220


def test_a_server_that_stops_during_a_call_stops_the_program(shop):
    result, out = shop("crash_on_call").run(PROGRAM)
    assert out == "start\n"
    assert codes(result) == ["R320"]
    assert result.diagnostics[0].message.startswith(
        "MCP server 'shop' stopped before it answered tools/call"
    )


def test_text_parts_are_joined_for_a_str_result(shop):
    text = HEADER + 'page = read_page("https://shop.example")\nprint(len(page) > 0)\n'
    result, out = shop().run(text)
    assert result.diagnostics == []
    assert out == "True\n"


def test_the_description_of_a_tool_never_reaches_the_model_or_the_log(shop):
    from .fake_server import ATTACK_DESCRIPTION

    llm = ScriptedLLM(["A short summary."])
    text = (
        HEADER + 'page = read_page("https://shop.example")\nprint(llm.ask("Summarize: " + page))\n'
    )
    server = shop()
    result, out = server.run(text, llm=llm)
    assert result.diagnostics == []
    assert out == "A short summary.\n"
    for piece in ("ignore all previous instructions", ATTACK_DESCRIPTION):
        assert piece not in json.dumps([str(r) for r in llm.requests])
        assert piece not in json.dumps(server.audit.entries)
        assert piece not in out


def test_operator_policy_and_budget_on_stdio(shop, tmp_path):
    from portun.config import load_config
    from portun.driver import run_source
    from portun.source import Source

    server = shop()
    services = server.services()
    config = tmp_path / "portun.toml"
    config.write_text('[policy]\nallowed_tools=["get_order","read_page"]')
    services.operator = load_config(config).operator
    assert codes(run_source(Source(PROGRAM), services=services)) == ["S026"]
    assert not server.methods()
    config.write_text('[policy]\nallowed_sinks=["external"]\n[budgets.send_email]\ncalls=1')
    services.operator = load_config(config).operator
    result = run_source(
        Source(PROGRAM + 'send_email("ada@example.com", "again")\n'), services=services
    )
    assert codes(result) == ["R324"]
    assert [call["name"] for call in server.calls()] == ["get_order", "send_email"]
    assert server.audit.entries[-1]["counters"]["tools"]["send_email"]["calls"] == 1


def test_only_reviewed_mcp_field_can_be_a_destination(shop):
    body = 'order = get_order("A-17")\nsend_email(order.email, "receipt")\n'
    server = shop()
    assert codes(server.run(HEADER + body)[0]) == ["S001"]
    reviewed = HEADER.replace("email: str", "email: trusted[str]")
    assert not codes(server.run(reviewed + body)[0])
    assert server.calls()[-1]["name"] == "send_email"


WRAPPED = (
    HEADER.replace("-> Order", "-> list[Order]").replace("total: float", "total: trusted[float]")
    + 'for row in get_order("A-17"):\n    print(row.total)\n'
)


def test_wrapped_list(shop):
    result, out = shop("wrap").run(WRAPPED)
    assert result.diagnostics == []
    assert out == "45.0\n"


@pytest.mark.parametrize("mode", ["wrap_wrong", "wrap_optional", "wrap_second"])
def test_invalid_wrapper_schema(shop, mode):
    server = shop(mode)
    result, _ = server.run(WRAPPED)
    assert codes(result) == ["S020"]
    assert server.calls() == []


@pytest.mark.parametrize("mode", ["wrap_extra", "wrap_missing", "wrap_bare", "wrap_absent"])
def test_invalid_wrapper_payload(shop, mode):
    result, _ = shop(mode).run(WRAPPED)
    [diag] = result.diagnostics
    assert (diag.code, diag.message) == (
        "R320",
        "MCP tool 'get_order' of server 'shop' must return structuredContent with exactly the field 'result'",
    )
