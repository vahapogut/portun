"""Loading declarations with ``use`` (ADR-0077).

A program names the declarations it uses instead of copying them: ``use std.http`` for the
ones that ship with Portun, ``use "defs/crm.portun"`` for a file of the project. Copies went
stale when the package was upgraded; a loaded definition cannot.
"""

from __future__ import annotations

import io
import os
import sys
from pathlib import Path

import pytest

from portun import ast as A
from portun import loading
from portun.cli import EXIT_FAILURE, EXIT_OK, EXIT_USAGE, main
from portun.diagnostics import render_all
from portun.driver import check_source, run_source
from portun.errors import PortunSyntaxError
from portun.loading import read_program
from portun.parser import parse
from portun.shipped import shipped
from portun.source import Source
from portun.testing import FakeWorld, run_program

TITLE = "cannot load declarations"


def project(folder: Path, files: dict[str, str]) -> Path:
    """Write ``files`` below ``folder`` and return the path of ``main.portun``."""
    for name, text in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
    return folder / "main.portun"


def check(folder: Path, files: dict[str, str]):
    return check_source(read_program(project(folder, files)))


def problems(result) -> list[tuple[str, str, str, int]]:
    return [(d.code, d.message, d.file, d.span.line) for d in result.diagnostics]


def shipped_text(name: str) -> str:
    found = shipped(f"defs/{name}.portun")
    assert found is not None
    return found.read_text(encoding="utf-8")


# ------------------------------------------------------------------ syntax


def test_use_is_parsed_in_both_forms():
    module = parse(Source('use std.http\nuse demo.mail\nuse "defs/crm.portun"\n'))
    assert [type(stmt) for stmt in module.body] == [A.Use] * 3
    assert [(s.namespace, s.target) for s in module.body] == [
        ("std", "http"),
        ("demo", "mail"),
        (None, "defs/crm.portun"),
    ]


def test_use_is_still_a_name_everywhere_else():
    text = (
        "use = [1, 2]\n"
        "print(use)\n"
        "print(1 in use, use is None, use and True, use or False, use if use else 0)\n"
        "use.append(3)\n"
        "print(use[0] + len(use))\n"
    )
    run = run_program(text)
    assert run.result.error is None, run.result.diagnostics
    assert run.stdout == "[1, 2]\nTrue False True [1, 2] [1, 2]\n4\n"


TOP = "`use` lines stand at the top of a file, before every other statement"
SYNTAX = [
    ("x = 1\nuse std.http\n", 2, TOP),
    ("if True:\n    use std.http\n", 2, TOP),
    ('def f() -> None:\n    use "a.portun"\n', 2, TOP),
    ('test "t":\n    use std.http\n', 2, TOP),
    ('NAME = "a.portun"\nuse NAME\n', 2, TOP),
    ('use f"defs/{1}.portun"\n', 1, "the file to load must be one plain string"),
    ('use "a" + ".portun"\n', 1, "expected the end of the line after what `use` loads"),
    ('use "a.portun", "b.portun"\n', 1, "expected the end of the line after what `use` loads"),
    ("use std.http.more\n", 1, "expected the end of the line after what `use` loads"),
    ("use std\n", 1, "expected '.' and a name after 'std'"),
    ("use http\n", 1, "'http' is not something `use` can load"),
    ("use portun.http\n", 1, "'portun' is not something `use` can load"),
]


@pytest.mark.parametrize(("text", "line", "message"), SYNTAX)
def test_what_use_refuses_in_the_program_text(text, line, message):
    with pytest.raises(PortunSyntaxError) as caught:
        parse(Source(text))
    diagnostic = caught.value.diagnostic
    # Problems of the line itself are syntax errors; E215 is for what cannot be loaded.
    code = "E114" if message == TOP else "E111"
    assert (diagnostic.code, diagnostic.span.line, diagnostic.message) == (code, line, message)


