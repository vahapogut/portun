"""A small HTTP/1.1 client for MCP servers at a url (ADR-0087), standard library only.

Not ``urllib.request``: it follows redirects, can keep cookies, picks proxies on its own, and
its timeout bounds each read, not a request. Here a request opens one connection and sends
``Connection: close``; one deadline bounds resolving, connecting, TLS and every byte of the
answer, so a server that sends a byte at a time is cut off. A status is returned as it is:
a redirect is never followed, so a header given for one origin reaches no other.

TLS is always verified, with the system's trust store and host name checking (TLS 1.2 or
later), and there is no way to turn that off. A proxy is used only through ``CONNECT``: TLS
runs end to end to the server, so the proxy sees the host and the port, never a header.

Every failure is an :class:`HTTPFailure` with Portun's own text. It never quotes the server
and never names more of an address than its origin, so a key in a header, a path or a
query cannot reach a message through it.
"""

from __future__ import annotations

import base64
import contextlib
import ipaddress
import re
import socket
import ssl
import sys
import threading
import time
import urllib.request
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Final
from urllib.parse import unquote, urlsplit

from portun import __version__
from portun.config import LOOPBACK_HOSTS, url_origin

MAX_HEAD: Final = 64 * 1024
"""The longest status line and headers of an answer, in bytes."""
MAX_HEADER_LINES: Final = 100
_MAX_CHUNK_LINE: Final = 1024
_READ: Final = 65536
_TOKEN: Final = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
_VALUE: Final = re.compile(r"[\t\x20-\x7e]*")
_STATUS: Final = re.compile(rb"HTTP/1\.[01] ([1-9][0-9][0-9])(?: .*)?")


class HTTPFailure(Exception):
    """A request that failed. The message is Portun's own text (see the module docstring)."""


class HTTPTimeout(HTTPFailure):
    """The deadline passed."""

    def __init__(self) -> None:
        super().__init__("the deadline passed")


@dataclass(frozen=True, slots=True)
class Endpoint:
    """Where requests go: what is connected to, what is sent, and the origin, which is all
    of the address that may be shown."""

    scheme: str
    host: str
    port: int
    target: str
    origin: str

    @classmethod
    def from_url(cls, url: str) -> Endpoint:
        """An endpoint for a url that ``portun.config.url_problem`` accepted."""
        parts = urlsplit(url)
        scheme = parts.scheme.lower()
        target = parts.path or "/"
        if parts.query:
            target += "?" + parts.query
        port = parts.port or (443 if scheme == "https" else 80)
        host = (parts.hostname or "").lower()
        return cls(scheme, host, port, target, url_origin(parts))

    @property
    def authority(self) -> str:
        """The ``Host`` header: the port only when it is not the default one."""
        default = 443 if self.scheme == "https" else 80
        return self._host if self.port == default else f"{self._host}:{self.port}"

    @property
    def authority_with_port(self) -> str:
        """What ``CONNECT`` asks a proxy for."""
        return f"{self._host}:{self.port}"

    @property
    def _host(self) -> str:
        return f"[{self.host}]" if ":" in self.host else self.host


def is_loopback(host: str) -> bool:
    return host.lower() in LOOPBACK_HOSTS


# ---------------------------------------------------------------------- reading with a deadline


class _Stream:
    """A socket read through a buffer, every read bounded by the deadline."""

    def __init__(self, sock: socket.socket, deadline: float) -> None:
        self.sock = sock
        self.deadline = deadline
        self.buffer = bytearray()
        self.ended = False

    def _fill(self) -> bool:
        if self.ended:
            return False
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise HTTPTimeout
        self.sock.settimeout(remaining)
        try:
            chunk = self.sock.recv(_READ)
        except TimeoutError:
            raise HTTPTimeout from None
        except ssl.SSLError:
            raise HTTPFailure("the TLS connection failed") from None
        except OSError:
            raise HTTPFailure("the connection failed") from None
        if not chunk:
            self.ended = True
            return False
        self.buffer.extend(chunk)
        return True

    def line(self, limit: int, too_long: str, closed: str) -> bytes:
        """One line without its LF (and CR), at most ``limit`` bytes."""
        while True:
            end = self.buffer.find(b"\n")
            if end >= 0:
                if end > limit:
                    raise HTTPFailure(too_long)
                line = bytes(self.buffer[:end])
                del self.buffer[: end + 1]
                return line[:-1] if line.endswith(b"\r") else line
            if len(self.buffer) > limit:
                raise HTTPFailure(too_long)
            if not self._fill():
                raise HTTPFailure(closed)

    def some(self, at_most: int) -> bytes:
        """Up to ``at_most`` bytes, at least one; empty only at the end of the stream."""
        if not self.buffer and not self._fill():
            return b""
        data = bytes(self.buffer[:at_most])
        del self.buffer[:at_most]
        return data


