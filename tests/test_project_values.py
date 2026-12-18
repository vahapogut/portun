"""``[vars]`` in ``portun.toml`` (ADR-0083): values that the developer gives a program.

``vars.get("name")`` reads one and ``vars.project_dir()`` is the folder of ``portun.toml``.
The values are trusted, because only the developer and the person who runs the program
write them, and they cannot be changed by the program. The command line can replace a
value only if the table names it, and every replacement is in the audit log. The checker
and the runtime are asked about every program on their own (invariant I8).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from portun.cli import EXIT_FAILURE, EXIT_OK, EXIT_USAGE, main
from portun.config import Config, ConfigError, load_config
from portun.driver import check_source
from portun.errors import PortunSecurityError
from portun.source import Source
from portun.testing import FakeWorld, ProgramRun, run_program

# ------------------------------------------------------------------ portun.toml


def write(folder: Path, text: str) -> Path:
    path = folder / "portun.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_the_table_is_read_with_its_types(tmp_path: Path):
    config = load_config(
        write(
            tmp_path,
            '[vars]\nnotes = "notes.md"\nlimit = 3\nratio = 0.5\ndry = true\n'
            'desks = ["a@example.com", "b@example.com"]\n',
        )
    )
    assert config.vars == {
        "notes": "notes.md",
        "limit": 3,
        "ratio": 0.5,
        "dry": True,
        "desks": ["a@example.com", "b@example.com"],
    }


def test_without_the_table_there_are_no_values(tmp_path: Path):
    assert load_config(write(tmp_path, "[project]\nname = 'x'\n")).vars == {}
    assert Config().vars == {}


VALUE = "must be a string, a number, true or false, or a list of those"


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("vars = 1\n", "[vars] must be a table"),
        ('[vars]\n"bad name" = 1\n', "[vars] 'bad name' is not a valid name"),
        ('[vars]\n"2nd" = 1\n', "[vars] '2nd' is not a valid name"),
        ("[vars]\nwhen = 2026-01-01\n", f"[vars] when {VALUE}"),
        ("[vars.inner]\na = 1\n", f"[vars] inner {VALUE}"),
        ("[vars]\nlists = [[1], [2]]\n", f"[vars] lists {VALUE}"),
        ("[vars]\nbig = inf\n", f"[vars] big {VALUE}"),
    ],
)
def test_an_invalid_table_is_an_error(tmp_path: Path, text: str, message: str):
    path = write(tmp_path, text)
    with pytest.raises(ConfigError) as info:
        load_config(path)
    assert str(info.value) == f"{path.as_posix()}: {message}"


# ------------------------------------------------------------------ in a program

HEADER = """\
extern python "world":
    @source(untrusted, public)
    @sink(external)
    def fetch(url: dest[str]) -> str

    @sink(external)
    def send_email(to: dest[str], subject: str, body: str) -> None

    @sink(public)
    def post_comment(issue_id: trusted[int], text: str) -> None

    @sink(local)
    def write_text(path: trusted[str], text: str) -> None

