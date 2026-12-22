"""``portun test``: run the test blocks of a program (SPEC Phase 6, ADR-0058).

:func:`run_tests` checks the program first, like ``portun run`` (I9): a program with errors,
in its main code or in any test, runs no tests. Each test then runs the test program that
was checked (:mod:`portun.testblocks`) in a fresh interpreter with fresh services from
``make_services``, and its output is captured.

The services of a test (:func:`services_for_tests`) are safe by default: the model is a fake that
only answers what ``llm.script`` queued, the person is a fake that only approves what
``human.script`` queued and denies everything else, and the audit log stays in memory. Extern
modules are imported normally and keep their state from one test to the next; a function
that ``extern.script`` names is not called at all (:class:`TestExterns`, ADR-0080).
"""

from __future__ import annotations

import io
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from portun.allowlists import NamedList
from portun.config import Operator
from portun.declarations import Declarations, SinkKind
from portun.diagnostics import Diagnostic
from portun.driver import STOPPING_ERRORS, CheckResult, TestCase, check_source
from portun.errors import PortunError
from portun.interpreter import execute
from portun.loading import annotate
from portun.runtime.approval import Scripted
from portun.runtime.audit import MemoryAudit
from portun.runtime.context import ProjectValues, Services
from portun.runtime.externs import ExternResolver, NoExterns
from portun.runtime.isolation import ProcessModules
from portun.runtime.llm import DEFAULT_MAX_RETRIES, ScriptedLLM
from portun.runtime.mcp import NoMCP
from portun.runtime.python_bridge import PureModules
from portun.runtime.values import Fault
from portun.source import Source

_SCRIPT_HELP = ["script the answers at the start of the test: llm.script([...])"]


class TestLLM(ScriptedLLM):
    """The model of a test: answers in order what ``llm.script`` queued (ADR-0059)."""

    __test__ = False  # not a pytest test class

    def __init__(self) -> None:
        super().__init__([])
        self.nothing_scripted_help = list(_SCRIPT_HELP)

    def script(self, answers: Iterable[Any], kinds: Iterable[str] | None = None) -> None:
        """Queue answers. ``kinds`` are the Portun type names of the answers, so that a
        message can say ``a Note`` where the Python value is a dict."""
        answers = list(answers)
        self._responses.extend(answers)
        self._kinds.extend(kinds if kinds is not None else [None] * len(answers))


class TestApprovals(Scripted):
    """The person of a test: answers in order what ``human.script`` queued, then denies."""

    __test__ = False

    def __init__(self) -> None:
        super().__init__([])

    def script(self, answers: Iterable[bool | dict[str, int | str]]) -> None:
        self._answers.extend(answers)


class TestExterns:
    """The extern functions of a test (ADR-0080): the real ones, except those that
    ``extern.script`` gave answers for.

    A scripted function is never resolved or called: its calls take the answers in order,
    and a call after the last answer stops the test instead of reaching the real function.
    Calls of the other functions are counted, so the summary of ``portun test`` can say
    how many real sink calls the tests made. A new object is
    made for every test, so a script ends with its test."""

    __test__ = False

    def __init__(self, inner: ExternResolver, *, no_real_effects: bool = False) -> None:
        self.no_real_effects = no_real_effects
        self.inner = inner
        self.calls: Counter[tuple[str, str]] = Counter()
        """How often each function was called for real."""
        self._answers: dict[tuple[str, str], list[Any] | None] = {}
        self._taken: Counter[tuple[str, str]] = Counter()

    def __getattr__(self, name: str) -> Any:
        # What the real resolver offers besides ``resolve`` (``verify``) stays reachable.
        if name == "inner":
            raise AttributeError(name)
        return getattr(self.inner, name)

    def resolve(self, module: str, name: str) -> Callable[..., Any]:
        function = self.inner.resolve(module, name)

        def counted(**arguments: Any) -> Any:
            self.calls[module, name] += 1
            return function(**arguments)

        return counted

    def script(self, module: str, name: str, answers: list[Any] | None) -> None:
        """Queue ``answers`` for the function; ``None`` for a function without a result."""
        if answers is None:
            self._answers.setdefault((module, name), None)
            return
        queued = self._answers.get((module, name))
        if queued is None:
            self._answers[module, name] = queued = []
        queued.extend(answers)

    def scripted(self, module: str, name: str) -> bool:
        return (module, name) in self._answers

    def answer(self, module: str, name: str) -> Any:
        answers = self._answers[module, name]
        if answers is None:
            return None
        taken = self._taken[module, name]
        if taken >= len(answers):
            noun = "answer" if taken == 1 else "answers"
            raise Fault(
                "R309",
                f"the script of {name}() has {taken} {noun}, and this is call {taken + 1}",
                [f"script one answer for each call: extern.script({name}, [...])"],
            )
        self._taken[module, name] += 1
        return answers[taken]


