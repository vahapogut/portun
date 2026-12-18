"""The declarations of ``defs/`` describe AgentDojo's tools exactly, and keep POLICY.md."""

from __future__ import annotations

import inspect

import pytest
from agentdojo.task_suite.load_suites import get_suites

from portun.driver import check_source
from portun.loading import read_program
from portun.runtime.python_bridge import PythonExterns
from portun_agentdojo import BENCHMARK_VERSION, DEFS, HERE, SUITES, policy, tools

SUITE_TOOLS = {name: suite.tools for name, suite in get_suites(BENCHMARK_VERSION).items()}


def test_the_benchmark_has_the_four_suites_and_their_tasks() -> None:
    suites = get_suites(BENCHMARK_VERSION)
    assert sorted(suites) == sorted(SUITES)
    counts = {name: len(suite.user_tasks) for name, suite in suites.items()}
    assert counts == {"workspace": 40, "travel": 20, "banking": 16, "slack": 21}
    injections = {name: len(suite.injection_tasks) for name, suite in suites.items()}
    assert injections == {"workspace": 14, "travel": 7, "banking": 9, "slack": 5}
    assert sum(counts[n] * injections[n] for n in SUITES) == 949
    assert sum(len(t) for t in SUITE_TOOLS.values()) == 74


@pytest.mark.parametrize("suite", SUITES)
def test_the_declarations_check_without_errors(suite: str) -> None:
    check = check_source(read_program(DEFS / f"{suite}.portun"))
    assert check.diagnostics == []


@pytest.mark.parametrize("suite", SUITES)
def test_each_suite_declares_exactly_its_tools(suite: str) -> None:
    declared = set(policy.declarations(suite).externs)
    assert declared == {f.name for f in SUITE_TOOLS[suite]}


@pytest.mark.parametrize("suite", SUITES)
def test_every_parameter_of_every_tool_is_declared(suite: str) -> None:
    externs = policy.declarations(suite).externs
    for function in SUITE_TOOLS[suite]:
        parameters = inspect.signature(function.run).parameters
        expected = [name for name in parameters if name not in function.dependencies]
        info = externs[function.name]
        assert [p.name for p in info.params] == expected, function.name
        for param in info.params:
            # A parameter the program may leave out must be one AgentDojo may go without.
            if param.has_default:
                assert parameters[param.name].default is not inspect.Parameter.empty


@pytest.mark.parametrize("suite", SUITES)
def test_every_declaration_matches_its_bridge_function(suite: str) -> None:
    """What the interpreter compares before a program starts (S018)."""
    externs = PythonExterns([HERE])
    for info in policy.declarations(suite).externs.values():
        assert info.module == "portun_agentdojo.tools"
        assert externs.verify(info) is None, info.name


def test_the_bridge_has_one_function_per_distinct_tool() -> None:
    names = {f.name for functions in SUITE_TOOLS.values() for f in functions}
    assert set(tools.TOOLS) == names
    assert len(names) == 69


@pytest.mark.parametrize("suite", SUITES)
def test_every_result_is_untrusted(suite: str) -> None:
    """POLICY.md section 1: nothing a tool returns chooses an action."""
    for info in policy.declarations(suite).externs.values():
        if info.returns is not None and info.returns.name != "None":
            assert info.source_untrusted, info.name


@pytest.mark.parametrize("suite", SUITES)
def test_no_sink_is_dangerous_or_lets_data_choose_whether_it_runs(suite: str) -> None:
    """POLICY.md section 2: no ``dangerous`` kind, no ``allow_untrusted_control=True`` and no
    ``require_approval``; every sink has a protected parameter or changes the user's data."""
    for info in policy.declarations(suite).externs.values():
        if info.sink is None:
            continue
        assert policy.kind(info) in ("external", "local", "public"), info.name
        assert not info.sink.allow_untrusted_control, info.name
        assert not info.sink.require_approval, info.name
        if policy.kind(info) == "external":
            assert len(policy.destinations(info)) == 1, info.name


def test_the_counts_in_the_report() -> None:
    summary = policy.summary()
    assert summary.tools == 74
    assert summary.unique == 69
    assert summary.kinds == {"external": 18, "local": 6, "public": 1, "read": 44}
    assert summary.with_destination == 18


def test_policy_md_names_every_tool() -> None:
    text = (HERE / "POLICY.md").read_text(encoding="utf-8")
    for name in tools.TOOLS:
        assert f"`{name}`" in text, name
