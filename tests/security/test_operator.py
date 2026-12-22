"""Operator boundaries, with recorded dispatches and no external connections."""

from pathlib import Path

import pytest

from portun.cli import main
from portun.config import ConfigError, PlanLimits, load_config
from portun.driver import run_source
from portun.plan.guard import PlanGuard
from portun.runtime.approval import Scripted
from portun.runtime.context import Services
from portun.runtime.llm import ScriptedLLM
from portun.runtime.values import Fault
from portun.source import Source
from portun.testing import plan_rules, run_unchecked

HERE = Path(__file__).parent
PAY = (HERE / "accept/operator/pay.portun").read_text()
DECL = PAY.split("pay(2)")[0]
LOOP = (HERE / "reject/operator/pay.portun").read_text()
WRITE = (HERE / "reject/operator/write.portun").read_text()
MCP = 'extern mcp "shop":\n    @read_only\n    @source(untrusted, public)\n    @tool("orders")\n    def view() -> int\n'
POLICY = "operator policy forbids this tool"
LIMIT = "operator limit reached"
INVALID = "invalid tool budget"


class Tools:
    servers = ("shop",)

    def __init__(self, answers=()):
        self.calls = []
        self.answers = iter(answers)

    def resolve(self, *args):
        def call(**kwargs):
            self.calls.append(kwargs)
            return next(self.answers, True)

        return call


def setup(tmp_path, text, answers=()):
    f = tmp_path / "portun.toml"
    f.write_text(text)
    tools = Tools(answers)
    return Services(
        operator=load_config(f).operator,
        externs=tools,
        mcp=tools,
        approvals=Scripted(lambda _: True),
        llm=ScriptedLLM(["bad", "ok"]),
    )


def stopped(result, code, message, label):
    diag = result.diagnostics[-1]
    assert (diag.code, diag.message, diag.label) == (code, message, label)


def test_read_only(tmp_path, capsys):
    s = setup(tmp_path, "[policy]\nallowed_sinks=[]")
    for text in (WRITE, WRITE.split('write("')[0]):
        r = run_source(Source(text), services=s)
        assert not r.executed
        stopped(r, "S026", POLICY, "write: local sinks are unavailable")
    stopped(
        run_unchecked(Source(WRITE), services=s),
        "S026",
        POLICY,
        "write: local sinks are unavailable",
    )
    assert not s.externs.calls
    path = tmp_path / "main.portun"
    path.write_text(WRITE)
    assert main(["check", str(path)]) == 1
    assert "allowed_sinks=[]" in capsys.readouterr().out.splitlines()[0]
    assert main(["run", str(path)]) == 1


def test_mcp(tmp_path):
    s = setup(tmp_path, '[policy]\nallowed_tools=["view"]')
    for runner in (run_source, run_unchecked):
        stopped(
            runner(Source(MCP + "view()"), services=s),
            "S026",
            POLICY,
            "orders: tool is unavailable",
        )
    assert not s.externs.calls
    s = setup(
        tmp_path,
        '[policy]\nallowed_sinks=[]\nallowed_tools=["orders"]\n[budgets.orders]\ncalls=1',
        [1, 2],
    )
    stopped(
        run_source(Source(MCP + "view()\nview()"), services=s),
        "R324",
        LIMIT,
        "budgets.orders.calls would exceed 1",
    )
    assert len(s.externs.calls) == 1


@pytest.mark.parametrize(
    ("config", "key", "maximum"),
    [
        ("[budgets.pay]\ncalls=2", "budgets.pay.calls", 2),
        ('[budgets.pay]\ncalls=5\nsum="amount"\nmax=5', "budgets.pay.max", 5),
        ("[limits]\nmax_sink_calls=2", "limits.max_sink_calls", 2),
    ],
)
def test_reserve_before_approval(tmp_path, config, key, maximum):
    s = setup(tmp_path, config)
    stopped(run_source(Source(LOOP), services=s), "R324", LIMIT, f"{key} would exceed {maximum}")
    assert len(s.externs.calls) == len(s.approvals.requests) == 2
    last = s.audit.entries[-1]
    assert last["decision"] == "blocked"
    assert last["counters"]["sink_calls"] == 2
    assert last["reason"] == f"{key} would exceed {maximum}"
    assert run_source(Source(PAY), services=s).ok


@pytest.mark.parametrize("annotation", ["int", "trusted[str]", "trusted[bool]"])
def test_invalid_budget(tmp_path, annotation):
    s = setup(tmp_path, '[budgets.pay]\ncalls=1\nsum="amount"\nmax=1')
    stopped(
        run_source(Source(DECL.replace("trusted[int]", annotation)), services=s),
        "E225",
        INVALID,
        "pay.amount must be a trusted int or float",
    )
    stopped(run_source(Source("pass"), services=s), "E225", INVALID, "pay is not a declared tool")


@pytest.mark.parametrize("arg", ["-1", "True", '"2"'])
def test_no_credit(tmp_path, arg):
    s = setup(tmp_path, '[budgets.pay]\ncalls=2\nsum="amount"\nmax=5')
    stopped(
        run_source(Source(DECL + f"pay({arg})"), services=s),
        "R324",
        LIMIT,
        "pay.amount must be a finite nonnegative number",
    )
    assert not s.approvals.requests


def test_breaker(tmp_path):
    s = setup(tmp_path, "[budgets.pay]\ncalls=10\nfailures=2", [False, True, False, False, True])
    stopped(
        run_source(Source(DECL + "pay(1)\n" * 5), services=s),
        "R324",
        LIMIT,
        "budgets.pay.failures reached 2",
    )
    assert len(s.externs.calls) == 4


