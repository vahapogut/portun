"""Shared helpers for the MCP tests (ADR-0085): a fake server started over stdio."""

from __future__ import annotations

import io
import json
import os
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from portun.config import MCPServerConfig
from portun.driver import RunResult, run_source
from portun.runtime.approval import ApprovalHandler, DenyAll
from portun.runtime.audit import MemoryAudit
from portun.runtime.context import Services
from portun.runtime.llm import LLMProvider, NoLLM
from portun.runtime.mcp import MCPServers
from portun.source import Source
from portun.testing import run_unchecked

FAKE_SERVER = Path(__file__).with_name("fake_server.py")
UNLISTED = "PORTUN_TEST_UNLISTED"
"""An environment variable that no server lists: it must never reach one."""

HEADER = """\
record Order:
    email: str
    total: float

extern mcp "shop":
    @read_only
    @source(untrusted, private)
    def get_order(order_id: str) -> Order

    @read_only
    @source(untrusted, public)
    def read_page(url: str) -> str

    @sink(external)
    def send_email(to: dest[str], body: str)
"""


def server_config(mode: str = "normal", timeout: int = 10) -> MCPServerConfig:
    return MCPServerConfig(
        command=sys.executable,
        args=(str(FAKE_SERVER), mode),
        env=("FAKE_MCP_LOG",),
        timeout=timeout,
    )


@dataclass
class Shop:
    """A started (or ready to start) fake server named ``shop`` and what it received."""

    servers: MCPServers
    log: Path
    folder: Path
    audit: MemoryAudit = field(default_factory=MemoryAudit)

    def lines(self) -> list[dict[str, Any]]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]

    def received(self) -> list[dict[str, Any]]:
        return [line["received"] for line in self.lines() if "received" in line]

    def methods(self) -> list[str]:
        return [message.get("method", "") for message in self.received()]

    def calls(self) -> list[dict[str, Any]]:
        """The ``params`` of every ``tools/call`` the server received."""
        return [m["params"] for m in self.received() if m.get("method") == "tools/call"]

    def environment(self) -> list[str]:
        return next(line["env"] for line in self.lines() if "env" in line)

    def working_folder(self) -> str:
        return next(line["cwd"] for line in self.lines() if "cwd" in line)

    def services(
        self, *, llm: LLMProvider | None = None, approvals: ApprovalHandler | None = None
    ) -> Services:
        return Services(
            mcp=self.servers,
            audit=self.audit,
            llm=llm if llm is not None else NoLLM(),
            approvals=approvals if approvals is not None else DenyAll(),
        )

    def run(
        self,
        text: str,
        *,
        check: bool = True,
        llm: LLMProvider | None = None,
        approvals: ApprovalHandler | None = None,
    ) -> tuple[RunResult, str]:
        out = io.StringIO()
        source = Source(text, path="main.portun")
        services = self.services(llm=llm, approvals=approvals)
        if check:
            result = run_source(source, stdout=out, services=services)
        else:
            result = run_unchecked(source, stdout=out, services=services)
        return result, out.getvalue()


@pytest.fixture
def shop(tmp_path: Path) -> Iterator[Callable[..., Shop]]:
    """``shop(mode)``: the fake server in that mode, as the server named ``shop``."""
    made: list[MCPServers] = []

    def make(mode: str = "normal", timeout: int = 10) -> Shop:
        log = tmp_path / f"server-{len(made)}.jsonl"
        environ = {**os.environ, "FAKE_MCP_LOG": str(log), UNLISTED: "do-not-pass-me"}
        servers = MCPServers({"shop": server_config(mode, timeout)}, tmp_path, environ=environ)
        made.append(servers)
        return Shop(servers, log, tmp_path)

    yield make
    for servers in made:
        servers.close()


def codes(result: RunResult) -> list[str]:
    return [d.code for d in result.diagnostics]


# ---------------------------------------------------------------------- MCP over HTTP (ADR-0087)

TOKEN = "sk-test-0123456789abcdef"  # noqa: S105 - a test key
"""The key the HTTP tests give with bearer_env: it must appear in no message, log or output."""


@pytest.fixture
def trust_test_ca(monkeypatch: pytest.MonkeyPatch) -> None:
    """Trust the test CA of tests/mcp/tls, as a system trust store would."""
    from .fake_http_server import TLS

    monkeypatch.setenv("SSL_CERT_FILE", str(TLS / "ca.crt"))
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)


@pytest.fixture
def https() -> Iterator[Callable[..., Any]]:
    """``https(**options)``: a fake HTTP MCP server (closed after the test)."""
    from .fake_http_server import FakeHTTPServer

    made: list[FakeHTTPServer] = []

    def make(**options: Any) -> FakeHTTPServer:
        server = FakeHTTPServer(**options)
        made.append(server)
        return server

    yield make
    for server in made:
        server.close()


@dataclass
class Remote:
    """A fake HTTP MCP server reached as the server named ``shop``."""

    fake: Any
    servers: MCPServers
    audit: MemoryAudit = field(default_factory=MemoryAudit)

    def run(self, text: str, *, check: bool = True) -> tuple[RunResult, str]:
        out = io.StringIO()
        source = Source(text, path="main.portun")
        services = Services(mcp=self.servers, audit=self.audit, llm=NoLLM(), approvals=DenyAll())
        if check:
            result = run_source(source, stdout=out, services=services)
        else:
            result = run_unchecked(source, stdout=out, services=services)
        return result, out.getvalue()


@pytest.fixture
def remote(https: Callable[..., Any], tmp_path: Path) -> Iterator[Callable[..., Remote]]:
    """``remote(timeout=10, token=TOKEN, url=None, environ=None, **server options)``: a fake
    HTTP server and the MCPServers that reach it with ``bearer_env = "SHOP_TOKEN"``."""
    made: list[MCPServers] = []

    def make(
        *,
        timeout: int = 10,
        token: str | None = TOKEN,
        url: str | None = None,
        environ: dict[str, str] | None = None,
        **options: Any,
    ) -> Remote:
        fake = https(**options)
        env = dict(environ or {})
        if token is not None:
            env["SHOP_TOKEN"] = token
        config = MCPServerConfig(
            url=url or fake.url,
            bearer_env="SHOP_TOKEN" if token is not None else None,
            timeout=timeout,
        )
        servers = MCPServers({"shop": config}, tmp_path, environ=env)
        made.append(servers)
        return Remote(fake, servers)

    yield make
    for servers in made:
        servers.close()
