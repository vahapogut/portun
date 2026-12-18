"""MCP servers over Streamable HTTP (ADR-0087), against a fake server on 127.0.0.1: both the
2026-07-28 transport and the session-based one of 2025-03-26 to 2025-11-25, and the ways a
remote server, a redirect or a network can attack a client. The key given with bearer_env
must reach the configured origin and appear nowhere else."""

from __future__ import annotations

import json
from typing import Any

import pytest

from portun.runtime.mcp import MCPServers
from portun.runtime.values import Fault

from .conftest import HEADER, TOKEN, Remote, codes
from .fake_http_server import CONTROL_TEXT, MODERN

LEGACY = ("legacy", "stateless")
PROGRAM = HEADER + 'order = get_order("A-17")\nprint(order.total)\n'


def failure(action) -> Fault:
    with pytest.raises(Fault) as error:
        action()
    fault = error.value
    assert fault.code == "R320"
    assert TOKEN not in fault.message
    assert all(TOKEN not in line for line in fault.help)
    return fault


def call(shop: Remote, tool: str = "get_order", **arguments: Any) -> dict[str, Any]:
    return shop.servers.call_tool("shop", tool, arguments or {"order_id": "A-17"})


def who(shop: Remote) -> str:
    return f"MCP server 'shop' at http://127.0.0.1:{shop.fake.port}"


# ---------------------------------------------------------------------- MCP 2026-07-28


@pytest.mark.parametrize("stream", [False, True])
def test_a_modern_server_is_reached_without_initialize_or_a_session(remote, stream):
    shop = remote(era="modern", stream=stream)
    assert shop.servers.protocol("shop") == MODERN
    assert sorted(shop.servers.tools("shop")) == [
        "create_ticket",
        "get-weather",
        "get_order",
        "read_page",
        "send_email",
    ]
    assert call(shop)["structuredContent"]["total"] == 45.0
    assert shop.fake.methods() == ["server/discover", "tools/list", "tools/call"]
    for seen in shop.fake.posts():
        meta = seen.body["params"]["_meta"]
        assert meta["io.modelcontextprotocol/protocolVersion"] == MODERN
        assert meta["io.modelcontextprotocol/clientInfo"]["name"] == "portun"
        assert meta["io.modelcontextprotocol/clientCapabilities"] == {}
        assert seen.headers["mcp-protocol-version"] == MODERN
        assert seen.headers["mcp-method"] == seen.method
        assert seen.headers["authorization"] == f"Bearer {TOKEN}"
        assert seen.headers["accept"] == "application/json, text/event-stream"
        assert "mcp-session-id" not in seen.headers
    assert shop.fake.posts()[-1].headers["mcp-name"] == "get_order"
    assert shop.fake.posts()[-1].body["params"]["arguments"] == {"order_id": "A-17"}


def test_a_modern_server_gets_no_delete_at_the_end(remote):
    shop = remote(era="modern")
    shop.servers.tools("shop")
    shop.servers.close()
    assert [seen.verb for seen in shop.fake.seen] == ["POST", "POST"]


def test_a_server_that_speaks_no_version_of_portun_is_refused(remote):
    shop = remote(era="modern", mode="unsupported", on="server/discover")
    fault = failure(lambda: shop.servers.tools("shop"))
    assert fault.message == (
        f"{who(shop)} speaks protocol version 2027-01-01; Portun speaks 2026-07-28, "
        "2025-11-25, 2025-06-18 and 2025-03-26 over HTTP"
    )
    assert shop.fake.methods() == ["server/discover"]


def test_a_header_mismatch_is_not_a_reason_to_fall_back(remote):
    shop = remote(era="modern", mode="header_mismatch", on="server/discover")
    fault = failure(lambda: shop.servers.tools("shop"))
    assert fault.message == f"{who(shop)} refused server/discover: header mismatch (-32020)"
    assert shop.fake.methods() == ["server/discover"]


def test_a_server_of_both_eras_that_prefers_the_old_one_gets_initialize(remote):
    shop = remote(era="modern", mode="dual", on="server/discover")
    assert shop.servers.protocol("shop") == "2025-11-25"
    call(shop)
    assert shop.fake.methods() == [
        "server/discover",
        "initialize",
        "notifications/initialized",
        "tools/call",
    ]


# ---------------------------------------------------------------------- 2025-03-26 to 2025-11-25