def test_steps_and_models(tmp_path):
    s = setup(tmp_path, "[limits]\nmax_steps=1\nmax_llm_calls=1")
    stopped(
        run_source(Source("a = 1\na = 2"), services=s),
        "R324",
        LIMIT,
        "limits.max_steps would exceed 1",
    )
    stopped(
        run_source(Source('record Item:\n    a: int\nx = llm.extract("data", Item)'), services=s),
        "R324",
        LIMIT,
        "limits.max_llm_calls would exceed 1",
    )
    assert s.llm.taken == 1


def test_plan(tmp_path):
    rules = plan_rules("pay 2", tools=DECL)
    for config, code in [
        ("[policy]\nallowed_tools=[]", "S026"),
        ("[budgets.pay]\ncalls=0", "R324"),
    ]:
        s = setup(tmp_path, config)
        s.plan = PlanGuard(rules, PlanLimits())
        r = run_source(Source(rules.tools.use_line + "pay(2)\n"), services=s)
        assert r.diagnostics[-1].code == code
        assert not s.approvals.requests


@pytest.mark.parametrize(
    ("bad", "message"),
    [
        ("[limits]\nmax_steps=true", "limits.max_steps must be a nonnegative integer"),
        ('[policy]\nallowed_sinks=["read"]', "policy.allowed_sinks must be a list of sink kinds"),
        ("[policy]\nallowed_tools=1", "policy.allowed_tools must be a list of tool names"),
        ("[budgets.pay]\ncalls=2\nmax=4", "budgets.pay requires sum and max together"),
        ("[budgets.pay]\ncalls=1\nfailures=0", "budgets.pay.failures must be a positive integer"),
        (
            "[budgets.pay]\ncalls=1\nsum='amount'\nmax=nan",
            "budgets.pay.max must be a finite nonnegative number",
        ),
        ("[budgets.pay]\ncalls=-1", "budgets.pay.calls must be a nonnegative integer"),
        ("[budgets.pay]\ncalls=1\nother=0", "unknown key 'other' in [budgets.pay]"),
    ],
)
def test_bad_settings(tmp_path, bad, message):
    with pytest.raises(ConfigError) as exc:
        setup(tmp_path, bad)
    assert str(exc.value).endswith(": " + message)


@pytest.mark.parametrize(
    ("bad", "message"),
    [
        ("budgets=1", "[budgets] must be a table"),
        ("[budgets]\npay=1", "each budget must be a table with a tool name"),
        ('[budgets.pay]\ncalls=1\nsum=""\nmax=3', "budgets.pay.sum must be a parameter name"),
    ],
)
def test_bad_tables(tmp_path, bad, message):
    with pytest.raises(ConfigError) as exc:
        setup(tmp_path, bad)
    assert str(exc.value).endswith(": " + message)


def test_decimal_boundary(tmp_path):
    s = setup(tmp_path, '[budgets.pay]\ncalls=8\nsum="amount"\nmax=0.3')
    result = run_source(
        Source(
            DECL.replace("trusted[int]", "trusted[float]") + "pay(0.1)\npay(0.2)\npay(0.000001)"
        ),
        services=s,
    )
    stopped(result, "R324", LIMIT, "budgets.pay.max would exceed 0.3")
    assert len(s.externs.calls) == 2


def test_failed_dispatch_does_not_retry(tmp_path):
    s = setup(tmp_path, "[budgets.pay]\ncalls=4\nfailures=1")

    def fail(**kwargs):
        raise Fault("R316", "payment failed")

    s.externs.resolve = lambda *args: fail
    result = run_source(Source(PAY), services=s)
    assert result.diagnostics[-1].code == "R316"
    assert s.audit.entries[-1]["reason"] == "budgets.pay.failures reached 1"
    assert len(s.approvals.requests) == 1


def test_result_record(tmp_path):
    s = setup(tmp_path, "[budgets.pay]\ncalls=4\nfailures=1", [{"ok": False}])
    result = run_source(
        Source("record Reply:\n    ok: bool\n" + PAY.replace("-> bool", "-> Reply")), services=s
    )
    stopped(result, "R324", LIMIT, "budgets.pay.failures reached 1")


def test_step_comprehension(tmp_path):
    s = setup(tmp_path, "[limits]\nmax_steps=2")
    stopped(
        run_source(Source("a = [i for i in range(2)]"), services=s),
        "R324",
        LIMIT,
        "limits.max_steps would exceed 2",
    )


def test_llm_ask(tmp_path):
    s = setup(tmp_path, "[limits]\nmax_llm_calls=0")
    stopped(
        run_source(Source('llm.ask("hi")'), services=s),
        "R324",
        LIMIT,
        "limits.max_llm_calls would exceed 0",
    )
    assert not s.llm.requests


def test_limit_audit_failure(tmp_path):
    s = setup(tmp_path, "[limits]\nmax_steps=0")

    def fail(entry):
        raise Fault("R315", "cannot record stop")

    s.audit.write = fail
    result = run_source(Source("pass"), services=s)
    assert result.diagnostics[-1].code == "R315"


def test_budget_requires_calls(tmp_path):
    with pytest.raises(ConfigError) as exc:
        setup(tmp_path, '[budgets.pay]\nsum = "amount"\nmax = 100')
    assert str(exc.value) == f"{tmp_path.as_posix()}/portun.toml: budgets.pay requires calls"
