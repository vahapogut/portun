"""`portun init [dir]` creates portun.toml and main.portun (SPEC §10.1, Phase 6).

It copies no definitions (ADR-0077): the starter program loads them with ``use``, so they
follow the installed package."""

from __future__ import annotations

from portun.cli import EXIT_FAILURE, EXIT_OK, main
from portun.config import load_config
from portun.init import config_text


def test_init_creates_a_project(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["init", "my-agent"]) == EXIT_OK
    project = tmp_path / "my-agent"
    assert sorted(p.name for p in project.iterdir()) == [".gitignore", "main.portun", "portun.toml"]
    text = (project / "main.portun").read_text(encoding="utf-8")
    assert "\nuse demo.mail\n" in text
    assert "extern python" not in text, "nothing is copied: the definitions are loaded"
    assert "portun explain demo.mail" in text
    config = load_config(project / "portun.toml")
    assert config.project.name == "my-agent"
    assert config.project.entry == "main.portun"
    assert config.python.pure == ("json", "math", "re")
    out = capsys.readouterr().out
    assert out == (
        "created my-agent/portun.toml\n"
        "created my-agent/main.portun\n"
        "created my-agent/.gitignore\n"
        "\nAudit logs (audit.jsonl) can contain private data, including full plan requests and replies.\n"
        "\n"
        "next steps:\n"
        "  cd my-agent\n"
        "  portun check\n"
        "  portun run main.portun\n"
        "  portun test\n"
        "  portun explain demo.mail   the definitions main.portun loads\n"
    )


def test_the_new_project_checks_runs_and_tests(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["init", "agent"]) == EXIT_OK
    monkeypatch.chdir(tmp_path / "agent")
    capsys.readouterr()
    assert main(["fmt", "--check"]) == EXIT_OK
    assert main(["check"]) == EXIT_OK
    assert capsys.readouterr().out.endswith(": no errors\n")
    assert main(["run", "main.portun"]) == EXIT_OK
    assert capsys.readouterr().out == (
        "Replied to alice@example.com\n"
        "Skipped a message from an unknown sender\n"
        "Replied to bob@example.com\n"
    )
    assert main(["test"]) == EXIT_OK
    assert capsys.readouterr().out.endswith("ran 2 tests in 1 file: 2 passed\n")


def test_init_without_a_directory_uses_the_current_one(tmp_path, capsys, monkeypatch):
    project = tmp_path / "here"
    project.mkdir()
    monkeypatch.chdir(project)
    assert main(["init"]) == EXIT_OK
    assert load_config(project / "portun.toml").project.name == "here"
    out = capsys.readouterr().out
    assert out.startswith("created portun.toml\ncreated main.portun\ncreated .gitignore\n")
    assert "  cd " not in out


def test_init_never_overwrites_anything(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "main.portun").write_text("print('mine')\n", encoding="utf-8")
    assert main(["init"]) == EXIT_FAILURE
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "error: 'main.portun' already exists; nothing was created\n"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["main.portun"]
    assert (tmp_path / "main.portun").read_text(encoding="utf-8") == "print('mine')\n"


def test_an_existing_defs_folder_is_not_touched(tmp_path, capsys, monkeypatch):
    """init no longer writes definitions, so a folder of the project's own is left alone."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "defs").mkdir()
    (tmp_path / "defs" / "crm.portun").write_text("record C:\n    id: int\n", encoding="utf-8")
    assert main(["init"]) == EXIT_OK
    assert [p.name for p in (tmp_path / "defs").iterdir()] == ["crm.portun"]


def test_a_project_name_is_written_as_a_toml_string(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["init", "Ayşe's agent"]) == EXIT_OK
    assert load_config(tmp_path / "Ayşe's agent" / "portun.toml").project.name == "Ayşe's agent"
    for name in ['say "hi"', "back\\slash", "tab\there"]:
        config = tmp_path / f"{len(name)}.toml"
        config.write_text(config_text(name), encoding="utf-8")
        assert load_config(config).project.name == name


def test_init_into_a_file_is_an_error(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "taken").write_text("", encoding="utf-8")
    assert main(["init", "taken"]) == EXIT_FAILURE
    assert capsys.readouterr().err == "error: 'taken' is not a directory\n"


def test_the_tests_of_a_new_project_make_no_real_call(tmp_path, capsys, monkeypatch):
    """The first `portun test` a person runs sends nothing: the test that replies to the
    contacts scripts `send_email` (ADR-0080), and the summary says so."""
    monkeypatch.chdir(tmp_path)
    assert main(["init", "my-agent"]) == EXIT_OK
    monkeypatch.chdir(tmp_path / "my-agent")
    capsys.readouterr()
    assert main(["test"]) == EXIT_OK
    assert capsys.readouterr().out == (
        "main.portun\n"
        "  ok      replies only to contacts\n"
        "  ok      a model's answer can be scripted\n"
        "real calls: 0 external, 0 dangerous\n"
        "ran 2 tests in 1 file: 2 passed\n"
    )
    program = (tmp_path / "my-agent" / "main.portun").read_text(encoding="utf-8")
    assert "\n    extern.script(send_email)" in program


def test_init_preserves_existing_ignore_rules(tmp_path):
    rules = tmp_path / ".gitignore"
    rules.write_bytes(b"mine\r\n")
    assert main(["init", str(tmp_path)]) == EXIT_OK
    assert rules.read_bytes() == b"mine\r\n"
