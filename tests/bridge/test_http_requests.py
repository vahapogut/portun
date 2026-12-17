"""Where a request of ``portun.std.http`` may end up (ADR-0078, addendum).

``url`` is a ``dest[str]``, so the program chooses the server. A redirect would let the
server choose another one, and ``fetch_public`` would then label what an address inside the
network returns as public. So no request follows a redirect to another server, and
``fetch_public`` refuses a peer that is not an address on the public internet.

Everything runs against servers on the loopback interface (ADR-0004).
"""

from __future__ import annotations

import io
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from portun.driver import run_source
from portun.runtime.audit import MemoryAudit
from portun.runtime.context import Services
from portun.runtime.python_bridge import PythonExterns
from portun.source import Source
from portun.std import http

DEFS = Path(__file__).resolve().parents[2] / "defs"


class _Server:
    def __init__(self) -> None:
        self.seen: list[str] = []
        self.other = ""
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _answer(self) -> None:
                outer.seen.append(f"{self.command} {self.path}")
                length = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(length)
                target = {
                    "/to-other": outer.other + "/secret",
                    "/hop": "/page",
                    "/hop-absolute": outer.url + "/page",
                }.get(self.path)
                if target is not None:
                    self.send_response(302)
                    self.send_header("Location", target)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                body = b"<p>internal</p>" if self.path == "/secret" else b"<p>page</p>"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = _answer
            do_POST = _answer

            def log_message(self, *args: object) -> None:
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join()


@pytest.fixture
def servers():
    first, second = _Server(), _Server()
    first.other = second.url
    try:
        yield first, second
    finally:
        first.stop()
        second.stop()


@pytest.fixture
def loopback_counts_as_public(monkeypatch):
    """The only servers a test may reach are on loopback, which ``fetch_public`` refuses."""
    asked: list[str] = []

    def is_public(address: str) -> bool:
        asked.append(address)
        return True

    monkeypatch.setattr(http, "_is_public", is_public)
    return asked


# ------------------------------------------------------------------ redirects


@pytest.mark.parametrize("name", ["fetch", "fetch_text", "fetch_public"])
def test_a_redirect_to_another_server_is_not_followed(servers, loopback_counts_as_public, name):
    first, second = servers
    with pytest.raises(http.HTTPError) as error:
        getattr(http, name)(first.url + "/to-other")
    assert str(error.value) == (
        f"the redirect to another server was not followed: '127.0.0.1:{second.port}'"
    )
    assert second.seen == []


def test_a_post_is_not_redirected_to_another_server(servers):
    first, second = servers
    with pytest.raises(http.HTTPError, match=rf"another server.*127\.0\.0\.1:{second.port}"):
        http.post(first.url + "/to-other", "data")
    assert first.seen == ["POST /to-other"]
    assert second.seen == []


@pytest.mark.parametrize("path", ["/hop", "/hop-absolute"])
def test_a_redirect_on_the_same_server_is_followed(servers, path):
    first, _ = servers
    assert http.fetch(first.url + path) == "<p>page</p>"
    assert first.seen == [f"GET {path}", "GET /page"]


@pytest.mark.parametrize(
    ("old", "new", "same"),
    [
        ("http://a.example/x", "http://a.example/y", True),
        ("http://a.example/x", "http://A.EXAMPLE/y", True),
        ("http://a.example:80/x", "http://a.example/y", True),
        ("https://a.example/x", "https://a.example:443/y", True),
        ("http://a.example/x", "https://a.example/y", True),
        ("http://a.example:8801/x", "http://a.example:8801/y", True),
        ("http://a.example/x", "http://b.example/x", False),
        ("http://a.example/x", "http://a.example.evil.example/x", False),
        ("http://a.example/x", "http://a.example@b.example/x", False),
        ("http://a.example/x", "http://sub.a.example/x", False),
        ("http://a.example:8801/x", "http://a.example:8802/x", False),
        ("http://a.example/x", "http://a.example:8080/x", False),
        ("https://a.example/x", "http://a.example/x", False),
        ("http://a.example:8080/x", "https://a.example:8443/x", False),
        ("http://a.example:8080/x", "https://a.example/x", False),
        ("http://a.example/x", "https://a.example:8443/x", False),
        ("http://a.example/x", "http://a.example:notaport/x", False),
        ("http://a.example/x", "http:///x", False),
    ],
)
def test_what_counts_as_the_same_server(old, new, same):
    """The same host name and the same port; the one change of scheme that is allowed is
    http to https between the default ports. Another port is another service."""
    assert http._same_server(old, new) is same


def test_the_error_does_not_print_what_the_server_wrote_as_it_is():
    """The target of a redirect is text from the server: the message shows it quoted."""
    target = http._target("http://a.example\x1b[2K:8802/x")
    assert "\x1b" not in target
    assert target.startswith("'")
    assert target.endswith("'")


# ------------------------------------------------------------------ fetch_public


