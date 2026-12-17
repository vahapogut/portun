"""The services a running program uses to reach the outside world.

All mutable state of a run lives in the interpreter and in these objects; nothing is global
(SPEC §10.5). Every default is the safe choice: no extern implementations, no pure Python
modules, no LLM, approvals denied, and an audit log kept in memory.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from portun.runtime.approval import ApprovalHandler, DenyAll
from portun.runtime.audit import AuditSink, MemoryAudit
from portun.runtime.externs import ExternResolver, NoExterns
from portun.runtime.isolation import ProcessModules
from portun.runtime.llm import DEFAULT_MAX_RETRIES, LLMProvider, NoLLM
from portun.runtime.progress import Progress
from portun.runtime.python_bridge import PureModules


@dataclass(slots=True)
class Services:
    externs: ExternResolver = field(default_factory=NoExterns)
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
    """``portun run --verbose``: told about every audit entry after it is written."""


def answers_in_order(fake: object) -> bool:
    """Whether a model or approval handler answers from a queue, so which answer a call gets
    depends on every call before it (ADR-0059)."""
    return getattr(fake, "ordered", False) is True
