"""MCP servers at a url, over Streamable HTTP (ADR-0087).

A server at a url is not code on this machine but a third party. Every argument of a call
leaves the machine; the server, a redirect or the network may try to take the key that
opens it, or to make Portun do more than it asked. So, on top of what ADR-0085 says of any
server (what it says is data, its schemas only compared, its results converted):

- the key from ``bearer_env`` goes to the configured origin only: redirects are never
  followed, TLS is always verified, and any copy of it in what the server sends is replaced
  by ``[redacted]`` before Portun shows or keeps it;
- messages name the origin of the url, never its path or query, and never the session id;
- the server asks for nothing: an ``InputRequiredResult`` or a request of a modern server
  stops it, and a session-based server gets ``-32601`` for anything but ``ping``;
- no request is ever sent twice, so a tool never runs twice for one call.

Two transports are spoken: MCP 2026-07-28 (no session; every request carries its version in
``_meta`` and in headers) and the session-based one of 2025-03-26 to 2025-11-25, found as the
Backward Compatibility section of 2026-07-28 says. The HTTP+SSE transport of 2024-11-05 is not.
This module does not import ``portun.runtime.mcp``, which imports it.
"""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Mapping
from http import HTTPStatus
from typing import Any, Final
from urllib.parse import urljoin, urlsplit

from portun import __version__
from portun.config import MCPServerConfig, url_origin, url_problem
from portun.runtime.httpclient import Endpoint, HTTPFailure, HTTPTimeout, Response, send
from portun.runtime.sse import SSEError, SSEParser
from portun.runtime.values import Fault

MODERN: Final = "2026-07-28"
LEGACY_OFFERED: Final = "2025-11-25"
LEGACY_VERSIONS: Final = ("2025-11-25", "2025-06-18", "2025-03-26")
"""The session-based versions a server may answer ``initialize`` with."""
SPOKEN: Final = (MODERN, *LEGACY_VERSIONS)
MAX_MESSAGE: Final = 4 * 1024 * 1024
"""The longest message (a JSON body, or the data of one event), in bytes."""
MAX_ANSWER: Final = 16 * 1024 * 1024
"""The longest answer, every event of a stream together, in bytes."""
MAX_SESSION_ID: Final = 4096
MIN_SECRET: Final = 8
"""The shortest key or session id Portun accepts. Every copy of either is replaced with
``[redacted]`` in what Portun shows and keeps, so a shorter one would take its characters out
of every message and every result (ADR-0087)."""
TOO_SHORT: Final = f"shorter than {MIN_SECRET} characters, too short to hide in what Portun shows"
REDACTED: Final = "[redacted]"
_SHOWN: Final = 200
_CLOSE_WAIT: Final = 5
_JSON: Final = "application/json"
_EVENTS: Final = "text/event-stream"
_MODERN_ERRORS: Final = (-32020, -32021, -32022)
_FALL_BACK: Final = (400, 404, 405)
"""Statuses of the first request that mean an older server (ADR-0087 point 6)."""
_HEADER_SAFE: Final = frozenset(chr(c) for c in range(0x21, 0x7F))


def _shown(text: object) -> str:
    """A server's own text in a message, cut short (the diagnostic escapes it)."""
    shown = str(text)
    return shown if len(shown) <= _SHOWN else shown[:_SHOWN] + "..."


def _seconds(count: int) -> str:
    return f"{count} second" + ("" if count == 1 else "s")


def _versions(versions: list[str]) -> str:
    return (
        "version " + ", ".join(versions)
        if len(versions) == 1
        else "versions " + ", ".join(versions)
    )


def _spoken() -> str:
    return ", ".join(SPOKEN[:-1]) + f" and {SPOKEN[-1]} over HTTP"


def _media_type(headers: Mapping[str, str]) -> str:
    return headers.get("content-type", "").split(";", 1)[0].strip().lower()


def _status_text(status: int) -> str:
    """``HTTP 404 Not Found``: the standard name, never the server's reason phrase."""
    try:
        return f"HTTP {status} {HTTPStatus(status).phrase}"
    except ValueError:
        return f"HTTP {status}"


class _Answer(Exception):
    """A JSON-RPC answer that is not a result, kept for the probe to decide on."""

    def __init__(self, status: int, error: dict[str, Any] | None) -> None:
        super().__init__(status)
        self.status = status
        self.error = error


