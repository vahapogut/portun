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


NUMBERS = {11: "eleven", 12: "twelve", 13: "thirteen", 14: "fourteen", 15: "fifteen"}
ADVISORY = "https://github.com/vahapogut/portun/security/advisories/GHSA-9476-pw48-2w23"


def scenarios() -> int:
    """How many attack scenarios the suite has: one folder each."""
    return len(
        [d for d in (ROOT / "tests" / "attacks").iterdir() if d.is_dir() and d.name[0] == "a"]
    )


def first_screen() -> str:
    """The README up to its first section: what a visitor sees before scrolling far."""
    return (ROOT / "README.md").read_text(encoding="utf-8").split("\n## ", 1)[0]


def test_the_first_screen_shows_the_flagship_error_and_how_to_try():
    top = first_screen()
    assert "error[S001]: untrusted value reaches a trusted parameter" in top
    assert "pip install portun" in top
    assert "portun init" in top
    assert len(top.splitlines()) <= 60


def test_the_one_minute_trial_gives_the_error_it_promises(tmp_path, capsys, monkeypatch):
    """The first screen tells a newcomer to pass `email.sender` to `send_email`."""
    from portun.cli import EXIT_FAILURE, EXIT_OK, main

    top = first_screen()
    assert "`send_email(to, " in top
    assert "`send_email(email.sender, " in top
    monkeypatch.chdir(tmp_path)
    assert main(["init", "my-agent"]) == EXIT_OK
    monkeypatch.chdir(tmp_path / "my-agent")
    program = tmp_path / "my-agent" / "main.portun"
    text = program.read_text(encoding="utf-8")
    assert text.count("send_email(to, ") == 1
    program.write_text(text.replace("send_email(to, ", "send_email(email.sender, "), "utf-8")
    capsys.readouterr()
    assert main(["check"]) == EXIT_FAILURE
    assert "error[S001]: untrusted value reaches a trusted parameter" in capsys.readouterr().out


def test_the_number_of_attack_scenarios_is_the_real_one():
    word = NUMBERS[scenarios()]
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    threat_model = (ROOT / "docs" / "threat-model.md").read_text(encoding="utf-8")
    assert f"runs {word} such scenarios" in readme
    assert f"runs {word} attacks" in threat_model


def test_the_security_section_names_the_advisory_and_the_fixed_version():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    section = readme.split("\n## Security\n", 1)[1].split("\n## ", 1)[0]
    assert ADVISORY in section
    assert "0.1.3" in section
    assert "within a day" in section


def test_the_readme_presents_the_research_agent():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "(examples/research_agent)" in readme
    assert "(docs/friction-log.md)" in readme
