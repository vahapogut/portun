"""HTTP for ``defs/http.portun``: ``fetch``, ``fetch_public``, ``fetch_text`` and ``post``
with ``urllib`` (SPEC §8.4).

Only ``http`` and ``https`` URLs are accepted: ``urllib`` would otherwise read ``file:`` URLs
from the local disk. Responses are capped at :data:`MAX_RESPONSE_BYTES` and every request has a
timeout, so a hostile server cannot exhaust memory or hang the program.

Every result is untrusted: the server writes the page that ``fetch`` returns and chooses the
status code that ``post`` returns (ADR-0071). It is private as well, because nothing here can
know whether an address is open to everyone. ``fetch_public`` is the same request under a
name that makes that claim (ADR-0078).
"""

from __future__ import annotations

import http.client
import ipaddress
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from typing import Any, Final

MAX_RESPONSE_BYTES: Final = 1_000_000
TIMEOUT_SECONDS: Final = 30
USER_AGENT: Final = "portun-std-http"
_SCHEMES: Final = ("http", "https")


class HTTPError(Exception):
    """A request that was refused before it was sent, or a response that was too large."""


def _check_scheme(url: str) -> None:
    try:
        scheme = urllib.parse.urlsplit(url).scheme.lower()
    except ValueError:
        raise HTTPError("the URL cannot be read as an address") from None
    if scheme not in _SCHEMES:
        raise HTTPError(f"only http and https URLs are allowed, not {scheme or 'no scheme'!r}")


_PORTS: Final = {"http": 80, "https": 443}


def _server(url: str) -> tuple[str, str, int] | None:
    """Scheme, host name and port of ``url``; ``None`` if it does not name a server."""
    try:
        parts = urllib.parse.urlsplit(url)
        scheme = parts.scheme.lower()
        port = parts.port or _PORTS.get(scheme)
    except ValueError:
        return None
    if not parts.hostname or port is None:
        return None
    return scheme, parts.hostname.lower(), port


def _same_server(old: str, new: str) -> bool:
    """Whether a redirect from ``old`` to ``new`` stays on the server the program chose.

    ``url`` is a ``dest[str]``: untrusted data never chooses where a request goes. A redirect
    is the server choosing, so it is followed only to the same host name and port. Another
    port is another service on that machine. The one change of scheme is http to https
    between the default ports (ADR-0078)."""
    before, after = _server(old), _server(new)
    if before is None or after is None or before[1] != after[1]:
        return False
    if before[0] == after[0]:
        return before[2] == after[2]
    return (before[0], before[2], after[0], after[2]) == ("http", 80, "https", 443)


def _target(url: str) -> str:
    """The server of a redirect target for an error message. It is text from the server
    that answered, so it is quoted: control characters never reach a terminal as they are."""
    try:
        netloc = urllib.parse.urlsplit(url).netloc
    except ValueError:
        netloc = url
    return repr(netloc.rpartition("@")[2][:200])


