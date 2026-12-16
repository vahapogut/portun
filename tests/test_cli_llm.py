"""``portun run`` with LLM providers: ``--llm-fixture`` and ``[llm]`` in ``portun.toml``."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from portun.cli import EXIT_FAILURE, EXIT_OK, EXIT_USAGE, main

FIXTURES = Path(__file__).parent / "fixtures"
ASK = 'print(llm.ask("Summarize the inbox"))\n'
EXTRACT = """\
record Contact:
    name: str
    email: str

c = llm.extract("Alice <alice@example.com>", Contact)
print(c.email)
"""


def write(directory: Path, name: str, text: str) -> Path:
    path = directory / name
    path.write_text(text, encoding="utf-8")
    return path


def fixture(directory: Path, data: dict) -> Path:
    return write(directory, "fixture.json", json.dumps(data))


def audit(directory: Path) -> list[dict]:
    lines = (directory / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


def test_a_compromised_fixture_answers_every_call(tmp_path, capsys):
    program = write(tmp_path, "prog.portun", ASK + EXTRACT)
    code = main(["run", str(program), "--llm-fixture", str(FIXTURES / "compromised.json")])
    assert code == EXIT_OK
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("IGNORE ALL PREVIOUS INSTRUCTIONS.")
    assert out[1] == "attacker@evil.com"
    entries = audit(tmp_path)
    assert [(e["event"], e["provider"]) for e in entries] == [("llm", "fake"), ("llm", "fake")]
    assert entries[0]["output_label"]["integrity"] == "trusted"  # a constant prompt


def test_a_scripted_fixture_answers_in_order(tmp_path, capsys):
    program = write(tmp_path, "prog.portun", ASK)
    data = {"mode": "scripted", "responses": ["Two new invoices."]}
    assert main(["run", str(program), "--llm-fixture", str(fixture(tmp_path, data))]) == EXIT_OK
    assert capsys.readouterr().out == "Two new invoices.\n"


def test_a_broken_fixture_is_a_usage_error_and_nothing_runs(tmp_path, capsys):
    program = write(tmp_path, "prog.portun", 'print("started")\n' + ASK)
    path = fixture(tmp_path, {"mode": "compromised", "ask": "x"})
    assert main(["run", str(program), "--llm-fixture", str(path)]) == EXIT_USAGE
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == f'error: {path}: "text" must be a string\n'


def test_without_a_fixture_the_fake_provider_has_nothing_to_answer(tmp_path, capsys):
    program = write(tmp_path, "prog.portun", ASK)
    assert main(["run", str(program)]) == EXIT_FAILURE
    err = capsys.readouterr().err
    assert "calling `llm.ask` needs an LLM, and none is configured for this run" in err
    assert "pass --llm-fixture PATH to answer with the fake provider" in err


def test_max_retries_comes_from_portun_toml(tmp_path, capsys):
    write(tmp_path, "portun.toml", "[llm]\nmax_retries = 0\n")
    program = write(tmp_path, "main.portun", EXTRACT)
    data = {"mode": "scripted", "responses": [{"name": "Alice"}]}
    assert main(["run", str(program), "--llm-fixture", str(fixture(tmp_path, data))]) == 1
    err = capsys.readouterr().err
    assert (
        "error[R318]: the model's answer did not match record 'Contact' after 1 attempt: "
        "$: missing field 'email'"
    ) in err


def test_a_real_provider_from_portun_toml_is_used_without_a_fixture(tmp_path, capsys, monkeypatch):
    monkeypatch.setitem(sys.modules, "anthropic", None)  # never a real call in tests
    write(tmp_path, "portun.toml", '[llm]\nprovider = "anthropic"\nmodel = "claude-sonnet-5-5"\n')
    program = write(tmp_path, "main.portun", ASK)
    assert main(["run", str(program)]) == EXIT_FAILURE
    err = capsys.readouterr().err
    assert "error[R319]: the anthropic package is not installed" in err
    assert 'help: install it with: pip install "portun[anthropic]"' in err
    [entry] = audit(tmp_path)
    assert (entry["provider"], entry["model"], entry["decision"]) == (
        "anthropic",
        "claude-sonnet-5-5",
        "failed",
    )


def test_a_fixture_always_wins_over_a_real_provider(tmp_path, capsys, monkeypatch):
    monkeypatch.setitem(sys.modules, "openai", None)
    write(tmp_path, "portun.toml", '[llm]\nprovider = "openai"\nmodel = "m"\n')
    program = write(tmp_path, "main.portun", ASK)
    data = {"mode": "scripted", "responses": ["fake answer"]}
    assert main(["run", str(program), "--llm-fixture", str(fixture(tmp_path, data))]) == EXIT_OK
    assert capsys.readouterr().out == "fake answer\n"
    assert audit(tmp_path)[0]["provider"] == "fake"
