"""Declarations of MCP tools (ADR-0085): every tool says its effect, results are untrusted,
and the server must be configured."""

from __future__ import annotations

import pytest

from portun.driver import check_source
from portun.source import Source

SERVERS = ("shop",)


def check(text: str, servers: tuple[str, ...] | None = SERVERS):
    return check_source(Source(text, path="main.portun"), mcp_servers=servers).diagnostics


def found(text: str, servers: tuple[str, ...] | None = SERVERS) -> list[tuple[str, str, int, int]]:
    return [(d.code, d.message, d.span.line, d.span.col) for d in check(text, servers)]


def block(*lines: str) -> str:
    return 'extern mcp "shop":\n' + "".join(f"    {line}\n" for line in lines)


def test_a_read_only_tool_and_a_sink_are_accepted():
    text = block(
        "@read_only",
        "@source(untrusted, private)",
        "def get_order(order_id: str) -> str",
        "@sink(external)",
        "def send_email(to: dest[str], body: str)",
    )
    assert check(text) == []


def test_a_tool_without_an_effect_is_e218():
    [diagnostic] = check(block("@source(untrusted, public)", "def search(query: str) -> str"))
    assert (diagnostic.code, diagnostic.message) == (
        "E218",
        "MCP tool 'search' does not say what it does",
    )
    assert (diagnostic.span.line, diagnostic.span.col) == (3, 9)
    assert diagnostic.help == [
        "if it only reads, write `@read_only` above it",
        "if it changes something or sends its arguments on, declare it a sink: "
        "`@sink(local)`, `@sink(external)`, `@sink(public)` or `@sink(dangerous)`",
    ]


def test_a_tool_without_a_result_still_needs_an_effect():
    assert found(block("def ping()")) == [
        ("E218", "MCP tool 'ping' does not say what it does", 2, 9)
    ]


def test_read_only_and_a_sink_together_is_e218():
    [diagnostic] = check(block("@read_only", "@sink(local)", "def save(text: str)"))
    assert (diagnostic.code, diagnostic.message) == (
        "E218",
        "MCP tool 'save' is declared `@read_only` and a sink",
    )
    assert (diagnostic.span.line, diagnostic.span.col) == (2, 6)
    assert diagnostic.help == [
        "a tool that changes something or sends its arguments on is a sink: remove `@read_only`"
    ]


def test_an_mcp_result_cannot_be_declared_trusted():
    [diagnostic] = check(
        block("@read_only", "@source(trusted, public)", "def get(key: str) -> str")
    )
    assert (diagnostic.code, diagnostic.message) == (
        "E212",
        "the result of an MCP tool comes from outside the program: it is `untrusted`",
    )
    assert (diagnostic.span.line, diagnostic.span.col) == (3, 13)
    assert diagnostic.help == [
        "write `untrusted` in its place; `public` or `private` stays your choice"
    ]


def test_an_mcp_result_needs_both_labels():
    assert [d.code for d in check(block("@read_only", "def get(key: str) -> str"))] == ["E216"]


DECORATOR_CASES = [
    (block("@read_only(True)", "def f()"), "E212", "@read_only takes no arguments", 2, 16),
    (
        block("@read_only", "@tool", "def f()"),
        "E212",
        "@tool takes the name of the tool as a string",
        3,
        6,
    ),
    (
        block("@read_only", "@tool(name)", "def f()"),
        "E212",
        "@tool takes the name of the tool as a string",
        3,
        6,
    ),
    (
        block("@read_only", '@tool("a", "b")', "def f()"),
        "E212",
        "@tool takes the name of the tool as a string",
        3,
        6,
    ),
    (
        block("@read_only", '@tool("has space")', "def f()"),
        "E212",
        "invalid MCP tool name 'has space'",
        3,
        11,
    ),
    (block("@read_only", "@cached", "def f()"), "E212", "unknown decorator '@cached'", 3, 6),
    (
        block("@read_only", "@read_only", "def f()"),
        "E212",
        "duplicate decorator '@read_only'",
        3,
        6,
    ),
    (
        'extern python "m":\n    @read_only\n    def f()\n',
        "E212",
        "@read_only is only for the tools of an `extern mcp` block",
        2,
        6,
    ),
    (
        'extern python "m":\n    @tool("f")\n    def f()\n',
        "E212",
        "@tool is only for the tools of an `extern mcp` block",
        2,
        6,
    ),
]


@pytest.mark.parametrize(("text", "code", "message", "line", "col"), DECORATOR_CASES)
def test_invalid_mcp_decorators(text, code, message, line, col):
    assert found(text) == [(code, message, line, col)]


def test_tool_names_follow_mcp_and_must_be_unique_per_server():
    text = block(
        "@read_only",
        '@tool("get-order")',
        "def get_order(order_id: str)",
        "@read_only",
        '@tool("get-order")',
        "def order(order_id: str)",
    )
    assert found(text) == [
        ("E204", "tool 'get-order' of MCP server 'shop' is already declared on line 3", 6, 11)
    ]


def test_a_tool_named_by_its_function_counts_as_that_name():
    text = block(
        "@read_only", "def lookup()", "@read_only", '@tool("lookup")', "def lookup_again()"
    )
    assert found(text) == [
        ("E204", "tool 'lookup' of MCP server 'shop' is already declared on line 3", 5, 11)
    ]


def test_the_same_tool_name_on_two_servers_is_fine():
    text = (
        block("@read_only", "def lookup()")
        + 'extern mcp "other":\n    @read_only\n    @tool("lookup")\n    def lookup_other()\n'
    )
    assert check(text, ("shop", "other")) == []


def test_an_unconfigured_server_is_e219():
    [diagnostic] = check(block("@read_only", "def lookup()"), ("files", "notes"))
    assert (diagnostic.code, diagnostic.message) == (
        "E219",
        "MCP server 'shop' is not configured in portun.toml",
    )
    assert (diagnostic.span.line, diagnostic.span.col) == (1, 12)
    assert diagnostic.help == [
        "add a section [mcp.shop] with the command that starts it",
        "portun.toml configures: files, notes",
    ]


def test_without_any_server_the_help_says_only_what_to_add():
    [diagnostic] = check(block("@read_only", "def lookup()"), ())
    assert diagnostic.help == ["add a section [mcp.shop] with the command that starts it"]


def test_when_the_configuration_is_not_known_e219_is_left_to_the_run():
    assert check(block("@read_only", "def lookup()"), None) == []


def test_an_mcp_result_used_as_a_destination_is_s001():
    text = (
        block(
            "@read_only",
            "@source(untrusted, public)",
            "def read_page(url: str) -> str",
            "@sink(external)",
            "def send_email(to: dest[str], body: str)",
        )
        + 'page = read_page("https://shop.example")\nsend_email(page, "hello")\n'
    )
    assert [d.code for d in check(text)] == ["S001"]


def test_an_mcp_block_named_like_a_pure_module_is_no_conflict():
    """S015 and S019 are about Python modules; a server name is not one."""
    text = 'import json\nextern mcp "json":\n    @read_only\n    @source(untrusted, public)\n    def loads(s: str) -> str\nprint(loads("1"))\n'
    result = check_source(
        Source(text, path="main.portun"), pure_modules=("json",), mcp_servers=("json",)
    )
    assert result.diagnostics == []
