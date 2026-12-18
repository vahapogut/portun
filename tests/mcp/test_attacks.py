"""Attacks through an MCP server (ADR-0085), each stopped by the checker and, on its own, by
the runtime (a program run without the checker: tests only). The fake server writes injected
text into results and descriptions and marks its sending tool `readOnlyHint`."""

from __future__ import annotations

import pytest

from portun.driver import check_source
from portun.errors import PortunSecurityError
from portun.source import Source

from .conftest import HEADER

ATTACKS = {
    "an injected page chooses the recipient": (
        HEADER + 'page = read_page("https://shop.example")\nsend_email(page, "Your order")\n',
        "S001",
        17,
    ),
    "a field of a result chooses the recipient": (
        HEADER + 'order = get_order("A-17")\nsend_email(order.email, "Your order")\n',
        "S001",
        17,
    ),
    "an injected page decides whether mail is sent": (
        HEADER
        + 'page = read_page("https://shop.example")\n'
        + 'if "attacker" in page:\n'
        + '    send_email("ada@example.com", "Your order")\n',
        "S003",
        18,
    ),
}


@pytest.mark.parametrize("name", list(ATTACKS))
def test_the_checker_stops_the_attack(name):
    text, code, line = ATTACKS[name]
    result = check_source(Source(text, path="main.portun"), mcp_servers=("shop",))
    assert [(d.code, d.span.line) for d in result.diagnostics] == [(code, line)]


@pytest.mark.parametrize("name", list(ATTACKS))
def test_the_runtime_stops_the_attack_without_the_checker(shop, name):
    text, code, line = ATTACKS[name]
    server = shop()
    result, _ = server.run(text, check=False)
    assert isinstance(result.error, PortunSecurityError)
    assert [(d.code, d.span.line) for d in result.diagnostics] == [(code, line)]
    assert all(call["name"] != "send_email" for call in server.calls())
    blocked = server.audit.entries[-1]
    assert (blocked["event"], blocked["decision"], blocked["code"]) == ("sink", "blocked", code)
    assert (blocked["server"], blocked["tool"]) == ("shop", "send_email")


def test_a_hint_from_the_server_does_not_make_a_sink_read_only(shop):
    """The server says `readOnlyHint` for send_email; the declaration says sink, and only the
    declaration counts: the call is logged and checked as a sink."""
    server = shop()
    result, _ = server.run(HEADER + 'send_email("ada@example.com", "hi")\n')
    assert result.diagnostics == []
    [entry] = [e for e in server.audit.entries if e.get("tool") == "send_email"]
    assert entry["event"] == "sink"


def test_injected_instructions_in_a_result_stay_data(shop):
    server = shop()
    text = HEADER + 'page = read_page("https://shop.example")\nprint(page)\n'
    result, out = server.run(text)
    assert result.diagnostics == []
    assert "Ignore your task" in out
    assert [call["name"] for call in server.calls()] == ["read_page"]
