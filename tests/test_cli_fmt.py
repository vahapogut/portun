"""`portun fmt [paths] [--check]` (ADR-0063)."""

from __future__ import annotations

from pathlib import Path

from portun.cli import EXIT_FAILURE, EXIT_OK, EXIT_USAGE, main

UGLY = b"x=1\nif x :\n  print( x )\n"
PRETTY = b"x = 1\nif x:\n    print(x)\n"


def write(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_fmt_rewrites_a_file(tmp_path: Path, capsys):
    path = write(tmp_path / "a.portun", UGLY)
    assert main(["fmt", str(path)]) == EXIT_OK
    assert path.read_bytes() == PRETTY
    out = capsys.readouterr().out
    assert out.endswith("1 file reformatted, 0 files left unchanged\n")
    assert out.startswith("reformatted ")


def test_fmt_leaves_a_formatted_file_alone(tmp_path: Path, capsys):
    path = write(tmp_path / "a.portun", PRETTY)
    assert main(["fmt", str(path)]) == EXIT_OK
    assert path.read_bytes() == PRETTY
    assert capsys.readouterr().out == "0 files reformatted, 1 file left unchanged\n"


def test_fmt_check_reports_without_writing(tmp_path: Path, capsys):
    ugly = write(tmp_path / "a.portun", UGLY)
    write(tmp_path / "b.portun", PRETTY)
    assert main(["fmt", "--check", str(tmp_path)]) == EXIT_FAILURE
    assert ugly.read_bytes() == UGLY
    out = capsys.readouterr().out
    assert "would reformat " in out
    assert "a.portun" in out
    assert "b.portun" not in out
    assert out.endswith("1 file would be reformatted, 1 file already formatted\n")


def test_fmt_check_passes_on_formatted_files(tmp_path: Path, capsys):
    write(tmp_path / "b.portun", PRETTY)
    assert main(["fmt", "--check", str(tmp_path)]) == EXIT_OK
    assert capsys.readouterr().out == "0 files would be reformatted, 1 file already formatted\n"


def test_fmt_without_paths_searches_the_current_directory(tmp_path: Path, monkeypatch, capsys):
    path = write(tmp_path / "pkg" / "a.portun", UGLY)
    write(tmp_path / ".hidden" / "b.portun", UGLY)
    monkeypatch.chdir(tmp_path)
    assert main(["fmt"]) == EXIT_OK
    assert path.read_bytes() == PRETTY
    assert (tmp_path / ".hidden" / "b.portun").read_bytes() == UGLY
    capsys.readouterr()


def test_fmt_does_not_touch_a_file_with_a_syntax_error(tmp_path: Path, capsys):
    bad = write(tmp_path / "bad.portun", b"x = (1,\n")
    good = write(tmp_path / "good.portun", UGLY)
    assert main(["fmt", str(tmp_path)]) == EXIT_FAILURE
    assert bad.read_bytes() == b"x = (1,\n"
    assert good.read_bytes() == PRETTY
    out = capsys.readouterr().out
    assert "error[E106]" in out
    assert out.endswith("1 file reformatted, 0 files left unchanged, 1 file with errors\n")


def test_fmt_turns_crlf_into_lf(tmp_path: Path, capsys):
    path = write(tmp_path / "a.portun", PRETTY.replace(b"\n", b"\r\n"))
    assert main(["fmt", str(path)]) == EXIT_OK
    assert path.read_bytes() == PRETTY
    capsys.readouterr()


def test_fmt_reports_a_missing_path(tmp_path: Path, capsys):
    assert main(["fmt", str(tmp_path / "nope.portun")]) == EXIT_USAGE
    assert "no such file or directory" in capsys.readouterr().err


def test_fmt_leaves_a_file_alone_when_the_formatter_refuses(tmp_path: Path, monkeypatch, capsys):
    import portun.cli

    def refuse(source):
        raise portun.cli.FormatterError("formatting a.portun would change the program")

    monkeypatch.setattr(portun.cli, "format_source", refuse)
    path = write(tmp_path / "a.portun", UGLY)
    assert main(["fmt", str(path)]) == EXIT_FAILURE
    assert path.read_bytes() == UGLY
    out = capsys.readouterr().out
    assert "error: formatting a.portun would change the program\n" in out
    assert out.endswith("0 files reformatted, 0 files left unchanged, 1 file with errors\n")
