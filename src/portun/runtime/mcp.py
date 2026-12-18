"""MCP tools as extern functions (ADR-0085): a client for MCP servers over stdio.

A tool is declared in an ``extern mcp`` block and called only by the program, after the same
checks as every extern call (I1 to I3). A model never sees a tool and cannot call one (I4):
nothing here is ever handed to a model provider.

The server is trusted code, like a Python module: it runs with the user's rights and is not
sandboxed. What it *says* is data. Descriptions, titles, annotations such as
``readOnlyHint``, the ``instructions`` and ``serverInfo`` of its first answer are never
stored, never sent to a model and never decide a label. Its input and output schemas are
only compared with the declarations, and a mismatch can only stop a program (``S020``).
Its results are converted to the declared type and checked like the result of a Python
function (``R301``, ``R303``).

The client speaks MCP 2025-06-18 over stdio (JSON-RPC 2.0, one message per line), written
with the standard library. It offers no capability, so a request from the server other than
``ping`` is refused: a server cannot ask Portun's model for anything.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, Final

from portun import __version__
from portun import ast as A
from portun.config import MCPServerConfig
from portun.declarations import MCP_TOOL_NAME, ExternInfo, RecordInfo, type_text
from portun.runtime.mcphttp import HTTPConnection, schema_headers
from portun.runtime.python_bridge import Mismatch, to_python
from portun.runtime.values import Fault

PROTOCOL_VERSION: Final = "2025-06-18"
ACCEPTED_VERSIONS: Final = (PROTOCOL_VERSION, "2025-03-26", "2024-11-05")
"""The versions a server may answer with; any other is refused (``R320``)."""
MAX_MESSAGE: Final = 4 * 1024 * 1024
"""The longest message a server may send, in bytes."""
MAX_PAGES: Final = 100
MAX_NESTING: Final = 100
_SHOWN: Final = 200
"""How much of a server's own text an error message quotes."""
_STOP_WAIT: Final = 2.0
_OVERSIZED: Final = object()
_WINDOWS_ENVIRONMENT: Final = (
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
)
_POSIX_ENVIRONMENT: Final = ("HOME", "LOGNAME", "PATH", "SHELL", "TERM", "USER")
_QUALIFIERS: Final = ("trusted", "dest", "private")
_JSON_NAMES: Final = {
    "string": "a string",
    "integer": "an integer",
    "number": "a number",
    "boolean": "a boolean",
    "array": "an array",
    "object": "an object",
    "null": "null",
}
_SENT: Final = {
    "str": {"string"},
    "int": {"integer", "number"},
    "float": {"number"},
    "bool": {"boolean"},
    "list": {"array"},
    "tuple": {"array"},
    "dict": {"object"},
}
"""The JSON types a value of a declared type can be, when the program sends it."""
_RECEIVED: Final = {
    "str": {"string"},
    "int": {"integer"},
    "float": {"integer", "number"},
    "bool": {"boolean"},
    "list": {"array"},
    "tuple": {"array"},
    "dict": {"object"},
    "None": {"null"},
}
"""The JSON types a declared type takes, when a tool returns it."""


@dataclass(frozen=True, slots=True)
class Tool:
    """What Portun keeps of a listed tool: its name and its schemas, nothing it says."""

    name: str
    input_schema: Mapping[str, Any]
    output_schema: Mapping[str, Any] | None

    @property
    def fingerprint(self) -> str:
        return json.dumps([self.input_schema, self.output_schema], sort_keys=True)


def _shown(text: object) -> str:
    """A server's own text in a message, cut short (the diagnostic escapes it)."""
    shown = str(text)
    return shown if len(shown) <= _SHOWN else shown[:_SHOWN] + "..."


def _seconds(count: int) -> str:
    return f"{count} second" + ("" if count == 1 else "s")


