"""A read-only MCP tool takes private data only where its declaration says so (ADR-0086).

The arguments of a tool go to the server, and a server can pass them on: a search engine, a
web request. `@read_only` says the tool changes nothing; it does not say where the arguments
end up. So a private value reaches a parameter of a read-only tool only when the parameter is
declared `private[T]` (`S021`), checked by the checker and, on its own, by the runtime."""

from __future__ import annotations

import pytest

from portun.diagnostics import render_all
from portun.driver import check_source
from portun.errors import PortunSecurityError
from portun.source import Source

from .conftest import HEADER

LEAK = HEADER + 'order = get_order("A-1001")\npage = read_page(order.email)\n'
ACCEPTED = HEADER.replace("def read_page(url: str)", "def read_page(url: private[str])")
LABEL = "parameter `url: str` of a read-only MCP tool cannot receive private data"
HELP = [
    "if the server keeps the value to itself, declare it `url: private[str]`",
    "if the tool sends its arguments on (a search, a web request), it is a sink: `@sink(external)`",
]


def check(text: str):
    return check_source(Source(text, path="main.portun"), mcp_servers=("shop",))


def test_the_checker_refuses_a_private_value_for_a_read_only_tool():
    [diagnostic] = check(LEAK).diagnostics
    assert diagnostic.code == "S021"
    assert diagnostic.message == "private value reaches a read-only extern"
    assert (diagnostic.span.line, diagnostic.span.col) == (17, 18)
    assert diagnostic.label == LABEL
    assert diagnostic.help == HELP


def test_the_error_shows_where_the_private_value_came_from():
    source = Source(LEAK, path="main.portun")
    text = render_all(check_source(source, mcp_servers=("shop",)).diagnostics, source)
    assert "= flow: get_order() [private] (line 16) -> order.email" in text


def test_the_advice_for_a_parameter_that_is_trusted():
    """A type takes one qualifier (`E206`), so the advice never puts one inside another."""
    text = (
        "record Note:\n    text: private[str]\n\n"
        + HEADER.replace("def read_page(url: str)", "def read_page(url: trusted[str])")
        + 'page = read_page(Note(text="A-1001").text)\n'
    )
    [diagnostic] = check(text).diagnostics
    assert diagnostic.code == "S021"
    assert diagnostic.label == LABEL.replace("url: str", "url: trusted[str]")
    assert diagnostic.help == [
        HELP[0],
        "that replaces `trusted[...]`: a parameter takes one qualifier, so it then accepts "
        "untrusted values too",
        HELP[1],
    ]
    assert check(text.replace("url: trusted[str]", "url: private[str]")).diagnostics == []


def test_a_parameter_declared_private_accepts_private_data():
    text = ACCEPTED + 'order = get_order("A-1001")\npage = read_page(order.email)\n'
    assert check(text).diagnostics == []


def test_public_data_needs_no_declaration():
    assert check(HEADER + 'page = read_page("https://shop.example")\n').diagnostics == []


def test_private_data_derived_by_a_model_is_private_too():
    text = (
        HEADER
        + 'order = get_order("A-1001")\n'
        + 'query = llm.ask(f"Search terms for {order.email}")\n'
        + "page = read_page(query)\n"
    )
    assert [(d.code, d.span.line) for d in check(text).diagnostics] == [("S021", 18)]


def test_the_runtime_refuses_it_without_the_checker(shop):
    server = shop()
    result, _ = server.run(LEAK, check=False)
    assert isinstance(result.error, PortunSecurityError)
    assert [(d.code, d.span.line) for d in result.diagnostics] == [("S021", 17)]
    assert [call["name"] for call in server.calls()] == ["get_order"]
    blocked = server.audit.entries[-1]
    assert (blocked["event"], blocked["decision"], blocked["code"]) == ("read", "blocked", "S021")
    assert (blocked["server"], blocked["tool"]) == ("shop", "read_page")


def test_a_declared_private_parameter_still_matches_the_server(shop):
    """`private[...]` says what the parameter accepts; the type compared with the server's
    schema is the one inside it."""
    server = shop()
    text = ACCEPTED + 'order = get_order("A-1001")\nprint(len(read_page(order.email)) > 0)\n'
    result, out = server.run(text)
    assert result.diagnostics == []
    assert out == "True\n"
    assert [call["name"] for call in server.calls()] == ["get_order", "read_page"]


PRIVATE_QUALIFIER = (
    "`private[...]` is only allowed on record fields, extern return types and the parameters "
    "of `@read_only` externs"
)
WRONG_PLACES = {
    "a parameter of an MCP sink": (
        'extern mcp "shop":\n'
        "    @sink(external)\n"
        "    def send_email(to: dest[str], body: private[str])\n",
        (3, 41),
    ),
    "a parameter of a Python function": (
        'extern python "fnmatch":\n'
        "    @source(trusted, public)\n"
        "    def fnmatch(name: private[str], pat: str) -> bool\n",
        (3, 23),
    ),
}


@pytest.mark.parametrize("name", list(WRONG_PLACES))
def test_private_is_not_a_parameter_type_elsewhere(name):
    text, position = WRONG_PLACES[name]
    [diagnostic] = check(text).diagnostics
    assert (diagnostic.code, diagnostic.message) == ("E206", PRIVATE_QUALIFIER)
    assert (diagnostic.span.line, diagnostic.span.col) == position
