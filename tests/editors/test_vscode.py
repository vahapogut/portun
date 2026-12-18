"""editors/vscode: the extension's manifest and grammar agree with the language (Phase 6).

The TypeScript client is compiled by `npm run compile` in that folder; these tests need no Node.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from portun import FILE_EXTENSION, LANGUAGE_NAME, __version__
from portun.lexer import KEYWORDS
from portun.names import BUILTIN_FUNCTIONS, NAMESPACE_FUNCTIONS
from portun.parser import _UNSUPPORTED_KEYWORDS

EXTENSION = Path(__file__).resolve().parents[2] / "editors" / "vscode"
LANGUAGE_ID = LANGUAGE_NAME.lower()


def load(name: str) -> dict:
    return json.loads((EXTENSION / name).read_text(encoding="utf-8"))


MANIFEST = load("package.json")
GRAMMAR = load("syntaxes/portun.tmLanguage.json")


def regexes(node: object) -> list[str]:
    found = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key in ("match", "begin", "end") and isinstance(value, str):
                found.append(value)
            else:
                found += regexes(value)
    elif isinstance(node, list):
        for item in node:
            found += regexes(item)
    return found


def words(rule: str) -> set[str]:
    return {w for p in regexes(GRAMMAR["repository"][rule]) for w in re.findall(r"\w+", p)}


def test_the_manifest_matches_the_language():
    assert MANIFEST["name"] == LANGUAGE_ID
    assert MANIFEST["displayName"] == LANGUAGE_NAME
    assert re.fullmatch(r"\d+\.\d+\.\d+", MANIFEST["version"]), "the Marketplace needs x.y.z"
    [language] = MANIFEST["contributes"]["languages"]
    assert language["id"] == LANGUAGE_ID
    assert language["extensions"] == [FILE_EXTENSION]
    [grammar] = MANIFEST["contributes"]["grammars"]
    assert grammar["language"] == LANGUAGE_ID
    assert grammar["scopeName"] == GRAMMAR["scopeName"] == f"source.{LANGUAGE_ID}"
    for path in (language["configuration"], grammar["path"], "src/extension.ts"):
        assert (EXTENSION / path).is_file()


def test_the_extension_version_follows_the_minor_version_of_the_package():
    """ADR-0065: the extension only starts `portun lsp`, so either can ship a patch release alone."""
    assert MANIFEST["version"].split(".")[:2] == __version__.split(".")[:2]


def test_the_readme_sets_up_the_extension_without_building_it():
    """The README is the Marketplace page: setup needs pip and VS Code, not a Node toolchain.

    Double quotes around the extra work in cmd, PowerShell and POSIX shells alike.
    """
    readme = (EXTENSION / "README.md").read_text(encoding="utf-8")
    setup = readme.split("\n## Setup\n", 1)[1].split("\n## ", 1)[0]
    assert 'pip install "portun[lsp]"' in setup
    assert f"{MANIFEST['publisher']}.{MANIFEST['name']}" in setup
    assert "npm" not in setup
    settings = MANIFEST["contributes"]["configuration"]["properties"]
    assert 'pip install "portun[lsp]"' in settings["portun.server.command"]["description"]


def test_the_server_command_cannot_come_from_a_workspace():
    """A workspace must not choose which executable the editor starts."""
    settings = MANIFEST["contributes"]["configuration"]["properties"]
    assert settings[f"{LANGUAGE_ID}.server.command"]["default"] == LANGUAGE_ID
    assert settings[f"{LANGUAGE_ID}.server.args"]["default"] == ["lsp"]
    for setting in settings.values():
        assert setting["scope"] == "machine"
    restricted = MANIFEST["capabilities"]["untrustedWorkspaces"]["restrictedConfigurations"]
    assert sorted(restricted) == sorted(settings)


@pytest.mark.parametrize("pattern", regexes(GRAMMAR), ids=lambda p: p[:40])
def test_grammar_patterns_are_valid_regexes(pattern):
    # An `end` may refer back to what its `begin` matched (`\\1`): a TextMate feature.
    re.compile(re.sub(r"\\[1-9]", "x", pattern))


def test_every_included_rule_exists():
    includes = re.findall(r'"include": "#([\w-]+)"', json.dumps(GRAMMAR))
    assert set(includes) <= set(GRAMMAR["repository"])


def test_every_keyword_is_highlighted():
    supported = KEYWORDS - set(_UNSUPPORTED_KEYWORDS) - {"True", "False", "None"}
    assert supported <= words("keyword")
    assert set(_UNSUPPORTED_KEYWORDS) <= words("keyword")
    assert {"True", "False", "None"} <= words("constant")
    assert {"record", "extern", "test"} <= words("keyword") | words("test-block")


def test_mcp_blocks_and_their_decorators_are_highlighted():
    rules = GRAMMAR["repository"]
    assert re.match(rules["extern-header"]["match"], 'extern mcp "files":')
    assert re.match(rules["extern-header"]["match"], 'extern python "json":')
    for line in ("    @read_only", '    @tool("get-order")', "    @source(untrusted, private)"):
        assert re.match(rules["decorator"]["begin"], line)


def test_builtins_and_namespaces_are_highlighted():
    assert words("builtin") >= BUILTIN_FUNCTIONS
    assert set(NAMESPACE_FUNCTIONS["llm"]) <= words("llm")
    assert set(NAMESPACE_FUNCTIONS["human"]) | set(NAMESPACE_FUNCTIONS["allowlist"]) <= words(
        "declassifier"
    )


def test_the_extension_keeps_build_output_out_of_git():
    ignored = (EXTENSION / ".gitignore").read_text(encoding="utf-8").split()
    assert {"node_modules/", "out/"} <= set(ignored)


def test_the_server_command_line_is_accepted_by_the_cli():
    """The client must not append `--stdio` (vscode-languageclient does for TransportKind.stdio),
    and `portun lsp` accepts it anyway, as other editors pass it."""
    from portun.cli import build_parser

    source = (EXTENSION / "src" / "extension.ts").read_text(encoding="utf-8")
    assert "TransportKind" not in source
    args = MANIFEST["contributes"]["configuration"]["properties"]["portun.server.args"]["default"]
    assert build_parser().parse_args(args).command == "lsp"
    assert build_parser().parse_args([*args, "--stdio"]).command == "lsp"


def test_the_extension_ships_the_project_license():
    # The Marketplace shows the license file packaged with the extension.
    assert MANIFEST["license"] == "Apache-2.0"
    assert (EXTENSION / "LICENSE").read_bytes() == (EXTENSION.parents[1] / "LICENSE").read_bytes()


def test_a_use_line_is_highlighted():
    rule = GRAMMAR["repository"]["use-line"]
    pattern = re.compile(rule["match"])
    for line in ("use std.http", "use demo.mail", 'use "defs/crm.portun"'):
        assert pattern.match(line), line
    for line in ("use = 3", "use.append(1)", "print(use)", "    use std.http"):
        assert not pattern.match(line), line
    assert {"include": "#use-line"} in GRAMMAR["patterns"]