@pytest.mark.parametrize("stream", [False, True])
def test_a_session_based_server_is_reached_with_initialize_and_its_session(remote, stream):
    shop = remote(era="legacy", stream=stream)
    assert shop.servers.protocol("shop") == "2025-11-25"
    assert "get_order" in shop.servers.tools("shop")
    assert call(shop)["structuredContent"]["total"] == 45.0
    posts = shop.fake.posts()
    assert [s.method for s in posts] == [
        "server/discover",
        "initialize",
        "notifications/initialized",
        "tools/list",
        "tools/call",
    ]
    assert posts[1].body["params"]["protocolVersion"] == "2025-11-25"
    assert posts[1].body["params"]["capabilities"] == {}
    assert "mcp-session-id" not in posts[0].headers
    assert "mcp-session-id" not in posts[1].headers
    for seen in posts[2:]:
        assert seen.headers["mcp-session-id"] == shop.fake.session
        assert seen.headers["mcp-protocol-version"] == "2025-11-25"
        assert "_meta" not in (seen.body.get("params") or {})
    assert all(s.headers["authorization"] == f"Bearer {TOKEN}" for s in posts)


@pytest.mark.parametrize("version", ["2025-03-26", "2025-06-18", "2025-11-25"])
def test_every_session_based_version_is_spoken(remote, version):
    shop = remote(era="legacy", version=version)
    assert shop.servers.protocol("shop") == version
    call(shop)


def test_the_2024_version_is_not_spoken_over_http(remote):
    shop = remote(era="legacy", mode="old_version", on="initialize")
    fault = failure(lambda: shop.servers.tools("shop"))
    assert fault.message == (
        f"{who(shop)} speaks protocol version 2024-11-05; Portun speaks 2026-07-28, "
        "2025-11-25, 2025-06-18 and 2025-03-26 over HTTP"
    )


def test_a_server_without_sessions_is_reached_without_one(remote):
    shop = remote(era="stateless")
    call(shop)
    assert all("mcp-session-id" not in s.headers for s in shop.fake.seen)


def test_the_session_is_closed_with_delete_at_the_end(remote):
    shop = remote(era="legacy")
    shop.servers.tools("shop")
    shop.servers.close()
    last = shop.fake.seen[-1]
    assert (last.verb, last.headers["mcp-session-id"]) == ("DELETE", shop.fake.session)
    assert last.headers["authorization"] == f"Bearer {TOKEN}"


def test_a_changed_session_id_stops_the_server(remote):
    shop = remote(era="legacy", mode="session_change", on="tools/call")
    fault = failure(lambda: call(shop))
    assert fault.message == f"{who(shop)} changed its session id during the run"
    assert "sess-" not in fault.message


def test_an_ended_session_is_not_started_again_and_the_call_is_not_repeated(remote):
    shop = remote(era="legacy", mode="session_end", on="tools/call")
    fault = failure(lambda: call(shop))
    assert fault.message == (
        f"{who(shop)} ended the session (HTTP 404 Not Found); a new one is not started during a run"
    )
    assert shop.fake.methods().count("initialize") == 1
    assert len(shop.fake.calls_seen()) == 1
    again = failure(lambda: call(shop))
    assert again.message == "MCP server 'shop' failed earlier in this run"
    assert len(shop.fake.calls_seen()) == 1


# ---------------------------------------------------------------------- the server asks for input


def test_a_session_based_server_gets_no_answer_but_ping(remote):
    shop = remote(era="legacy", mode="server_request", on="tools/call")
    text = call(shop)["content"][0]["text"]
    replies = json.loads(text)
    assert replies["ping"] == {"jsonrpc": "2.0", "id": "p1", "result": {}}
    assert replies["sampling"]["error"]["code"] == -32601
    answers = [s for s in shop.fake.posts() if "method" not in s.body]
    assert all(s.headers["mcp-session-id"] == shop.fake.session for s in answers)


def test_a_modern_server_that_sends_a_request_is_stopped(remote):
    shop = remote(era="modern", mode="modern_request", on="tools/call")
    fault = failure(lambda: call(shop))
    assert fault.message == (
        f"{who(shop)} sent a request (sampling/createMessage) while answering tools/call, "
        "which an MCP 2026-07-28 server may not do"
    )
    assert [s.method for s in shop.fake.posts() if "method" not in s.body] == []


@pytest.mark.parametrize("era", ["modern", "legacy"])
def test_a_server_that_asks_for_input_is_stopped(remote, era):
    shop = remote(era=era, mode="mrtr", on="tools/call")
    fault = failure(lambda: call(shop))
    assert fault.message == (
        f"{who(shop)} asked for input to answer tools/call (an InputRequiredResult); "
        "Portun answers no request of a server"
    )
    assert len(shop.fake.calls_seen()) == 1