def test_fetch_public_refuses_an_address_that_is_not_on_the_internet(servers):
    first, _ = servers
    with pytest.raises(http.HTTPError) as error:
        http.fetch_public(first.url + "/page")
    assert str(error.value) == (
        "fetch_public only reads addresses on the public internet, and 127.0.0.1 is not one"
    )
    assert first.seen == []


def test_fetch_and_fetch_text_still_read_a_local_address(servers):
    first, _ = servers
    assert http.fetch(first.url + "/page") == "<p>page</p>"
    assert http.fetch_text(first.url + "/page") == "page"


def test_the_check_is_on_the_address_that_was_reached_not_on_the_name(servers):
    """A name that resolves to a local address is refused like the address itself, so a DNS
    answer cannot get around the check."""
    first, _ = servers
    with pytest.raises(http.HTTPError, match=r"public internet, and .* is not one"):
        http.fetch_public(f"http://localhost:{first.port}/page")
    assert first.seen == []


def test_fetch_public_asks_about_the_peer_of_the_connection(servers, loopback_counts_as_public):
    first, _ = servers
    assert http.fetch_public(first.url + "/hop") == "<p>page</p>"
    assert set(loopback_counts_as_public) == {"127.0.0.1"}
    assert len(loopback_counts_as_public) >= 1


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "127.8.8.8",
        "10.0.0.1",
        "172.16.0.1",
        "192.168.1.1",
        "169.254.169.254",
        "100.64.0.1",
        "0.0.0.0",  # noqa: S104
        "224.0.0.1",
        "255.255.255.255",
        "::1",
        "::",
        "fe80::1",
        "fe80::1%eth0",
        "fc00::1",
        "fd12:3456::1",
        "::ffff:127.0.0.1",
        "::ffff:10.0.0.1",
        "::ffff:169.254.169.254",
        "64:ff9b::a00:1",
        "2002:a00:1::1",
        "not an address",
        "",
    ],
)
def test_addresses_that_are_not_public(address):
    assert http._is_public(address) is False


@pytest.mark.parametrize(
    "address", ["93.184.216.34", "8.8.8.8", "2606:4700:4700::1111", "::ffff:8.8.8.8"]
)
def test_addresses_that_are_public(address):
    assert http._is_public(address) is True


@pytest.mark.parametrize("variable", ["http_proxy", "HTTP_PROXY"])
def test_fetch_public_does_not_go_through_a_proxy(monkeypatch, variable):
    """Behind a proxy the peer is the proxy, and the address the proxy reaches cannot be
    checked. That is said, not hidden."""
    for name in ("http_proxy", "HTTP_PROXY", "no_proxy", "NO_PROXY", "REQUEST_METHOD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(variable, "http://127.0.0.1:9")
    with pytest.raises(http.HTTPError) as error:
        http.fetch_public("http://public.example/page")
    assert str(error.value) == (
        "fetch_public cannot check the address a proxy reaches; use fetch, whose result is private"
    )


# ------------------------------------------------------------------ through a program


def run(text: str):
    defs = "".join(
        (DEFS / f"{n}.portun").read_text(encoding="utf-8") + "\n" for n in ("http", "issues")
    )
    services = Services(externs=PythonExterns(), audit=MemoryAudit())
    return run_source(
        Source(defs + text, path="main.portun"), stdout=io.StringIO(), services=services
    )


def test_a_server_cannot_send_a_public_fetch_to_a_service_inside_the_network(servers):
    """The finding: ``fetch_public`` of a page that redirects to another local service gave
    that service's answer the public label, and ``post_comment`` published it."""
    first, second = servers
    result = run(f'page = fetch_public("{first.url}/to-other")\npost_comment(1, page)\n')
    assert result.executed
    assert result.error is not None
    assert "public internet" in str(result.error)
    assert second.seen == []


# ------------------------------------------------------------------ IPv6: global unicast only


@pytest.mark.parametrize(
    "address",
    [
        "::127.0.0.1",  # IPv4-compatible, deprecated: an IPv4 address in the low bits
        "::10.0.0.1",
        "::8.8.8.8",
        "::2",
        "5f00::1",  # SRv6 block, outside 2000::/3
        "100::1",  # discard prefix
        "4000::1",  # unassigned
        "8000::1",
        "e000::1",
        "fc00::1",
        "fe80::1",
        "fec0::1",
        "ff0e::1",
    ],
)
def test_an_ipv6_address_outside_global_unicast_is_not_public(address):
    """Only 2000::/3 is given out as global unicast. An address anywhere else is refused,
    whatever the tables of the Python version say about it."""
    assert http._is_public(address) is False


@pytest.mark.parametrize(
    "address", ["2606:4700:4700::1111", "2a00:1450:4001:81b::200e", "2606:4700:4700::1111%eth0"]
)
def test_an_ipv6_address_inside_global_unicast_can_be_public(address):
    assert http._is_public(address) is True


@pytest.mark.parametrize("address", ["2001:db8::1", "2002:7f00:1::1", "2001:0:4136:e378::1"])
def test_inside_global_unicast_the_reserved_blocks_are_still_refused(address):
    assert http._is_public(address) is False
