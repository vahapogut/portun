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
    scheme = urllib.parse.urlsplit(url).scheme.lower()
    if scheme not in _SCHEMES:
        raise HTTPError(f"only http and https URLs are allowed, not {scheme or 'no scheme'!r}")


class _Redirects(urllib.request.HTTPRedirectHandler):
    """Follow redirects to http and https only (``urllib`` would also follow ``ftp:``)."""

    def redirect_request(  # type: ignore[override]
        self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> urllib.request.Request | None:
        _check_scheme(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER: Final = urllib.request.build_opener(_Redirects)


def _request(url: str, **options: Any) -> urllib.request.Request:
    _check_scheme(url)
    return urllib.request.Request(url, **options)  # noqa: S310 - scheme checked


def _send(request: urllib.request.Request) -> tuple[int, bytes]:
    with _OPENER.open(request, timeout=TIMEOUT_SECONDS) as response:
        data = response.read(MAX_RESPONSE_BYTES + 1)
        if len(data) > MAX_RESPONSE_BYTES:
            raise HTTPError(f"the response is larger than {MAX_RESPONSE_BYTES} bytes")
        return int(response.status), data


def fetch(url: str) -> str:
    """GET ``url`` and return the body as text (invalid UTF-8 is replaced)."""
    _, data = _send(_request(url, headers={"User-Agent": USER_AGENT}))
    return data.decode("utf-8", errors="replace")


def fetch_public(url: str) -> str:
    """:func:`fetch` for a page that anyone may read. The difference is in the declaration:
    its result is public, which is a claim of the program that calls it."""
    return fetch(url)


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
