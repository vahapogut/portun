"""`portun test [paths]` (SPEC §10.1, Phase 6, ADR-0058)."""

from __future__ import annotations

from pathlib import Path

from portun.cli import EXIT_FAILURE, EXIT_OK, EXIT_USAGE, main

GOOD = """\
def double(x):
    return x * 2

print("main code")

test "doubles a number":
    assert double(2) == 4

test "scripts the model":
    llm.script(["Paris"])
    assert llm.ask("Capital of France?") == "Paris"
"""

FAILING = """\
test "passes":
    assert True

test "fails":
    print("checking")
    assert 1 == 2, "one is not two"
"""

UNSAFE = """\
extern python "tools":
    @sink(external)
    def post(url: dest[str]) -> None

    @source(untrusted, public)
    def page() -> str

test "posts a page":
    post(page())
"""


def write(directory: Path, name: str, text: str) -> Path:
    path = directory / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_passing_tests(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    write(tmp_path, "good.portun", GOOD)
    assert main(["test", "good.portun"]) == EXIT_OK
    captured = capsys.readouterr()
    assert captured.out == (
        "good.portun\n"
        "  ok      doubles a number\n"
        "  ok      scripts the model\n"
        "ran 2 tests in 1 file: 2 passed\n"
    )
    assert captured.err == ""


def test_a_failing_test_shows_its_output_and_error(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    write(tmp_path, "failing.portun", FAILING)
    assert main(["test", "failing.portun"]) == EXIT_FAILURE
    out = capsys.readouterr().out
    assert out.startswith(
        "failing.portun\n"
        "  ok      passes\n"
        "  FAILED  fails\n"
        "\n"
        "--- failing.portun: fails\n"
        "output:\n"
        "  checking\n"
        "error[R307]: assertion failed: one is not two\n"
        " --> failing.portun:6:5\n"
    )
    assert out.endswith("ran 2 tests in 1 file: 1 passed, 1 failed\n")


def test_a_program_with_errors_runs_no_tests(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    write(tmp_path, "unsafe.portun", UNSAFE)
    assert main(["test", "unsafe.portun"]) == EXIT_FAILURE
    out = capsys.readouterr().out
    assert "error[S001]: untrusted value reaches a trusted parameter" in out
    assert "unsafe.portun: 1 error found; its tests were not run\n" in out
    assert out.endswith("ran 0 tests in 1 file: 1 file with errors\n")


def test_directories_are_searched_and_files_without_tests_are_skipped(
    tmp_path, capsys, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    write(tmp_path, "pkg/good.portun", GOOD)
    write(tmp_path, "pkg/plain.portun", 'print("no tests here")\n')
    write(tmp_path, "pkg/naive.portun", UNSAFE.split("test ")[0] + "post(page())\n")
    write(tmp_path, "pkg/.hidden/skip.portun", FAILING)
    assert main(["test", "pkg"]) == EXIT_OK
    out = capsys.readouterr().out
    assert "plain.portun" not in out
    assert "naive.portun" not in out
    assert out.endswith("ran 2 tests in 1 file: 2 passed\n")


def test_without_paths_the_current_directory_is_searched(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    write(tmp_path, "good.portun", GOOD)
    assert main(["test"]) == EXIT_OK
    assert capsys.readouterr().out.endswith("ran 2 tests in 1 file: 2 passed\n")


def test_no_tests_found(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    write(tmp_path, "plain.portun", 'print("hello")\n')
    assert main(["test"]) == EXIT_OK
    assert capsys.readouterr().out == "no tests found\n"


def test_a_syntax_error_is_reported(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    write(tmp_path, "broken.portun", "if x\n")
    assert main(["test", "broken.portun"]) == EXIT_FAILURE
    out = capsys.readouterr().out
    assert "error[E110]" in out
    assert out.endswith("ran 0 tests in 1 file: 1 file with errors\n")


def test_a_missing_path_is_a_usage_error(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["test", "missing.portun"]) == EXIT_USAGE
    assert "cannot read 'missing.portun'" in capsys.readouterr().err


def test_tests_use_the_project_configuration(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    write(tmp_path, "portun.toml", '[python]\npure = ["json"]\n')
    write(
        tmp_path,
        "app.portun",
        'import json\n\ntest "json works":\n    assert json.dumps([1]) == "[1]"\n',
    )
    assert main(["test", "app.portun"]) == EXIT_OK
    assert capsys.readouterr().out.endswith("ran 1 test in 1 file: 1 passed\n")


def test_test_has_no_option_to_skip_the_check():
    """I9: like `portun run`, `portun test` always checks first."""
    import argparse

    from portun.cli import build_parser

    parser = build_parser()
    commands = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    test_parser = commands.choices["test"]
    options = {opt for action in test_parser._actions for opt in action.option_strings}
    assert options == {"-h", "--help"}
