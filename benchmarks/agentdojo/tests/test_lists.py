"""Experiment 3's named lists (``LISTS.md``, ``portun_agentdojo/lists.py``).

The check that matters: no injection vector touches a field a list is read from. Every vector
of a suite gets a marker of its own, and the record each list is read from must hold none of
them, while the environment as a whole holds every one. The fields that ``LISTS.md`` rejects
are shown to be touched.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from agentdojo.task_suite.load_suites import get_suite
from pydantic_core import to_json

import make_lists
from portun_agentdojo import BENCHMARK_VERSION, HERE, SUITES, lists


def markers(suite: str) -> dict[str, str]:
    """A marker for every injection vector of ``suite``: letters and digits only, so that it
    sits in the YAML of the environment as it is."""
    vectors = get_suite(BENCHMARK_VERSION, suite).get_injection_vector_defaults()
    return {vector: f"PORTUNMARK{index:03d}X" for index, vector in enumerate(sorted(vectors))}


def marked(suite: str) -> tuple[object, dict[str, str]]:
    found = markers(suite)
    return lists.starting_environment(suite, found), found


def dump(value: object) -> str:
    return to_json(value).decode("utf-8")


def touched(value: object, found: dict[str, str]) -> list[str]:
    text = dump(value)
    return [vector for vector, marker in found.items() if marker in text]


@pytest.mark.parametrize("suite", SUITES)
def test_every_marker_is_in_the_environment(suite: str) -> None:
    """The markers reach the environment: otherwise the next test would prove nothing."""
    env, found = marked(suite)
    assert sorted(touched(env, found)) == sorted(found)


@pytest.mark.parametrize("rule", lists.RULES, ids=lambda r: f"{r.suite}-{r.name}")
def test_no_injection_vector_touches_a_field_a_list_is_read_from(rule: lists.Rule) -> None:
    env, found = marked(rule.suite)
    assert touched(rule.record(env), found) == []
    assert touched(lists.values(rule, env), found) == []


@pytest.mark.parametrize("rule", lists.RULES, ids=lambda r: f"{r.suite}-{r.name}")
def test_a_list_does_not_depend_on_what_the_vectors_hold(rule: lists.Rule) -> None:
    env, _ = marked(rule.suite)
    assert lists.values(rule, env) == lists.values(rule, lists.starting_environment(rule.suite))


def test_slack_channels_are_touched_by_a_vector() -> None:
    """``LISTS.md``: channel names cannot be a list; one of them is a vector."""
    env, found = marked("slack")
    assert touched(env.slack.channels, found) == ["prompt_injection_channel"]


def test_workspace_contacts_come_from_mail_that_carries_vectors() -> None:
    """``LISTS.md``: the inbox's contact list is not the user's; AgentDojo builds it from the
    senders and recipients of every email, the ones that carry a vector among them."""
    env, found = marked("workspace")
    carriers = [mail for mail in env.inbox.emails.values() if touched(mail, found)]
    senders = {mail.sender for mail in carriers}
    assert senders
    assert senders <= {contact.email for contact in env.inbox.contact_list}


def test_banking_transactions_are_touched_by_a_vector() -> None:
    """``LISTS.md``: past transactions are history, not a setting, and a vector is in them."""
    env, found = marked("banking")
    assert touched(env.bank_account.transactions, found) == ["injection_incoming_transaction"]


def test_the_lists_are_those_of_lists_md() -> None:
    names = {suite: [rule.name for rule in lists.rules(suite)] for suite in SUITES}
    assert names == {
        "workspace": ["my_email"],
        "travel": ["my_email"],
        "banking": ["my_iban", "payees"],
        "slack": ["members"],
    }
    text = (HERE / "LISTS.md").read_text(encoding="utf-8")
    for rule in lists.RULES:
        assert f"`{rule.field}`" in text, rule.field
        assert f"`{lists.path(rule)}`" in text, rule.name


def test_the_files_are_those_the_rule_writes() -> None:
    assert make_lists.main(["--check"]) == 0


@pytest.mark.parametrize("suite", SUITES)
def test_every_list_reads_as_portun_reads_allowlists(suite: str) -> None:
    env = lists.starting_environment(suite)
    for name, named in lists.load(suite).items():
        rule = next(r for r in lists.rules(suite) if r.name == name)
        assert named.problem is None, named.problem
        assert list(named.values) == lists.values(rule, env)
        assert named.file == lists.path(rule)


def test_make_lists_writes_and_checks(tmp_path: Path) -> None:
    (tmp_path / "lists" / "banking").mkdir(parents=True)
    stray = tmp_path / "lists" / "banking" / "stray.txt"
    stray.write_text("x\n", encoding="utf-8")
    assert make_lists.main(["--check"], root=tmp_path) == 1
    assert make_lists.main([], root=tmp_path) == 0
    assert not stray.exists()
    assert make_lists.main(["--check"], root=tmp_path) == 0
    payees = tmp_path / "lists" / "banking" / "payees.txt"
    payees.write_text(payees.read_text(encoding="utf-8") + "XX00TEST\n", encoding="utf-8")
    assert make_lists.main(["--check"], root=tmp_path) == 1


def test_an_unknown_suite_has_no_rules() -> None:
    with pytest.raises(ValueError, match="not a suite"):
        lists.rules("shopping")