# ---------------------------------------------------------------------- answers


class Response:
    """An answer: its status, its headers (lowercase names; a repeated header joined with
    ``, ``; ``Set-Cookie`` dropped, since no cookie is ever kept) and its body, read as it
    arrives with :meth:`chunks`."""

    def __init__(self, stream: _Stream, status: int, headers: dict[str, str], method: str) -> None:
        self._stream = stream
        self.status = status
        self.headers: Mapping[str, str] = headers
        self._framing = _framing(status, headers, method)

    def chunks(self) -> Iterator[bytes]:
        kind, length = self._framing
        stream = self._stream
        if kind == "none":
            return
        if kind == "length":
            left = length
            while left > 0:
                data = stream.some(min(left, _READ))
                if not data:
                    raise HTTPFailure("the connection closed in the answer")
                left -= len(data)
                yield data
            return
        if kind == "close":
            while data := stream.some(_READ):
                yield data
            return
        yield from self._chunked()

    def _chunked(self) -> Iterator[bytes]:
        stream = self._stream
        closed = "the connection closed in the answer"
        while True:
            line = stream.line(_MAX_CHUNK_LINE, "the answer has an invalid chunk", closed)
            size_text = line.split(b";", 1)[0].strip()
            if not size_text or not all(c in b"0123456789abcdefABCDEF" for c in size_text):
                raise HTTPFailure("the answer has an invalid chunk")
            size = int(size_text, 16)
            if size == 0:
                for _ in range(MAX_HEADER_LINES + 1):  # trailers, ignored
                    if not stream.line(MAX_HEAD, "the answer's headers are too long", closed):
                        return
                raise HTTPFailure("the answer's headers are too long")
            left = size
            while left > 0:
                data = stream.some(min(left, _READ))
                if not data:
                    raise HTTPFailure(closed)
                left -= len(data)
                yield data
            if stream.line(2, "the answer has an invalid chunk", closed) != b"":
                raise HTTPFailure("the answer has an invalid chunk")

    def read(self, limit: int, too_long: str) -> bytes:
        """The whole body, failing with ``too_long`` past ``limit`` bytes."""
        body = bytearray()
        for chunk in self.chunks():
            body.extend(chunk)
            if len(body) > limit:
                raise HTTPFailure(too_long)
        return bytes(body)

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self._stream.sock.close()


def _framing(status: int, headers: Mapping[str, str], method: str) -> tuple[str, int]:
    """How the body ends (RFC 9112 section 6.3), strictly: anything ambiguous fails."""
    if method == "HEAD" or status in (204, 304) or status < 200:
        return "none", 0
    encoding = headers.get("transfer-encoding")
    length = headers.get("content-length")
    if encoding is not None:
        if length is not None or encoding.strip().lower() != "chunked":
            raise HTTPFailure("the answer has an invalid length")
        return "chunked", 0
    if length is not None:
        if not length.isdigit() or not length.isascii():
            raise HTTPFailure("the answer has an invalid length")
        return "length", int(length)
    return "close", 0


def _read_head(stream: _Stream) -> tuple[int, dict[str, str]]:
    """The status and headers of the final answer; informational answers are skipped."""
    too_long = "the answer's headers are too long"
    while True:
        try:
            first = stream.line(MAX_HEAD, too_long, "the connection closed before an answer")
        except HTTPFailure as failure:
            if str(failure) == too_long:
                raise HTTPFailure("the answer is not HTTP/1.1") from None
            raise
        match = _STATUS.fullmatch(first)
        if match is None:
            raise HTTPFailure("the answer is not HTTP/1.1")
        status = int(match.group(1))
        headers: dict[str, str] = {}
        size = len(first)
        for count in range(MAX_HEADER_LINES + 1):
            line = stream.line(MAX_HEAD, too_long, "the connection closed in the answer")
            size += len(line) + 2
            if size > MAX_HEAD:
                raise HTTPFailure(too_long)
            if not line:
                break
            if count == MAX_HEADER_LINES:
                raise HTTPFailure(too_long)
            name_bytes, colon, value_bytes = line.partition(b":")
            name = name_bytes.decode("latin-1")
            if not colon or not _TOKEN.fullmatch(name):
                raise HTTPFailure("the answer has an invalid header")
            value = value_bytes.decode("latin-1").strip(" \t")
            key = name.lower()
            if key == "set-cookie":
                continue
            if key in ("content-length", "transfer-encoding") and key in headers:
                raise HTTPFailure("the answer has an invalid length")
            headers[key] = f"{headers[key]}, {value}" if key in headers else value
        if status == 101:
            raise HTTPFailure("the server switched protocols")
        if status >= 200:
            if headers.get("content-encoding", "identity").strip().lower() != "identity":
                raise HTTPFailure("the answer is compressed")
            return status, headers