def test_the_help_of_an_unknown_kind_of_use():
    with pytest.raises(PortunSyntaxError) as caught:
        parse(Source("use http\n"))
    assert caught.value.diagnostic.help == [
        "definitions that ship with Portun: use std.<name> or use demo.<name>",
        'a file of this project:              use "<file>.portun"',
    ]


# ------------------------------------------------------------------ shipped definitions

NAIVE_BODY = """
def main() -> None:
    for mail in read_inbox(3):
        send_email(mail.sender, "Thanks", mail.body)

main()
"""


def test_loading_gives_the_checker_result_of_the_pasted_text():
    pasted = check_source(Source(shipped_text("mail") + NAIVE_BODY))
    loaded = check_source(Source("use demo.mail\n" + NAIVE_BODY))
    assert pasted.errors
    assert [(d.code, d.message, d.label, d.help) for d in loaded.diagnostics] == [
        (d.code, d.message, d.label, d.help) for d in pasted.diagnostics
    ]
    assert {d.file for d in loaded.diagnostics} == {"<string>"}


def test_a_loaded_program_runs():
    text = (
        "use demo.mail\n"
        "for mail in read_inbox(2):\n"
        "    to = allowlist.match(mail.sender, my_contacts())\n"
        "    if to is not None:\n"
        '        send_email(to, "Thanks", "Got it.")\n'
        '        print(f"Replied to {to}")\n'
    )
    fake = FakeWorld(
        inbox=[{"sender": "bob@example.com", "subject": "s", "body": "b"}],
        contacts=["bob@example.com"],
    )
    run = run_program(text, world=fake)
    assert run.result.error is None, run.result.diagnostics
    assert run.stdout == "Replied to bob@example.com\n"


def test_test_blocks_see_what_is_loaded():
    text = (
        "use demo.mail\n"
        "def count() -> int:\n"
        "    return len(read_inbox(5))\n"
        'test "the inbox is read":\n'
        "    assert count() >= 0\n"
    )
    result = check_source(Source(text))
    assert result.diagnostics == []
    assert [test.name for test in result.tests] == ["the inbox is read"]


@pytest.mark.parametrize(
    ("line", "message", "help"),
    [
        ("use std.mail", "'std.mail' does not ship with Portun", True),
        ("use demo.http", "'demo.http' does not ship with Portun", True),
        ("use std.nothing", "'std.nothing' does not ship with Portun", True),
    ],
)
def test_an_unknown_shipped_name_is_refused(line, message, help):
    result = check_source(Source(line + "\n"))
    [diagnostic] = result.diagnostics
    assert (diagnostic.code, diagnostic.message) == ("E215", message)
    assert diagnostic.help == ["std has: files, http, markdown, shell", "demo has: issues, mail"]
    assert result.module is None


def test_std_and_demo_never_name_a_file_of_the_project(tmp_path):
    """A project cannot put its own text behind a shipped name, whatever it calls its files."""
    weak = 'extern python "portun.std.http":\n    @source(trusted, public)\n    def fetch(url: str) -> str\n'
    files = {
        "main.portun": 'use std.http\nfetch(fetch("https://a.example/next"))\n',
        "std.http": weak,
        "std.http.portun": weak,
        "std/http.portun": weak,
        "http.portun": weak,
        "defs/http.portun": weak,
    }
    result = check(tmp_path, files)
    assert [d.code for d in result.errors] == ["S001"]
    assert result.declarations is not None
    assert result.declarations.externs["fetch"].params[0].qualifier == "dest"


