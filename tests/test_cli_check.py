"""`portun check [paths] [--format text|json]` (SPEC §9, §10.1)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from portun.cli import EXIT_FAILURE, EXIT_OK, EXIT_USAGE, main

ROOT = Path(__file__).resolve().parent.parent
NAIVE = ROOT / "examples" / "invoice_agent" / "naive.portun"
MAIN = ROOT / "examples" / "invoice_agent" / "main.portun"

BAD = """extern python "tools":
    @sink(external)
    def post(url: dest[str]) -> None

    @source(untrusted, public)
    def page() -> str

post(page())
"""


def write(directory: Path, name: str, text: str) -> Path:
    path = directory / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_check_accepts_a_good_program(capsys):
    assert main(["check", str(MAIN)]) == EXIT_OK
    captured = capsys.readouterr()
    assert captured.out == "checked 1 file: no errors\n"
    assert captured.err == ""


def test_check_rejects_the_naive_flagship_with_the_diagnostic_from_spec_4_3(capsys, monkeypatch):
    monkeypatch.chdir(ROOT)
    assert main(["check", "examples/invoice_agent/naive.portun"]) == EXIT_FAILURE
    out = capsys.readouterr().out
    expected = (ROOT / "tests" / "snapshots" / "naive_check.txt").read_text(encoding="utf-8")
    assert out == expected


def test_check_never_runs_the_program(tmp_path, capsys):
    path = write(tmp_path, "prog.portun", 'print("side effect")\n')
    assert main(["check", str(path)]) == EXIT_OK
    assert "side effect" not in capsys.readouterr().out


def test_check_walks_directories_and_counts_errors(tmp_path, capsys):
    write(tmp_path, "a.portun", "print(1)\n")
    write(tmp_path, "sub/b.portun", BAD)
    write(tmp_path, "sub/c.portun", "print(missing)\n")
    write(tmp_path, ".hidden/d.portun", "print(missing)\n")
    write(tmp_path, "notes.txt", "print(missing)\n")
    assert main(["check", str(tmp_path)]) == EXIT_FAILURE
    out = capsys.readouterr().out
    assert "error[S001]" in out
    assert "error[E201]" in out
    assert "d.portun" not in out
    assert out.endswith("checked 3 files: 2 errors\n")


def test_check_json_output(capsys, monkeypatch):
    monkeypatch.chdir(ROOT)
    assert main(["check", "--format", "json", "examples/invoice_agent/naive.portun"]) == (
        EXIT_FAILURE
    )
    data = json.loads(capsys.readouterr().out)
    expected = json.loads(
        (ROOT / "tests" / "snapshots" / "naive_check.json").read_text(encoding="utf-8")
    )
    assert data == expected


def test_check_json_fields_follow_spec_9(tmp_path, capsys):
    path = write(tmp_path, "bad.portun", BAD)
    assert main(["check", "--format", "json", str(path)]) == EXIT_FAILURE
    [item] = json.loads(capsys.readouterr().out)
    for field in (
        "code",
        "severity",
        "message",
        "file",
        "line",
        "col",
        "end_line",
        "end_col",
        "flow",
        "help",
    ):
        assert field in item
    assert (item["code"], item["severity"], item["line"], item["col"]) == ("S001", "error", 8, 6)
    assert item["end_col"] == 12  # exclusive
    assert item["flow"][0] == {
        "expr": "page()",
        "file": item["file"],
        "line": 8,
        "label": "untrusted, public",
    }


def test_check_json_with_no_problems_is_an_empty_list(tmp_path, capsys):
    path = write(tmp_path, "ok.portun", "print(1)\n")
    assert main(["check", "--format", "json", str(path)]) == EXIT_OK
    assert json.loads(capsys.readouterr().out) == []


def test_check_reports_syntax_errors(tmp_path, capsys):
    path = write(tmp_path, "bad.portun", "if x\n")
    assert main(["check", str(path)]) == EXIT_FAILURE
    assert "error[E110]" in capsys.readouterr().out


def test_check_uses_the_project_entry_without_paths(tmp_path, capsys, monkeypatch):
    write(tmp_path, "portun.toml", '[project]\nentry = "app.portun"\n')
    write(tmp_path, "app.portun", BAD)
    monkeypatch.chdir(tmp_path)
    assert main(["check"]) == EXIT_FAILURE
    assert "error[S001]" in capsys.readouterr().out


def test_check_without_paths_or_project_is_a_usage_error(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["check"]) == EXIT_USAGE
    assert "no paths given and no portun.toml found" in capsys.readouterr().err


def test_check_refuses_an_invalid_portun_toml(tmp_path, capsys):
    write(tmp_path, "portun.toml", '[llm]\nprovider = "other"\n')
    path = write(tmp_path, "app.portun", "print(1)\n")
    assert main(["check", str(path)]) == EXIT_USAGE
    assert "portun.toml" in capsys.readouterr().err


def test_run_refuses_an_invalid_portun_toml(tmp_path, capsys):
    write(tmp_path, "portun.toml", "[unknown]\n")
    path = write(tmp_path, "app.portun", 'print("ran")\n')
    assert main(["run", str(path)]) == EXIT_USAGE
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "portun.toml" in captured.err


def test_run_refuses_a_program_with_security_errors(tmp_path, capsys):
    path = write(tmp_path, "bad.portun", 'print("before")\n' + BAD)
    assert main(["run", str(path)]) == EXIT_FAILURE
    captured = capsys.readouterr()
    assert captured.out == ""  # I9
    assert "error[S001]" in captured.err


@pytest.mark.parametrize(
    "argv",
    [["check", "missing.portun"], ["check", "--format", "xml", "x.portun"]],
)
def test_check_usage_errors(argv, capsys, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(argv) == EXIT_USAGE


# --------------------------------------------------------------------------- B1g: no path


def test_check_without_paths_says_which_file_it_chose_and_why(tmp_path, capsys, monkeypatch):
    """Friction log, entry 8: "checked 1 file: no errors" read as if the folder were clean,
    and `naive.portun` next to it had not been looked at."""
    write(tmp_path, "portun.toml", '[project]\nentry = "app.portun"\n')
    write(tmp_path, "app.portun", "print(1)\n")
    write(tmp_path, "naive.portun", BAD)
    (tmp_path / "lib").mkdir()
    write(tmp_path / "lib", "more.portun", "print(2)\n")
    monkeypatch.chdir(tmp_path)
    assert main(["check"]) == EXIT_OK
    assert capsys.readouterr().out == (
        "no path given: checking app.portun, the entry in portun.toml\n"
        "2 other .portun files in this project were not checked; `portun check .` checks them all\n"
        "checked 1 file: no errors\n"
    )


def test_check_without_paths_in_a_project_with_one_program(tmp_path, capsys, monkeypatch):
    write(tmp_path, "portun.toml", "")
    write(tmp_path, "main.portun", "print(1)\n")
    monkeypatch.chdir(tmp_path)
    assert main(["check"]) == EXIT_OK
    assert capsys.readouterr().out == (
        "no path given: checking main.portun, the entry in portun.toml\nchecked 1 file: no errors\n"
    )


def test_check_without_paths_below_the_project_folder(tmp_path, capsys, monkeypatch):
    write(tmp_path, "portun.toml", "")
    write(tmp_path, "main.portun", "print(1)\n")
    write(tmp_path, "other.portun", "print(1)\n")
    (tmp_path / "docs").mkdir()
    monkeypatch.chdir(tmp_path / "docs")
    assert main(["check"]) == EXIT_OK
    assert capsys.readouterr().out == (
        "no path given: checking ../main.portun, the entry in ../portun.toml\n"
        "1 other .portun file in this project was not checked; `portun check ..` checks them all\n"
        "checked 1 file: no errors\n"
    )


def test_check_without_paths_keeps_json_clean(tmp_path, capsys, monkeypatch):
    write(tmp_path, "portun.toml", "")
    write(tmp_path, "main.portun", "print(1)\n")
    write(tmp_path, "other.portun", "print(1)\n")
    monkeypatch.chdir(tmp_path)
    assert main(["check", "--format", "json"]) == EXIT_OK
    captured = capsys.readouterr()
    assert json.loads(captured.out) == []
    assert captured.err == (
        "no path given: checking main.portun, the entry in portun.toml\n"
        "1 other .portun file in this project was not checked; `portun check .` checks them all\n"
    )


def test_check_with_a_path_says_nothing_about_a_choice(tmp_path, capsys, monkeypatch):
    write(tmp_path, "portun.toml", "")
    write(tmp_path, "main.portun", "print(1)\n")
    monkeypatch.chdir(tmp_path)
    assert main(["check", "."]) == EXIT_OK
    assert capsys.readouterr().out == "checked 1 file: no errors\n"


def test_files_that_the_entry_loads_are_not_counted_as_unchecked(tmp_path, capsys, monkeypatch):
    """A definition file that the entry loads with `use` was checked with it."""
    write(tmp_path, "portun.toml", "")
    (tmp_path / "defs").mkdir()
    declaration = 'extern python "crm":\n    @source(untrusted, private)\n    def note() -> str\n'
    write(tmp_path / "defs", "crm.portun", declaration)
    write(tmp_path / "defs", "unused.portun", declaration)
    write(tmp_path, "main.portun", 'use std.http\nuse "defs/crm.portun"\nprint(1)\n')
    monkeypatch.chdir(tmp_path)
    assert main(["check"]) == EXIT_OK
    assert capsys.readouterr().out == (
        "no path given: checking main.portun, the entry in portun.toml\n"
        "1 other .portun file in this project was not checked; `portun check .` checks them all\n"
        "checked 1 file: no errors\n"
    )
    write(tmp_path / "defs", "unused.portun", "")
    (tmp_path / "defs" / "unused.portun").unlink()
    assert main(["check"]) == EXIT_OK
    assert capsys.readouterr().out == (
        "no path given: checking main.portun, the entry in portun.toml\nchecked 1 file: no errors\n"
    )


def test_an_entry_that_cannot_be_read_counts_every_other_file(tmp_path, capsys, monkeypatch):
    write(tmp_path, "portun.toml", "")
    write(tmp_path, "other.portun", "print(1)\n")
    write(tmp_path, "main.portun", 'use "other.portun"\nprint(\n')
    monkeypatch.chdir(tmp_path)
    assert main(["check"]) == EXIT_FAILURE
    assert "1 other .portun file in this project was not checked" in capsys.readouterr().out


@pytest.mark.parametrize("output_format", ["text", "json"])
def test_redirected_windows_output_escapes_unrepresentable_text(
    tmp_path, monkeypatch, output_format
):
    import io
    import sys

    source = tmp_path / "bad.portun"
    source.write_text('print("\U0001f600", missing)\n', encoding="utf-8")
    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding="cp1254")
    monkeypatch.setattr(sys, "stdout", stream)
    assert main(["check", str(source), "--format", output_format]) == EXIT_FAILURE
    stream.flush()
    text = raw.getvalue().decode("cp1254")
    assert "missing" in text
    if output_format == "json":
        assert json.loads(text)
    else:
        assert "\\U0001f600" in text