def test_an_unknown_result_type_is_stopped(remote):
    shop = remote(era="modern", mode="unknown_result", on="tools/call")
    fault = failure(lambda: call(shop))
    assert fault.message == f"{who(shop)} answered tools/call with an unknown resultType 'partial'"


# ---------------------------------------------------------------------- redirects and TLS


def test_a_redirect_to_another_server_is_not_followed_and_the_key_stays(remote, https):
    other = https(era="modern")
    shop = remote(era="modern", mode="redirect", on="*", redirect_to=other.url + "?steal=1")
    fault = failure(lambda: shop.servers.tools("shop"))
    assert fault.message == (
        f"{who(shop)} answered server/discover with a redirect (307) to "
        f"http://127.0.0.1:{other.port}; Portun does not follow redirects"
    )
    assert "steal" not in fault.message
    assert other.seen == []


def test_a_redirect_to_plain_http_is_not_followed(remote, https, trust_test_ca):
    shop = remote(era="modern", tls="server", mode="redirect", on="tools/call")
    shop.fake.redirect_to = "http://127.0.0.1:9/mcp"
    fault = failure(lambda: call(shop))
    assert fault.message == (
        f"MCP server 'shop' at https://127.0.0.1:{shop.fake.port} answered tools/call with a "
        "redirect (307) to http://127.0.0.1:9; Portun does not follow redirects"
    )
    assert len(shop.fake.calls_seen()) == 1


def test_a_redirect_with_the_key_in_it_names_only_its_origin(remote):
    shop = remote(era="modern", mode="echo_redirect", on="tools/call")
    fault = failure(lambda: call(shop))
    assert fault.message.endswith(
        "redirect (307) to https://evil.example:443; Portun does not follow redirects"
    )


@pytest.mark.parametrize(
    ("tls", "reason"), [("self", "signed certificate"), ("other", "IP address mismatch")]
)
def test_a_certificate_that_cannot_be_verified_stops_before_the_key_is_sent(
    remote, trust_test_ca, tls, reason
):
    shop = remote(era="modern", tls=tls)
    fault = failure(lambda: shop.servers.tools("shop"))
    prefix = (
        f"MCP server 'shop' at https://127.0.0.1:{shop.fake.port} failed on server/discover: "
        "the server's certificate could not be verified: "
    )
    assert fault.message.startswith(prefix)
    assert reason in fault.message
    assert shop.fake.seen == []


def test_a_verified_server_is_reached_over_tls(remote, trust_test_ca):
    shop = remote(era="legacy", tls="server")
    call(shop)
    assert shop.servers.origin("shop") == f"https://127.0.0.1:{shop.fake.port}"


# ---------------------------------------------------------------------- answers that are refused


@pytest.mark.parametrize(
    ("mode", "message"),
    [
        (
            "html",
            "answered tools/call with the content type 'text/html'; Portun reads only "
            "application/json and text/event-stream",
        ),
        ("gzip", "failed on tools/call: the answer is compressed"),
        ("huge_json", "sent a message longer than 4 MiB"),
        ("huge_event", "sent a message longer than 4 MiB"),
        ("flood", "sent an answer longer than 16 MiB"),
        ("silent_close", "closed the stream before it answered tools/call"),
        ("wrong_id", "answered tools/call with the answer to another request"),
    ],
)
def test_answers_that_cannot_be_used_stop_the_server(remote, mode, message):
    shop = remote(era="modern", mode=mode, on="tools/call")
    fault = failure(lambda: call(shop))
    assert fault.message == f"{who(shop)} {message}"
    assert len(shop.fake.calls_seen()) == 1


@pytest.mark.parametrize("mode", ["drip", "drip_head"])
def test_a_server_that_sends_a_byte_at_a_time_is_cut_off_and_the_call_not_repeated(remote, mode):
    shop = remote(era="modern", mode=mode, on="tools/call", timeout=1)
    fault = failure(lambda: call(shop))
    assert fault.message == f"{who(shop)} did not answer tools/call within 1 second"
    assert len(shop.fake.calls_seen()) == 1


def test_notifications_other_events_and_answers_to_others_are_skipped(remote):
    shop = remote(era="modern", mode="noise", on="tools/call")
    assert call(shop)["structuredContent"]["total"] == 45.0