class HTTPConnection:
    """One server at a url, with the same interface as a stdio connection: ``name``,
    ``protocol``, ``broken``, ``request`` and ``close``. The first request finds out which
    transport the server speaks; a failure stops the server for the rest of the run."""

    def __init__(self, name: str, config: MCPServerConfig, environ: Mapping[str, str]) -> None:
        url = config.url or ""
        if url_problem(url) is not None:  # config refuses it; this is the second lock
            raise Fault("R320", f"MCP server '{name}' has a url that cannot be used")
        self.name = name
        self.endpoint = Endpoint.from_url(url)
        self.origin = self.endpoint.origin
        self.who = f"MCP server '{name}' at {self.origin}"
        self.timeout = config.timeout
        self.environ = environ
        self.broken: Fault | None = None
        self.session: str | None = None
        self.modern = False
        self.protocol = ""
        self._next_id = 0
        self._authorization = self._key(name, config, environ)
        try:
            self._start()
        except Fault as fault:
            self.broken = self._clean(fault)
            self.close()
            raise self.broken from None

    @staticmethod
    def _key(name: str, config: MCPServerConfig, environ: Mapping[str, str]) -> str | None:
        variable = config.bearer_env
        if variable is None:
            return None
        help = [f"[mcp.{name}] bearer_env names it; set it in the environment that runs Portun"]
        needs = f"MCP server '{name}' needs the environment variable '{variable}'"
        value = environ.get(variable)
        if value is None:
            raise Fault("R320", f"{needs}, which is not set", help)
        if not value:
            raise Fault("R320", f"{needs}, which is empty", help)
        if not all(char in _HEADER_SAFE for char in value):
            raise Fault(
                "R320",
                f"MCP server '{name}' cannot send the value of the environment variable "
                f"'{variable}' in an HTTP header",
                help,
            )
        if len(value) < MIN_SECRET:
            raise Fault(
                "R320",
                f"MCP server '{name}' cannot use the value of the environment variable "
                f"'{variable}': it is {TOO_SHORT}",
                help,
            )
        return value

    def _secret_values(self) -> list[str]:
        found = [self._authorization] if self._authorization else []
        if self.session:
            found.append(self.session)
        return found

    # ------------------------------------------------------------------ redaction

    def _redact_text(self, text: str) -> str:
        for secret in self._secret_values():
            text = text.replace(secret, REDACTED)
        return text

    def _redact(self, value: Any) -> Any:
        """Every string of a message, keys too, with the key and the session id replaced."""
        if isinstance(value, str):
            return self._redact_text(value)
        if isinstance(value, list):
            return [self._redact(item) for item in value]
        if isinstance(value, dict):
            return {self._redact_text(k): self._redact(v) for k, v in value.items()}
        return value

    def _clean(self, fault: Fault) -> Fault:
        """The last lock: no message of this connection carries the key or the session."""
        return Fault(
            fault.code, self._redact_text(fault.message), [self._redact_text(h) for h in fault.help]
        )

    # ------------------------------------------------------------------ starting

    def _start(self) -> None:
        try:
            result = self._request("server/discover", None, modern=True)
        except _Answer as answer:
            if not self._fall_back(answer, "server/discover"):
                raise self._refused("server/discover", answer) from None
            self._initialize()
            return
        versions = result.get("supportedVersions")
        listed = [v for v in versions if isinstance(v, str)] if isinstance(versions, list) else []
        if MODERN in listed:
            self.modern = True
            self.protocol = MODERN
            return
        if any(version in LEGACY_VERSIONS for version in listed):
            self._initialize()
            return
        shown = [_shown(v) for v in listed] or ["(none)"]
        raise Fault(
            "R320", f"{self.who} speaks protocol {_versions(shown)}; Portun speaks {_spoken()}"
        )

    def _fall_back(self, answer: _Answer, method: str) -> bool:
        """Whether a refused ``server/discover`` means a session-based server."""
        error = answer.error or {}
        code = error.get("code")
        if code == -32022:
            data = error.get("data")
            supported = data.get("supported") if isinstance(data, dict) else None
            listed = (
                [v for v in supported if isinstance(v, str)] if isinstance(supported, list) else []
            )
            if any(version in LEGACY_VERSIONS for version in listed):
                return True
            shown = [_shown(v) for v in listed] or ["(none)"]
            raise Fault(
                "R320", f"{self.who} speaks protocol {_versions(shown)}; Portun speaks {_spoken()}"
            )
        if code in _MODERN_ERRORS:
            return False
        return answer.status == 200 or answer.status in _FALL_BACK

    def _initialize(self) -> None:
        params = {
            "protocolVersion": LEGACY_OFFERED,
            "capabilities": {},
            "clientInfo": {"name": "portun", "version": __version__},
        }
        result = self.request_once("initialize", params, modern=False)
        version = result.get("protocolVersion")
        if version not in LEGACY_VERSIONS:
            raise Fault(
                "R320",
                f"{self.who} speaks protocol version {_shown(version)}; Portun speaks {_spoken()}",
            )
        self.protocol = str(version)
        self._notify("notifications/initialized")

    # ------------------------------------------------------------------ requests

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """Send one request and return its result. A failure stops the server for the run;
        nothing is ever sent again for the same request."""
        if self.broken is not None:
            raise Fault("R320", f"MCP server '{self.name}' failed earlier in this run")
        try:
            return self.request_once(method, params, modern=self.modern)
        except Fault as fault:
            self.broken = self._clean(fault)
            self.close()
            raise self.broken from None

    def request_once(
        self, method: str, params: dict[str, Any] | None, *, modern: bool
    ) -> dict[str, Any]:
        try:
            return self._request(method, params, modern=modern)
        except _Answer as answer:
            raise self._refused(method, answer) from None

    def _refused(self, method: str, answer: _Answer) -> Fault:
        error = answer.error
        code = error.get("code") if error else None
        if code == -32020:
            return Fault("R320", f"{self.who} refused {method}: header mismatch (-32020)")
        if code == -32021:
            return Fault(
                "R320",
                f"{self.who} requires a client capability that Portun does not offer (-32021)",
            )
        detail = ""
        if error is not None:
            detail = f"error {_shown(code)}: {_shown(error.get('message'))}"
        if answer.status == 200:
            return Fault("R320", f"{self.who} answered {method} with {detail}")
        text = f"{self.who} answered {method} with {_status_text(answer.status)}"
        if detail:
            text += f" ({detail})"
        help = []
        if answer.status == 401:
            help.append(
                "Portun sends only a bearer key, read from the variable that bearer_env names; "
                "OAuth is not supported in this version"
            )
        return Fault("R320", text, help)

    def _headers(
        self, method: str, params: dict[str, Any] | None, modern: bool
    ) -> list[tuple[str, str]]:
        headers = [("Content-Type", _JSON), ("Accept", f"{_JSON}, {_EVENTS}")]
        if modern:
            headers += [("MCP-Protocol-Version", MODERN), ("Mcp-Method", method)]
            if method == "tools/call" and params is not None:
                headers.append(("Mcp-Name", _header_name(str(params.get("name", "")))))
        else:
            if self.protocol:
                headers.append(("MCP-Protocol-Version", self.protocol))
            if self.session is not None:
                headers.append(("Mcp-Session-Id", self.session))
        if self._authorization is not None:
            headers.append(("Authorization", f"Bearer {self._authorization}"))
        return headers

    def _body(self, message: dict[str, Any]) -> bytes:
        return json.dumps(message, ensure_ascii=False, allow_nan=False).encode("utf-8")

    def _request(
        self, method: str, params: dict[str, Any] | None, *, modern: bool
    ) -> dict[str, Any]:
        self._next_id += 1
        ident = self._next_id
        message: dict[str, Any] = {"jsonrpc": "2.0", "id": ident, "method": method}
        if modern:
            message["params"] = {**(params or {}), "_meta": _meta()}
        elif params is not None:
            message["params"] = params
        deadline = time.monotonic() + self.timeout
        response = self._send(method, self._body(message), modern, deadline, params)
        try:
            return self._answer(response, method, ident, modern, deadline)
        finally:
            response.close()

    def _send(
        self,
        method: str,
        body: bytes,
        modern: bool,
        deadline: float,
        params: dict[str, Any] | None = None,
    ) -> Response:
        try:
            return send(
                self.endpoint,
                "POST",
                self._headers(method, params, modern),
                body,
                deadline=deadline,
                environ=self.environ,
            )
        except HTTPTimeout:
            raise self._late(method) from None
        except HTTPFailure as failure:
            raise Fault("R320", f"{self.who} failed on {method}: {failure}") from None

    def _late(self, method: str) -> Fault:
        return Fault("R320", f"{self.who} did not answer {method} within {_seconds(self.timeout)}")

    def _notify(self, method: str) -> None:
        message = {"jsonrpc": "2.0", "method": method}
        deadline = time.monotonic() + self.timeout
        response = self._send(method, self._body(message), False, deadline)
        try:
            self._check_session(response, method)
            if response.status not in (200, 202):
                self._status(response, method)
        except _Answer as answer:
            raise self._refused(method, answer) from None
        finally:
            response.close()

    # ------------------------------------------------------------------ answers

    def _answer(
        self,
        response: Response,
        method: str,
        ident: int,
        modern: bool,
        deadline: float,
    ) -> dict[str, Any]:
        if method == "initialize":
            self._take_session(response)
        elif not modern:
            self._check_session(response, method)
        if response.status != 200:
            return self._status(response, method)
        kind = _media_type(response.headers)
        try:
            if kind == _JSON:
                body = response.read(MAX_MESSAGE, "too long")
                message = self._decode(body)
                if "method" in message:
                    raise Fault("R320", f"{self.who} answered {method} with a request")
                return self._result(message, method, ident, modern)
            if kind == _EVENTS:
                return self._stream(response, method, ident, modern, deadline)
        except HTTPTimeout:
            raise self._late(method) from None
        except HTTPFailure as failure:
            if str(failure) == "too long":
                raise Fault("R320", f"{self.who} sent a message longer than 4 MiB") from None
            raise Fault("R320", f"{self.who} failed on {method}: {failure}") from None
        shown = _shown(self._redact_text(response.headers.get("content-type", "")))
        raise Fault(
            "R320",
            f"{self.who} answered {method} with the content type '{shown}'; Portun reads only "
            f"{_JSON} and {_EVENTS}",
        )

    def _status(self, response: Response, method: str) -> dict[str, Any]:
        """A status other than 200: a ``Fault``, or an ``_Answer`` for the caller to judge."""
        status = response.status
        if 300 <= status < 400:
            raise Fault(
                "R320",
                f"{self.who} answered {method} with a redirect ({status}) to "
                f"{self._target(response.headers.get('location'))}; Portun does not follow "
                "redirects",
            )
        if status == 404 and self.session is not None and not self.modern:
            raise Fault(
                "R320",
                f"{self.who} ended the session ({_status_text(404)}); a new one is not started "
                "during a run",
            )
        if status == 202:
            raise Fault("R320", f"{self.who} accepted {method} without answering it")
        error = None
        if _media_type(response.headers) == _JSON:
            try:
                message = self._decode(response.read(MAX_MESSAGE, "too long"))
            except (Fault, HTTPFailure):
                message = {}
            found = message.get("error")
            error = found if isinstance(found, dict) else None
        raise _Answer(status, error)

    def _target(self, location: str | None) -> str:
        """The origin a redirect points to (what Portun would have sent the key to)."""
        if not location:
            return "an address that is not given"
        try:
            target = urljoin(f"{self.origin}{self.endpoint.target}", location.strip())
            parts = urlsplit(target)
            if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
                raise ValueError
            return _shown(self._redact_text(url_origin(parts)))
        except ValueError:
            return "an address that is not valid"

    def _take_session(self, response: Response) -> None:
        given = response.headers.get("mcp-session-id")
        if given is None:
            return
        if not given or len(given) > MAX_SESSION_ID or not all(c in _HEADER_SAFE for c in given):
            raise Fault("R320", f"{self.who} sent a session id that is not valid")
        if len(given) < MIN_SECRET:
            raise Fault("R320", f"{self.who} sent a session id {TOO_SHORT}")
        self.session = given

    def _check_session(self, response: Response, method: str) -> None:
        given = response.headers.get("mcp-session-id")
        if given is not None and given != self.session:
            raise Fault("R320", f"{self.who} changed its session id during the run")

    def _decode(self, data: bytes | str) -> dict[str, Any]:
        try:
            message = json.loads(data)
        except (ValueError, RecursionError):
            raise Fault("R320", f"{self.who} sent a message that is not JSON") from None
        if not isinstance(message, dict):
            raise Fault("R320", f"{self.who} sent a message that is not a JSON-RPC object")
        try:
            return self._redact(message)
        except RecursionError:
            raise Fault("R320", f"{self.who} sent a message nested too deeply") from None

    def _result(
        self, message: dict[str, Any], method: str, ident: int, modern: bool
    ) -> dict[str, Any]:
        given = message.get("id")
        if type(given) is not int or given != ident:
            raise Fault("R320", f"{self.who} answered {method} with the answer to another request")
        if "error" in message:
            error = message["error"]
            raise _Answer(200, error if isinstance(error, dict) else {"message": error})
        result = message.get("result")
        if not isinstance(result, dict):
            raise Fault("R320", f"{self.who} answered {method} without a result")
        kind = result.get("resultType", "complete")
        if kind == "input_required":
            raise Fault(
                "R320",
                f"{self.who} asked for input to answer {method} (an InputRequiredResult); "
                "Portun answers no request of a server",
            )
        if kind != "complete":
            raise Fault(
                "R320", f"{self.who} answered {method} with an unknown resultType '{_shown(kind)}'"
            )
        return result

    def _stream(
        self, response: Response, method: str, ident: int, modern: bool, deadline: float
    ) -> dict[str, Any]:
        parser = SSEParser(MAX_MESSAGE)
        total = 0
        for chunk in response.chunks():
            total += len(chunk)
            if total > MAX_ANSWER:
                raise Fault("R320", f"{self.who} sent an answer longer than 16 MiB")
            try:
                events = parser.feed(chunk)
            except SSEError as error:
                if str(error) == "an event longer than the limit":
                    raise Fault("R320", f"{self.who} sent a message longer than 4 MiB") from None
                raise Fault(
                    "R320", f"{self.who} sent an event stream that cannot be read: {error}"
                ) from None
            for event in events:
                if event.type != "message" or not event.data.strip():
                    continue  # another kind of event, or a priming event
                message = self._decode(event.data)
                if "method" in message:
                    self._from_server(message, method, modern, deadline)
                    continue
                if message.get("id") != ident or type(message.get("id")) is not int:
                    continue  # an answer to nothing this request asked
                return self._result(message, method, ident, modern)
        raise Fault("R320", f"{self.who} closed the stream before it answered {method}")

    def _from_server(
        self, message: dict[str, Any], method: str, modern: bool, deadline: float
    ) -> None:
        """A notification or a request of the server. Notifications change nothing (the
        tools are read again before every call). A modern server may not send a request; a
        session-based one gets ``-32601`` for anything but ``ping``, as over stdio."""
        if "id" not in message:
            return
        asked = _shown(message.get("method"))
        if modern:
            raise Fault(
                "R320",
                f"{self.who} sent a request ({asked}) while answering {method}, which an MCP "
                f"{MODERN} server may not do",
            )
        reply: dict[str, Any] = {"jsonrpc": "2.0", "id": message["id"]}
        if message.get("method") == "ping":
            reply["result"] = {}
        else:
            reply["error"] = {"code": -32601, "message": "Method not found"}
        response = self._send(method, self._body(reply), False, deadline)
        try:
            self._check_session(response, method)
        finally:
            response.close()

    # ------------------------------------------------------------------ the end

    def close(self) -> None:
        """End a session with ``DELETE``; an error there changes nothing."""
        session, self.session = self.session, None
        if session is None or self.modern:
            return
        headers = [("Mcp-Session-Id", session)]
        if self.protocol:
            headers.append(("MCP-Protocol-Version", self.protocol))
        if self._authorization is not None:
            headers.append(("Authorization", f"Bearer {self._authorization}"))
        deadline = time.monotonic() + min(self.timeout, _CLOSE_WAIT)
        try:
            response = send(
                self.endpoint, "DELETE", headers, None, deadline=deadline, environ=self.environ
            )
        except HTTPFailure:
            return
        response.close()


def _meta() -> dict[str, Any]:
    return {
        "io.modelcontextprotocol/protocolVersion": MODERN,
        "io.modelcontextprotocol/clientInfo": {"name": "portun", "version": __version__},
        "io.modelcontextprotocol/clientCapabilities": {},
    }


def _header_name(name: str) -> str:
    """``Mcp-Name``: the tool name, or its Base64 form when it cannot be a header value."""
    if name and all(char in _HEADER_SAFE for char in name) and not name.startswith("=?"):
        return name
    return "=?base64?" + base64.b64encode(name.encode("utf-8")).decode("ascii") + "?="


def schema_headers(schema: object) -> bool:
    """Whether an input schema asks for a parameter in an HTTP header (``x-mcp-header``)."""
    stack: list[tuple[object, int]] = [(schema, 0)]
    while stack:
        value, depth = stack.pop()
        if depth > 100:
            return True  # too deep to know: treated as asking, so it is not called
        if isinstance(value, dict):
            if "x-mcp-header" in value:
                return True
            stack.extend((item, depth + 1) for item in value.values())
        elif isinstance(value, list):
            stack.extend((item, depth + 1) for item in value)
    return False


__all__ = ["MODERN", "SPOKEN", "HTTPConnection", "schema_headers"]