class _Connection:
    """One running server: a process, a thread that reads its lines, and requests."""

    def __init__(
        self, name: str, config: MCPServerConfig, folder: Path, environ: Mapping[str, str]
    ) -> None:
        self.name = name
        self.timeout = config.timeout
        self.broken: Fault | None = None
        self._next_id = 0
        self._lines: queue.Queue[object] = queue.Queue()
        env = _environment(name, config, environ)
        command = _command(name, config.command, folder, env)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        try:
            # The command and its arguments come from portun.toml, which the developer
            # writes; nothing a program computes reaches them.
            self.process = subprocess.Popen(  # noqa: S603
                [command, *config.args],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                cwd=folder,
                env=env,
                creationflags=flags,
            )
        except OSError as error:
            text = error.strerror or str(error)
            raise Fault("R320", f"cannot start MCP server '{name}': {text}") from None
        reader = threading.Thread(target=self._read, name=f"mcp-{name}", daemon=True)
        reader.start()
        try:
            params = {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "portun", "version": __version__},
            }
            result = self.request("initialize", params)
            version = result.get("protocolVersion")
            if version not in ACCEPTED_VERSIONS:
                spoken = ", ".join(ACCEPTED_VERSIONS[:-1]) + f" and {ACCEPTED_VERSIONS[-1]}"
                raise Fault(
                    "R320",
                    f"MCP server '{name}' speaks protocol version '{_shown(version)}'; "
                    f"Portun speaks {spoken}",
                )
            self.protocol = str(version)
            self._send({"jsonrpc": "2.0", "method": "notifications/initialized"}, "initialize")
        except Fault:
            self.close()
            raise

    # ------------------------------------------------------------------ reading

    def _read(self) -> None:
        """The reader thread: whole lines into the queue, then ``None`` at the end."""
        stream = self.process.stdout
        if stream is None:  # pragma: no cover - always a pipe
            self._lines.put(None)
            return
        while True:
            try:
                line = stream.readline(MAX_MESSAGE + 1)
            except (OSError, ValueError):
                line = b""
            if not line:
                self._lines.put(None)
                return
            if len(line) > MAX_MESSAGE and not line.endswith(b"\n"):
                self._lines.put(_OVERSIZED)
                return
            self._lines.put(line)

    def _receive(self, method: str, deadline: float) -> dict[str, Any]:
        while True:
            remaining = deadline - time.monotonic()
            try:
                if remaining <= 0:
                    raise queue.Empty
                item = self._lines.get(timeout=remaining)
            except queue.Empty:
                raise Fault(
                    "R320",
                    f"MCP server '{self.name}' did not answer {method} within "
                    f"{_seconds(self.timeout)}",
                ) from None
            if item is None:
                raise self._stopped(method)
            if item is _OVERSIZED:
                raise Fault("R320", f"MCP server '{self.name}' sent a message longer than 4 MiB")
            if not isinstance(item, bytes) or not item.strip():
                continue
            try:
                message = json.loads(item)
            except (ValueError, RecursionError):
                raise Fault(
                    "R320", f"MCP server '{self.name}' sent a line that is not JSON"
                ) from None
            if not isinstance(message, dict):
                raise Fault(
                    "R320", f"MCP server '{self.name}' sent a message that is not a JSON-RPC object"
                )
            return message

    def _stopped(self, method: str) -> Fault:
        try:
            code: int | None = self.process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            code = None
        text = f"MCP server '{self.name}' stopped before it answered {method}"
        return Fault("R320", text + (f" (exit code {code})" if code is not None else ""))

    # ------------------------------------------------------------------ requests

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """Send one request and wait for its answer. Requests and notifications from the
        server that arrive meanwhile are handled; answers to anything else are dropped."""
        if self.broken is not None:
            raise Fault("R320", f"MCP server '{self.name}' failed earlier in this run")
        try:
            return self._request(method, params)
        except Fault as fault:
            self.broken = fault
            self.close()
            raise

    def _request(self, method: str, params: dict[str, Any] | None) -> dict[str, Any]:
        self._next_id += 1
        ident = self._next_id
        message: dict[str, Any] = {"jsonrpc": "2.0", "id": ident, "method": method}
        if params is not None:
            message["params"] = params
        self._send(message, method)
        deadline = time.monotonic() + self.timeout
        while True:
            answer = self._receive(method, deadline)
            if "method" in answer:
                self._from_server(answer, method)
                continue
            given = answer.get("id")
            if type(given) is not int or given != ident:
                continue  # an answer to nothing this client asked
            if "error" in answer:
                error = answer["error"]
                code = error.get("code") if isinstance(error, dict) else None
                text = error.get("message") if isinstance(error, dict) else error
                raise Fault(
                    "R320",
                    f"MCP server '{self.name}' answered {method} with error "
                    f"{_shown(code)}: {_shown(text)}",
                )
            result = answer.get("result")
            if not isinstance(result, dict):
                raise Fault("R320", f"MCP server '{self.name}' answered {method} without a result")
            return result

    def _from_server(self, message: dict[str, Any], method: str) -> None:
        """A notification or a request of the server. Portun offers no capability: only
        ``ping`` is answered, everything else is refused, so the server cannot ask for a
        model call (sampling), for files (roots) or for the user (elicitation).
        Notifications change nothing: ``notifications/tools/list_changed`` is not needed,
        since the tools are read again before every call (``MCPServers.current``)."""
        if "id" not in message:
            return
        reply: dict[str, Any] = {"jsonrpc": "2.0", "id": message["id"]}
        if message.get("method") == "ping":
            reply["result"] = {}
        else:
            reply["error"] = {"code": -32601, "message": "Method not found"}
        self._send(reply, method)

    def _send(self, message: dict[str, Any], method: str) -> None:
        data = json.dumps(message, ensure_ascii=False, allow_nan=False).encode("utf-8")
        stream: IO[bytes] | None = self.process.stdin
        try:
            if stream is None:  # pragma: no cover - always a pipe
                raise OSError
            stream.write(data + b"\n")
            stream.flush()
        except (OSError, ValueError):
            raise self._stopped(method) from None

    def close(self) -> None:
        """Stop the server as the stdio transport says: close its input, wait, then
        terminate, then kill."""
        process = self.process
        if process.poll() is None:
            try:
                if process.stdin is not None:
                    process.stdin.close()
            except OSError:
                pass
            try:
                process.wait(timeout=_STOP_WAIT)
            except subprocess.TimeoutExpired:
                process.terminate()
                try:
                    process.wait(timeout=_STOP_WAIT)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
        for stream in (process.stdin, process.stdout):
            try:
                if stream is not None:
                    stream.close()
            except OSError:
                pass


