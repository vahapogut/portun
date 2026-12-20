"""`portun lsp`: checker diagnostics in the editor (SPEC §11 Phase 6).

The acceptance test starts the real server (`python -m portun lsp`) with pygls's language
client and receives `S001` for a bad file.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

pytest.importorskip("pygls")

from lsprotocol import types
from pygls.lsp.client import LanguageClient
from pygls.uris import from_fs_path

from portun.lsp.server import diagnostics_for, formatting_for

BAD = """\
extern python "tools":
    @sink(external)
    def post(url: dest[str]) -> None

    @source(untrusted, public)
    def page() -> str

post(page())
"""

GOOD = BAD.replace("post(page())", 'post("https://example.com/notes")')
TIMEOUT = 60


def test_a_bad_program_gives_s001_with_its_range(tmp_path):
    diagnostics = diagnostics_for(BAD, tmp_path / "bad.portun")
    assert [d.code for d in diagnostics] == ["S001"]
    [d] = diagnostics
    assert d.range == types.Range(types.Position(7, 5), types.Position(7, 11))
    assert d.severity == types.DiagnosticSeverity.Error
    assert d.source == "portun"
    assert d.message.splitlines() == [
        "untrusted value reaches a trusted parameter",
        "parameter `url: dest[str]` requires a trusted value",
        "flow: page() [untrusted] (line 8) -> page()",
        "help: check it against a trusted list:  allowlist.match(page(), <trusted list>)",
        'help: or ask a person:                  human.approve(page(), reason="...")',
    ]


def test_a_good_program_has_no_diagnostics(tmp_path):
    assert diagnostics_for(GOOD, tmp_path / "good.portun") == []


def test_a_syntax_error_is_reported(tmp_path):
    [d] = diagnostics_for("if x\n", tmp_path / "broken.portun")
    assert d.code == "E110"
    assert d.range.start == types.Position(0, 4)


def test_problems_in_test_blocks_are_reported(tmp_path):
    program = BAD.replace("post(page())", 'test "posts":\n    post(page())')
    [d] = diagnostics_for(program, tmp_path / "t.portun")
    assert d.code == "S001"
    assert d.range.start.line == 8


def test_the_project_configuration_is_used(tmp_path):
    (tmp_path / "portun.toml").write_text('[python]\npure = ["json"]\n', encoding="utf-8")
    program = "import json\nprint(json.dumps([1]))\n"
    assert diagnostics_for(program, tmp_path / "app.portun") == []
    other = tmp_path.parent / f"{tmp_path.name}-other"
    other.mkdir()
    [d] = diagnostics_for(program, other / "app.portun")
    assert d.code == "S010"


def test_an_invalid_configuration_is_one_diagnostic(tmp_path):
    (tmp_path / "portun.toml").write_text("[pyhton]\n", encoding="utf-8")
    [d] = diagnostics_for(GOOD, tmp_path / "app.portun")
    assert d.code is None
    assert d.range == types.Range(types.Position(0, 0), types.Position(0, 0))
    assert d.message.endswith("portun.toml: unknown section [pyhton]")


def test_the_server_never_runs_the_program(tmp_path):
    """Opening a file in an editor must not execute it: the server only checks."""
    marker = tmp_path / "ran.txt"
    program = (
        'extern python "pathlib":\n'
        "    @sink(local)\n"
        "    def write(path: trusted[str]) -> None\n\n"
        f"print({str(marker)!r})\n"
    )
    diagnostics_for(program, tmp_path / "p.portun")
    assert not marker.exists()


async def _session(path: Path, steps) -> list[types.PublishDiagnosticsParams]:
    client = LanguageClient("portun-test", "1")
    published: asyncio.Queue[types.PublishDiagnosticsParams] = asyncio.Queue()

    @client.feature(types.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS)
    def _publish(params: types.PublishDiagnosticsParams) -> None:
        published.put_nowait(params)

    await client.start_io(sys.executable, "-m", "portun", "lsp")
    try:
        await client.initialize_async(
            types.InitializeParams(
                process_id=None,
                capabilities=types.ClientCapabilities(),
                root_uri=from_fs_path(str(path.parent)),
            )
        )
        client.initialized(types.InitializedParams())
        results = []
        for step in steps:
            step(client)
            results.append(await asyncio.wait_for(published.get(), TIMEOUT))
        await client.shutdown_async(None)
        client.exit(None)
    finally:
        await client.stop()
    return results


def test_the_server_publishes_s001_on_open_and_save(tmp_path):
    """Acceptance: pygls's client receives S001 for a bad file."""
    path = tmp_path / "bad.portun"
    path.write_text(BAD, encoding="utf-8")
    uri = from_fs_path(str(path))
    document = types.TextDocumentItem(uri=uri, language_id="portun", version=1, text=BAD)
    identifier = types.TextDocumentIdentifier(uri=uri)

    def change(client: LanguageClient) -> None:
        client.text_document_did_change(
            types.DidChangeTextDocumentParams(
                text_document=types.VersionedTextDocumentIdentifier(uri=uri, version=2),
                content_changes=[types.TextDocumentContentChangeWholeDocument(text=GOOD)],
            )
        )

    results = asyncio.run(
        _session(
            path,
            [
                lambda c: c.text_document_did_open(types.DidOpenTextDocumentParams(document)),
                lambda c: c.text_document_did_save(types.DidSaveTextDocumentParams(identifier)),
                change,
                lambda c: c.text_document_did_close(types.DidCloseTextDocumentParams(identifier)),
            ],
        )
    )
    opened, saved, changed, closed = results
    assert opened.uri == uri
    assert [d.code for d in opened.diagnostics] == ["S001"]
    assert opened.diagnostics[0].range.start == types.Position(7, 5)
    assert [d.code for d in saved.diagnostics] == ["S001"]
    assert list(changed.diagnostics) == []
    assert list(closed.diagnostics) == []