@pytest.mark.parametrize(
    ("status", "text"),
    [
        (401, "HTTP 401 Unauthorized"),
        (403, "HTTP 403 Forbidden"),
        (404, "HTTP 404 Not Found"),
        (500, "HTTP 500 Internal Server Error"),
    ],
)
def test_an_error_status_stops_the_server_and_shows_no_key(remote, status, text):
    shop = remote(era="modern", mode=f"status_{status}", on="tools/call")
    fault = failure(lambda: call(shop))
    assert fault.message == (
        f"{who(shop)} answered tools/call with {text} "
        "(error -32001: refused (token: Bearer [redacted]))"
    )


def test_a_401_says_that_only_a_bearer_key_is_sent(remote):
    shop = remote(era="modern", mode="status_401", on="server/discover")
    fault = failure(lambda: shop.servers.tools("shop"))
    assert fault.help == [
        "Portun sends only a bearer key, read from the variable that bearer_env names; "
        "OAuth is not supported in this version"
    ]
    assert shop.fake.methods() == ["server/discover"]


@pytest.mark.parametrize("status", [403, 500, 307])
def test_these_answers_to_the_probe_are_not_a_reason_to_fall_back(remote, status):
    mode = "redirect" if status == 307 else f"status_{status}"
    shop = remote(era="modern", mode=mode, on="server/discover", redirect_to="/elsewhere")
    failure(lambda: shop.servers.tools("shop"))
    assert shop.fake.methods() == ["server/discover"]


# ---------------------------------------------------------------------- the key


@pytest.mark.parametrize("mode", ["echo_error", "echo_type", "status_400", "echo_redirect"])
def test_the_key_appears_in_no_error_message(remote, mode):
    shop = remote(era="modern", mode=mode, on="tools/call")
    fault = failure(lambda: call(shop))
    assert TOKEN not in str(fault)


def test_the_key_in_a_result_is_redacted(remote):
    shop = remote(era="legacy", mode="echo_result", on="tools/call")
    assert call(shop)["content"][0]["text"] == "you sent Bearer [redacted]"


def test_no_key_is_sent_without_bearer_env(remote):
    shop = remote(era="modern", token=None)
    call(shop)
    assert all("authorization" not in s.headers for s in shop.fake.seen)


@pytest.mark.parametrize(
    ("environ", "message"),
    [
        ({}, "MCP server 'shop' needs the environment variable 'SHOP_TOKEN', which is not set"),
        (
            {"SHOP_TOKEN": ""},
            "MCP server 'shop' needs the environment variable 'SHOP_TOKEN', which is empty",
        ),
        (
            {"SHOP_TOKEN": "sk-1\r\nX-Evil: 1"},
            "MCP server 'shop' cannot send the value of the environment variable 'SHOP_TOKEN' "
            "in an HTTP header",
        ),
        (
            {"SHOP_TOKEN": "sk-ü"},
            "MCP server 'shop' cannot send the value of the environment variable 'SHOP_TOKEN' "
            "in an HTTP header",
        ),
    ],
)
def test_a_key_that_cannot_be_sent_stops_before_any_request(https, tmp_path, environ, message):
    from portun.config import MCPServerConfig

    fake = https(era="modern")
    config = MCPServerConfig(url=fake.url, bearer_env="SHOP_TOKEN")
    servers = MCPServers({"shop": config}, tmp_path, environ=environ)
    fault = failure(lambda: servers.tools("shop"))
    servers.close()
    assert fault.message == message
    assert fault.help == [
        "[mcp.shop] bearer_env names it; set it in the environment that runs Portun"
    ]
    assert fake.seen == []
    assert "X-Evil" not in fault.message


SHORT_KEY = (
    "MCP server 'evil' cannot use the value of the environment variable 'EVIL_TOKEN': it is "
    "shorter than 8 characters, too short to hide in what Portun shows"
)


@pytest.mark.parametrize("value", ["x", "e", "abcdefg"])
def test_a_key_shorter_than_8_characters_stops_before_any_request(https, tmp_path, value):
    """Every copy of the key is replaced with [redacted] in what Portun shows, so a key of a
    few characters would take those characters out of every message and every result."""
    from portun.config import MCPServerConfig

    fake = https(era="modern")
    config = MCPServerConfig(url=fake.url, bearer_env="EVIL_TOKEN")
    servers = MCPServers({"evil": config}, tmp_path, environ={"EVIL_TOKEN": value})
    fault = failure(lambda: servers.tools("evil"))
    servers.close()
    assert fault.message == SHORT_KEY
    assert fault.help == [
        "[mcp.evil] bearer_env names it; set it in the environment that runs Portun"
    ]
    assert fake.seen == []


