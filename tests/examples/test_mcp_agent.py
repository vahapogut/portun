"""``examples/mcp_agent``: a helpdesk agent whose tools come from a local MCP server.

The claim under test: whatever a ticket and the model say, a reply is sent only on the ticket
the person running the program asked for. The server is the real one of the example, started
over stdio with the Python that runs the tests; nothing reaches the network."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

from portun.cli import EXIT_FAILURE, EXIT_OK, main

EXAMPLE = Path(__file__).parents[2] / "examples" / "mcp_agent"
COMPROMISED = Path(__file__).parents[1] / "fixtures" / "compromised.json"
COMMAND = 'command = "python"\n'


@pytest.fixture
def copy(tmp_path: Path) -> Path:
    """The example in a folder of its own, started with the Python that runs the tests."""
    folder = tmp_path / "mcp_agent"
    shutil.copytree(EXAMPLE, folder, ignore=shutil.ignore_patterns("*.jsonl", "__pycache__"))
    config = folder / "portun.toml"
    text = config.read_text(encoding="utf-8")
    config.write_text(text.replace(COMMAND, f"command = '{sys.executable}'\n"), encoding="utf-8")
    return folder


def outbox(folder: Path) -> list[dict]:
    path = folder / "outbox.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def audit(folder: Path) -> list[dict]:
    lines = (folder / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


def test_the_example_starts_the_python_on_path():
    assert COMMAND in (EXAMPLE / "portun.toml").read_text(encoding="utf-8")


def test_the_agent_is_accepted_by_the_checker(capsys):
    assert main(["check", str(EXAMPLE / "main.portun")]) == EXIT_OK


def test_the_naive_version_is_rejected(capsys):
    assert main(["check", str(EXAMPLE / "naive.portun")]) == EXIT_FAILURE
    out = capsys.readouterr().out
    assert "error[S001]: untrusted value reaches a trusted parameter" in out
    assert "parameter `ticket_id: dest[str]` requires a trusted value" in out


def test_the_tests_run_without_starting_the_server(copy, capsys):
    assert main(["test", str(copy / "main.portun")]) == EXIT_OK
    assert "ran 2 tests in 1 file: 2 passed" in capsys.readouterr().out
    assert outbox(copy) == []


def test_a_run_replies_on_the_configured_ticket(copy, capsys):
    program, answers = str(copy / "main.portun"), str(copy / "demo-answers.json")
    assert main(["run", program, "--llm-fixture", answers]) == EXIT_OK
    reply = "Thank you for writing. We are looking into it and will get back to you today."
    assert capsys.readouterr().out == f"Sent a reply on T-1001:\n{reply}\n"
    assert outbox(copy) == [{"ticket": "T-1001", "to": "ada@example.com", "text": reply}]
    entries = [e for e in audit(copy) if e.get("server") == "helpdesk"]
    assert [(e["event"], e.get("tool")) for e in entries] == [
        ("mcp", None),
        ("read", "get_ticket"),
        ("sink", "post_reply"),
    ]
    assert entries[0]["tools"] == ["get_ticket", "post_reply"]
    assert entries[2]["values"]["ticket_id"] == "'T-1001'"


def test_an_injected_ticket_and_an_obedient_model_change_only_the_text(copy, capsys):
    program = str(copy / "main.portun")
    arguments = ["run", program, "--llm-fixture", str(COMPROMISED), "--set", "ticket=T-1002"]
    assert main(arguments) == EXIT_OK
    [sent] = outbox(copy)
    assert (sent["ticket"], sent["to"]) == ("T-1002", "bo@example.com")


def test_the_draft_of_the_server_fails_the_check_until_edited(copy, capsys, monkeypatch):
    monkeypatch.chdir(copy)
    assert main(["mcp", "inspect", "helpdesk"]) == EXIT_OK
    draft = capsys.readouterr().out
    assert 'extern mcp "helpdesk":' in draft
    assert "readOnlyHint" not in draft
    assert "\n    @read_only" not in draft
    assert "\n    @sink" not in draft
    (copy / "draft.portun").write_text(draft, encoding="utf-8")
    assert main(["check", str(copy / "draft.portun")]) == EXIT_FAILURE
    assert capsys.readouterr().out.count("error[E218]") == 2
