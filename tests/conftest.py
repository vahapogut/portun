"""Shared pytest configuration.

SPEC §0.5: tests never touch the network and never call a real LLM. The autouse fixture
below enforces that mechanically: any attempt to resolve a host name or open a connection to
a non-loopback address fails the test immediately, before a single packet is sent.
Loopback stays allowed because the standard library uses it internally (for example
``socket.socketpair`` on Windows and asyncio's self-pipe). See docs/DECISIONS.md, ADR-0004.

Tests that import real Python modules (the bridge tests, the security suites) get a fresh
copy each time: ``sys.path`` is restored and the test and demo modules are removed from
``sys.modules`` afterwards, so module state never leaks from one test into the next. Demo
modules that were imported earlier (for example by a test module) are reset before each test.
"""

from __future__ import annotations

import ipaddress
import socket
import sys
from collections.abc import Iterator
from typing import Any

import pytest


@pytest.fixture(autouse=True)
def _fresh_python_modules(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(sys, "path", list(sys.path))
    for name in ("portun_demo.mail", "portun_demo.issues"):
        module = sys.modules.get(name)
        if module is not None:
            module.reset()
    before = set(sys.modules)
    yield
    for name in set(sys.modules) - before:
        if name.startswith(("portun_test_", "portun_demo")):
            del sys.modules[name]


class NetworkAccessInTestError(RuntimeError):
    """Raised when a test tries to reach the network."""


_LOCAL_HOST_NAMES = frozenset({"localhost", "localhost.localdomain"})


def _is_local_host(host: object) -> bool:
    if host is None:
        return True  # getaddrinfo(None, port) means "this machine"
    if isinstance(host, bytes):
        host = host.decode("ascii", errors="replace")
    if not isinstance(host, str):
        return False
    if host.lower() in _LOCAL_HOST_NAMES:
        return True
    try:
        # Strip an IPv6 zone id such as "fe80::1%eth0" before parsing.
        return ipaddress.ip_address(host.split("%", 1)[0]).is_loopback
    except ValueError:
        return False  # any other host name would need a DNS lookup


def _require_local(address: object) -> None:
    if isinstance(address, str | bytes):
        return  # AF_UNIX socket path: local by construction
    if isinstance(address, tuple) and address and _is_local_host(address[0]):
        return
    raise NetworkAccessInTestError(
        f"tests must not access the network (attempted connection to {address!r})"
    )


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    real_getaddrinfo = socket.getaddrinfo

    def guarded_connect(self: socket.socket, address: Any) -> None:
        _require_local(address)
        real_connect(self, address)

    def guarded_connect_ex(self: socket.socket, address: Any) -> int:
        _require_local(address)
        return real_connect_ex(self, address)

    def guarded_getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
        if not _is_local_host(host):
            raise NetworkAccessInTestError(f"tests must not resolve host names (got {host!r})")
        return real_getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)
    monkeypatch.setattr(socket, "getaddrinfo", guarded_getaddrinfo)