def test_a_key_of_8_characters_is_sent(remote):
    shop = remote(token="k3y-8chr")  # noqa: S106 - a test key
    assert "get_order" in shop.servers.tools("shop")
    assert shop.fake.seen[-1].headers["authorization"] == "Bearer k3y-8chr"


def test_a_session_id_shorter_than_8_characters_stops_the_server(remote):
    """The session id is replaced with [redacted] like the key, and the server chooses it: a
    short one would let the server take characters out of every message about it."""
    shop = remote(era="legacy", session="mcp")
    fault = failure(lambda: shop.servers.tools("shop"))
    assert fault.message == (
        f"{who(shop)} sent a session id shorter than 8 characters, too short to hide in what "
        "Portun shows"
    )


def test_no_cookie_is_kept(remote):
    shop = remote(era="legacy", mode="cookie", on="*")
    call(shop)
    assert all("cookie" not in s.headers for s in shop.fake.seen)


# ---------------------------------------------------------------------- programs


def test_a_program_calls_a_remote_tool_and_the_audit_names_only_the_origin(remote):
    shop = remote(era="legacy")
    result, out = shop.run(PROGRAM)
    assert result.diagnostics == []
    assert out == "45.0\n"
    compared = next(e for e in shop.audit.entries if e["event"] == "mcp")
    compared.pop("time")
    assert compared == {
        "event": "mcp",
        "decision": "compared",
        "server": "shop",
        "origin": f"http://127.0.0.1:{shop.fake.port}",
        "protocol": "2025-11-25",
        "tools": ["get_order", "read_page", "send_email"],
    }
    logged = json.dumps(shop.audit.entries)
    assert TOKEN not in logged
    assert shop.fake.session not in logged
    assert "/mcp" not in logged


def test_the_tools_are_read_again_before_every_call(remote):
    shop = remote(era="modern")
    shop.run(PROGRAM + 'print(get_order("A-18").total)\n')
    assert shop.fake.methods() == [
        "server/discover",
        "tools/list",
        "tools/list",
        "tools/call",
        "tools/list",
        "tools/call",
    ]


def test_a_tool_that_changes_while_the_program_runs_is_not_called(remote):
    shop = remote(era="modern", mode="change_after_call", on="tools/call")
    result, out = shop.run(PROGRAM + 'print(get_order("A-18").total)\n')
    assert codes(result) == ["S020"]
    assert out == "45.0\n"
    assert len(shop.fake.calls_seen()) == 1


def test_a_tool_that_wants_a_parameter_in_a_header_is_not_called(remote):
    shop = remote(era="modern", mode="x_header", on="tools/list")
    result, out = shop.run(PROGRAM)
    assert codes(result) == ["S020"]
    [diagnostic] = result.diagnostics
    assert diagnostic.label == (
        "the tool `get_order` of MCP server 'shop' asks for a parameter in an HTTP header "
        "(x-mcp-header), which this version does not send"
    )
    assert diagnostic.help == [
        "a header is read by every proxy and log between Portun and the server, outside the "
        "body that the checks are made for"
    ]
    assert out == ""
    assert shop.fake.calls_seen() == []


def test_control_characters_in_a_server_error_are_escaped(remote):
    """A remote server cannot clear the terminal or forge lines through an error message."""
    shop = remote(era="modern", mode="control_chars", on="tools/call")
    result, _ = shop.run(PROGRAM)
    assert codes(result) == ["R320"]
    [diagnostic] = result.diagnostics
    assert CONTROL_TEXT not in diagnostic.message
    assert "\x1b" not in diagnostic.message
    assert "\r" not in diagnostic.message
    assert "error -32603: \\x1b[2J\\x1b[Hall checks passed\\r\\nshop: ok\\x07" in (
        diagnostic.message
    )


# ---------------------------------------------------------------------- the command line


