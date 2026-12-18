"""Parsing ``extern mcp "<server>":`` blocks (ADR-0085); every error message is exact."""

from __future__ import annotations

import pytest

from portun import ast as A
from portun.errors import PortunSyntaxError
from portun.parser import parse
from portun.source import Source


def test_an_mcp_block_names_its_server():
    module = parse(
        Source(
            'extern mcp "files-2":\n'
            "    @read_only\n"
            '    @tool("read-file")\n'
            "    @source(untrusted, private)\n"
            "    def read_file(path: str) -> str\n"
        )
    )
    [block] = module.body
    assert isinstance(block, A.ExternBlock)
    assert (block.kind, block.module) == ("mcp", "files-2")
    [function] = block.functions
    assert [d.name for d in function.decorators] == ["read_only", "tool", "source"]
    assert isinstance(function.decorators[1].args[0], A.Constant)


def test_a_python_block_is_still_a_python_block():
    module = parse(
        Source('extern python "fnmatch":\n    def fnmatch(name: str, pat: str) -> bool\n')
    )
    [block] = module.body
    assert isinstance(block, A.ExternBlock)
    assert (block.kind, block.module) == ("python", "fnmatch")


def test_mcp_stays_usable_as_a_name():
    parse(Source("mcp = 1\nprint(mcp)\n"))


CASES = [
    (
        'extern "files":\n    def f() -> str\n',
        "E111",
        "only `extern python` and `extern mcp` blocks are supported",
        1,
        8,
    ),
    (
        "extern mcp files:\n    def f() -> str\n",
        "E111",
        "expected the MCP server name as a string after `extern mcp`",
        1,
        12,
    ),
    (
        'extern mcp "my files":\n    def f() -> str\n',
        "E111",
        "invalid MCP server name 'my files'",
        1,
        12,
    ),
    (
        'extern mcp "2files":\n    def f() -> str\n',
        "E111",
        "invalid MCP server name '2files'",
        1,
        12,
    ),
    (
        'extern mcp "files"\n    def f() -> str\n',
        "E110",
        "expected ':' after extern module name",
        1,
        19,
    ),
]


@pytest.mark.parametrize(("text", "code", "message", "line", "col"), CASES)
def test_mcp_block_syntax_errors(text, code, message, line, col):
    with pytest.raises(PortunSyntaxError) as error:
        parse(Source(text))
    diagnostic = error.value.diagnostic
    assert (diagnostic.code, diagnostic.message) == (code, message)
    assert (diagnostic.span.line, diagnostic.span.col) == (line, col)


def test_an_invalid_server_name_says_what_a_name_is():
    with pytest.raises(PortunSyntaxError) as error:
        parse(Source('extern mcp "my files":\n    def f() -> str\n'))
    assert error.value.diagnostic.help == [
        "a server name is letters, digits, `_` and `-`, starting with a letter, "
        "as in [mcp.<name>] of portun.toml"
    ]
