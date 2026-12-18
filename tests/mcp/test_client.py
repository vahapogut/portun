"""The MCP client (ADR-0085): the handshake, the environment a server gets, and every way a
server can fail. Each failure is ``R320`` with a message that names the server."""

from __future__ import annotations

import os

import pytest

from portun.config import MCPServerConfig
from portun.runtime.mcp import ACCEPTED_VERSIONS, PROTOCOL_VERSION, MCPServers
from portun.runtime.values import Fault

from .conftest import UNLISTED


def failure(call) -> Fault:
    with pytest.raises(Fault) as error:
        call()
    assert error.value.code == "R320"
    return error.value


def test_the_protocol_version_is_2025_06_18():
    assert PROTOCOL_VERSION == "2025-06-18"
    assert ACCEPTED_VERSIONS == ("2025-06-18", "2025-03-26", "2024-11-05")


def test_the_handshake_offers_no_capability_and_lists_the_tools(shop):
    server = shop()
    tools = server.servers.tools("shop")
    assert list(tools) == ["get_order", "read_page", "send_email", "get-weather", "create_ticket"]
    assert server.servers.protocol("shop") == "2025-06-18"
    initialize, initialized, listing = server.received()
    assert initialize["method"] == "initialize"
    assert initialize["params"]["protocolVersion"] == "2025-06-18"
    assert initialize["params"]["capabilities"] == {}
    assert initialize["params"]["clientInfo"]["name"] == "portun"
    assert initialized == {"jsonrpc": "2.0", "method": "notifications/initialized"}
    assert listing["method"] == "tools/list"


def test_a_server_gets_only_the_variables_it_names_and_what_a_process_needs(shop):
    server = shop()
    server.servers.tools("shop")
    names = server.environment()
    assert "FAKE_MCP_LOG" in names
    assert UNLISTED not in names
    allowed = {
        "APPDATA",
        "HOMEDRIVE",
        "HOMEPATH",
        "LOCALAPPDATA",
        "PATH",
        "PATHEXT",
        "PROCESSOR_ARCHITECTURE",
        "SYSTEMDRIVE",
        "SYSTEMROOT",
        "TEMP",
        "USERNAME",
        "USERPROFILE",
        "HOME",
        "LOGNAME",
        "SHELL",
        "TERM",
        "USER",
        "FAKE_MCP_LOG",
    }
    # Python itself adds a few of its own on some systems (a virtual environment on Windows).
    assert set(names) - allowed <= {"LC_CTYPE", "__CF_USER_TEXT_ENCODING", "__PYVENV_LAUNCHER__"}


def test_a_server_starts_in_the_project_folder(shop):
    server = shop()
    server.servers.tools("shop")
    assert os.path.samefile(server.working_folder(), server.folder)


def test_tools_on_several_pages_are_all_listed(shop):
    assert len(shop("paged").servers.tools("shop")) == 5


def test_an_older_protocol_version_is_accepted(shop):
    server = shop("old_version")
    assert server.servers.protocol("shop") == "2024-11-05"


def test_an_unknown_protocol_version_is_refused(shop):
    error = failure(lambda: shop("bad_version").servers.tools("shop"))
    assert error.message == (
        "MCP server 'shop' speaks protocol version '1999-01-01'; "
        "Portun speaks 2025-06-18, 2025-03-26 and 2024-11-05"
    )


def test_a_server_that_stops_at_once(shop):
    error = failure(lambda: shop("crash_on_start").servers.tools("shop"))
    assert error.message.startswith("MCP server 'shop' stopped before it answered initialize")


def test_a_command_is_never_taken_from_the_current_folder(tmp_path, monkeypatch):
    """On Windows, ``shutil.which`` and ``CreateProcess`` look in the current folder first:
    a file dropped there would run as the server. A bare name is looked up only in the
    absolute folders of PATH; an empty or relative entry is skipped."""
    planted = tmp_path / ("portun-planted.exe" if os.name == "nt" else "portun-planted")
    planted.write_bytes(b"")
    planted.chmod(0o755)
    monkeypatch.chdir(tmp_path)
    environ = {"PATH": os.pathsep.join([".", "", "relative"])}
    servers = MCPServers({"shop": MCPServerConfig("portun-planted")}, tmp_path, environ=environ)
    try:
        error = failure(lambda: servers.tools("shop"))
    finally:
        servers.close()
    assert error.message == (
        "cannot start MCP server 'shop': the command 'portun-planted' was not found"
    )