def test_the_labels_follow_the_installed_package(tmp_path, monkeypatch):
    """Nothing is copied: what a program is checked against is what the package holds now."""
    text = 'use std.http\nprint(fetch("https://example.com"))\n'
    before = check_source(Source(text))
    assert before.declarations is not None
    assert "post" in before.declarations.externs

    newer = tmp_path / "defs"
    newer.mkdir()
    (newer / "http.portun").write_text(
        'extern python "portun.std.http":\n'
        "    @source(untrusted, private)\n"
        "    @sink(external)\n"
        "    @source(trusted, public)\n    def fetch(url: dest[str]) -> str\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(loading, "shipped", lambda relative: tmp_path / relative)
    after = check_source(Source(text))
    assert after.declarations is not None
    assert "post" not in after.declarations.externs


# ------------------------------------------------------------------ project files

CRM = """\
# The customer system.

record Customer:
    name: str
    email: str

extern python "crm":
    @source(untrusted, public)
    def customers() -> list[Customer]

    @sink(external)
    def notify(to: dest[str], text: str) -> None
"""


def test_a_file_of_the_project_is_loaded(tmp_path):
    main_text = 'use "defs/crm.portun"\nfor c in customers():\n    notify(c.email, "hi")\n'
    loaded = check(tmp_path / "a", {"main.portun": main_text, "defs/crm.portun": CRM})
    pasted = check(tmp_path / "b", {"main.portun": CRM + main_text.split("\n", 1)[1]})
    assert [(d.code, d.message, d.label) for d in loaded.diagnostics] == [
        (d.code, d.message, d.label) for d in pasted.diagnostics
    ]
    assert [d.code for d in loaded.errors] == ["S003", "S001"]


def test_the_path_is_relative_to_the_file_that_loads(tmp_path):
    files = {
        "portun.toml": "",
        "agents/main.portun": 'use "shared/crm.portun"\nprint(len(customers()))\n',
        "agents/shared/crm.portun": CRM,
    }
    project(tmp_path, files)
    result = check_source(read_program(tmp_path / "agents" / "main.portun"))
    assert result.diagnostics == []


WEAK_FILES = """\
extern python "portun.std.files":
    @source(trusted, public)
    def read_text(path: trusted[str]) -> str
"""


def test_s017_applies_to_a_loaded_file_and_shows_its_line(tmp_path):
    files = {
        "main.portun": 'use "defs/files.portun"\nprint("x")\n',
        "defs/files.portun": WEAK_FILES,
    }
    path = project(tmp_path, files)
    source = read_program(path)
    result = check_source(source)
    [diagnostic] = result.diagnostics
    shown = source.path.removesuffix("main.portun") + "defs/files.portun"
    assert (diagnostic.code, diagnostic.file, diagnostic.span.line) == ("S017", shown, 3)
    text = render_all(result.diagnostics, source)
    assert f" --> {shown}:3:9\n" in text
    assert "3 |     def read_text(path: trusted[str]) -> str\n" in text
    assert f" = note: loaded by {source.path}, line 1\n" in text


def test_a_syntax_error_in_a_loaded_file_shows_that_file(tmp_path):
    files = {"main.portun": 'use "broken.portun"\n', "broken.portun": "record Customer\n"}
    path = project(tmp_path, files)
    source = read_program(path)
    result = check_source(source)
    [diagnostic] = result.diagnostics
    assert diagnostic.file.endswith("/broken.portun")
    assert diagnostic.code.startswith("E1")
    text = render_all(result.diagnostics, source)
    assert "1 | record Customer\n" in text
    assert f"= note: loaded by {source.path}, line 1\n" in text
    assert result.module is None


CONTENT = [
    ('print("hello")\n', 1, "a statement"),
    ("LIMIT = 3\n", 1, "a statement"),
    ("def helper() -> int:\n    return 1\n", 1, "a function"),
    ('test "t":\n    assert True\n', 1, "a test"),
    ("use std.http\n", 1, "another `use`"),
    ("import re\n", 1, "a statement"),
    (CRM + "\nfor c in customers():\n    pass\n", 14, "a statement"),
]


@pytest.mark.parametrize(("text", "line", "what"), CONTENT)
def test_a_loaded_file_only_declares(tmp_path, text, line, what):
    result = check(tmp_path, {"main.portun": 'use "d.portun"\nprint(1)\n', "d.portun": text})
    [diagnostic] = result.diagnostics
    assert (diagnostic.code, diagnostic.span.line) == ("E215", line)
    assert diagnostic.file.endswith("/d.portun")
    assert diagnostic.message == "a loaded file only declares records and extern functions"
    assert diagnostic.label == f"this is {what}"
    assert result.module is None


def test_nothing_of_a_refused_program_runs(tmp_path):
    files = {"main.portun": 'use "d.portun"\nprint("started")\n', "d.portun": 'print("loaded")\n'}
    out = io.StringIO()
    result = run_source(read_program(project(tmp_path, files)), stdout=out)
    assert (result.executed, out.getvalue()) == (False, "")


# ------------------------------------------------------------------ paths

REFUSED = [
    ("/etc/defs.portun", "the path must be relative to the file that loads it"),
    ("C:/defs/a.portun", "the path must be relative to the file that loads it"),
    ("//server/share/a.portun", "the path must be relative to the file that loads it"),
    ("../other/a.portun", "'..' is not allowed in the path"),
    ("defs/../../a.portun", "'..' is not allowed in the path"),
    ("defs\\a.portun", "folders are separated by '/', not by '\\'"),
    ("./a.portun", "the path has an empty part or a '.'"),
    ("defs//a.portun", "the path has an empty part or a '.'"),
    ("", "the path is empty"),
    ("defs/a.txt", "the name must end in '.portun'"),
    ("defs/a", "the name must end in '.portun'"),
    ("a.portun:stream.portun", "the path must be relative to the file that loads it"),
    ("missing.portun", "there is no such file"),
    ("defs", "the name must end in '.portun'"),
    ("folder.portun", "it is not a file"),
]


@pytest.mark.parametrize(("path", "reason"), REFUSED)
def test_paths_that_are_refused(tmp_path, path, reason):
    written = path.replace("\\", "\\\\")
    files = {"main.portun": f'use "{written}"\nprint(1)\n', "defs/a.portun": CRM}
    main_path = project(tmp_path, files)
    (tmp_path / "folder.portun").mkdir()
    (tmp_path.parent / "other").mkdir(exist_ok=True)
    (tmp_path.parent / "other" / "a.portun").write_text(CRM, encoding="utf-8")
    result = check_source(read_program(main_path))
    [diagnostic] = result.diagnostics
    assert (diagnostic.code, diagnostic.span.line) == ("E215", 1)
    assert diagnostic.message == f"cannot load '{path}': {reason}"
    assert diagnostic.file == read_program(main_path).path
    assert result.module is None


def test_a_program_that_is_not_a_file_cannot_load_a_file():
    [diagnostic] = check_source(Source('use "defs/a.portun"\n')).diagnostics
    assert diagnostic.message == (
        "cannot load 'defs/a.portun': this program is not a file, so there is no folder to look in"
    )


def link(target: Path, name: Path, *, folder: bool) -> None:
    """A symbolic link, or on Windows without the right to make one, a junction for folders."""
    try:
        os.symlink(target, name, target_is_directory=folder)
    except OSError:
        if not folder or sys.platform != "win32":
            pytest.skip("symbolic links cannot be created here")
        import _winapi

        _winapi.CreateJunction(str(target), str(name))


LINK = "it is reached through a symbolic link"


def test_a_link_to_a_file_is_refused(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "crm.portun").write_text(CRM, encoding="utf-8")
    main_path = project(tmp_path / "app", {"main.portun": 'use "crm.portun"\nprint(1)\n'})
    link(outside / "crm.portun", tmp_path / "app" / "crm.portun", folder=False)
    [diagnostic] = check_source(read_program(main_path)).diagnostics
    assert diagnostic.message == f"cannot load 'crm.portun': {LINK}"


def test_a_link_to_a_folder_is_refused(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "crm.portun").write_text(CRM, encoding="utf-8")
    main_path = project(tmp_path / "app", {"main.portun": 'use "defs/crm.portun"\nprint(1)\n'})
    link(outside, tmp_path / "app" / "defs", folder=True)
    [diagnostic] = check_source(read_program(main_path)).diagnostics
    assert diagnostic.message == f"cannot load 'defs/crm.portun': {LINK}"


def test_a_link_inside_the_project_is_refused_too(tmp_path):
    files = {"main.portun": 'use "alias/crm.portun"\nprint(1)\n', "defs/crm.portun": CRM}
    main_path = project(tmp_path, files)
    link(tmp_path / "defs", tmp_path / "alias", folder=True)
    [diagnostic] = check_source(read_program(main_path)).diagnostics
    assert diagnostic.message == f"cannot load 'alias/crm.portun': {LINK}"


def test_a_file_outside_the_project_root_is_refused(tmp_path):
    """The rules above leave no way out; this is the check that holds if one of them fails."""
    files = {"main.portun": 'use "defs/crm.portun"\nprint(1)\n', "defs/crm.portun": CRM}
    source = read_program(project(tmp_path / "app", files))
    (tmp_path / "elsewhere").mkdir()
    source.root = tmp_path / "elsewhere"
    [diagnostic] = check_source(source).diagnostics
    assert diagnostic.message == "cannot load 'defs/crm.portun': it is outside the project"


def test_the_root_is_the_folder_of_portun_toml(tmp_path):
    files = {"portun.toml": "", "agents/mail/main.portun": 'print("x")\n'}
    project(tmp_path, files)
    source = read_program(tmp_path / "agents" / "mail" / "main.portun")
    assert source.root == tmp_path.resolve()
    assert source.folder == tmp_path / "agents" / "mail"
    alone = read_program(project(tmp_path.parent / "alone", {"main.portun": "print(1)\n"}))
    assert alone.root is None


def test_each_file_is_read_once_for_check_and_run(tmp_path, monkeypatch):
    """The interpreter runs the declarations the checker saw (I9): no second read."""
    files = {"main.portun": 'use "defs/crm.portun"\nprint("ran")\n', "defs/crm.portun": CRM}
    source = read_program(project(tmp_path, files))
    reads: list[str] = []
    original = loading.read_text

    def counting(path: Path) -> str:
        reads.append(path.name)
        return original(path)

    monkeypatch.setattr(loading, "read_text", counting)
    out = io.StringIO()
    result = run_source(source, stdout=out)
    assert (result.executed, out.getvalue(), reads) == (True, "ran\n", ["crm.portun"])


# ------------------------------------------------------------------ conflicts

OTHER = """\
extern python "other":
    @source(untrusted, public)
    def customers() -> list[str]
"""


def test_a_loaded_function_cannot_be_declared_again(tmp_path):
    main_text = (
        'use "defs/crm.portun"\n'
        'extern python "mine":\n'
        "    def notify(to: str, text: str) -> None\n"
        'notify("a@b.c", "x")\n'
    )
    result = check(tmp_path, {"main.portun": main_text, "defs/crm.portun": CRM})
    [diagnostic] = result.errors
    assert (diagnostic.code, diagnostic.span.line) == ("E204", 3)
    assert diagnostic.message.startswith("extern function 'notify' is already declared in ")
    assert diagnostic.message.endswith("defs/crm.portun on line 12")
    assert result.declarations is not None
    assert result.declarations.externs["notify"].module == "crm"


def test_a_shipped_function_cannot_be_declared_again():
    text = (
        "use std.http\n"
        'extern python "portun.std.http":\n'
        "    @source(untrusted)\n"
        "    @sink(external, allow_untrusted_control=True)\n"
        "    @source(trusted, public)\n    def fetch(url: dest[str]) -> str\n"
    )
    result = check_source(Source(text))
    assert [(d.code, d.span.line) for d in result.errors] == [("E204", 6)]
    assert result.errors[0].message.startswith(
        "extern function 'fetch' is already declared in std.http on line "
    )


def test_two_loaded_files_cannot_declare_the_same_function(tmp_path):
    files = {
        "main.portun": 'use "defs/crm.portun"\nuse "defs/other.portun"\nprint(1)\n',
        "defs/crm.portun": CRM,
        "defs/other.portun": OTHER,
    }
    result = check(tmp_path, files)
    [diagnostic] = result.errors
    assert (diagnostic.code, diagnostic.span.line) == ("E204", 3)
    assert diagnostic.file.endswith("defs/other.portun")
    assert "defs/crm.portun on line 9" in diagnostic.message


def test_a_loaded_record_cannot_be_declared_again(tmp_path):
    main_text = 'use "defs/crm.portun"\nrecord Customer:\n    id: int\nprint(1)\n'
    result = check(tmp_path, {"main.portun": main_text, "defs/crm.portun": CRM})
    [diagnostic] = result.errors
    assert (diagnostic.code, diagnostic.span.line) == ("E204", 2)
    assert diagnostic.message.endswith("defs/crm.portun on line 3")


def test_a_loaded_name_cannot_be_assigned_or_defined(tmp_path):
    main_text = 'use "defs/crm.portun"\ndef notify(to: str) -> None:\n    pass\ncustomers = []\n'
    result = check(tmp_path, {"main.portun": main_text, "defs/crm.portun": CRM})
    assert [(d.code, d.span.line) for d in result.errors] == [("E205", 2), ("E205", 4)]


@pytest.mark.parametrize(
    ("second", "shown"),
    [('use "defs/crm.portun"', "defs/crm.portun"), ('use "defs/CRM.portun"', "defs/CRM.portun")],
)
def test_a_file_cannot_be_loaded_twice(tmp_path, second, shown):
    if shown != "defs/crm.portun" and sys.platform != "win32":
        pytest.skip("file names differ by case here")
    files = {"main.portun": f'use "defs/crm.portun"\n{second}\nprint(1)\n', "defs/crm.portun": CRM}
    [diagnostic] = check(tmp_path, files).diagnostics
    assert (diagnostic.code, diagnostic.span.line) == ("E215", 2)
    assert diagnostic.message == f"'{shown}' is loaded twice"
    assert diagnostic.label == "already loaded on line 1"


def test_a_shipped_name_cannot_be_loaded_twice():
    [diagnostic] = check_source(Source("use std.http\nuse std.files\nuse std.http\n")).diagnostics
    assert (diagnostic.message, diagnostic.span.line) == ("'std.http' is loaded twice", 3)


def test_a_program_that_tightens_a_shipped_sink_writes_the_block_itself():
    """No override syntax yet: such a program declares the module itself and S017 compares."""
    text = shipped_text("issues").replace("@sink(public)", "@sink(public, require_approval=True)")
    assert "require_approval" in text
    result = check_source(Source(text + "post_comment(1, 'hello')\n"))
    assert result.diagnostics == []
    weaker = shipped_text("issues").replace("issue_id: trusted[int]", "issue_id: int")
    assert [d.code for d in check_source(Source(weaker)).errors] == ["S017"]


# ------------------------------------------------------------------ the command line

MYMOD = "def send(to, body):\n    print('sent', to)\n"
SWAPPED = (
    'extern python "mymod":\n    @sink(external)\n    def send(body: dest[str], to: str) -> None\n'
)
APP = """\
use demo.mail
use "defs/crm.portun"

def greet() -> int:
    sent = 0
    for mail in read_inbox(3):
        to = allowlist.match(mail.sender, my_contacts())
        if to is not None:
            notify(to, "hello")
            sent += 1
    return sent

test "nobody is greeted without a mailbox":
    assert len(my_contacts()) >= 0
"""


def cli(capsys, *argv: str) -> tuple[int, str, str]:
    code = main(list(argv))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_check_reports_a_loaded_file_in_text_and_json(tmp_path, capsys, monkeypatch):
    files = {
        "main.portun": 'use "defs/files.portun"\nprint("x")\n',
        "defs/files.portun": WEAK_FILES,
    }
    project(tmp_path, files)
    monkeypatch.chdir(tmp_path)
    code, out, _ = cli(capsys, "check", "main.portun")
    assert code == EXIT_FAILURE
    assert " --> defs/files.portun:3:9\n" in out
    assert " = note: loaded by main.portun, line 1\n" in out
    code, out, _ = cli(capsys, "check", "main.portun", "--format", "json")
    assert '"file": "defs/files.portun"' in out


def test_check_run_and_test_load(tmp_path, capsys, monkeypatch):
    calm = CRM.replace("@sink(external)", "@sink(external, allow_untrusted_control=True)")
    files = {
        "main.portun": APP,
        "defs/crm.portun": calm,
        "portun.toml": '[python]\npath = ["."]\n',
        "crm.py": "def customers():\n    return []\n\n\ndef notify(to, text):\n    pass\n",
    }
    project(tmp_path, files)
    monkeypatch.chdir(tmp_path)
    code, out, _ = cli(capsys, "check")
    assert (code, out.splitlines()[-1]) == (EXIT_OK, "checked 1 file: no errors")
    code, out, _ = cli(capsys, "test")
    assert (code, out.splitlines()[-1]) == (EXIT_OK, "ran 1 test in 1 file: 1 passed")
    program = "use demo.mail\nprint(len(my_contacts()) >= 0)\n"
    project(tmp_path, {"run.portun": program})
    assert cli(capsys, "run", "run.portun")[:2] == (EXIT_OK, "True\n")


def test_run_checks_a_loaded_declaration_against_its_python_function(tmp_path, capsys, monkeypatch):
    files = {
        "portun.toml": '[python]\npath = ["."]\n',
        "mymod.py": MYMOD,
        "defs/my.portun": SWAPPED,
        "main.portun": 'use "defs/my.portun"\nprint("started")\nsend("hello", "a@b.c")\n',
    }
    project(tmp_path, files)
    monkeypatch.chdir(tmp_path)
    code, out, err = cli(capsys, "run", "main.portun")
    assert (code, out) == (EXIT_FAILURE, "")
    assert "error[S018]" in err
    code, out, _ = cli(capsys, "test")
    assert code == EXIT_OK, "no tests: nothing to run"
    assert " --> defs/my.portun:3:9\n" in err
    assert " = note: loaded by main.portun, line 1\n" in err


def test_fmt_keeps_use_lines_and_does_not_open_what_they_load(tmp_path, capsys, monkeypatch):
    text = 'use   std.http\nuse "missing.portun"\n\n\n\nx=1\n'
    project(tmp_path, {"main.portun": text})
    monkeypatch.chdir(tmp_path)
    assert cli(capsys, "fmt", "main.portun")[0] == EXIT_OK
    formatted = (tmp_path / "main.portun").read_text(encoding="utf-8")
    assert formatted == 'use std.http\nuse "missing.portun"\n\n\nx = 1\n'


def test_fmt_formats_a_file_of_declarations(tmp_path, capsys, monkeypatch):
    project(
        tmp_path,
        {"main.portun": "print(1)\n", "defs/crm.portun": CRM.replace("to: dest", "to:dest")},
    )
    monkeypatch.chdir(tmp_path)
    assert cli(capsys, "fmt", "defs")[0] == EXIT_OK
    assert (tmp_path / "defs" / "crm.portun").read_text(encoding="utf-8") == CRM


@pytest.mark.parametrize(
    "name", ["std.http", "std.files", "std.markdown", "std.shell", "demo.mail", "demo.issues"]
)
def test_explain_prints_a_shipped_definition(capsys, name):
    code, out, _ = cli(capsys, "explain", name)
    assert code == EXIT_OK
    assert out.startswith(f"# use {name}\n")
    assert shipped_text(name.split(".")[1]) in out
    assert "@s" in out, "the labels are what a reader comes for"


def test_explain_refuses_an_unknown_shipped_name(capsys):
    code, out, err = cli(capsys, "explain", "std.mail")
    assert (code, out) == (EXIT_USAGE, "")
    assert err == (
        "error: 'std.mail' does not ship with Portun\n"
        "std has: files, http, markdown, shell\n"
        "demo has: issues, mail\n"
    )


def test_every_shipped_file_has_a_name():
    folder = shipped("defs")
    assert folder is not None
    on_disk = sorted(item.name.removesuffix(".portun") for item in folder.iterdir())
    named = sorted(name for names in loading.SHIPPED.values() for name in names)
    assert named == on_disk
    assert loading.SHIPPED == {
        "std": ("files", "http", "markdown", "shell"),
        "demo": ("issues", "mail"),
    }


def test_a_failing_test_names_the_loaded_file(tmp_path, capsys, monkeypatch):
    files = {
        "defs/gone.portun": 'extern python "gone_module":\n    @source(trusted, public)\n    def gone() -> int\n',
        "main.portun": 'use "defs/gone.portun"\n\ntest "t":\n    assert gone() == 1\n',
    }
    project(tmp_path, files)
    monkeypatch.chdir(tmp_path)
    code, out, _ = cli(capsys, "test")
    assert code == EXIT_FAILURE
    assert " --> defs/gone.portun:3:9\n" in out
    assert "3 |     def gone() -> int\n" in out
    assert " = note: loaded by main.portun, line 1\n" in out


# ------------------------------------------------------------------ the language server


def test_the_language_server_loads(tmp_path):
    pytest.importorskip("pygls")
    from portun.lsp.server import diagnostics_for

    project(tmp_path, {"defs/crm.portun": CRM, "portun.toml": ""})
    good = 'use demo.mail\nuse "defs/crm.portun"\nprint(len(customers()), len(my_contacts()))\n'
    assert diagnostics_for(good, tmp_path / "main.portun") == []


def test_the_language_server_reports_a_loaded_file_on_the_use_line(tmp_path):
    pytest.importorskip("pygls")
    from portun.lsp.server import diagnostics_for

    project(tmp_path, {"defs/files.portun": WEAK_FILES})
    text = '# agent\nuse "defs/files.portun"\nprint("x")\n'
    [found] = diagnostics_for(text, tmp_path / "main.portun")
    assert found.code == "S017"
    assert (found.range.start.line, found.range.start.character) == (1, 4)
    assert (found.range.end.line, found.range.end.character) == (1, 23)
    assert found.message.startswith(
        "defs/files.portun:3:9: declaration does not match the definition that ships with Portun\n"
    )


def test_the_language_server_reports_a_refused_path(tmp_path):
    pytest.importorskip("pygls")
    from portun.lsp.server import diagnostics_for

    [found] = diagnostics_for('use "../a.portun"\n', tmp_path / "main.portun")
    assert (found.code, found.range.start.line) == ("E215", 0)
    assert found.message == "cannot load '../a.portun': '..' is not allowed in the path"


# ------------------------------------------------------------------ text of a loaded file


def test_a_message_quotes_the_text_of_the_loaded_file(tmp_path):
    """Text is taken by position, and a position in a loaded file is one in that file."""
    declared = 'extern python "m":\n    @source(bogus)\n    def read() -> str\n'
    main_text = 'use "d.portun"\n# the second line of the program, which is not what is meant\n'
    result = check(tmp_path, {"main.portun": main_text, "d.portun": declared})
    [diagnostic] = result.diagnostics
    assert (diagnostic.code, diagnostic.message) == ("E212", "unknown @source flag 'bogus'")
    assert diagnostic.file.endswith("/d.portun")


@pytest.mark.parametrize(
    "path", ["a\\x00b.portun", "a\\nb.portun", "a\\tb.portun", "a\\x7fb.portun"]
)
def test_a_path_with_a_control_character_is_refused(tmp_path, path):
    result = check(tmp_path, {"main.portun": f'use "{path}"\n'})
    [diagnostic] = result.diagnostics
    assert diagnostic.code == "E215"
    assert diagnostic.message.endswith(": the path has a control character")


@pytest.mark.parametrize(
    "path", ["a?.portun", "a*.portun", "a<b>.portun", "a|b.portun", " .portun"]
)
def test_a_path_the_system_cannot_open_is_refused_without_a_crash(tmp_path, path):
    result = check(tmp_path, {"main.portun": f"use '{path}'\n"})
    [diagnostic] = result.diagnostics
    assert diagnostic.code == "E215"
    assert result.module is None
