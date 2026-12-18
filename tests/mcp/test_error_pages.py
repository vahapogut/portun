"""The errors shown in ``docs/errors/S020.md`` and ``R320.md`` are produced by a real run.

They need a server, so the pages show them in ``text`` blocks, which the documentation tests
only check for a program that passes the checker. Here the programs run against the fake
server (``S020``) and against a command that does not exist (``R320``), and the rendered
diagnostics must be the text on the page."""

from __future__ import annotations

import io
import re
from pathlib import Path

from portun.config import MCPServerConfig
from portun.diagnostics import render_all
from portun.driver import run_source
from portun.runtime.context import Services
from portun.runtime.mcp import MCPServers
from portun.source import Source

ERRORS = Path(__file__).resolve().parents[2] / "docs" / "errors"
EXAMPLE = re.compile(r"## Example\n.*?```portun\n(.*?)```\n\n```text\n(.*?)```\n", re.DOTALL)


def example(code: str) -> tuple[str, str]:
    found = EXAMPLE.search((ERRORS / f"{code}.md").read_text(encoding="utf-8"))
    if found is None:
        raise AssertionError(f"{code}.md has no example with a text block")
    return found.group(1), found.group(2)


def rendered(program: str, servers: MCPServers) -> tuple[str, str]:
    source = Source(program, path="example.portun")
    out = io.StringIO()
    try:
        result = run_source(source, stdout=out, services=Services(mcp=servers))
    finally:
        servers.close()
    return out.getvalue(), render_all(result.diagnostics, source)


def test_the_s020_page_shows_the_error_of_a_real_run(shop):
    program, error = example("S020")
    out, text = rendered(program, shop("mismatch_name").servers)
    assert (out, text) == ("", error)


def test_the_r320_page_shows_the_error_of_a_real_run(tmp_path):
    program, error = example("R320")
    servers = MCPServers({"shop": MCPServerConfig("shop-server")}, tmp_path, environ={})
    out, text = rendered(program, servers)
    assert (out, text) == ("", error)
