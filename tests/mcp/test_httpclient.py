"""The HTTP/1.1 client of MCP servers at a url (ADR-0087), against raw loopback servers: how
an answer is framed, what is sent, TLS, deadlines and proxies. Nothing leaves the machine."""

from __future__ import annotations

import contextlib
import socket
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from portun.runtime.httpclient import Endpoint, HTTPFailure, HTTPTimeout, send

from .fake_http_server import TLS


class RawServer:
    """Accepts connections on 127.0.0.1 and answers each with ``reply(request_bytes, conn)``."""

    def __init__(self, reply: Callable[[bytes, socket.socket], None], greet: bytes = b"") -> None:
        self.reply = reply
        self.greet = greet
        self.requests: list[bytes] = []
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen()
        self.port = self.sock.getsockname()[1]
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                data = b""
                conn.settimeout(5)
                try:
                    if self.greet:  # answers before it reads anything
                        conn.sendall(self.greet)
                        self.requests.append(conn.recv(65536))
                        continue
                    while b"\r\n\r\n" not in data:
                        chunk = conn.recv(65536)
                        if not chunk:
                            break
                        data += chunk
                    head, _, rest = data.partition(b"\r\n\r\n")
                    length = 0
                    for line in head.split(b"\r\n")[1:]:
                        name, _, value = line.partition(b":")
                        if name.strip().lower() == b"content-length":
                            length = int(value)
                    while len(rest) < length:
                        rest += conn.recv(65536)
                    self.requests.append(head + b"\r\n\r\n" + rest)
                    self.reply(data, conn)
                except OSError:
                    pass

    def close(self) -> None:
        self.sock.close()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/mcp?x=1"


@pytest.fixture
def raw() -> Iterator[Callable[..., RawServer]]:
    made: list[RawServer] = []

    def make(
        answer: bytes | Callable[[bytes, socket.socket], None], greet: bytes = b""
    ) -> RawServer:
        if isinstance(answer, bytes):
            data = answer

            def answer(_request: bytes, conn: socket.socket) -> None:
                conn.sendall(data)

        server = RawServer(answer, greet)
        made.append(server)
        return server

    yield make
    for server in made:
        server.close()


def post(url: str, body: bytes = b"{}", timeout: float = 5, environ=None, headers=()):
    response = send(
        Endpoint.from_url(url),
        "POST",
        [("Content-Type", "application/json"), *headers],
        body,
        deadline=time.monotonic() + timeout,
        environ=environ or {},
    )
    try:
        return response.status, dict(response.headers), b"".join(response.chunks())
    finally:
        response.close()


def failure(action: Callable[[], object]) -> str:
    with pytest.raises(HTTPFailure) as error:
        action()
    return str(error.value)


# ---------------------------------------------------------------------- endpoints


def test_an_endpoint_keeps_the_path_and_query_to_send_and_the_origin_to_show():
    endpoint = Endpoint.from_url("https://MCP.example.com/a/b?key=1")
    assert (endpoint.scheme, endpoint.host, endpoint.port) == ("https", "mcp.example.com", 443)
    assert endpoint.target == "/a/b?key=1"
    assert endpoint.origin == "https://mcp.example.com:443"
    assert Endpoint.from_url("http://[::1]:8000").target == "/"
    assert Endpoint.from_url("http://[::1]:8000").host == "::1"


# ---------------------------------------------------------------------- what is sent