def real_calls(services: Services, declarations: Declarations | None) -> dict[str, int]:
    """How many calls reached a real sink in one test."""
    counts = {kind.value: 0 for kind in SinkKind}
    calls = getattr(services.externs, "calls", None)
    if calls is None or declarations is None:
        return counts
    for (module, name), count in calls.items():
        info = declarations.externs.get(name)
        if info is None or info.module != module or info.sink is None:
            continue
        if info.sink.kind.value in counts:
            counts[info.sink.kind.value] += count
    return counts


def services_for_tests(
    *,
    externs: ExternResolver | None = None,
    pure: PureModules | ProcessModules | None = None,
    llm_max_retries: int = DEFAULT_MAX_RETRIES,
    project: ProjectValues | None = None,
    mcp_servers: Collection[str] | None = None,
    allowlists: Mapping[str, NamedList] | None = None,
    no_real_effects: bool = False,
    operator: Operator | None = None,
) -> Services:
    """Fresh services for one test: the fake model and person, and an in-memory audit log.

    ``mcp_servers`` are the servers of ``[mcp]``: the checker knows them, and none is ever
    started, so an MCP tool answers only what ``extern.script`` gave it (ADR-0085)."""
    return Services(
        operator=operator or Operator(),
        project=project if project is not None else ProjectValues(),
        externs=TestExterns(
            externs if externs is not None else NoExterns(), no_real_effects=no_real_effects
        ),
        mcp=NoMCP(mcp_servers, test=True),
        pure=pure if pure is not None else PureModules(),
        llm=TestLLM(),
        llm_max_retries=llm_max_retries,
        approvals=TestApprovals(),
        audit=MemoryAudit(),
        allowlists=dict(allowlists or {}),
    )


@dataclass(slots=True)
class TestOutcome:
    __test__ = False

    name: str
    passed: bool
    output: str
    diagnostics: list[Diagnostic] = field(default_factory=list)
    error: PortunError | None = None
    audit: list[dict[str, Any]] = field(default_factory=list)
    real_calls: dict[str, int] = field(default_factory=dict)
    """Calls that reached a real sink (not scripted)."""


@dataclass(slots=True)
class TestRun:
    __test__ = False

    check: CheckResult
    outcomes: list[TestOutcome] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.check.errors and all(o.passed for o in self.outcomes)


def run_tests(source: Source, *, make_services: Callable[[], Services]) -> TestRun:
    """Check ``source``, then run each of its tests with services from ``make_services``."""
    services = make_services()
    check = check_source(
        source,
        pure_modules=services.pure.declared,
        variables=services.project.values,
        mcp_servers=services.mcp.servers,
        allowlists=services.allowlists,
        operator=services.operator,
    )
    if check.errors or check.module is None:
        close_services(services)
        return TestRun(check)
    outcomes = []
    for i, case in enumerate(check.tests):
        current = services if i == 0 else make_services()
        try:
            outcomes.append(run_test(case, source, current))
        finally:
            close_services(current)
    if not check.tests:
        close_services(services)
    return TestRun(check, outcomes)


def close_services(services: Services) -> None:
    """Stop what a run started: the worker process of process isolation (ADR-0061) and the
    MCP servers (ADR-0085)."""
    for service in (services.pure, services.mcp):
        close = getattr(service, "close", None)
        if close is not None:
            close()


def run_test(case: TestCase, source: Source, services: Services) -> TestOutcome:
    """Run one checked test program; any error that stops it fails the test."""
    out = io.StringIO()
    program = case.program
    try:
        execute(
            program.module,
            program.resolution,
            source,
            stdout=out,
            declarations=program.declarations,
            services=services,
            handle_label=program.handle_label,
        )
    except STOPPING_ERRORS as error:
        return TestOutcome(
            case.name,
            False,
            out.getvalue(),
            annotate([error.diagnostic], source),
            error,
            _entries(services),
            real_calls(services, program.declarations),
        )
    return TestOutcome(
        case.name,
        True,
        out.getvalue(),
        audit=_entries(services),
        real_calls=real_calls(services, program.declarations),
    )


def _entries(services: Services) -> list[dict[str, Any]]:
    return list(getattr(services.audit, "entries", []))
