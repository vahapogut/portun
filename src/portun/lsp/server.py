"""``portun lsp``: checker diagnostics in the editor, on open, change and save (SPEC Phase 6).

The server never runs a program. It reads the text the editor sends, finds the
``portun.toml`` that applies to the file (only to learn which pure modules are declared), and
runs the same stages as ``portun check``: parse, resolve, declarations and the label checker,
test blocks included. Opening a file in an editor therefore cannot execute it, import its
Python modules or reach a sink.

"Format Document" uses the formatter of ``portun fmt`` (ADR-0063), which only parses: a document
with a syntax error, or one the formatter cannot format without changing its meaning, gets no
edits.
"""

from __future__ import annotations

import asyncio
import re
from functools import lru_cache
from pathlib import Path

from lsprotocol import types
from pygls.lsp.server import LanguageServer
from pygls.uris import to_fs_path

from portun import LANGUAGE_NAME, __version__, allowlists
from portun.config import ConfigError, config_for
from portun.diagnostics import Diagnostic, Severity, format_flow
from portun.driver import check_source
from portun.errors import PortunSyntaxError
from portun.formatter import FormatterError, format_source
from portun.source import Source, Span

SOURCE = LANGUAGE_NAME.lower()

_LINE_BREAK = re.compile(r"\r\n|\r|\n")

_SEVERITY = {
    Severity.ERROR: types.DiagnosticSeverity.Error,
    Severity.WARNING: types.DiagnosticSeverity.Warning,
}


# Keyed by exact bytes and display name. Equal-size edits and atomic renames
# are visible immediately. The runtime always validates its own snapshot.
_decode_list = lru_cache(maxsize=8)(allowlists.decode_list)


def _units(text: str, encoding: str | None) -> int:
    if encoding == "utf-8":
        return len(text.encode("utf-8"))
    if encoding == "utf-32":
        return len(text)
    return len(text.encode("utf-16-le")) // 2


def diagnostics_for(text: str, path: Path, encoding: str | None = None) -> list[types.Diagnostic]:
    """The checker's diagnostics for ``text``, as if it were the file at ``path``."""
    try:
        config = config_for(path)
    except ConfigError as exc:
        origin = types.Position(line=0, character=0)
        return [
            types.Diagnostic(
                range=types.Range(start=origin, end=origin),
                message=str(exc),
                severity=types.DiagnosticSeverity.Error,
                source=SOURCE,
            )
        ]
    source = Source(text, path=path.name)
    # ADR-0077: `use "..."` looks next to the document and stays inside its project.
    source.folder = path.parent
    source.root = config.root
    result = check_source(
        source,
        operator=config.operator,
        pure_modules=config.python.pure,
        variables=config.vars,
        mcp_servers=tuple(config.mcp),
        allowlists=allowlists.load(config, decode=_decode_list),
    )
    return [_convert(diag, source, encoding) for diag in result.diagnostics]


def formatting_for(text: str, encoding: str | None = None) -> list[types.TextEdit]:
    """One edit that replaces the whole document with its formatted text, or none."""
    try:
        formatted = format_source(Source(text, path="untitled"))
    except (PortunSyntaxError, FormatterError):
        return []
    if formatted == text:
        return []
    lines = _LINE_BREAK.split(text)
    # LSP counts characters in UTF-16 code units by default.
    end = types.Position(line=len(lines) - 1, character=_units(lines[-1], encoding))
    whole = types.Range(start=types.Position(line=0, character=0), end=end)
    return [types.TextEdit(range=whole, new_text=formatted)]


def _convert(diag: Diagnostic, source: Source, encoding: str | None) -> types.Diagnostic:
    def position(line: int, column: int) -> types.Position:
        prefix = source.line_text(line)[: max(column - 1, 0)]
        return types.Position(line=max(line - 1, 0), character=_units(prefix, encoding))

    span = diag.span
    lines = [diag.message]
    if diag.file != source.path:
        # A problem in a loaded file is shown where the open document loads it.
        lines = [f"{diag.file}:{span.line}:{span.col}: {diag.message}"]
        span = source.loaded_spans.get(diag.file, Span(1, 1, 1, 1))
    if diag.label:
        lines.append(diag.label)
    if diag.flow:
        lines.append(f"flow: {format_flow(diag)}")
    lines += [f"note: {note}" for note in diag.notes]
    lines += [f"help: {hint}" for hint in diag.help]
    return types.Diagnostic(
        # Portun spans are 1-based with an exclusive end column; LSP positions are 0-based.
        range=types.Range(
            start=position(span.line, span.col),
            end=position(span.end_line, span.end_col),
        ),
        message="\n".join(lines),
        severity=_SEVERITY[diag.severity],
        code=diag.code,
        source=SOURCE,
    )


def build_server() -> LanguageServer:
    server = LanguageServer(
        f"{SOURCE}-lsp", __version__, text_document_sync_kind=types.TextDocumentSyncKind.Full
    )

    pending: dict[str, asyncio.TimerHandle] = {}

    def cancel(uri: str) -> None:
        handle = pending.pop(uri, None)
        if handle is not None:
            handle.cancel()

    def schedule(uri: str) -> None:
        cancel(uri)
        pending[uri] = asyncio.get_running_loop().call_later(0.08, publish, uri)

    def publish(uri: str) -> None:
        cancel(uri)
        document = server.workspace.get_text_document(uri)
        path = Path(to_fs_path(uri) or document.filename or "untitled")
        server.text_document_publish_diagnostics(
            types.PublishDiagnosticsParams(
                uri=uri,
                version=document.version,
                diagnostics=diagnostics_for(
                    document.source, path, server.workspace.position_encoding
                ),
            )
        )

    @server.feature(types.TEXT_DOCUMENT_DID_OPEN)
    def did_open(params: types.DidOpenTextDocumentParams) -> None:
        publish(params.text_document.uri)

    @server.feature(types.TEXT_DOCUMENT_DID_CHANGE)
    def did_change(params: types.DidChangeTextDocumentParams) -> None:
        schedule(params.text_document.uri)

    @server.feature(types.WORKSPACE_DID_CHANGE_WATCHED_FILES)
    def watched(params: types.DidChangeWatchedFilesParams) -> None:
        # The client watches config, declarations and list files. A changed
        # file can affect multiple buffers, including unsaved source text.
        for uri in tuple(server.workspace.text_documents):
            schedule(uri)

    @server.feature(types.TEXT_DOCUMENT_DID_SAVE)
    def did_save(params: types.DidSaveTextDocumentParams) -> None:
        publish(params.text_document.uri)

    @server.feature(types.TEXT_DOCUMENT_FORMATTING)
    def formatting(params: types.DocumentFormattingParams) -> list[types.TextEdit]:
        return formatting_for(
            server.workspace.get_text_document(params.text_document.uri).source,
            server.workspace.position_encoding,
        )

    @server.feature(types.TEXT_DOCUMENT_DID_CLOSE)
    def did_close(params: types.DidCloseTextDocumentParams) -> None:
        cancel(params.text_document.uri)
        server.text_document_publish_diagnostics(
            types.PublishDiagnosticsParams(uri=params.text_document.uri, diagnostics=[])
        )

    return server


def main() -> None:
    """Serve over stdin and stdout until the editor exits."""
    build_server().start_io()
