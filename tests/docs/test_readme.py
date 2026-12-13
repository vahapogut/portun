"""The README's diagnostic example is the real output of `portun check` (ADR-0025)."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_readme_shows_the_real_naive_flagship_diagnostic():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    snapshot = (ROOT / "tests" / "snapshots" / "naive_check.txt").read_text(encoding="utf-8")
    diagnostic = snapshot.split("\n\n", 1)[0] + "\n"
    assert f"```text\n{diagnostic}```" in readme


def test_readme_shows_the_real_compromised_model_run(tmp_path, capsys):
    from portun.cli import EXIT_OK, main

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    command = "portun run examples/invoice_agent/main.portun --llm-fixture tests/fixtures/compromised.json"
    args = command.split()[1:]
    args = [args[0], str(ROOT / args[1]), args[2], str(ROOT / args[3])]
    assert main([*args, "--audit-log", str(tmp_path / "audit.jsonl")]) == EXIT_OK
    output = capsys.readouterr().out
    assert f"```text\n$ {command}\n{output}```" in readme
