"""The services a running program uses to reach the outside world.

All mutable state of a run lives in the interpreter and in these objects; nothing is global
(SPEC §10.5). Every default is the safe choice: no extern implementations, no MCP servers, no
pure Python modules, no LLM, approvals denied, and an audit log kept in memory.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from portun.allowlists import NamedList
from portun.config import Operator
from portun.runtime.approval import ApprovalHandler, DenyAll
from portun.runtime.audit import AuditSink, MemoryAudit
from portun.runtime.externs import ExternResolver, NoExterns
from portun.runtime.isolation import ProcessModules
from portun.runtime.llm import DEFAULT_MAX_RETRIES, LLMProvider, NoLLM
from portun.runtime.mcp import MCPServers, NoMCP
from portun.runtime.progress import Progress
from portun.runtime.python_bridge import PureModules

if TYPE_CHECKING:
    from portun.plan.guard import PlanGuard


@dataclass(frozen=True, slots=True)
class ProjectValues:
    """What ``vars.get`` and ``vars.project_dir`` answer (ADR-0083).

    Nothing in a run writes to this object: a program can read the values and nothing
    else. ``replaced`` holds, for every value that the command line replaced, what
    ``portun.toml`` declares; each is written to the audit log before the first statement."""

    values: Mapping[str, Any] = field(default_factory=dict)
    folder: str = "."
    """The folder of ``portun.toml`` (of the program, without one), with ``/`` separators."""
    replaced: Mapping[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class Services:
    externs: ExternResolver = field(default_factory=NoExterns)
    mcp: MCPServers | NoMCP = field(default_factory=NoMCP)
    """The MCP servers whose tools ``extern mcp`` blocks declare (ADR-0085)."""
    pure: PureModules | ProcessModules = field(default_factory=PureModules)
    """In-process pure modules, or a worker process with ``isolation = "process"``."""
    llm: LLMProvider = field(default_factory=NoLLM)
    llm_max_retries: int = DEFAULT_MAX_RETRIES
    """How many times ``llm.extract`` asks again after an invalid answer (``[llm]``)."""
    approvals: ApprovalHandler = field(default_factory=DenyAll)
    audit: AuditSink = field(default_factory=MemoryAudit)
    timer: Callable[[], float] = time.monotonic
    """Seconds, for the duration of a model call in the audit log."""
    progress: Progress | None = None
    project: ProjectValues = field(default_factory=ProjectValues)
    """``portun run --verbose``: told about every audit entry after it is written."""
    allowlists: Mapping[str, NamedList] = field(default_factory=dict)
    """``[allowlists]``, read once when the run starts (ADR-0090)."""
    mark_untrusted: bool | None = None
    """Mark outside text on stdout. None follows the stream's terminal status (ADR-0106)."""
    operator: Operator = field(default_factory=Operator)
    planning_calls: int = 0
    plan: PlanGuard | None = None
    """The rules and limits of a generated plan (ADR-0084), for a run of one; ``None`` for
    any other program."""


def answers_in_order(fake: object) -> bool:
    """Whether a model or approval handler answers from a queue, so which answer a call gets
    depends on every call before it (ADR-0059)."""
    return getattr(fake, "ordered", False) is True