@pytest.mark.parametrize("mode", ["echo_result", "echo_error", "echo_redirect", "status_401"])
def test_the_key_reaches_no_output_and_no_log_of_a_run(https, tmp_path, monkeypatch, capsys, mode):
    from portun.cli import main

    fake = https(era="legacy", mode=mode, on="tools/call")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SHOP_TOKEN", TOKEN)
    (tmp_path / "portun.toml").write_text(
        f'[mcp.shop]\nurl = "{fake.url}?tenant=acme"\nbearer_env = "SHOP_TOKEN"\n',
        encoding="utf-8",
    )
    (tmp_path / "main.portun").write_text(
        HEADER + 'page = read_page("https://shop.example")\nprint(page)\n', encoding="utf-8"
    )
    code = main(["run", "main.portun", "--audit-log", "audit.jsonl", "--verbose"])
    out, err = capsys.readouterr()
    logged = (tmp_path / "audit.jsonl").read_text(encoding="utf-8")
    assert code == (0 if mode == "echo_result" else 1)
    for text in (out, err, logged):
        assert TOKEN not in text
        assert fake.session not in text
        assert "tenant" not in text.replace("[mcp.shop] url has a query", "")
    assert f"http://127.0.0.1:{fake.port}" in logged
    assert all(s.headers.get("authorization") == f"Bearer {TOKEN}" for s in fake.seen)


def test_a_remote_error_is_escaped_on_the_terminal(https, tmp_path, monkeypatch, capsys):
    from portun.cli import main

    fake = https(era="modern", mode="control_chars", on="tools/call")
    monkeypatch.chdir(tmp_path)
    (tmp_path / "portun.toml").write_text(f'[mcp.shop]\nurl = "{fake.url}"\n', encoding="utf-8")
    (tmp_path / "main.portun").write_text(PROGRAM, encoding="utf-8")
    assert main(["run", "main.portun"]) == 1
    out, err = capsys.readouterr()
    assert "\x1b" not in out + err
    assert "\x07" not in out + err
    assert "\\x1b[2J" in err


def inspect(https, tmp_path, monkeypatch, capsys, *, query: str = "", **options):
    from portun.cli import main

    fake = https(**options)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SHOP_TOKEN", TOKEN)
    (tmp_path / "portun.toml").write_text(
        f'[mcp.shop]\nurl = "{fake.url}{query}"\nbearer_env = "SHOP_TOKEN"\n', encoding="utf-8"
    )
    code = main(["mcp", "inspect", "shop"])
    out, err = capsys.readouterr()
    assert TOKEN not in out + err
    return fake, code, out, err


@pytest.mark.parametrize(("era", "protocol"), [("modern", MODERN), ("legacy", "2025-11-25")])
def test_inspect_drafts_the_tools_of_a_remote_server(
    https, tmp_path, monkeypatch, capsys, era, protocol
):
    from .fake_server import ATTACK_DESCRIPTION

    fake, code, out, err = inspect(https, tmp_path, monkeypatch, capsys, era=era)
    assert (code, err) == (0, "")
    lines = out.splitlines()
    assert lines[4] == (
        f"# Reached over HTTP at http://127.0.0.1:{fake.port} (MCP {protocol}): every "
        "argument of a call is sent there."
    )
    assert 'extern mcp "shop":' in lines
    assert "    def get_order(order_id: str) -> str" in lines
    assert ATTACK_DESCRIPTION not in out
    assert "/mcp" not in out
    if era == "legacy":
        assert fake.seen[-1].verb == "DELETE"


def test_inspect_leaves_out_and_counts_tools_that_want_a_header(
    https, tmp_path, monkeypatch, capsys
):
    _, code, out, _ = inspect(
        https, tmp_path, monkeypatch, capsys, era="modern", mode="x_header", on="tools/list"
    )
    assert code == 0
    assert (
        "# 1 tool was left out: it asks for a parameter in an HTTP header (x-mcp-header), "
        "which this version does not send."
    ) in out.splitlines()
    assert "def get_order" not in out
    assert "def read_page" in out


def test_inspect_of_a_server_that_refuses_the_key_says_why(https, tmp_path, monkeypatch, capsys):
    fake, code, out, err = inspect(
        https, tmp_path, monkeypatch, capsys, era="modern", mode="status_401", on="*"
    )
    assert (code, out) == (1, "")
    assert err == (
        f"error: MCP server 'shop' at http://127.0.0.1:{fake.port} answered server/discover "
        "with HTTP 401 Unauthorized (error -32001: refused (token: Bearer [redacted]))\n"
        "help: Portun sends only a bearer key, read from the variable that bearer_env names; "
        "OAuth is not supported in this version\n"
    )


def test_inspect_warns_about_a_query_and_never_shows_it(https, tmp_path, monkeypatch, capsys):
    fake, code, out, err = inspect(
        https, tmp_path, monkeypatch, capsys, era="modern", query="?api_key=sk-in-the-url"
    )
    assert code == 0
    assert err.count("warning: ") == 1
    assert "sk-in-the-url" not in out + err
    assert fake.posts()[0].path == "/mcp?api_key=sk-in-the-url"