def test_a_command_with_a_folder_is_relative_to_the_project(tmp_path):
    """``./server`` and ``tools/server`` mean the folder of portun.toml, not the current one."""
    environ = {"PATH": ""}
    config = MCPServerConfig("tools/portun-no-such-server")
    servers = MCPServers({"shop": config}, tmp_path, environ=environ)
    try:
        error = failure(lambda: servers.tools("shop"))
    finally:
        servers.close()
    assert error.message == (
        "cannot start MCP server 'shop': the command 'tools/portun-no-such-server' was not found"
    )


def test_a_command_that_does_not_exist(tmp_path):
    config = MCPServerConfig("portun-no-such-command-xyz")
    servers = MCPServers({"shop": config}, tmp_path, environ=dict(os.environ))
    try:
        error = failure(lambda: servers.tools("shop"))
    finally:
        servers.close()
    assert error.message == (
        "cannot start MCP server 'shop': the command 'portun-no-such-command-xyz' was not found"
    )


def test_a_variable_the_server_names_must_be_set(tmp_path):
    config = MCPServerConfig("python", env=("PORTUN_UNSET_TOKEN",))
    environ = {k: v for k, v in os.environ.items() if k != "PORTUN_UNSET_TOKEN"}
    servers = MCPServers({"shop": config}, tmp_path, environ=environ)
    try:
        error = failure(lambda: servers.tools("shop"))
    finally:
        servers.close()
    assert error.message == (
        "MCP server 'shop' needs the environment variable 'PORTUN_UNSET_TOKEN', which is not set"
    )


def test_an_unknown_server(tmp_path):
    servers = MCPServers({}, tmp_path, environ={})
    error = failure(lambda: servers.tools("shop"))
    assert error.message == "MCP server 'shop' is not configured in portun.toml"


def test_notifications_and_answers_to_other_requests_are_ignored(shop):
    server = shop("noise")
    assert (
        server.servers.call_tool("shop", "read_page", {"url": "x"})["content"][0]["type"] == "text"
    )


def test_requests_from_the_server_are_refused_except_ping(shop):
    """Portun offers no capability: a server cannot ask Portun's model for anything (I4)."""
    import json

    server = shop("server_request")
    result = server.servers.call_tool("shop", "read_page", {"url": "x"})
    replies = json.loads(result["content"][0]["text"])
    assert replies["ping"] == {"jsonrpc": "2.0", "id": "p1", "result": {}}
    assert replies["sampling"]["id"] == "s1"
    assert replies["sampling"]["error"]["code"] == -32601
    assert "result" not in replies["sampling"]


def test_a_server_that_does_not_answer_in_time(shop):
    server = shop("hang", timeout=1)
    error = failure(lambda: server.servers.call_tool("shop", "read_page", {"url": "x"}))
    assert error.message == "MCP server 'shop' did not answer tools/call within 1 second"


def test_a_line_that_is_not_json(shop):
    server = shop("not_json")
    error = failure(lambda: server.servers.call_tool("shop", "read_page", {"url": "x"}))
    assert error.message == "MCP server 'shop' sent a line that is not JSON"


def test_a_message_longer_than_4_mib(shop):
    server = shop("huge")
    error = failure(lambda: server.servers.call_tool("shop", "read_page", {"url": "x"}))
    assert error.message == "MCP server 'shop' sent a message longer than 4 MiB"


def test_a_json_rpc_error(shop):
    server = shop("rpc_error")
    error = failure(lambda: server.servers.call_tool("shop", "read_page", {"url": "x"}))
    assert error.message == (
        "MCP server 'shop' answered tools/call with error -32602: Unknown tool: invalid_tool_name"
    )


def test_a_server_that_stops_during_a_call(shop):
    server = shop("crash_on_call")
    error = failure(lambda: server.servers.call_tool("shop", "read_page", {"url": "x"}))
    assert error.message.startswith("MCP server 'shop' stopped before it answered tools/call")


def test_close_stops_the_server(shop):
    server = shop()
    server.servers.tools("shop")
    process = server.servers.process("shop")
    server.servers.close()
    assert process.poll() is not None


def test_a_server_at_a_url_is_never_started_as_a_command(tmp_path):
    """Until the HTTP client exists, a server at a url fails closed instead of being
    started as an empty command (ADR-0087)."""
    servers = MCPServers({"wiki": MCPServerConfig(url="https://mcp.example.com/mcp")}, tmp_path)
    fault = failure(lambda: servers.tools("wiki"))
    assert fault.message == "MCP server 'wiki' is at a url, which this version cannot reach yet"