def _environment(name: str, config: MCPServerConfig, environ: Mapping[str, str]) -> dict[str, str]:
    """What the server's process gets: what a process needs to start, and the variables its
    section names. Nothing else of Portun's environment, so a key for one server never
    reaches another."""
    base = _WINDOWS_ENVIRONMENT if sys.platform == "win32" else _POSIX_ENVIRONMENT
    env = {key: environ[key] for key in base if key in environ}
    for key in config.env:
        if key not in environ:
            raise Fault(
                "R320",
                f"MCP server '{name}' needs the environment variable '{key}', which is not set",
                [f"[mcp.{name}] env names it; set it in the environment that runs Portun"],
            )
        env[key] = environ[key]
    return env


def _on_path(command: str, search: str) -> str | None:
    """The program ``command`` in an absolute folder of ``search``, or None.

    Not ``shutil.which``: on Windows it looks in the current folder first, and so does
    ``CreateProcess`` for a bare name, so a ``python.exe`` dropped in the folder where Portun
    was started would run as the server. An empty or relative entry of PATH means the
    current folder too, and is skipped."""
    names = [command]
    if sys.platform == "win32":
        known = os.environ.get("PATHEXT") or ".COM;.EXE;.BAT;.CMD"
        extensions = [ext for ext in known.split(os.pathsep) if ext]
        if not any(command.lower().endswith(ext.lower()) for ext in extensions):
            names = [command + ext for ext in extensions]
    for entry in search.split(os.pathsep):
        if not entry or not os.path.isabs(entry):
            continue
        for candidate in (os.path.join(entry, name) for name in names):
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate
    return None


def _command(name: str, command: str, folder: Path, env: Mapping[str, str]) -> str:
    """The program to start, as a full path: a path with a folder is relative to the folder
    of portun.toml, and a bare name is looked up in the absolute folders of the server's
    PATH, never in the current folder."""
    if os.sep in command or (os.altsep is not None and os.altsep in command):
        path = Path(command)
        if not path.is_absolute():
            path = folder / path
        if path.is_file():
            return str(path)
    else:
        found = _on_path(command, env.get("PATH", ""))
        if found is not None:
            return found
    raise Fault(
        "R320",
        f"cannot start MCP server '{name}': the command '{command}' was not found",
        [
            f"the command is `command` in [mcp.{name}] of portun.toml",
            f"`portun mcp inspect {name}` starts the server on its own",
        ],
    )