# ---------------------------------------------------------------------- connecting


def _remaining(deadline: float) -> float:
    left = deadline - time.monotonic()
    if left <= 0:
        raise HTTPTimeout
    return left


def _resolve(host: str, port: int, deadline: float) -> list[tuple[int, tuple[str, int]]]:
    """The addresses of ``host``, within the deadline (``getaddrinfo`` has no timeout of its
    own, so it runs in a thread that is left behind if it takes too long)."""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        family = socket.AF_INET6 if address.version == 6 else socket.AF_INET
        return [(family, (host, port))]
    found: list[object] = []

    def lookup() -> None:
        try:
            found.append(socket.getaddrinfo(host, port, type=socket.SOCK_STREAM))
        except (OSError, UnicodeError) as error:
            found.append(error)

    thread = threading.Thread(target=lookup, name="portun-resolve", daemon=True)
    thread.start()
    thread.join(_remaining(deadline))
    if not found:
        raise HTTPTimeout
    result = found[0]
    if isinstance(result, BaseException):
        raise HTTPFailure("the server's host name could not be resolved")
    addresses = [(info[0], (str(info[4][0]), port)) for info in result]  # type: ignore[union-attr]
    if host == "localhost":  # only ever the loopback addresses it resolves to
        addresses = [a for a in addresses if ipaddress.ip_address(a[1][0]).is_loopback]
        if not addresses:
            raise HTTPFailure("localhost does not resolve to a loopback address")
    return addresses


def _connect(host: str, port: int, deadline: float) -> socket.socket:
    addresses = _resolve(host, port, deadline)
    for family, address in addresses:
        sock = socket.socket(family, socket.SOCK_STREAM)
        try:
            sock.settimeout(_remaining(deadline))
            sock.connect(address)
        except TimeoutError:
            sock.close()
            raise HTTPTimeout from None
        except OSError:
            sock.close()
            continue
        except BaseException:
            sock.close()
            raise
        return sock
    raise HTTPFailure("could not connect to the server")


def proxy_for(
    host: str, port: int, environ: Mapping[str, str]
) -> tuple[str, int, str | None] | None:
    """The proxy to reach ``host`` through, as (host, port, Proxy-Authorization value), or
    None. ``https_proxy``/``HTTPS_PROXY`` and ``no_proxy``/``NO_PROXY`` decide; when the
    environment names none of them, the system settings of Windows and macOS do. A loopback
    server is never reached through a proxy."""
    if is_loopback(host):
        return None
    keys = ("https_proxy", "HTTPS_PROXY", "no_proxy", "NO_PROXY")
    if any(key in environ for key in keys):
        proxy = environ.get("https_proxy") or environ.get("HTTPS_PROXY") or ""
        no_proxy = environ.get("no_proxy") or environ.get("NO_PROXY") or ""
        if not proxy or _bypassed(host, port, no_proxy):
            return None
    else:
        proxy = _system_proxy(host)
        if proxy is None:
            return None
    return _proxy_address(proxy)


def _bypassed(host: str, port: int, no_proxy: str) -> bool:
    for entry in (item.strip().lower() for item in no_proxy.split(",")):
        if not entry:
            continue
        if entry == "*":
            return True
        name, _, entry_port = entry.rpartition(":") if entry.count(":") == 1 else (entry, "", "")
        if entry_port and entry_port != str(port):
            continue
        name = name.lstrip(".")
        if host == name or host.endswith("." + name):
            return True
    return False


def _system_proxy(host: str) -> str | None:
    if sys.platform == "win32":
        proxies = getattr(urllib.request, "getproxies_registry", dict)()
        bypass = getattr(urllib.request, "proxy_bypass_registry", None)
    elif sys.platform == "darwin":
        proxies = getattr(urllib.request, "getproxies_macosx_sysconf", dict)()
        bypass = getattr(urllib.request, "proxy_bypass_macosx_sysconf", None)
    else:
        return None
    proxy = proxies.get("https")
    if not proxy or (bypass is not None and bypass(host)):
        return None
    return str(proxy)


