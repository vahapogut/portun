"""The helpdesk of this folder as an MCP server over Streamable HTTP (MCP 2026-07-28).

Start it from this folder, in a terminal of its own:

    python helpdesk_http_server.py              # http://127.0.0.1:8765/mcp
    python helpdesk_http_server.py --port 0     # any free port; the address is printed

It listens on 127.0.0.1 only and uses only the Python standard library. If another program
already listens on the port, it stops with an error instead of sharing the port. When HELPDESK_TOKEN
is set in its environment, every request must carry `Authorization: Bearer <that value>`:
Portun sends it because over_http/portun.toml says `bearer_env = "HELPDESK_TOKEN"`. The
tools are those of helpdesk_server.py, and a sent reply is written to outbox.jsonl here.

MCP 2026-07-28 has no session and no `initialize`: every request carries its protocol version
in `_meta` and in the `MCP-Protocol-Version` header, and the `Mcp-Method` header repeats the
method of the body. A client finds the server with `server/discover`.
"""

from __future__ import annotations

import argparse
import errno
import hmac
import json
import os
import socket
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from helpdesk_server import TOOLS, call

VERSION = "2026-07-28"
MAX_BODY = 1024 * 1024


class Helpdesk(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    token = os.environ.get("HELPDESK_TOKEN") or None

    def log_message(self, format: str, *args: Any) -> None:
        pass  # quiet: the outbox shows what happened

    def do_GET(self) -> None:
        self.send(405, None)  # no stream to open: answers come with each request

    do_DELETE = do_GET

    def do_POST(self) -> None:
        if self.path != "/mcp":
            self.send(404, None)
            return
        if self.token is not None:
            given = self.headers.get("Authorization", "")
            if not hmac.compare_digest(given.encode(), f"Bearer {self.token}".encode()):
                self.send(401, None)
                return
        length = int(self.headers.get("Content-Length") or 0)
        if not 0 < length <= MAX_BODY:
            self.send(400, None)
            return
        try:
            message = json.loads(self.rfile.read(length))
        except ValueError:
            self.send(400, None)
            return
        if not isinstance(message, dict) or "method" not in message:
            self.send(400, None)
            return
        if "id" not in message:
            self.send(202, None)  # a notification
            return
        self.answer(message)

    def answer(self, message: dict[str, Any]) -> None:
        method, ident = message["method"], message["id"]
        params = message.get("params") or {}
        meta = params.get("_meta") or {}
        version = meta.get("io.modelcontextprotocol/protocolVersion")
        if version != VERSION or self.headers.get("MCP-Protocol-Version") != version:
            data = {"supported": [VERSION], "requested": version}
            error = {"code": -32022, "message": "Unsupported protocol version", "data": data}
            self.send(400, {"jsonrpc": "2.0", "id": ident, "error": error})
            return
        if self.headers.get("Mcp-Method") != method:
            error = {"code": -32020, "message": "Header mismatch"}
            self.send(400, {"jsonrpc": "2.0", "id": ident, "error": error})
            return
        if method == "server/discover":
            result: dict[str, Any] = {
                "supportedVersions": [VERSION],
                "capabilities": {"tools": {}},
                "_meta": {"io.modelcontextprotocol/serverInfo": {"name": "helpdesk"}},
            }
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            if self.headers.get("Mcp-Name") != params.get("name"):
                error = {"code": -32020, "message": "Header mismatch"}
                self.send(400, {"jsonrpc": "2.0", "id": ident, "error": error})
                return
            result = call(params.get("name", ""), params.get("arguments") or {})
        else:
            error = {"code": -32601, "message": "Method not found"}
            self.send(404, {"jsonrpc": "2.0", "id": ident, "error": error})
            return
        result = {"resultType": "complete", **result}
        self.send(200, {"jsonrpc": "2.0", "id": ident, "result": result})

    def send(self, status: int, message: dict[str, Any] | None) -> None:
        body = b"" if message is None else json.dumps(message).encode("utf-8")
        self.send_response(status)
        if message is not None:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class Server(ThreadingHTTPServer):
    """The HTTP server, which never shares its port.

    On Windows, SO_REUSEADDR (which the standard library's HTTP server sets) lets a second
    socket listen on a port that is in use, and a connection then reaches either of them: a
    program started second could answer in place of this server and receive the key. There
    the port is bound with SO_EXCLUSIVEADDRUSE instead, so binding a port in use fails. On
    other systems SO_REUSEADDR only lets a server restart while old connections close, and it
    is kept."""

    if sys.platform == "win32":
        allow_reuse_address = False

        def server_bind(self) -> None:
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            super().server_bind()


IN_USE = {errno.EADDRINUSE, getattr(errno, "WSAEADDRINUSE", errno.EADDRINUSE)}
if sys.platform == "win32":
    IN_USE.add(errno.WSAEACCES)  # a port bound exclusively by another program, or reserved


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8765)
    port = parser.parse_args().port
    try:
        server = Server(("127.0.0.1", port), Helpdesk)
    except OSError as error:
        if error.errno not in IN_USE:
            raise
        sys.exit(
            f"error: port {port} of 127.0.0.1 is in use by another program; stop it, or start "
            "this server on a free port with --port"
        )
    print(f"listening on http://127.0.0.1:{server.server_address[1]}/mcp", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