"""
FIRST = HEADER.count("\n")
VARS: dict[str, Any] = {
    "to": "desk@example.com",
    "limit": 3,
    "ratio": 0.5,
    "dry": False,
    "desks": ["a@example.com", "b@example.com"],
}


def diagnostics(body: str, variables: dict[str, Any] | None = None):
    source = Source(HEADER + body, path="main.portun")
    return check_source(source, variables=VARS if variables is None else variables).diagnostics


def codes(body: str) -> list[str]:
    return [d.code for d in diagnostics(body)]


def run(body: str, *, check: bool = True, **options: Any) -> ProgramRun:
    options.setdefault("variables", VARS)
    options.setdefault("world", FakeWorld(pages={"https://a.example/": "x marks it"}))
    return run_program(HEADER + body, check=check, **options)


def stopped(outcome: ProgramRun) -> str:
    error = outcome.result.error
    assert isinstance(error, PortunSecurityError), error
    return error.diagnostic.code


def test_a_value_is_read_with_its_type():
    body = (
        'print(vars.get("to"), vars.get("limit") + 1, vars.get("ratio") * 2)\n'
        'print(vars.get("dry"), len(vars.get("desks")), vars.get("desks")[1])\n'
    )
    assert codes(body) == []
    assert run(body).stdout == "desk@example.com 4 1.0\nFalse 2 b@example.com\n"


def test_a_value_is_trusted_and_public():
    """It may choose where data goes (I1) and be shown to anyone (I2)."""
    body = (
        'send_email(vars.get("to"), "s", "b")\n'
        'for desk in vars.get("desks"):\n'
        '    send_email(desk, "s", "b")\n'
        'post_comment(vars.get("limit"), vars.get("to"))\n'
    )
    assert codes(body) == []
    done = run(body)
    assert done.result.error is None
    assert [mail["to"] for mail in done.world.outbox] == [
        "desk@example.com",
        "a@example.com",
        "b@example.com",
    ]


def test_the_program_cannot_change_a_value():
    """Read-only: there is nothing to assign to, and a list that was read is a copy."""
    assert codes("vars = 1\n") == ["E205"]
    assert codes("x = vars\n") == ["E209"]
    assert [d.code[0] for d in diagnostics('vars.get("to") = "x"\n')] == ["E"]
    body = 'desks = vars.get("desks")\ndesks.append("c@example.com")\nprint(vars.get("desks"))\n'
    assert codes(body) == []
    assert run(body).stdout == "['a@example.com', 'b@example.com']\n"


def test_a_name_that_the_table_does_not_have_is_an_error():
    [diagnostic] = diagnostics('print(vars.get("topic"))\n')
    assert diagnostic.code == "E217"
    assert diagnostic.message == "'topic' is not in [vars] of portun.toml"
    assert diagnostic.help == ["[vars] has: desks, dry, limit, ratio, to"]
    assert (diagnostic.span.line - FIRST, diagnostic.span.col) == (1, 16)
    [diagnostic] = diagnostics('print(vars.get("topic"))\n', {})
    assert diagnostic.help == ['add it to portun.toml: a line `topic = "..."` under `[vars]`']


def test_the_name_is_written_in_the_program():
    """A name that data could choose would let data choose among the values."""
    [diagnostic] = diagnostics('name = "to"\nprint(vars.get(name))\n')
    assert diagnostic.code == "E208"
    assert diagnostic.message == "vars.get() takes the name of a value as a string literal"
    assert codes("print(vars.get())\n") == ["E208"]
    assert codes('print(vars.get("to", "limit"))\n') == ["E208"]
    assert codes('print(vars.project_dir("x"))\n') == ["E208"]


def test_the_runtime_refuses_an_unknown_name_on_its_own():
    done = run('print(vars.get("topic"))\n', check=False)
    assert done.result.error is not None
    assert done.result.error.diagnostic.code == "R311"
    assert done.result.error.diagnostic.message == "'topic' is not in [vars] of portun.toml"
    assert done.stdout == ""


UNTRUSTED_CHOICE = (
    'page = fetch("https://a.example/")\n'
    'to = "a@example.com"\n'
    'if "x" in page:\n'
    '    to = vars.get("to")\n'
    'send_email(to, "s", "b")\n'
)


def test_a_value_chosen_by_untrusted_data_is_not_trusted():
    """Reading a value makes nothing trusted that was not: the branch still counts."""
    assert codes(UNTRUSTED_CHOICE) == ["S001"]
    assert stopped(run(UNTRUSTED_CHOICE, check=False)) == "S001"


# ------------------------------------------------------------------ the project folder


def test_the_project_folder_is_a_trusted_path():
    body = 'write_text(vars.project_dir() + "/notes.md", "x")\nprint(vars.project_dir())\n'
    assert codes(body) == []
    done = run(body, project_dir="/work/agent")
    assert done.world.files == {"/work/agent/notes.md": "x"}
    assert done.stdout == "/work/agent\n"


FOLDER_TO_PUBLIC = "post_comment(1, vars.project_dir())\n"


def test_the_project_folder_is_private():
    """A path on the machine names the user and the layout of the disk (I2)."""
    assert codes(FOLDER_TO_PUBLIC) == ["S002"]
    assert stopped(run(FOLDER_TO_PUBLIC, check=False)) == "S002"


# ------------------------------------------------------------------ the command line

PROGRAM = (
    'print(vars.get("notes"), vars.get("limit"), vars.get("ratio"), vars.get("dry"))\n'
    "print(vars.project_dir())\n"
)
TOML = '[vars]\nnotes = "notes.md"\nlimit = 3\nratio = 0.5\ndry = false\ndesks = ["a"]\n'


def project(folder: Path, program: str = PROGRAM, toml: str | None = TOML) -> Path:
    if toml is not None:
        write(folder, toml)
    path = folder / "main.portun"
    path.write_text(program, encoding="utf-8")
    return path


def entries(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_a_run_reads_the_table_and_knows_its_folder(tmp_path, capsys, monkeypatch):
    (tmp_path / "agent").mkdir()
    path = project(tmp_path / "agent")
    monkeypatch.chdir(tmp_path)
    log = tmp_path / "a.jsonl"
    assert main(["run", "--audit-log", str(log), "agent/main.portun"]) == EXIT_OK
    assert capsys.readouterr().out == (
        f"notes.md 3 0.5 False\n{path.parent.resolve().as_posix()}\n"
    )
    assert not log.exists() or entries(log) == []


def test_check_and_test_see_the_table(tmp_path, capsys):
    path = project(tmp_path, 'test "it":\n    assert vars.get("limit") == 3\n')
    assert main(["check", str(path)]) == EXIT_OK
    assert main(["test", str(path)]) == EXIT_OK
    path = project(tmp_path, 'print(vars.get("topic"))\n')
    assert main(["check", str(path)]) == EXIT_FAILURE
    assert "error[E217]: 'topic' is not in [vars] of portun.toml" in capsys.readouterr().out


def test_set_replaces_a_declared_value_and_the_audit_log_says_so(tmp_path, capsys):
    path = project(tmp_path)
    log = tmp_path / "a.jsonl"
    argv = ["run", "--audit-log", str(log), "--set", "notes=other.md", "--set", "limit=7"]
    assert main([*argv, "--set", "ratio=2", "--set", "dry=true", str(path)]) == EXIT_OK
    assert capsys.readouterr().out.splitlines()[0] == "other.md 7 2.0 True"
    written = [
        {key: entry[key] for key in ("event", "decision", "name", "value", "declared", "by")}
        for entry in entries(log)
    ]
    assert written == [
        {
            "event": "var",
            "decision": "set",
            "name": "notes",
            "value": "other.md",
            "declared": "notes.md",
            "by": "command line",
        },
        {
            "event": "var",
            "decision": "set",
            "name": "limit",
            "value": 7,
            "declared": 3,
            "by": "command line",
        },
        {
            "event": "var",
            "decision": "set",
            "name": "ratio",
            "value": 2.0,
            "declared": 0.5,
            "by": "command line",
        },
        {
            "event": "var",
            "decision": "set",
            "name": "dry",
            "value": True,
            "declared": False,
            "by": "command line",
        },
    ]
    assert all("time" in entry for entry in entries(log))


def test_a_value_that_contains_an_equals_sign_is_kept_whole(tmp_path, capsys):
    path = project(tmp_path, 'print(vars.get("notes"))\n')
    assert main(["run", "--set", "notes=a=b = c", str(path)]) == EXIT_OK
    assert capsys.readouterr().out == "a=b = c\n"


HAS = "[vars] has: desks, dry, limit, notes, ratio"


@pytest.mark.parametrize(
    ("given", "message"),
    [
        (["topic=x"], f"--set topic: 'topic' is not in [vars] of portun.toml ({HAS})"),
        (
            ["project_dir=/tmp"],
            f"--set project_dir: 'project_dir' is not in [vars] of portun.toml ({HAS})",
        ),
        (["notes"], "--set expects NAME=VALUE, not 'notes'"),
        (["=x"], "--set expects NAME=VALUE, not '=x'"),
        (["limit=many"], "--set limit: [vars] limit is a whole number, not 'many'"),
        (["limit=1.5"], "--set limit: [vars] limit is a whole number, not '1.5'"),
        (["ratio=nan"], "--set ratio: [vars] ratio is a number, not 'nan'"),
        (["dry=yes"], "--set dry: [vars] dry is true or false, not 'yes'"),
        (["desks=b"], "--set desks: a list cannot be set from the command line"),
        (["notes=a", "notes=b"], "--set notes is given twice"),
    ],
)
def test_set_refuses_what_the_table_does_not_allow(tmp_path, capsys, given, message):
    """Nothing runs and nothing is written: the program prints only if it ran."""
    path = project(tmp_path)
    log = tmp_path / "a.jsonl"
    argv = ["run", "--audit-log", str(log)]
    for item in given:
        argv += ["--set", item]
    assert main([*argv, str(path)]) == EXIT_USAGE
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == f"error: {message}\n"
    assert not log.exists() or entries(log) == []


def test_set_without_a_table_is_refused(tmp_path, capsys):
    path = project(tmp_path, "print(1)\n", toml=None)
    assert main(["run", "--set", "topic=x", str(path)]) == EXIT_USAGE
    assert capsys.readouterr().err == (
        "error: --set topic: 'topic' is not in [vars] of portun.toml (there is no [vars] table)\n"
    )


def test_a_program_that_fails_the_check_writes_no_entry(tmp_path, capsys):
    path = project(tmp_path, 'print(vars.get("topic"))\n')
    log = tmp_path / "a.jsonl"
    argv = ["run", "--audit-log", str(log), "--set", "notes=x", str(path)]
    assert main(argv) == EXIT_FAILURE
    assert not log.exists() or entries(log) == []