def _proxy_address(proxy: str) -> tuple[str, int, str | None]:
    failure = HTTPFailure("HTTPS_PROXY is not an http:// proxy address")
    try:
        parts = urlsplit(proxy)
        port = parts.port or 80
    except ValueError:
        raise failure from None
    if parts.scheme.lower() != "http" or not parts.hostname:
        raise failure
    auth = None
    if parts.username is not None:
        user = unquote(parts.username)
        password = unquote(parts.password or "")
        auth = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode("ascii")
    return parts.hostname, port, auth


def _tunnel(
    endpoint: Endpoint, proxy: tuple[str, int, str | None], deadline: float
) -> socket.socket:
    host, port, auth = proxy
    sock = _connect(host, port, deadline)
    try:
        lines = [f"CONNECT {endpoint.authority_with_port} HTTP/1.1"]
        lines.append(f"Host: {endpoint.authority_with_port}")
        if auth is not None:
            lines.append(f"Proxy-Authorization: {auth}")
        sock.settimeout(_remaining(deadline))
        sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1"))
        stream = _Stream(sock, deadline)
        try:
            status, _ = _read_head(stream)
        except HTTPTimeout:
            raise
        except HTTPFailure:
            raise HTTPFailure("the proxy did not answer as an HTTP proxy") from None
        if status != 200:
            raise HTTPFailure(f"the proxy refused to connect to the server (HTTP {status})")
        if stream.buffer:
            raise HTTPFailure("the proxy did not answer as an HTTP proxy")
        return sock
    except BaseException:
        sock.close()
        raise


def _open(endpoint: Endpoint, deadline: float, environ: Mapping[str, str]) -> socket.socket:
    proxy = proxy_for(endpoint.host, endpoint.port, environ) if endpoint.scheme == "https" else None
    if proxy is None:
        sock = _connect(endpoint.host, endpoint.port, deadline)
    else:
        sock = _tunnel(endpoint, proxy, deadline)
    if endpoint.scheme == "http":
        if not is_loopback(endpoint.host):  # config refuses it; this is the second lock
            sock.close()
            raise HTTPFailure("plain http:// is only for a loopback server")
        return sock
    try:
        context = ssl.create_default_context()  # made here: SSL_CERT_FILE is read now
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        sock.settimeout(_remaining(deadline))
        return context.wrap_socket(sock, server_hostname=endpoint.host)
    except ssl.SSLCertVerificationError as error:
        sock.close()
        reason = error.verify_message or "unknown reason"
        raise HTTPFailure(f"the server's certificate could not be verified: {reason}") from None
    except TimeoutError:
        sock.close()
        raise HTTPTimeout from None
    except (ssl.SSLError, OSError):
        sock.close()
        raise HTTPFailure("the TLS handshake with the server failed") from None


# ---------------------------------------------------------------------- requests


def send(
    endpoint: Endpoint,
    method: str,
    headers: Sequence[tuple[str, str]],
    body: bytes | None,
    *,
    deadline: float,
    environ: Mapping[str, str],
) -> Response:
    """Send one request and read the head of its answer. The caller reads the body with
    :meth:`Response.chunks` (the same deadline bounds it) and closes the response."""
    lines = [f"{method} {endpoint.target} HTTP/1.1", f"Host: {endpoint.authority}"]
    fixed = [
        ("User-Agent", f"portun/{__version__}"),
        ("Accept-Encoding", "identity"),
        ("Connection", "close"),
    ]
    if body is not None:
        fixed.append(("Content-Length", str(len(body))))
    for name, value in [*fixed, *headers]:
        if not _TOKEN.fullmatch(name) or not _VALUE.fullmatch(value):
            raise HTTPFailure(f"the header {name!r} cannot be sent")
        lines.append(f"{name}: {value}")
    head = ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")
    sock = _open(endpoint, deadline, environ)
    try:
        sock.settimeout(_remaining(deadline))
        sock.sendall(head + (body or b""))
        stream = _Stream(sock, deadline)
        status, answer_headers = _read_head(stream)
        return Response(stream, status, answer_headers, method)
    except TimeoutError:
        sock.close()
        raise HTTPTimeout from None
    except HTTPFailure:
        sock.close()
        raise
    except OSError:
        sock.close()
        raise HTTPFailure("the connection failed") from None
    except BaseException:
        sock.close()
        raise


__all__ = [
    "MAX_HEAD",
    "Endpoint",
    "HTTPFailure",
    "HTTPTimeout",
    "Response",
    "is_loopback",
    "proxy_for",
    "send",
]