def test_formatting_replaces_the_whole_document():
    text = "x=1\r\nif x :\r\n  print( x )   # done\r\n"
    [edit] = formatting_for(text)
    assert edit.range == types.Range(types.Position(0, 0), types.Position(3, 0))
    assert edit.new_text == "x = 1\nif x:\n    print(x)  # done\n"


def test_formatting_ends_at_the_last_character_in_utf16_units():
    [edit] = formatting_for("s='\U0001f600'")
    assert edit.range.end == types.Position(0, 6)
    assert edit.new_text == "s = '\U0001f600'\n"


def test_formatting_changes_nothing_in_a_formatted_or_broken_document():
    assert formatting_for("x = 1\n") == []
    assert formatting_for("x = (1,\n") == []


def test_the_server_formats_a_document(tmp_path):
    uri = from_fs_path(str(tmp_path / "ugly.portun"))

    async def session():
        client = LanguageClient("portun-test", "1")

        @client.feature(types.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS)
        def _publish(params: types.PublishDiagnosticsParams) -> None:
            pass

        await client.start_io(sys.executable, "-m", "portun", "lsp")
        try:
            result = await client.initialize_async(
                types.InitializeParams(process_id=None, capabilities=types.ClientCapabilities())
            )
            client.initialized(types.InitializedParams())
            document = types.TextDocumentItem(uri=uri, language_id="portun", version=1, text="x=1")
            client.text_document_did_open(types.DidOpenTextDocumentParams(document))
            request = types.DocumentFormattingParams(
                text_document=types.TextDocumentIdentifier(uri=uri),
                options=types.FormattingOptions(tab_size=4, insert_spaces=True),
            )
            edits = await asyncio.wait_for(client.text_document_formatting_async(request), TIMEOUT)
            await client.shutdown_async(None)
            client.exit(None)
        finally:
            await client.stop()
        return result, edits

    result, edits = asyncio.run(session())
    assert result.capabilities.document_formatting_provider
    assert [e.new_text for e in edits] == ["x = 1\n"]


@pytest.mark.parametrize(
    ("encoding", "start"), [(None, 12), ("utf-16", 12), ("utf-8", 14), ("utf-32", 11)]
)
def test_ranges_follow_client_encoding(tmp_path, encoding, start):
    [d] = diagnostics_for('print("\U0001f600", missing)\n', tmp_path / "bad.portun", encoding)
    assert d.range.start == types.Position(0, start)
    assert d.range.end == types.Position(0, start + len("missing"))


def test_unchanged_list_is_parsed_once_and_same_size_edits_are_seen(tmp_path):
    from portun.lsp.server import _decode_list

    path = tmp_path / "main.portun"
    (tmp_path / "portun.toml").write_text('[allowlists]\npeople = "people.txt"\n', encoding="utf-8")
    people = tmp_path / "people.txt"
    people.write_bytes(b"alice\n")
    _decode_list.cache_clear()
    for program in ['print(allowlist.named("people"))\n', 'x = allowlist.named("people")\n']:
        assert diagnostics_for(program, path) == []
    assert _decode_list.cache_info().hits == 1
    people.write_bytes(b" lice\n")
    assert diagnostics_for(program, path)


def test_watched_list_change_rechecks_an_open_document(tmp_path):
    path = tmp_path / "main.portun"
    uri = from_fs_path(str(path))
    (tmp_path / "portun.toml").write_text('[allowlists]\npeople = "people.txt"\n', encoding="utf-8")
    people = tmp_path / "people.txt"
    people.write_text("alice\n", encoding="utf-8")
    document = types.TextDocumentItem(
        uri=uri, language_id="portun", version=1, text='print(allowlist.named("people"))\n'
    )

    def edit_list(client):
        people.write_text(" lice\n", encoding="utf-8")
        change = types.FileEvent(uri=from_fs_path(str(people)), type=types.FileChangeType.Changed)
        client.workspace_did_change_watched_files(
            types.DidChangeWatchedFilesParams(changes=[change])
        )

    first, second = asyncio.run(
        _session(
            path,
            [
                lambda c: c.text_document_did_open(types.DidOpenTextDocumentParams(document)),
                edit_list,
            ],
        )
    )
    assert not first.diagnostics
    assert second.uri == uri
    assert "people.txt" in second.diagnostics[0].message