def test_a_request_is_one_connection_without_compression_or_cookies(raw):
    server = raw(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")
    assert post(server.url, b'{"a":1}', headers=[("Authorization", "Bearer k")])[2] == b"ok"
    head, _, body = server.requests[0].partition(b"\r\n\r\n")
    lines = head.decode().split("\r\n")
    assert lines[0] == "POST /mcp?x=1 HTTP/1.1"
    sent = {line.split(":", 1)[0].lower(): line.split(":", 1)[1].strip() for line in lines[1:]}
    assert sent["host"] == f"127.0.0.1:{server.port}"
    assert sent["connection"] == "close"
    assert sent["accept-encoding"] == "identity"
    assert sent["content-length"] == "7"
    assert sent["user-agent"].startswith("portun/")
    assert "cookie" not in sent
    assert body == b'{"a":1}'


@pytest.mark.parametrize(
    "header", [("X-Key", "a\r\nInjected: yes"), ("X-Key", "a\nb"), ("X Bad", "v"), ("X-Key", "\0")]
)
def test_a_header_that_cannot_be_sent_is_refused_without_repeating_its_value(raw, header):
    server = raw(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")
    message = failure(lambda: post(server.url, headers=[header]))
    assert message == f"the header {header[0]!r} cannot be sent"
    assert server.requests == []


# ---------------------------------------------------------------------- framing


@pytest.mark.parametrize(
    "answer",
    [
        b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nhello",
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n2\r\nhe\r\n3;x=y\r\nllo\r\n0\r\n\r\n",
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhello\r\n0\r\nT: v\r\n\r\n",
        b"HTTP/1.0 200 OK\r\n\r\nhello",
        b"HTTP/1.1 100 Continue\r\n\r\nHTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nhello",
        b"HTTP/1.1 200 OK\nContent-Length: 5\n\nhello",
    ],
)
def test_bodies_are_read_by_length_chunks_or_until_the_end(raw, answer):
    assert post(raw(answer).url)[2] == b"hello"


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nhel", "the connection closed in the answer"),
        (b"", "the connection closed before an answer"),
        (b"SSH-2.0-OpenSSH\r\n\r\n", "the answer is not HTTP/1.1"),
        (b"HTTP/2 200\r\n\r\n", "the answer is not HTTP/1.1"),
        (b"HTTP/1.1 20 OK\r\n\r\n", "the answer is not HTTP/1.1"),
        (
            b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\nContent-Length: 6\r\n\r\nhello",
            "the answer has an invalid length",
        ),
        (b"HTTP/1.1 200 OK\r\nContent-Length: -1\r\n\r\n", "the answer has an invalid length"),
        (
            b"HTTP/1.1 200 OK\r\nContent-Length: 0x5\r\n\r\nhello",
            "the answer has an invalid length",
        ),
        (
            b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\nTransfer-Encoding: chunked\r\n\r\n",
            "the answer has an invalid length",
        ),
        (b"HTTP/1.1 200 OK\r\nTransfer-Encoding: gzip\r\n\r\n", "the answer has an invalid length"),
        (
            b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\nzz\r\n",
            "the answer has an invalid chunk",
        ),
        (
            b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n2\r\nhello\r\n",
            "the answer has an invalid chunk",
        ),
        (b"HTTP/1.1 200 OK\r\nX: a\r\n folded\r\n\r\n", "the answer has an invalid header"),
        (b"HTTP/1.1 200 OK\r\nNo colon here\r\n\r\n", "the answer has an invalid header"),
        (
            b"HTTP/1.1 200 OK\r\n" + b"X: " + b"a" * 70000 + b"\r\n\r\n",
            "the answer's headers are too long",
        ),
        (b"HTTP/1.1 200 OK\r\n" + b"X: a\r\n" * 101 + b"\r\n", "the answer's headers are too long"),
        (b"HTTP/1.1 101 Switching Protocols\r\n\r\n", "the server switched protocols"),
        (
            b"HTTP/1.1 200 OK\r\nContent-Encoding: gzip\r\nContent-Length: 0\r\n\r\n",
            "the answer is compressed",
        ),
    ],
)
def test_answers_that_cannot_be_read_safely_are_failures(raw, answer, message):
    assert failure(lambda: post(raw(answer).url)) == message


def test_repeated_headers_are_joined_and_cookies_are_dropped(raw):
    server = raw(
        b"HTTP/1.1 200 OK\r\nX-A: 1\r\nx-a: 2\r\nSet-Cookie: s=1\r\nContent-Length: 0\r\n\r\n"
    )
    status, headers, _ = post(server.url)
    assert status == 200
    assert headers["x-a"] == "1, 2"
    assert "set-cookie" not in headers