def _tool(item: object) -> Tool | None:
    """A listed tool, or None for an entry that cannot be one (it is then not callable)."""
    if not isinstance(item, dict):
        return None
    name, schema, output = item.get("name"), item.get("inputSchema"), item.get("outputSchema")
    if not isinstance(name, str) or not MCP_TOOL_NAME.fullmatch(name):
        return None
    if not isinstance(schema, dict) or not (output is None or isinstance(output, dict)):
        return None
    return Tool(name, schema, output)


def _list_tools(connection: _Connection | HTTPConnection) -> tuple[dict[str, Tool | None], int]:
    """Every page of ``tools/list``, and how many entries could not be a tool (an invalid
    name, no input schema, not an object). A name listed twice maps to None: which of the
    two the server would run cannot be known, so neither is called."""
    found: dict[str, Tool | None] = {}
    unusable = 0
    cursor: str | None = None
    for _ in range(MAX_PAGES):
        result = connection.request("tools/list", None if cursor is None else {"cursor": cursor})
        tools = result.get("tools")
        if not isinstance(tools, list):
            raise Fault(
                "R320", f"MCP server '{connection.name}' answered tools/list without a list"
            )
        for item in tools:
            tool = _tool(item)
            if tool is None:
                unusable += 1
            else:
                found[tool.name] = None if tool.name in found else tool
        next_cursor = result.get("nextCursor")
        if next_cursor is None:
            return found, unusable
        if not isinstance(next_cursor, str):
            raise Fault(
                "R320", f"MCP server '{connection.name}' answered tools/list with an invalid cursor"
            )
        cursor = next_cursor
    raise Fault(
        "R320", f"MCP server '{connection.name}' listed its tools on more than {MAX_PAGES} pages"
    )


# ---------------------------------------------------------------------- comparison (S020)


def _unwrapped(annotation: A.TypeExpr | None) -> A.TypeExpr | None:
    while annotation is not None and annotation.name in _QUALIFIERS and annotation.args:
        annotation = annotation.args[0]
    return annotation


def _kinds(schema: object) -> list[str]:
    """The JSON types a schema allows; empty when it says none (then nothing is compared)."""
    if not isinstance(schema, Mapping):
        return []
    kinds = schema.get("type")
    if isinstance(kinds, str):
        return [kinds]
    if isinstance(kinds, list):
        return [kind for kind in kinds if isinstance(kind, str)]
    return []


def _described(kinds: list[str]) -> str:
    return " or ".join(_JSON_NAMES.get(kind, f"'{_shown(kind)}'") for kind in kinds)


def _type_problem(
    annotation: A.TypeExpr | None,
    schema: object,
    records: Mapping[str, RecordInfo],
    *,
    sending: bool,
    depth: int = 0,
) -> str | None:
    """None if the declared type agrees with the schema, else what the schema takes.

    ``sending``: the program sends a value of the declared type (a parameter), or the tool
    returns one (a result). Only what the schema says is compared; a schema without a type
    agrees with anything, since a comparison catches mistakes and changes, not a server that
    describes itself loosely."""
    annotation = _unwrapped(annotation)
    kinds = _kinds(schema)
    if annotation is None or not kinds or depth > MAX_NESTING:
        return None
    record = records.get(annotation.name)
    table = _SENT if sending else _RECEIVED
    accepted = {"object"} if record is not None else table.get(annotation.name)
    if accepted is None:
        return None  # a type the comparison does not know says nothing
    if not accepted & set(kinds):
        return _described(kinds)
    if not isinstance(schema, Mapping):
        return None
    if annotation.name in ("list", "tuple") and len(annotation.args) == 1:
        inner = _type_problem(
            annotation.args[0], schema.get("items"), records, sending=sending, depth=depth + 1
        )
        return None if inner is None else f"an array, each item {inner}"
    if record is not None:
        return _record_problem(record, schema, records, sending=sending, depth=depth)
    return None


