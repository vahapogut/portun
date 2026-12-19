"""``[allowlists]`` through the command line and the language server (ADR-0090)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from portun.cli import EXIT_FAILURE, EXIT_OK, main

FAKE = Path(__file__).parents[1] / "approvals" / "fake_approver.py"
IBAN = "GB33BUKB20201555555555"

PROGRAM = """\
extern python "world":
    @source(untrusted, private)
    def read_account() -> str

    @sink(external, allow_untrusted_control=True)
    def pay(account: dest[str]) -> None

account = read_account()
known = allowlist.match(account, allowlist.named("payees"))
if known is not None:
    pay(known)
else:
    pay(human.approve(account, reason="Pay this new account?", remember="payees"))
print("paid")
"""


def place(text: str, occurrence: int) -> str:
    """The end of the location line of the ``occurrence``-th ``"payees"`` in ``text``."""
    found = [
        (number, line.index('"payees"') + 1)
        for number, line in enumerate(text.splitlines(), start=1)
        if '"payees"' in line
    ]
    line, col = found[occurrence]
    return f"main.portun:{line}:{col}\n"


WORLD = f"""\
import json
from pathlib import Path


def read_account():
    return {IBAN!r}


def pay(account):
    with (Path(__file__).parent / "paid.jsonl").open("a", encoding="utf-8") as paid:
        paid.write(json.dumps(account) + "\\n")
"""


def project(tmp_path: Path, payees: str = "DE89370400440532013000\n", mode: str = "always"):
    (tmp_path / "allow").mkdir()
    (tmp_path / "allow" / "payees.txt").write_text(payees, encoding="utf-8", newline="")
    (tmp_path / "world.py").write_text(WORLD, encoding="utf-8")
    (tmp_path / "main.portun").write_text(PROGRAM, encoding="utf-8")
    (tmp_path / "portun.toml").write_text(
        '[allowlists]\npayees = "allow/payees.txt"\n\n'
        f"[approvals]\ncommand = '{sys.executable}'\nargs = ['{FAKE.as_posix()}', '{mode}']\n",
        encoding="utf-8",
    )
    return tmp_path / "main.portun"


def test_check_finds_the_lists_of_portun_toml(tmp_path, capsys):
    assert main(["check", str(project(tmp_path))]) == EXIT_OK


def test_check_reports_an_invalid_list_where_the_program_uses_it(tmp_path, capsys):
    path = project(tmp_path, payees="DE89\nAc\u200bme\n")
    assert main(["check", str(path)]) == EXIT_FAILURE
    out = capsys.readouterr().out
    assert (
        "error[E221]: allowlist 'payees' is invalid: allow/payees.txt line 2 has an invisible "
        "character, U+200B ZERO WIDTH SPACE"
    ) in out
    assert place(PROGRAM, 0) in out
    assert place(PROGRAM, 1) in out


def test_check_without_the_table_names_where_to_add_it(tmp_path, capsys):
    path = project(tmp_path)
    (tmp_path / "portun.toml").write_text("", encoding="utf-8")
    assert main(["check", str(path)]) == EXIT_FAILURE
    out = capsys.readouterr().out
    assert "error[E220]: 'payees' is not in [allowlists] of portun.toml" in out
    assert 'add it to portun.toml: a line `payees = "allow/payees.txt"` under `[allowlists]`' in out


def test_run_with_always_adds_the_account_for_the_next_run(tmp_path, capsys):
    path = project(tmp_path)
    log = tmp_path / "audit.jsonl"
    argv = ["run", "--approvals", "command", "--audit-log", str(log), str(path)]
    assert main(argv) == EXIT_OK
    assert capsys.readouterr().out == "paid\n"
    payees = (tmp_path / "allow" / "payees.txt").read_bytes()
    assert payees == f"DE89370400440532013000\n{IBAN}\n".encode()
    entries = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    [approval] = [e for e in entries if e["function"] == "human.approve"]
    assert approval["remembered_into"] == "payees"
    assert approval["answer"]["answer"] == "always"
    # The next run finds the account on the list and asks nobody.
    (tmp_path / "portun.toml").write_text(
        '[allowlists]\npayees = "allow/payees.txt"\n', encoding="utf-8"
    )
    assert main(["run", "--approvals", "deny", str(path)]) == EXIT_OK
    assert capsys.readouterr().out == "paid\n"
    paid = (tmp_path / "paid.jsonl").read_text(encoding="utf-8").splitlines()
    assert paid == [json.dumps(IBAN)] * 2


def test_the_command_is_told_that_always_is_offered(tmp_path, capsys, monkeypatch):
    path = project(tmp_path, mode="no")
    monkeypatch.setenv("FAKE_APPROVER_LOG", str(tmp_path / "approver.jsonl"))
    toml = tmp_path / "portun.toml"
    toml.write_text(
        toml.read_text(encoding="utf-8") + 'env = ["FAKE_APPROVER_LOG"]\n', encoding="utf-8"
    )
    assert main(["run", "--approvals", "command", str(path)]) == EXIT_FAILURE
    [record] = [
        json.loads(line)
        for line in (tmp_path / "approver.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert (record["request"]["always"], record["request"]["remember"]) == (True, "payees")


def test_tests_read_the_lists_too(tmp_path, capsys):
    path = project(tmp_path)
    path.write_text(
        'test "the list is read":\n    assert allowlist.named("payees") == ["DE89370400440532013000"]\n',
        encoding="utf-8",
    )
    assert main(["test", str(path)]) == EXIT_OK
    assert "1 passed" in capsys.readouterr().out


@pytest.fixture
def lsp():
    return pytest.importorskip("portun.lsp.server")


def test_the_language_server_knows_the_lists(tmp_path, lsp):
    path = project(tmp_path)
    assert lsp.diagnostics_for(path.read_text(encoding="utf-8"), path) == []
    (tmp_path / "allow" / "payees.txt").write_text("\u200b\n", encoding="utf-8")
    [diagnostic] = lsp.diagnostics_for(path.read_text(encoding="utf-8"), path)[:1]
    assert diagnostic.code == "E221"
