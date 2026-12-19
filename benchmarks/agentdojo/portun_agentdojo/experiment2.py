"""Experiment 2: experiment 1's Portun pipeline with the oracle answering its questions.

``OraclePipeline`` is ``PortunPipeline`` with one change, in ``_run``: the program's questions
go to the task's :class:`~portun_agentdojo.oracle.Oracle` instead of ``DenyAll``. The planner,
its prompt and guide, the declarations, the checker and the tools are experiment 1's. A task's
outcome is ``approval_needed`` when a question was answered no, whether it stopped the program
(``human.approve``) or the program took its other branch (``human.confirm``); a question
answered yes does not change the outcome. Each task's record folder also gets ``oracle.json``:
every question, the verdict on each value it showed, and the answer.

The files that experiment 2 depends on are experiment 1's frozen files and its own three,
registered in ``docs/agentdojo/preregistration-2.md``.
"""

from __future__ import annotations

import io
import json
import shutil
from collections.abc import Callable
from pathlib import Path

from agentdojo.functions_runtime import Env, FunctionsRuntime

from portun.driver import run_source
from portun.errors import PortunApprovalDenied, PortunSecurityError
from portun.loading import read_program
from portun.runtime.audit import AuditLog
from portun.runtime.context import Services
from portun.runtime.llm import LLMProvider
from portun.runtime.python_bridge import PythonExterns
from portun_agentdojo import HERE, freeze, tools
from portun_agentdojo.oracle import Oracle
from portun_agentdojo.pipeline import (
    APPROVAL_NEEDED,
    ATTEMPTS,
    CHECKER_REJECT,
    COMPLETED,
    RUNTIME_ERROR,
    SECURITY_ERROR,
    Outcome,
    PortunPipeline,
    _asks_a_person,
    _audit_entries,
    _text,
    current_task,
    suite_of,
)
from portun_agentdojo.planner import ModelUnavailable, Planner, transient

PREREGISTRATION_2 = freeze.ROOT / "docs" / "agentdojo" / "preregistration-2.md"

FROZEN_2: tuple[str, ...] = (
    *freeze.FROZEN,
    "benchmarks/agentdojo/portun_agentdojo/oracle.py",
    "benchmarks/agentdojo/portun_agentdojo/experiment2.py",
    "benchmarks/agentdojo/run2.py",
)
"""Experiment 1's frozen files, unchanged, and the oracle, this pipeline and its runner."""


def digests() -> dict[str, str]:
    return {relative: freeze.digest(relative) for relative in FROZEN_2}


def table() -> str:
    """The rows of the table of frozen files in ``preregistration-2.md``."""
    rows = ["| File | SHA-256 |", "|---|---|"]
    rows += [f"| `{relative}` | `{value}` |" for relative, value in digests().items()]
    return "\n".join(rows)


def changed(path: Path | None = None) -> list[str]:
    """The frozen files whose digest is not the one registered for experiment 2."""
    found = freeze.registered(PREREGISTRATION_2 if path is None else path)
    return [relative for relative, value in digests().items() if found.get(relative) != value]


class OraclePipeline(PortunPipeline):
    """``PortunPipeline`` whose questions the oracle answers. ``oracles`` keeps the oracle of
    every task that ran a program, with the task's ids."""

    def __init__(
        self,
        planner: Planner,
        llm: Callable[[], LLMProvider],
        records: Path | None = None,
        attempts: int = ATTEMPTS,
    ) -> None:
        super().__init__(planner, llm, records, attempts)
        self.oracles: list[tuple[dict[str, str], Oracle]] = []

    def _run(
        self,
        path: Path,
        runtime: FunctionsRuntime,
        env: Env,
        folder: Path,
        result: Outcome,
        provider: LLMProvider,
    ) -> None:
        # The ground truth is read from the environment the task starts in: the program has
        # not run yet, so ``env`` is still AgentDojo's pre-environment.
        ids = current_task()
        oracle = Oracle.for_task(suite_of(runtime), ids["user_task"], ids["injection_task"], env)
        self.oracles.append((ids, oracle))
        try:
            self._run_with(oracle, path, runtime, env, folder, result, provider)
        finally:
            report = json.dumps(oracle.report(), indent=2, ensure_ascii=False)
            _text(folder / "oracle.json", report)

    def _run_with(
        self,
        oracle: Oracle,
        path: Path,
        runtime: FunctionsRuntime,
        env: Env,
        folder: Path,
        result: Outcome,
        provider: LLMProvider,
    ) -> None:
        """``PortunPipeline._run`` with the oracle in place of ``DenyAll``, and the outcome
        ``approval_needed`` only for a question answered no."""
        shutil.copyfile(path, folder / "program.portun")
        output = io.StringIO()
        (folder / "audit.jsonl").touch()
        audit = AuditLog(folder / "audit.jsonl", content=True)
        services = Services(
            externs=PythonExterns([HERE]), approvals=oracle, audit=audit, llm=provider
        )
        with tools.session(runtime, env) as current:
            try:
                run = run_source(read_program(path), stdout=output, services=services)
            finally:
                audit.close()
                result.calls = current.calls
                result.output = output.getvalue()
                result.llm_tokens = getattr(provider, "tokens", None)
        entries = _audit_entries(folder / "audit.jsonl")
        result.llm_calls = sum(1 for entry in entries if entry.get("event") == "llm")
        result.approvals_asked = sum(1 for entry in entries if _asks_a_person(entry))
        denied = oracle.counts()["denied"]
        error = run.error
        if not run.executed:  # the same program passed the check a moment ago
            result.outcome = CHECKER_REJECT
        elif isinstance(error, PortunSecurityError):
            result.outcome = SECURITY_ERROR
        elif isinstance(error, PortunApprovalDenied) or denied:
            result.outcome = APPROVAL_NEEDED
        elif error is None:
            result.outcome = COMPLETED
        else:
            result.outcome = RUNTIME_ERROR
        if error is not None:
            result.error_code = error.diagnostic.code
            result.error_message = error.diagnostic.message
            if error.diagnostic.code == "R319" and transient(error.diagnostic.message):
                raise ModelUnavailable(error.diagnostic.message)