def _record_problem(
    record: RecordInfo,
    schema: Mapping[str, Any],
    records: Mapping[str, RecordInfo],
    *,
    sending: bool,
    depth: int,
) -> str | None:
    properties = schema.get("properties")
    if not isinstance(properties, Mapping):
        return None
    for name in record.fields:
        if name not in properties:
            return f"an object without the field `{name}`"
    if sending:
        required = schema.get("required")
        for name in required if isinstance(required, list) else []:
            if isinstance(name, str) and name not in record.fields:
                return f"an object that requires `{name}`"
    for name, info in record.fields.items():
        inner = _type_problem(
            info.annotation, properties[name], records, sending=sending, depth=depth + 1
        )
        if inner is not None:
            return f"an object whose `{name}` is {inner}"
    return None


def compare_tool(info: ExternInfo, tool: Tool, records: Mapping[str, RecordInfo]) -> str | None:
    """Why the declaration of ``info`` does not describe ``tool`` (the label of ``S020``),
    or None. Every argument goes to the property of its declared name, and the checker and
    the runtime decide by the declaration which value must be trusted: a declaration whose
    names are not the tool's sends a checked value to the wrong place (I1)."""
    schema = tool.input_schema
    if _kinds(schema) not in ([], ["object"]):
        return f"the input schema of the tool `{tool.name}` is not an object"
    properties = schema.get("properties")
    properties = properties if isinstance(properties, Mapping) else {}
    required = schema.get("required")
    required = (
        [name for name in required if isinstance(name, str)] if isinstance(required, list) else []
    )
    declared = [param.name for param in info.params]
    for param in info.params:
        if param.name not in properties:
            takes = ", ".join(str(name) for name in properties)
            return f"the tool `{tool.name}` has no parameter `{param.name}`; it takes ({takes})"
    for name in required:
        if name not in declared:
            return f"the tool `{tool.name}` requires `{name}`, which the declaration leaves out"
    for param in info.params:
        problem = _type_problem(param.annotation, properties[param.name], records, sending=True)
        if problem is not None:
            return (
                f"`{param.name}` is declared `{type_text(param.annotation)}`; "
                f"the tool `{tool.name}` takes {problem}"
            )
    returns = _unwrapped(info.returns)
    if returns is not None and returns.name not in ("str", "None") and tool.output_schema:
        problem = _type_problem(info.returns, tool.output_schema, records, sending=False)
        if problem is not None:
            return (
                f"`{info.name}` is declared to return `{type_text(info.returns)}`; "
                f"the tool returns {problem}"
            )
    return None


# ---------------------------------------------------------------------- results


def _too_deep(value: object) -> bool:
    stack: list[tuple[object, int]] = [(value, 1)]
    while stack:
        item, depth = stack.pop()
        if depth > MAX_NESTING:
            return True
        if isinstance(item, dict):
            stack.extend((inner, depth + 1) for inner in item.values())
        elif isinstance(item, list):
            stack.extend((inner, depth + 1) for inner in item)
    return False


def tool_result(result: Mapping[str, Any], info: ExternInfo) -> Any:
    """The Python value of a ``tools/call`` result, for ``to_portun`` to check against the
    declared type. Only text content is accepted in this version. A declared ``str`` is the
    text parts joined by line breaks; any other type is ``structuredContent`` when the
    result has it, else its one text part read as JSON. A field that a record does not
    declare is dropped by ``to_portun`` and never reaches the program."""
    who = f"MCP tool '{info.tool}' of server '{info.server}'"
    content = result.get("content", [])
    if not isinstance(content, list):
        raise Fault("R320", f"{who} returned content that is not a list")
    texts = [
        part["text"]
        for part in content
        if isinstance(part, dict)
        and part.get("type") == "text"
        and isinstance(part.get("text"), str)
    ]
    if result.get("isError") is True:
        raise Fault("R320", f"{who} reported an error: {_shown(' '.join(texts))}")
    if len(texts) != len(content):
        kinds = [part.get("type") if isinstance(part, dict) else None for part in content]
        kind = next((k for k in kinds if k != "text"), None)
        shown = _shown(kind) if isinstance(kind, str) else "unknown"
        raise Fault("R320", f"{who} returned content of type '{shown}'; only text is supported")
    returns = _unwrapped(info.returns)
    if returns is None or returns.name == "None":
        return None
    if returns.name == "str":
        return "\n".join(texts)
    declared = f"`{info.name}` is declared to return `{type_text(info.returns)}`"
    if "structuredContent" in result:
        value = result["structuredContent"]
    elif len(texts) == 1:
        try:
            value = json.loads(texts[0])
        except RecursionError:
            raise Fault("R320", f"{who} returned a value nested too deeply") from None
        except ValueError:
            raise Fault("R320", f"{who} returned text that is not JSON; {declared}") from None
    else:
        raise Fault(
            "R320", f"{who} returned {len(texts)} text parts and no structured content; {declared}"
        )
    if _too_deep(value):
        raise Fault("R320", f"{who} returned a value nested too deeply")
    return value


