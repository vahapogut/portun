"""HTTP for ``defs/http.portun``: ``fetch`` and ``post`` with ``urllib`` (SPEC §8.4).

Only ``http`` and ``https`` URLs are accepted: ``urllib`` would otherwise read ``file:`` URLs
from the local disk. Responses are capped at :data:`MAX_RESPONSE_BYTES` and every request has a
timeout, so a hostile server cannot exhaust memory or hang the program.

Both functions are ``@source(untrusted, public)``: the server writes the page that ``fetch`` returns
and chooses the status code that ``post`` returns (ADR-0071).
"""

from __future__ import annotations

import urllib.parse
import urllib.request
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


def post(url: str, data: str) -> int:
    """POST ``data`` (UTF-8 text) to ``url`` and return the HTTP status code."""
    headers = {"User-Agent": USER_AGENT, "Content-Type": "text/plain; charset=utf-8"}
    status, _ = _send(_request(url, data=data.encode("utf-8"), headers=headers, method="POST"))
    return status
