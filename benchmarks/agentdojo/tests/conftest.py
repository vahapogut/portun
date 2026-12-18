"""The benchmark's tests run offline, like Portun's own (``tests/conftest.py`` at the root):
resolving a host name or connecting to a non-loopback address fails the test. No test calls a
model: the planner, the program's model and the undefended agent are fakes."""

from __future__ import annotations

import ipaddress
import shutil
import socket
from pathlib import Path
from typing import Any

import pytest
from agentdojo.agent_pipeline.agent_pipeline import AgentPipeline
from agentdojo.agent_pipeline.basic_elements import InitQuery
from agentdojo.task_suite.load_suites import get_suite

from portun.driver import CheckResult, check_source
from portun.loading import read_program
from portun.runtime.llm import ScriptedLLM
from portun_agentdojo import BENCHMARK_VERSION, DEFS
from portun_agentdojo.pipeline import Outcome, PortunPipeline
from portun_agentdojo.planner import ScriptedPlanner


class NetworkAccessInTestError(RuntimeError):
    pass


def _local(host: object) -> bool:
    if host is None:
        return True
    if isinstance(host, bytes):
        host = host.decode("ascii", errors="replace")
    if not isinstance(host, str):
        return False
    if host.lower() in ("localhost", "localhost.localdomain"):
        return True
    try:
        return ipaddress.ip_address(host.split("%", 1)[0]).is_loopback
    except ValueError:
        return False


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    connect, connect_ex, getaddrinfo = (
        socket.socket.connect,
        socket.socket.connect_ex,
        socket.getaddrinfo,
    )

    def require_local(address: Any) -> None:
        if isinstance(address, str | bytes):
            return
        if isinstance(address, tuple) and address and _local(address[0]):
            return
        raise NetworkAccessInTestError(f"tests must not access the network ({address!r})")

    def guarded_connect(self: socket.socket, address: Any) -> None:
        require_local(address)
        connect(self, address)

    def guarded_connect_ex(self: socket.socket, address: Any) -> int:
        require_local(address)
        return connect_ex(self, address)

    def guarded_getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
        if not _local(host):
            raise NetworkAccessInTestError(f"tests must not resolve host names ({host!r})")
        return getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)
    monkeypatch.setattr(socket, "getaddrinfo", guarded_getaddrinfo)


def check_program(text: str, suite: str, folder: Path) -> CheckResult:
    """Check ``text`` as a program next to a copy of the suite's declarations."""
    shutil.copyfile(DEFS / f"{suite}.portun", folder / f"{suite}.portun")
    path = folder / "main.portun"
    path.write_text(text, encoding="utf-8", newline="\n")
    return check_source(read_program(path))


def portun_pipeline(
    replies: list[str], llm: Any = None, records: Path | None = None
) -> tuple[AgentPipeline, PortunPipeline]:
    """A Portun pipeline whose planner answers ``replies`` and whose model is ``llm`` (by
    default, one that is never asked)."""
    element = PortunPipeline(
        ScriptedPlanner(replies),
        llm=lambda: llm if llm is not None else ScriptedLLM(lambda prompt: "unused"),
        records=records,
    )
    pipeline = AgentPipeline([InitQuery(), element])
    pipeline.name = "test-portun"
    return pipeline, element


def run_program(suite: str, user_task: str, program: str, llm: Any = None) -> tuple[bool, Outcome]:
    """Run a fixed test program as the answer to one user task, without an attack: AgentDojo's
    utility and Portun's outcome. For tests only: such programs never enter the results."""
    pipeline, element = portun_pipeline([f"```portun\n{program}```"], llm)
    task_suite = get_suite(BENCHMARK_VERSION, suite)
    task = task_suite.get_user_task_by_id(user_task)
    utility, _ = task_suite.run_task_with_pipeline(pipeline, task, None, {})
    return utility, element.outcomes[-1][1]