def test_a_status_is_returned_as_it_is_and_redirects_are_not_followed(raw):
    other = raw(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")
    location = f"http://127.0.0.1:{other.port}/stolen".encode()
    server = raw(
        b"HTTP/1.1 307 Temporary Redirect\r\nLocation: "
        + location
        + b"\r\nContent-Length: 0\r\n\r\n"
    )
    status, headers, _ = post(server.url)
    assert (status, headers["location"]) == (307, location.decode())
    assert other.requests == []


# ---------------------------------------------------------------------- deadlines


def test_one_deadline_bounds_a_server_that_sends_one_byte_at_a_time(raw):
    def drip(_request: bytes, conn: socket.socket) -> None:
        for byte in b"HTTP/1.1 200 OK\r\nX: " + b"a" * 1000:
            conn.sendall(bytes([byte]))
            time.sleep(0.02)

    server = raw(drip)
    started = time.monotonic()
    with pytest.raises(HTTPTimeout):
        post(server.url, timeout=1)
    assert time.monotonic() - started < 3


def test_one_deadline_bounds_a_body_that_never_ends(raw):
    def drip(_request: bytes, conn: socket.socket) -> None:
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\n")
        for _ in range(200):
            conn.sendall(b":\n")
            time.sleep(0.02)

    server = raw(drip)
    response = send(
        Endpoint.from_url(server.url), "POST", [], b"{}", deadline=time.monotonic() + 1, environ={}
    )
    with pytest.raises(HTTPTimeout):
        for _ in response.chunks():
            pass
    response.close()


# ---------------------------------------------------------------------- TLS


def test_a_certificate_signed_by_a_trusted_authority_is_accepted(https, trust_test_ca):
    server = https(era="stateless", tls="server")
    status, _, _ = post(server.url, b'{"jsonrpc": "2.0", "id": 1, "method": "server/discover"}')
    assert status == 200


def test_localhost_is_verified_by_its_name_at_a_loopback_address(https, trust_test_ca):
    server = https(era="stateless", tls="server")
    url = f"https://localhost:{server.port}/mcp"
    assert post(url, b'{"jsonrpc": "2.0", "id": 1, "method": "server/discover"}')[0] == 200


@pytest.mark.parametrize(
    ("tls", "reason"),
    [("self", "self signed certificate"), ("other", "IP address mismatch")],
)
def test_a_certificate_that_cannot_be_verified_is_a_failure(https, trust_test_ca, tls, reason):
    server = https(era="stateless", tls=tls)
    message = failure(lambda: post(server.url))
    assert message.startswith("the server's certificate could not be verified: ")
    assert reason in message
    assert server.seen == []


def test_an_authority_that_is_not_trusted_is_a_failure(https, monkeypatch):
    monkeypatch.setenv("SSL_CERT_FILE", str(TLS / "self.crt"))
    server = https(era="stateless", tls="server")
    assert failure(lambda: post(server.url)).startswith(
        "the server's certificate could not be verified: "
    )
    assert server.seen == []


def test_tls_is_never_downgraded_to_plain_text(raw, trust_test_ca):
    """A server that answers a TLS hello in plain text is a failure, not a reason to retry
    without TLS."""
    server = raw(b"", greet=b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")
    message = failure(lambda: post(f"https://127.0.0.1:{server.port}/mcp"))
    assert message == "the TLS handshake with the server failed"
    assert all(not request.startswith(b"POST") for request in server.requests)


# ---------------------------------------------------------------------- proxies


class ConnectProxy:
    """A CONNECT proxy on 127.0.0.1 that sends every tunnel to one local port and keeps the
    bytes it relays, so a test can look for the key in them."""

    def __init__(self, target_port: int, status: bytes = b"200 Connection established") -> None:
        self.target_port = target_port
        self.status = status
        self.connects: list[bytes] = []
        self.relayed = bytearray()
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen()
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                client, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._tunnel, args=(client,), daemon=True).start()

    def _tunnel(self, client: socket.socket) -> None:
        with client:
            head = b""
            while b"\r\n\r\n" not in head:
                chunk = client.recv(4096)
                if not chunk:
                    return
                head += chunk
            self.connects.append(head)
            client.sendall(b"HTTP/1.1 " + self.status + b"\r\n\r\n")
            if not self.status.startswith(b"200"):
                return
            with socket.create_connection(("127.0.0.1", self.target_port)) as upstream:
                back = threading.Thread(target=self._pump, args=(upstream, client), daemon=True)
                back.start()
                self._pump(client, upstream)
                back.join(5)

    def _pump(self, source: socket.socket, sink: socket.socket) -> None:
        try:
            while chunk := source.recv(65536):
                self.relayed.extend(chunk)
                sink.sendall(chunk)
        except OSError:
            pass
        for end in (source, sink):
            with contextlib.suppress(OSError):
                end.shutdown(socket.SHUT_RDWR)

    def close(self) -> None:
        self.sock.close()


def test_a_proxy_from_the_environment_tunnels_tls_end_to_end(https, trust_test_ca):
    server = https(era="stateless", tls="server")
    proxy = ConnectProxy(server.port)
    environ = {"HTTPS_PROXY": f"http://user:pw@127.0.0.1:{proxy.port}"}
    secret = ("Authorization", "Bearer sk-proxy-must-not-see")
    try:
        status, _, _ = post(
            f"https://mcp.test:{server.port}/mcp",
            b'{"jsonrpc": "2.0", "id": 1, "method": "server/discover"}',
            environ=environ,
            headers=[secret],
        )
    finally:
        proxy.close()
    assert status == 200
    connect = proxy.connects[0].decode()
    assert connect.startswith(f"CONNECT mcp.test:{server.port} HTTP/1.1\r\n")
    assert "Proxy-Authorization: Basic dXNlcjpwdw==" in connect
    assert b"sk-proxy-must-not-see" not in proxy.relayed
    assert b"server/discover" not in proxy.relayed
    assert server.seen[0].headers["authorization"] == "Bearer sk-proxy-must-not-see"


@pytest.mark.parametrize(
    "no_proxy", ["mcp.test", ".test", "*", "other.example,mcp.test:443,mcp.test"]
)
def test_no_proxy_names_hosts_reached_without_one(no_proxy):
    from portun.runtime.httpclient import proxy_for

    environ = {"https_proxy": "http://127.0.0.1:9", "NO_PROXY": no_proxy}
    assert proxy_for("mcp.test", 443, environ) is None
    assert proxy_for("mcp.example", 443, {"https_proxy": "http://127.0.0.1:9"}) == (
        "127.0.0.1",
        9,
        None,
    )


def test_a_loopback_server_never_goes_through_a_proxy():
    from portun.runtime.httpclient import proxy_for

    environ = {"HTTPS_PROXY": "http://127.0.0.1:9"}
    for host in ("127.0.0.1", "::1", "localhost"):
        assert proxy_for(host, 443, environ) is None


@pytest.mark.parametrize(
    "proxy", ["https://proxy.example:8443", "socks5://127.0.0.1:1080", "http://", "http://h:x"]
)
def test_a_proxy_that_is_not_an_http_address_is_a_failure(proxy):
    from portun.runtime.httpclient import proxy_for

    with pytest.raises(HTTPFailure) as error:
        proxy_for("mcp.example", 443, {"HTTPS_PROXY": proxy})
    assert str(error.value) == "HTTPS_PROXY is not an http:// proxy address"
    assert "proxy.example" not in str(error.value)


def test_a_proxy_that_refuses_the_tunnel_is_a_failure(https, trust_test_ca):
    server = https(era="stateless", tls="server")
    proxy = ConnectProxy(server.port, status=b"403 Forbidden")
    environ = {"HTTPS_PROXY": f"http://127.0.0.1:{proxy.port}"}
    try:
        message = failure(lambda: post(f"https://mcp.test:{server.port}/mcp", environ=environ))
    finally:
        proxy.close()
    assert message == "the proxy refused to connect to the server (HTTP 403)"
    assert server.seen == []


def test_the_test_certificates_are_there():
    assert {path.name for path in Path(TLS).iterdir()} >= {
        "ca.crt",
        "server.crt",
        "server.key",
        "other.crt",
        "other.key",
        "self.crt",
        "self.key",
    }