class _Redirects(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only on the same server (:func:`_same_server`), and only to http
    and https (``urllib`` would also follow ``ftp:``)."""

    def redirect_request(  # type: ignore[override]
        self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> urllib.request.Request | None:
        try:
            _check_scheme(newurl)
            if not _same_server(req.full_url, newurl):
                target = _target(newurl)
                raise HTTPError(f"the redirect to another server was not followed: {target}")
        except HTTPError:
            fp.close()  # the answer that redirected: nothing else would close it
            raise
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER: Final = urllib.request.build_opener(_Redirects)

_TRANSLATED: Final = tuple(
    ipaddress.ip_network(block) for block in ("64:ff9b::/96", "2002::/16", "2001::/32")
)
"""NAT64, 6to4 and Teredo: an IPv6 address in these blocks stands for an IPv4 address."""

_GLOBAL_UNICAST: Final = ipaddress.ip_network("2000::/3")
"""The only block of IPv6 that is given out as global unicast addresses."""


def _is_public(address: str) -> bool:
    """Whether ``address`` is an address on the public internet: not loopback, a private
    network, link-local (where cloud metadata services live), shared, multicast or
    reserved. An IPv4 address written as IPv6 (``::ffff:a.b.c.d``) is judged as the IPv4
    address; one behind a translation prefix is refused. Every other IPv6 address must be
    in ``2000::/3``: what lies outside is not given out as a public address, whatever the
    tables of this Python version say (``::127.0.0.1``, ``5f00::1``). Anything that is not
    an address is refused."""
    try:
        ip = ipaddress.ip_address(address.partition("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif ip not in _GLOBAL_UNICAST or any(ip in block for block in _TRANSLATED):
            return False
    return ip.is_global and not ip.is_multicast


class _Peer(http.client.HTTPConnection):
    """A connection that sends nothing to a peer that is not on the public internet.

    The check is on the address of the other end of the socket, after it is connected and
    before the request (and, for https, the handshake). A check of the host name before
    connecting would be a check of one DNS answer, and the connection could use another."""

    def connect(self) -> None:
        super().connect()
        address = str(self.sock.getpeername()[0])
        if not _is_public(address):
            self.close()
            raise HTTPError(
                "fetch_public only reads addresses on the public internet, "
                f"and {address} is not one"
            )


class _SecurePeer(http.client.HTTPSConnection, _Peer):
    """``HTTPSConnection.connect`` calls :meth:`_Peer.connect` before the TLS handshake."""


class _PublicHTTP(urllib.request.HTTPHandler):
    def http_open(self, req: urllib.request.Request) -> Any:
        return self.do_open(_Peer, req)


class _PublicHTTPS(urllib.request.HTTPSHandler):
    def https_open(self, req: urllib.request.Request) -> Any:
        return self.do_open(_SecurePeer, req)


class _Direct(urllib.request.BaseHandler):
    """Refuse a request that the environment would send through a proxy: the peer would be
    the proxy, and the address the proxy reaches cannot be checked."""

    def http_request(self, req: urllib.request.Request) -> urllib.request.Request:
        parts = urllib.parse.urlsplit(req.full_url)
        if parts.scheme.lower() in urllib.request.getproxies() and not (
            urllib.request.proxy_bypass(parts.hostname or "")
        ):
            raise HTTPError(
                "fetch_public cannot check the address a proxy reaches; "
                "use fetch, whose result is private"
            )
        return req

    https_request = http_request


_PUBLIC_OPENER: Final = urllib.request.build_opener(
    urllib.request.ProxyHandler({}), _Direct, _PublicHTTP, _PublicHTTPS, _Redirects
)


def _request(url: str, **options: Any) -> urllib.request.Request:
    _check_scheme(url)
    return urllib.request.Request(url, **options)  # noqa: S310 - scheme checked


def _send(
    request: urllib.request.Request, opener: urllib.request.OpenerDirector = _OPENER
) -> tuple[int, bytes]:
    with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
        data = response.read(MAX_RESPONSE_BYTES + 1)
        if len(data) > MAX_RESPONSE_BYTES:
            raise HTTPError(f"the response is larger than {MAX_RESPONSE_BYTES} bytes")
        return int(response.status), data


def _get(url: str, opener: urllib.request.OpenerDirector = _OPENER) -> str:
    _, data = _send(_request(url, headers={"User-Agent": USER_AGENT}), opener)
    return data.decode("utf-8", errors="replace")


def fetch(url: str) -> str:
    """GET ``url`` and return the body as text (invalid UTF-8 is replaced)."""
    return _get(url)


def fetch_public(url: str) -> str:
    """:func:`fetch` for a page that anyone may read: its declaration says the result is
    public, which is a claim of the program that calls it. What can be checked of that claim
    is checked: the address that answers must be on the public internet (:class:`_Peer`),
    and no proxy is used (:class:`_Direct`)."""
    return _get(url, _PUBLIC_OPENER)


_SKIPPED: Final = frozenset({"script", "style"})
_INLINE: Final = frozenset(
    {"a", "abbr", "b", "bdi", "bdo", "cite", "code", "del", "dfn", "em", "font", "i", "ins"}
    | {"kbd", "mark", "q", "s", "samp", "small", "span", "strong", "sub", "sup", "u", "var"}
)
"""Tags inside a word or a sentence. Every other tag separates what is around it."""


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skipping = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIPPED:
            self._skipping += 1
        elif not self._skipping:
            if tag not in _INLINE:
                self.parts.append(" ")
            href = dict(attrs).get("href") or "" if tag == "a" else ""
            if href.lower().startswith(("http://", "https://")):
                self.parts.append(f" [{href}] ")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIPPED:
            self._skipping = max(0, self._skipping - 1)
        elif not self._skipping and tag not in _INLINE:
            self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        if not self._skipping:
            self.parts.append(data)


def text_of(html: str) -> str:
    """The text of an HTML page: no tags, scripts, styles or comments; entities as
    characters; white space as single spaces. The address of a link to another page is kept
    in brackets before the link's text, because without it a reader cannot say which pages
    a page recommends. Nothing is fetched or run: this only reads ``html``.

    "No tags" is about the markup of the page, not about angle brackets in the result. A
    page that writes ``&lt;img src=x&gt;`` as text gives ``<img src=x>``: escape the result
    before it goes into a page.

    The result is as untrusted as the page. Removing markup is not a defense against what
    the page says."""
    parser = _Text()
    parser.feed(html)
    parser.close()
    return " ".join("".join(parser.parts).split())


def fetch_text(url: str) -> str:
    """GET ``url`` and return the text of the page (:func:`text_of`)."""
    return text_of(fetch(url))


def post(url: str, data: str) -> int:
    """POST ``data`` (UTF-8 text) to ``url`` and return the HTTP status code."""
    headers = {"User-Agent": USER_AGENT, "Content-Type": "text/plain; charset=utf-8"}
    status, _ = _send(_request(url, data=data.encode("utf-8"), headers=headers, method="POST"))
    return status