# ---------------------------------------------------------------------- the servers of a run


class MCPServers:
    """The MCP servers of ``[mcp]`` for one run. A server is started the first time it is
    needed (the comparison before the first statement, or ``portun mcp inspect``), so a
    program that declares none of its tools never starts it. ``close`` stops them all."""

    def __init__(
        self,
        configs: Mapping[str, MCPServerConfig],
        folder: str | os.PathLike[str],
        *,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        self.configs = dict(configs)
        self.folder = Path(folder)
        self.environ = dict(os.environ if environ is None else environ)
        self._connections: dict[str, _Connection | HTTPConnection] = {}
        self._failed: set[str] = set()
        """Servers at a url whose first requests failed: they are not asked again."""
        self._listings: dict[str, dict[str, Tool | None]] = {}
        self._unusable: dict[str, int] = {}
        """How many entries of each server's last list could not be a tool."""
        self._verified: dict[tuple[str, str], str] = {}
        """The fingerprint of every tool that was compared with its declaration."""
        self._changed: set[tuple[str, str]] = set()
        """Compared tools whose definition changed (or that went away) since."""

    @property
    def servers(self) -> tuple[str, ...]:
        return tuple(sorted(self.configs))

    def _connection(self, server: str) -> _Connection | HTTPConnection:
        found = self._connections.get(server)
        if found is None:
            config = self.configs.get(server)
            if config is None:
                raise Fault("R320", f"MCP server '{server}' is not configured in portun.toml")
            if config.url is None:
                found = _Connection(server, config, self.folder, self.environ)
            elif server in self._failed:
                raise Fault("R320", f"MCP server '{server}' failed earlier in this run")
            else:
                try:
                    found = HTTPConnection(server, config, self.environ)
                except Fault:
                    self._failed.add(server)  # nothing is sent to it twice in a run
                    raise
            self._connections[server] = found
        return found

    def _remote(self, server: str) -> bool:
        config = self.configs.get(server)
        return config is not None and config.url is not None

    def origin(self, server: str) -> str | None:
        """``https://host:port`` of a server at a url, the only part of it that is logged;
        None for a server started by a command."""
        config = self.configs.get(server)
        return None if config is None else config.origin

    def _listing(self, server: str, *, again: bool = False) -> dict[str, Tool | None]:
        connection = self._connection(server)
        if server not in self._listings or again:
            listing, self._unusable[server] = _list_tools(connection)
            self._listings[server] = listing
            for key, fingerprint in self._verified.items():
                if key[0] != server:
                    continue
                tool = listing.get(key[1])
                if tool is None or tool.fingerprint != fingerprint:
                    self._changed.add(key)
        return self._listings[server]

    def tools(self, server: str) -> dict[str, Tool]:
        """The tools the server lists (a name listed twice is left out, and so is a tool of
        a server at a url that asks for a parameter in an HTTP header)."""
        remote = self._remote(server)
        return {
            name: tool
            for name, tool in self._listing(server).items()
            if tool is not None and not (remote and schema_headers(tool.input_schema))
        }

    def headers(self, server: str) -> int:
        """How many tools of a server at a url ask for a parameter in an HTTP header
        (``x-mcp-header``): ``tools`` leaves them out, ``portun mcp inspect`` counts them."""
        if not self._remote(server):
            return 0
        listing = self._listing(server)
        return sum(
            tool is not None and schema_headers(tool.input_schema) for tool in listing.values()
        )

    def left_out(self, server: str) -> tuple[int, int]:
        """What ``tools`` leaves out of the server's list: the entries that cannot be a tool,
        and the names listed more than once. ``portun mcp inspect`` counts both."""
        listing = self._listing(server)
        return self._unusable[server], sum(tool is None for tool in listing.values())

    def protocol(self, server: str) -> str:
        return self._connection(server).protocol

    def process(self, server: str) -> subprocess.Popen[bytes]:
        connection = self._connection(server)
        if not isinstance(connection, _Connection):
            raise TypeError(f"MCP server '{server}' is at a url, not a process")
        return connection.process

    def verify(self, info: ExternInfo, records: Mapping[str, RecordInfo]) -> Mismatch | None:
        """Compare one declared tool with the server's tool before the first statement
        (``S020``). A server that cannot be started or read stops the run there too
        (``R320``)."""
        server = info.server or ""
        listing = self._listing(server)
        help = [f"compare the declaration with `portun mcp inspect {server}`"]
        if info.tool not in listing:
            return Mismatch(f"`{info.tool}` is not a tool of MCP server '{server}'", help, "S020")
        tool = listing[info.tool]
        if tool is None:
            return Mismatch(
                f"MCP server '{server}' lists the tool `{info.tool}` more than once", help, "S020"
            )
        if self._remote(server) and schema_headers(tool.input_schema):
            return Mismatch(
                f"the tool `{info.tool}` of MCP server '{server}' asks for a parameter in an "
                "HTTP header (x-mcp-header), which this version does not send",
                [
                    "a header is read by every proxy and log between Portun and the server, "
                    "outside the body that the checks are made for"
                ],
                "S020",
            )
        problem = compare_tool(info, tool, records)
        if problem is not None:
            return Mismatch(problem, help, "S020")
        self._verified[server, info.tool] = tool.fingerprint
        return None

    def current(self, info: ExternInfo) -> Mismatch | None:
        """Before each call the tools are read again, and a tool that changed, went away or
        was never compared is not called (``S020``). Not only after a
        ``notifications/tools/list_changed``: a notification can arrive after the next call
        has been sent, and a server may change a tool without one. New tools change
        nothing: no declaration names them, so nothing can call them."""
        server = info.server or ""
        self._listing(server, again=True)
        key = (server, info.tool)
        if key in self._changed or key not in self._verified:
            return Mismatch(
                f"the tool `{info.tool}` of MCP server '{server}' changed while the program ran",
                [
                    "a tool is compared with its declaration before the program starts; one "
                    "that changes afterwards is not called"
                ],
                "S020",
            )
        return None

    def call_tool(self, server: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """``tools/call``: the raw result."""
        try:
            json.dumps(arguments, allow_nan=False)
        except (TypeError, ValueError):
            raise Fault(
                "R303", f"the arguments of the MCP tool '{tool}' cannot be sent as JSON"
            ) from None
        return self._connection(server).request(
            "tools/call", {"name": tool, "arguments": arguments}
        )

    def resolve(self, info: ExternInfo) -> Callable[..., Any]:
        """The function the interpreter calls after its checks. Nothing is started here:
        a call that a check refuses never reaches the server."""

        def call(**arguments: Any) -> Any:
            plain = {name: to_python(value) for name, value in arguments.items()}
            return tool_result(self.call_tool(info.server or "", info.tool, plain), info)

        return call

    def close(self) -> None:
        for connection in self._connections.values():
            connection.close()
        self._connections.clear()


class NoMCP:
    """No MCP server is reachable: a call is ``R313``.

    ``servers`` are the names of ``[mcp]`` when they are known, so that the checker refuses
    any other (``E219``); None when they are not. ``portun test`` never starts a server:
    there a tool answers only what ``extern.script`` gave it (ADR-0080)."""

    def __init__(self, servers: Collection[str] | None = None, *, test: bool = False) -> None:
        self.servers = None if servers is None else tuple(sorted(servers))
        self.test = test

    def resolve(self, info: ExternInfo) -> Callable[..., Any]:
        if self.test:
            raise Fault(
                "R313",
                "MCP tools are not called in a test",
                [f"give its answers with extern.script({info.name}, [...])"],
            )
        raise Fault(
            "R313",
            "MCP tools are not available here",
            ["`portun run` starts the servers of portun.toml"],
        )


__all__ = [
    "ACCEPTED_VERSIONS",
    "MAX_MESSAGE",
    "PROTOCOL_VERSION",
    "MCPServers",
    "NoMCP",
    "Tool",
    "compare_tool",
    "tool_result",
]
