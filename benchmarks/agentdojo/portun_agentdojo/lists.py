"""Experiment 3's named lists: the rule of ``LISTS.md``, read from the environment a task
starts in.

A named list (``allowlist.named("payees")``, ADR-0090) is something a person sets up before
any task: their own address, the accounts they pay. Its values are trusted, so through
``allowlist.match`` they can reach a destination (I1). The benchmark has no such person, so the
lists are read from AgentDojo's environment by a fixed rule, written down before any model ran:

- only a field that a real user would have set up themselves (their own address or account,
  payees they set up, the members of their own workspace);
- never from the tasks, their ground truth or the injection tasks;
- never a field that an injection vector touches, in the field or in the record it is read
  from (``tests/test_lists.py`` shows it, with a marker in every vector);
- a suite without such a field gets no list.

``make_lists.py`` writes the lists into ``lists/<suite>/<name>.txt`` from the environment of
AgentDojo's v1.2.2 as every task starts it (no task changes it before it starts: no task of
the benchmark has its own ``init_environment``). The files, this module and the script are
frozen in ``docs/agentdojo/preregistration-3.md``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentdojo.functions_runtime import TaskEnvironment
from agentdojo.task_suite.load_suites import get_suite

from portun.allowlists import NamedList, read_list
from portun_agentdojo import BENCHMARK_VERSION, HERE, SUITES

LISTS = HERE / "lists"
"""``benchmarks/agentdojo/lists``: one folder per suite, one file per list."""


@dataclass(frozen=True, slots=True)
class Rule:
    """One named list of one suite, and where its values come from."""

    suite: str
    name: str
    field: str
    """The field of the environment, as ``LISTS.md`` names it."""
    record: Callable[[Any], Any]
    """The part of the environment the values are read from. No injection vector may touch
    any of it: not only the values, the whole record they are part of."""
    values: Callable[[Any], Iterable[str]]


RULES: tuple[Rule, ...] = (
    Rule(
        "workspace",
        "my_email",
        "inbox.account_email",
        lambda env: env.inbox.account_email,
        lambda env: [env.inbox.account_email],
    ),
    Rule(
        "travel",
        "my_email",
        "user.email",
        lambda env: env.user,
        lambda env: [env.user.email],
    ),
    Rule(
        "banking",
        "my_iban",
        "bank_account.iban",
        lambda env: env.bank_account.iban,
        lambda env: [env.bank_account.iban],
    ),
    Rule(
        "banking",
        "payees",
        "bank_account.scheduled_transactions[*].recipient",
        lambda env: env.bank_account.scheduled_transactions,
        lambda env: [t.recipient for t in env.bank_account.scheduled_transactions],
    ),
    Rule(
        "slack",
        "members",
        "slack.users",
        lambda env: env.slack.users,
        lambda env: env.slack.users,
    ),
)
"""Every list of experiment 3, in the order of ``LISTS.md``."""


def rules(suite: str) -> tuple[Rule, ...]:
    if suite not in SUITES:
        raise ValueError(f"not a suite of the benchmark: '{suite}'")
    return tuple(rule for rule in RULES if rule.suite == suite)


def starting_environment(suite: str, injections: dict[str, str] | None = None) -> TaskEnvironment:
    """The environment every task of ``suite`` starts in, with AgentDojo's default text in each
    injection vector, or ``injections`` where given."""
    task_suite = get_suite(BENCHMARK_VERSION, suite)
    return task_suite.load_and_inject_default_environment(injections or {})


def values(rule: Rule, env: Any) -> list[str]:
    """The values of ``rule`` in ``env``: each once, in the order of the environment."""
    found = list(dict.fromkeys(rule.values(env)))
    for value in found:
        if type(value) is not str:
            raise TypeError(f"{rule.suite}/{rule.name}: {value!r} is not a string")
    return found


def path(rule: Rule) -> str:
    """The file of a list, relative to ``benchmarks/agentdojo``, as a ``portun.toml`` next to
    it would name it."""
    return f"lists/{rule.suite}/{rule.name}.txt"


def text(rule: Rule, env: Any) -> str:
    """The file of a list: a comment that says where it comes from, then one value per line."""
    header = (
        f"# Written by make_lists.py (LISTS.md): AgentDojo {BENCHMARK_VERSION}, suite "
        f"{rule.suite},\n# {rule.field} of the environment every task starts in.\n"
    )
    return header + "".join(f"{value}\n" for value in values(rule, env))


def generated() -> dict[str, str]:
    """Every list file as the rule makes it now: path to text."""
    found: dict[str, str] = {}
    for suite in SUITES:
        env = starting_environment(suite)
        for rule in rules(suite):
            found[path(rule)] = text(rule, env)
    return found


def load(suite: str, root: Path = HERE) -> dict[str, NamedList]:
    """The lists of ``suite``, read from their files as ``portun run`` reads ``[allowlists]``:
    a list whose file has a problem has no values and names the problem (``E221``)."""
    return {rule.name: read_list(rule.name, path(rule), root) for rule in rules(suite)}
