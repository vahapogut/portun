"""S019: a standard library function whose effect is known is declared with it (ADR-0075).

A declaration says what a Python function does, and Portun believes it. For the standard
library it does not have to: what ``subprocess.getoutput`` does is known. Before this check

    extern python "subprocess":
        def getoutput(cmd: str) -> str

was accepted and run: text from a mail was executed as a command, no sink was checked and the
audit log had no call. The must-reject programs come first.

The table catches a mistake and a shortcut. It is not a guarantee: a function of the
developer's own that calls ``subprocess`` is whatever its declaration says, and the last
tests of this file pin that down as the known limit."""

from __future__ import annotations

import importlib
import io
import json
import os
import sys
from pathlib import Path

import pytest

from portun import effects
from portun.cli import EXIT_FAILURE, main
from portun.driver import check_source, run_source
from portun.errors import PortunSecurityError
from portun.runtime.context import Services
from portun.runtime.python_bridge import PythonExterns
from portun.source import Source

from ..bridge.conftest import PYLIB

TITLE = "declaration says less than the standard library function does"
MORE = "a declaration may ask for more than this, never for less"
NOT_A_GUARANTEE = (
    "this check catches a mistake, it is not a guarantee: a function of your own that calls "
    "this one is whatever its declaration says"
)
LABELS = "    @source(untrusted, private)\n"


def declared(module: str, body: str) -> str:
    return f'extern python "{module}":\n{body}'


def diagnostics(text: str):
    return check_source(Source(text, path="main.portun")).diagnostics


def one(text: str):
    found = diagnostics(text)
    assert len(found) == 1, [(d.code, d.message, d.label) for d in found]
    assert (found[0].code, found[0].message) == ("S019", TITLE)
    return found[0]


# --------------------------------------------------------------------------- must reject

REJECTED = {
    # runs a command or code: a `dangerous` sink
    "command without a sink": (
        "subprocess",
        LABELS + "    def getoutput(cmd: str) -> str\n",
        "it must be a `dangerous` sink",
        "subprocess.getoutput runs a command or code",
    ),
    "command with a weaker sink": (
        "subprocess",
        LABELS + "    @sink(local)\n    def getoutput(cmd: trusted[str]) -> str\n",
        "it must be a `dangerous` sink, not a `local` one",
        "subprocess.getoutput runs a command or code",
    ),
    "command with a sink of another kind": (
        "subprocess",
        LABELS + "    @sink(external)\n    def getoutput(cmd: dest[str]) -> str\n",
        "it must be a `dangerous` sink, not an `external` one",
        "subprocess.getoutput runs a command or code",
    ),
    "os.system": (
        "os",
        LABELS + "    def system(command: str) -> int\n",
        "it must be a `dangerous` sink",
        "os.system runs a command or code",
    ),
    "os.exec*": (
        "os",
        "    def execv(path: str, argv: list[str])\n",
        "it must be a `dangerous` sink",
        "os.execv runs a command or code",
    ),
    "eval": (
        "builtins",
        LABELS + "    def eval(source: str) -> str\n",
        "it must be a `dangerous` sink",
        "builtins.eval runs a command or code",
    ),
    "pickle.loads": (
        "pickle",
        LABELS + "    @sink(local)\n    def loads(data: str) -> list[str]\n",
        "it must be a `dangerous` sink, not a `local` one",
        "pickle.loads runs a command or code",
    ),
    "importlib": (
        "importlib",
        LABELS + "    def import_module(name: str) -> str\n",
        "it must be a `dangerous` sink",
        "importlib.import_module runs a command or code",
    ),
    # sends data out: an `external` sink (which has its `dest[...]` parameter, E213)
    "request without a sink": (
        "urllib.request",
        "    @source(untrusted, public)\n    def urlopen(url: str) -> str\n",
        "it must be an `external` sink",
        "urllib.request.urlopen sends data out of this machine",
    ),
    "request with a weaker sink": (
        "urllib.request",
        "    @source(untrusted, public)\n    @sink(local)\n    def urlopen(url: trusted[str]) -> str\n",
        "it must be an `external` sink, not a `local` one",
        "urllib.request.urlopen sends data out of this machine",
    ),
    "request with a sink of another kind": (
        "urllib.request",
        "    @source(untrusted, public)\n    @sink(public)\n    def urlopen(url: str) -> str\n",
        "it must be an `external` sink, not a `public` one",
        "urllib.request.urlopen sends data out of this machine",
    ),
    "socket": (
        "socket",
        "    @source(untrusted, public)\n    def gethostbyname(hostname: str) -> str\n",
        "it must be an `external` sink",
        "socket.gethostbyname sends data out of this machine",
    ),
    "webbrowser": (
        "webbrowser",
        "    def open_new_tab(url: str)\n",
        "it must be an `external` sink",
        "webbrowser.open_new_tab sends data out of this machine",
    ),
    # writes, moves or deletes files: a `local` sink with trusted paths
    "delete without a sink": (
        "shutil",
        "    def rmtree(path: trusted[str])\n",
        "it must be a `local` sink",
        "shutil.rmtree writes, moves or deletes files",
    ),
    "delete with a sink of another kind": (
        "shutil",
        "    @sink(public)\n    def rmtree(path: str)\n",
        "it must be a `local` sink, not a `public` one",
        "shutil.rmtree writes, moves or deletes files",
    ),
    "delete with a path that need not be trusted": (
        "shutil",
        "    @sink(local)\n    def rmtree(path: str)\n",
        "parameter `path` must be `trusted[...]`",
        "shutil.rmtree writes, moves or deletes files",
    ),
    "os.remove": (
        "os",
        "    @sink(local)\n    def remove(path: str)\n",
        "parameter `path` must be `trusted[...]`",
        "os.remove writes, moves or deletes files",
    ),
    "os.rename, one path of two": (
        "os",
        "    @sink(local)\n    def rename(src: trusted[str], dst: str)\n",
        "parameter `dst` must be `trusted[...]`",
        "os.rename writes, moves or deletes files",
    ),
    "open": (
        "builtins",
        LABELS + "    def open(file: str) -> str\n",
        "it must be a `local` sink",
        "builtins.open writes, moves or deletes files",
    ),
    "tempfile": (
        "tempfile",
        "    @source(trusted, private)\n    def mkdtemp() -> str\n",
        "it must be a `local` sink",
        "tempfile.mkdtemp writes, moves or deletes files",
    ),
    # changes the process: a `dangerous` sink
    "chdir": (
        "os",
        "    @sink(local)\n    def chdir(path: trusted[str])\n",
        "it must be a `dangerous` sink, not a `local` one",
        "os.chdir changes the running process",
    ),
    "kill": (
        "os",
        "    def kill(pid: int, sig: int)\n",
        "it must be a `dangerous` sink",
        "os.kill changes the running process",
    ),
    "sys.exit": (
        "sys",
        "    def exit(status: int)\n",
        "it must be a `dangerous` sink",
        "sys.exit changes the running process",
    ),
    "signal": (
        "signal",
        "    def raise_signal(signalnum: int)\n",
        "it must be a `dangerous` sink",
        "signal.raise_signal changes the running process",
    ),
    # results
    "command output declared trusted": (
        "subprocess",
        "    @source(trusted, private)\n    @sink(dangerous)\n    def getoutput(cmd: str) -> str\n",
        "the result must be `untrusted`",
        "subprocess.getoutput runs a command or code",
    ),
    "command output declared public": (
        "subprocess",
        "    @source(untrusted, public)\n    @sink(dangerous)\n    def getoutput(cmd: str) -> str\n",
        "the result must be `private`",
        "subprocess.getoutput runs a command or code",
    ),
    "page declared trusted": (
        "urllib.request",
        "    @source(trusted, public)\n    @sink(external)\n    def urlopen(url: dest[str]) -> str\n",
        "the result must be `untrusted`",
        "urllib.request.urlopen sends data out of this machine",
    ),
    "file contents declared trusted and public": (
        "builtins",
        "    @source(trusted, public)\n    @sink(local)\n    def open(file: trusted[str]) -> str\n",
        "the result must be `untrusted` and `private`",
        "builtins.open writes, moves or deletes files",
    ),
    "environment declared public": (
        "os",
        "    @source(trusted, public)\n    def getenv(key: str) -> str\n",
        "the result must be `private`",
        "os.getenv reads the environment of the process",
    ),
    "several things at once": (
        "subprocess",
        "    @source(trusted, public)\n    def getoutput(cmd: str) -> str\n",
        "it must be a `dangerous` sink; the result must be `untrusted` and `private`",
        "subprocess.getoutput runs a command or code",
    ),
    # the same functions under the names of the modules behind `os`
    "posix.system": (
        "posix",
        LABELS + "    def system(command: str) -> int\n",
        "it must be a `dangerous` sink",
        "os.system runs a command or code",
    ),
    "nt.system": (
        "nt",
        LABELS + "    def system(command: str) -> int\n",
        "it must be a `dangerous` sink",
        "os.system runs a command or code",
    ),
    "io.open is open": (
        "io",
        LABELS + "    def open(file: str) -> str\n",
        "it must be a `local` sink",
        "io.open writes, moves or deletes files",
    ),
    # A function the table does not know, in a module it knows: refused until someone has
    # looked at it, not accepted.
    "a function of a later Python version": (
        "subprocess",
        LABELS + "    def run_in_a_new_way(cmd: str) -> str\n",
        "it must be a `dangerous` sink",
        "subprocess.run_in_a_new_way runs a command or code",
    ),
    "an os function nobody has looked at": (
        "os",
        "    def something_new(x: int)\n",
        "it must be a `dangerous` sink",
        "os.something_new is not on the list of `os` functions without effects",
    ),
}


@pytest.mark.parametrize("name", REJECTED)
def test_a_declaration_with_less_is_rejected(name):
    module, body, label, why = REJECTED[name]
    diagnostic = one(declared(module, body))
    assert diagnostic.label == label
    assert diagnostic.help == [why, MORE, NOT_A_GUARANTEE]
    line = body.count("\n") + 1
    assert (diagnostic.span.line, diagnostic.span.col) == (line, 9)


CLASSES = [
    ("smtplib", "SMTP"),
    ("smtplib", "SMTP_SSL"),
    ("socket", "socket"),
    ("subprocess", "Popen"),
    ("http.client", "HTTPSConnection"),
    ("ftplib", "FTP"),
    ("pathlib", "Path"),
    ("tempfile", "TemporaryDirectory"),
    ("ctypes", "CDLL"),
]


@pytest.mark.parametrize(("module", "name"), CLASSES)
def test_a_listed_class_cannot_be_declared_as_a_function(module, name):
    """Its methods would be called through a handle, where no sink is declared. No sink on
    the declaration helps: making the object is not the effect."""
    for sink in ("", "    @sink(dangerous)\n"):
        text = declared(module, f"    @source(untrusted, private)\n{sink}    def {name}() -> str\n")
        diagnostic = one(text)
        assert diagnostic.label == (
            f"`{module}.{name}` is a class: its methods would be called without a sink"
        )
        assert diagnostic.help == [
            "write a Python function that does the one thing you need, and declare that "
            "function with its sink",
            NOT_A_GUARANTEE,
        ]


def test_the_program_of_the_adr_is_rejected():
    text = (
        "use demo.mail\n"
        'extern python "subprocess":\n'
        "    @source(untrusted, private)\n"
        "    def getoutput(cmd: str) -> str\n\n"
        "for mail in read_inbox(1):\n"
        '    print(getoutput("echo " + mail.subject))\n'
    )
    assert [d.code for d in diagnostics(text)] == ["S019"]


def test_with_its_sink_the_call_is_checked_like_any_dangerous_sink():
    """The purpose: once the function is a sink, I1 and I3 apply to the call."""
    text = (
        "use demo.mail\n"
        'extern python "subprocess":\n'
        "    @source(untrusted, private)\n    @sink(dangerous)\n"
        "    def getoutput(cmd: str) -> str\n\n"
        "for mail in read_inbox(1):\n"
        '    print(getoutput("echo " + mail.subject))\n'
    )
    assert sorted(d.code for d in diagnostics(text)) == ["S001", "S003"]


def test_every_declaration_of_a_block_is_reported():
    text = declared(
        "os",
        LABELS + "    def system(command: str) -> int\n"
        "    @source(trusted, private)\n    def getcwd() -> str\n"
        "    def remove(path: str)\n",
    )
    assert [(d.code, d.span.line) for d in diagnostics(text)] == [("S019", 3), ("S019", 6)]


def test_a_loaded_file_is_held_to_the_same_rule(tmp_path):
    from portun.loading import read_program

    (tmp_path / "d.portun").write_text(
        declared("os", LABELS + "    def system(command: str) -> int\n"), encoding="utf-8"
    )
    (tmp_path / "main.portun").write_text('use "d.portun"\nprint(1)\n', encoding="utf-8")
    (diagnostic,) = check_source(read_program(tmp_path / "main.portun")).diagnostics
    assert diagnostic.code == "S019"
    assert diagnostic.file.endswith("d.portun")


def test_portun_check_prints_it_and_json_has_the_code(tmp_path, capsys):
    path = tmp_path / "main.portun"
    path.write_text(declared("os", LABELS + "    def system(command: str) -> int\n"), "utf-8")
    assert main(["check", str(path)]) == EXIT_FAILURE
    out = capsys.readouterr().out
    assert f"error[S019]: {TITLE}\n" in out
    assert "  |         ^^^^^^ it must be a `dangerous` sink\n" in out
    assert f"  = help: {NOT_A_GUARANTEE}\n" in out
    assert main(["check", "--format", "json", str(path)]) == EXIT_FAILURE
    (item,) = json.loads(capsys.readouterr().out)
    assert item["code"] == "S019"


# --------------------------------------------------------------------------- must accept

ACCEPTED = {
    "command as a dangerous sink": (
        "subprocess",
        "    @source(untrusted, private)\n    @sink(dangerous)\n    def getoutput(cmd: str) -> str\n",
    ),
    "request as an external sink": (
        "urllib.request",
        "    @source(untrusted, public)\n    @sink(external)\n    def urlopen(url: dest[str]) -> str\n",
    ),
    "request with a private result: more than asked": (
        "urllib.request",
        "    @source(untrusted, private)\n    @sink(external)\n"
        "    def urlopen(url: dest[str]) -> str\n",
    ),
    "request as a dangerous sink: more than asked": (
        "urllib.request",
        "    @source(untrusted, public)\n    @sink(dangerous)\n    def urlopen(url: str) -> str\n",
    ),
    "delete as a local sink": ("shutil", "    @sink(local)\n    def rmtree(path: trusted[str])\n"),
    "delete as a dangerous sink": ("shutil", "    @sink(dangerous)\n    def rmtree(path: str)\n"),
    "os.remove": ("os", "    @sink(local)\n    def remove(path: trusted[str])\n"),
    "os.rename": (
        "os",
        "    @sink(local)\n    def rename(src: trusted[str], dst: trusted[str])\n",
    ),
    "open": (
        "builtins",
        "    @source(untrusted, private)\n    @sink(local)\n"
        '    def open(file: trusted[str], mode: str = "r") -> str\n',
    ),
    "a result that is thrown away needs no label": (
        "os",
        "    @sink(dangerous)\n    def system(command: str)\n",
    ),
    "chdir": ("os", "    @sink(dangerous)\n    def chdir(path: str)\n"),
    "sys.exit": ("sys", "    @sink(dangerous)\n    def exit(status: int)\n"),
    "the environment is private and trusted": (
        "os",
        "    @source(trusted, private)\n    def getenv(key: str) -> str\n",
    ),
    # functions without effects
    "os.getcwd": ("os", "    @source(trusted, private)\n    def getcwd() -> str\n"),
    "os.listdir": (
        "os",
        "    @source(untrusted, private)\n    def listdir(path: str) -> list[str]\n",
    ),
    "os.path": ("os.path", "    @source(trusted, public)\n    def basename(p: str) -> str\n"),
    "posixpath": ("posixpath", "    @source(trusted, public)\n    def basename(p: str) -> str\n"),
    "shutil.which": (
        "shutil",
        "    @source(trusted, private)\n    def which(cmd: str) -> str\n",
    ),
    "shutil.disk_usage": (
        "shutil",
        "    @source(trusted, private)\n    def disk_usage(path: str) -> list[int]\n",
    ),
    "urllib.parse": (
        "urllib.parse",
        "    @source(trusted, public)\n    def quote(string: str) -> str\n",
    ),
    "pickle.dumps": ("pickle", "    @source(trusted, public)\n    def dumps(obj: str) -> str\n"),
    "sys, other than exit": (
        "sys",
        "    @source(trusted, public)\n    def getrecursionlimit() -> int\n",
    ),
    # modules the table does not name
    "math": ("math", "    @source(trusted, public)\n    def sqrt(x: float) -> float\n"),
    "fnmatch": (
        "fnmatch",
        "    @source(trusted, public)\n    def fnmatch(name: str, pat: str) -> bool\n",
    ),
    "a module of your own": ("crm", "    @source(trusted, public)\n    def system() -> str\n"),
    "a module of your own named like a part": (
        "my.subprocess",
        "    @source(trusted, public)\n    def getoutput(cmd: str) -> str\n",
    ),
}


@pytest.mark.parametrize("name", ACCEPTED)
def test_a_declaration_with_its_sink_and_a_function_without_effects_are_accepted(name):
    module, body = ACCEPTED[name]
    assert diagnostics(declared(module, body)) == []


def test_the_shipped_definitions_and_the_examples_are_not_affected():
    for name in ("std.files", "std.http", "std.shell", "demo.mail", "demo.issues"):
        assert diagnostics(f"use {name}\n") == []


# --------------------------------------------------------------------------- the table


def test_every_name_in_the_table_exists_in_this_python():
    """A name that is misspelled, or that Python has removed, protects nothing. Names of
    another platform are skipped where they do not exist; the table says which they are."""
    missing = []
    for module, name, optional in effects.named():
        try:
            loaded = importlib.import_module(module)
        except ImportError:
            if not optional:
                missing.append(module)
            continue
        if not hasattr(loaded, name) and not optional:
            missing.append(f"{module}.{name}")
    assert missing == []


def test_the_table_names_every_row_of_the_adr():
    need = {
        (m, n): effects.rule(m, n)
        for m, n in [
            ("subprocess", "getoutput"),
            ("os", "system"),
            ("os", "popen"),
            ("os", "execv"),
            ("os", "spawnv"),
            ("os", "startfile"),
            ("pty", "spawn"),
            ("runpy", "run_path"),
            ("importlib", "import_module"),
            ("builtins", "eval"),
            ("builtins", "exec"),
            ("ctypes", "string_at"),
            ("pickle", "load"),
            ("pickle", "loads"),
            ("marshal", "load"),
            ("marshal", "loads"),
            ("shelve", "open"),
        ]
    }
    assert {r.sink for r in need.values()} == {"dangerous"}
    out = [
        ("urllib.request", "urlopen"),
        ("http.client", "parse_headers"),
        ("smtplib", "anything"),
        ("ftplib", "anything"),
        ("poplib", "anything"),
        ("imaplib", "anything"),
        ("socket", "create_connection"),
        ("ssl", "get_server_certificate"),
        ("xmlrpc.client", "anything"),
        ("webbrowser", "open"),
    ]
    assert {effects.rule(m, n).sink for m, n in out} == {"external"}
    files = [
        ("shutil", "copy"),
        ("os", "remove"),
        ("os", "unlink"),
        ("os", "rename"),
        ("os", "replace"),
        ("os", "rmdir"),
        ("os", "removedirs"),
        ("os", "mkdir"),
        ("os", "makedirs"),
        ("os", "chmod"),
        ("os", "chown"),
        ("os", "link"),
        ("os", "symlink"),
        ("os", "truncate"),
        ("os", "write"),
        ("tempfile", "mkstemp"),
        ("builtins", "open"),
    ]
    assert {effects.rule(m, n).sink for m, n in files} == {"local"}
    process = [
        ("os", "putenv"),
        ("os", "unsetenv"),
        ("os", "chdir"),
        ("os", "kill"),
        ("os", "abort"),
        ("os", "_exit"),
        ("sys", "exit"),
        ("signal", "signal"),
    ]
    assert {effects.rule(m, n).sink for m, n in process} == {"dangerous"}
    for module, name in [
        ("os.path", "join"),
        ("os", "getcwd"),
        ("os", "listdir"),
        ("shutil", "which"),
        ("shutil", "disk_usage"),
        ("urllib.parse", "quote"),
        ("math", "sqrt"),
        ("json", "loads"),
    ]:
        assert effects.rule(module, name) is None, (module, name)


def test_the_results_of_the_adr():
    assert (effects.rule("urllib.request", "urlopen").untrusted,) == (True,)
    for module, name in [
        ("subprocess", "getoutput"),
        ("subprocess", "check_output"),
        ("os", "popen"),
        ("builtins", "open"),
    ]:
        found = effects.rule(module, name)
        assert (found.untrusted, found.private) == (True, True), (module, name)
    env = effects.rule("os", "getenv")
    assert (env.sink, env.untrusted, env.private) == (None, False, True)


# --------------------------------------------------------------------------- the bridge


@pytest.fixture
def reexports():
    sys.path.insert(0, str(PYLIB))
    try:
        module = importlib.import_module("reexports")
        module.CALLS.clear()
        yield module
        module.CALLS.clear()
    finally:
        sys.path.remove(str(PYLIB))


def run(text: str):
    out = io.StringIO()
    result = run_source(
        Source(text, path="main.portun"),
        stdout=out,
        services=Services(externs=PythonExterns([PYLIB])),
    )
    return result, out.getvalue()


BEHIND_ANOTHER_NAME = {
    "a command": (
        LABELS + "    def getoutput(cmd: str) -> str\n",
        "`reexports.getoutput` is `subprocess.getoutput`: it must be a `dangerous` sink",
        "subprocess.getoutput runs a command or code",
    ),
    "os.system, which is posix.system or nt.system": (
        LABELS + "    def system(command: str) -> int\n",
        "`reexports.system` is `os.system`: it must be a `dangerous` sink",
        "os.system runs a command or code",
    ),
    "a request": (
        "    @source(untrusted, public)\n    def urlopen(url: str) -> str\n",
        "`reexports.urlopen` is `urllib.request.urlopen`: it must be an `external` sink",
        "urllib.request.urlopen sends data out of this machine",
    ),
    "a delete with a weaker declaration": (
        "    @sink(local)\n    def rmtree(path: str)\n",
        "`reexports.rmtree` is `shutil.rmtree`: parameter `path` must be `trusted[...]`",
        "shutil.rmtree writes, moves or deletes files",
    ),
}


@pytest.mark.parametrize("name", BEHIND_ANOTHER_NAME)
def test_a_listed_function_under_another_name_does_not_start(reexports, name):
    """The checker compares names and imports nothing. The bridge has the object, and the
    object says what it is, whatever module handed it out."""
    body, label, why = BEHIND_ANOTHER_NAME[name]
    text = declared("reexports", body) + 'print("started")\n'
    assert check_source(Source(text, path="main.portun")).diagnostics == []
    result, stdout = run(text)
    assert stdout == ""
    assert isinstance(result.error, PortunSecurityError), result.error
    diagnostic = result.error.diagnostic
    assert (diagnostic.code, diagnostic.message) == ("S019", TITLE)
    assert diagnostic.label == label
    assert diagnostic.help == [why, MORE, NOT_A_GUARANTEE]
    assert (diagnostic.span.line, diagnostic.span.col) == (body.count("\n") + 1, 9)


def test_a_method_of_a_listed_class_does_not_start(reexports):
    text = (
        declared(
            "reexports",
            "    @sink(external)\n    def send(from_addr: str, to_addrs: dest[str], msg: str)\n",
        )
        + 'print("started")\n'
    )
    result, stdout = run(text)
    assert stdout == ""
    diagnostic = result.error.diagnostic
    assert diagnostic.code == "S019"
    assert diagnostic.label == (
        "`reexports.send` is a method of the class `smtplib.SMTP`: declare a function of "
        "your own that does the one thing you need"
    )


def test_a_re_export_with_its_sink_runs(reexports):
    text = (
        declared(
            "reexports",
            "    @source(trusted, private)\n    def getcwd() -> str\n"
            "    @source(trusted, private)\n    def which(cmd: str) -> str\n"
            "    @sink(local)\n    def rmtree(path: trusted[str], ignore_errors: trusted[bool] = False)\n",
        )
        + "print(len(getcwd()) > 0)\n"
    )
    result, stdout = run(text)
    assert result.error is None, result.error
    assert stdout == "True\n"


def test_the_platform_module_of_os_is_refused_by_name_and_by_object():
    """`posix.system` and `nt.system` are `os.system`: the same object under the module that
    defines it. Run without the checker, the bridge still refuses it."""
    from portun.testing import run_program

    module = "nt" if os.name == "nt" else "posix"
    text = declared(module, LABELS + "    def system(command: str) -> int\n") + 'print("go")\n'
    assert [d.code for d in diagnostics(text)] == ["S019"]
    outcome = run_program(text, check=False, world=PythonExterns([]))
    assert outcome.stdout == ""
    assert outcome.result.error.diagnostic.code == "S019"


# --------------------------------------------------------------------------- the known limit


def test_a_wrapper_of_your_own_is_whatever_its_declaration_says(reexports):
    """Not a guarantee. `reexports.wrapped` could call `subprocess.getoutput`; the table does
    not look inside a function, and the author of the program's Python modules is trusted
    (threat model). The rule removes the mistake and the shortcut, not the ability to
    declare one's own code wrongly. If this ever fails, the documentation must change."""
    text = (
        declared("reexports", "    @source(trusted, public)\n    def wrapped(cmd: str) -> str\n")
        + 'print(wrapped("x"))\n'
    )
    result, stdout = run(text)
    assert result.error is None
    assert (stdout, reexports.CALLS) == ("wrapped\n", ["x"])


def test_every_parameter_of_a_whole_module_entry_is_trusted():
    """`shutil` is listed as a whole, and the table does not know which parameter of each
    function is a path. So all of them are: fail closed."""
    text = declared(
        "shutil",
        "    @sink(local)\n    def rmtree(path: trusted[str], ignore_errors: bool = False)\n",
    )
    assert one(text).label == "parameter `ignore_errors` must be `trusted[...]`"


@pytest.mark.parametrize("version", ["this"])
def test_an_unlisted_class_of_a_listed_module_is_refused_by_the_bridge(reexports, version):
    """The checker goes by the names in the table. The bridge sees that the object is a
    class of a module the table lists as a whole."""
    import urllib.request

    reexports.Opener = urllib.request.HTTPCookieProcessor
    try:
        text = declared(
            "reexports",
            "    @source(untrusted, public)\n    @sink(external)\n"
            "    def Opener(cookiejar: dest[str]) -> str\n",
        )
        result, stdout = run(text + 'print("started")\n')
    finally:
        del reexports.Opener
    assert stdout == ""
    assert result.error.diagnostic.code == "S019"
    assert result.error.diagnostic.label == (
        "`reexports.Opener` is `urllib.request.HTTPCookieProcessor`: "
        "`urllib.request.HTTPCookieProcessor` is a class: its methods would be called "
        "without a sink"
    )


# --------------------------------------------------------------------------- more that runs code

RUNS_CODE = [
    ("timeit", "timeit"),
    ("timeit", "repeat"),
    ("cProfile", "run"),
    ("cProfile", "runctx"),
    ("profile", "run"),
    ("profile", "runctx"),
    ("pdb", "run"),
    ("pdb", "runeval"),
    ("pdb", "set_trace"),
    ("bdb", "set_trace"),
    ("trace", "main"),
    ("code", "interact"),
    ("codeop", "compile_command"),
    ("asyncio", "create_subprocess_exec"),
    ("asyncio", "create_subprocess_shell"),
    ("asyncio.subprocess", "create_subprocess_shell"),
    ("doctest", "testmod"),
    ("doctest", "testfile"),
    ("doctest", "run_docstring_examples"),
    ("doctest", "debug_src"),
    ("pydoc", "locate"),
    ("pydoc", "importfile"),
    ("pydoc", "render_doc"),
    ("pydoc", "pipepager"),
    ("site", "addsitedir"),
    ("site", "main"),
    ("logging.config", "dictConfig"),
    ("logging.config", "fileConfig"),
    ("logging.config", "listen"),
    ("pkgutil", "resolve_name"),
]


@pytest.mark.parametrize(("module", "name"), RUNS_CODE)
def test_a_function_that_runs_code_given_to_it_needs_a_dangerous_sink(module, name):
    """`timeit.timeit("...")` and `cProfile.run("...")` are `exec` under another name, the
    debugger and `code.interact` hand the process to whoever types, and the subprocess
    functions of `asyncio` start a program."""
    assert effects.rule(module, name).sink == "dangerous"
    found = one(declared(module, f"    def {name}(stmt: str)\n"))
    assert found.label == "it must be a `dangerous` sink"
    assert found.help == [f"{module}.{name} runs a command or code", MORE, NOT_A_GUARANTEE]
    assert diagnostics(declared(module, f"    @sink(dangerous)\n    def {name}(stmt: str)\n")) == []


MORE_CLASSES = [
    ("timeit", "Timer"),
    ("cProfile", "Profile"),
    ("profile", "Profile"),
    ("pdb", "Pdb"),
    ("bdb", "Bdb"),
    ("trace", "Trace"),
    ("code", "InteractiveConsole"),
    ("code", "InteractiveInterpreter"),
    ("codeop", "CommandCompiler"),
    ("zipfile", "ZipFile"),
    ("tarfile", "TarFile"),
    ("doctest", "DocTestRunner"),
    ("pydoc", "Helper"),
    ("zipimport", "zipimporter"),
    ("logging.config", "DictConfigurator"),
]


@pytest.mark.parametrize(("module", "name"), MORE_CLASSES)
def test_more_classes_that_cannot_be_declared(module, name):
    found = one(declared(module, f"    @sink(dangerous)\n    def {name}(arg: str)\n"))
    assert found.label == (
        f"`{module}.{name}` is a class: its methods would be called without a sink"
    )


def test_the_rest_of_asyncio_and_a_timer_are_left_alone():
    assert effects.rule("asyncio", "sleep") is None
    assert effects.rule("timeit", "default_timer") is None
    assert diagnostics(declared("timeit", LABELS + "    def default_timer() -> float\n")) == []


def test_an_archive_is_opened_by_a_function_of_your_own():
    """`zipfile` and `tarfile` are covered the way `smtplib` is: the work is done by methods
    of an object (`extractall` writes wherever the archive says), so neither the class nor
    the function that returns one can be declared."""
    found = one(declared("tarfile", "    @sink(local)\n    def open(name: trusted[str])\n"))
    assert found.label == (
        "`tarfile.open` returns a `tarfile.TarFile`: its methods would be called without a sink"
    )
    assert found.help[1] == NOT_A_GUARANTEE
    assert effects.rule("zipfile", "is_zipfile") is None
    assert effects.rule("tarfile", "is_tarfile") is None


READS_A_FILE = [
    ("tokenize", "open", "filename", "reads what is in a file"),
    ("linecache", "getline", "filename", "reads what is in a file"),
    ("linecache", "getlines", "filename", "reads what is in a file"),
    ("linecache", "updatecache", "filename", "reads what is in a file"),
    ("codecs", "open", "filename", "writes, moves or deletes files"),
    ("_pyio", "open", "file", "writes, moves or deletes files"),
]


@pytest.mark.parametrize(("module", "name", "path", "why"), READS_A_FILE)
def test_more_ways_to_read_a_file(module, name, path, why):
    """`open` under other names (`codecs.open` and `_pyio.open` write as well). Which file
    is read is the program's choice, as it is for `read_text`, and what comes back is as
    untrusted and private as any file."""
    wanted = effects.rule(module, name)
    assert (wanted.sink, wanted.untrusted, wanted.private) == ("local", True, True)
    found = one(declared(module, f"{LABELS}    def {name}({path}: str) -> str\n"))
    assert found.label == "it must be a `local` sink"
    assert found.help[0] == f"{effects.shown(module)}.{name} {why}"
    claim = f"    @source(trusted, public)\n    @sink(local)\n    def {name}({path}: trusted[str]) -> str\n"
    assert one(declared(module, claim)).label == "the result must be `untrusted` and `private`"
    found = one(declared(module, f"{LABELS}    @sink(local)\n    def {name}({path}: str) -> str\n"))
    assert found.label == f"parameter `{path}` must be `trusted[...]`"
    good = f"{LABELS}    @sink(local)\n    def {name}({path}: trusted[str]) -> str\n"
    assert diagnostics(declared(module, good)) == []


def test_what_only_part_of_a_module_is_listed_for():
    """`pkgutil.resolve_name` imports what it is given; the rest of `pkgutil` is not judged.
    Asking where the site packages are runs nothing."""
    assert effects.rule("pkgutil", "iter_modules") is None
    assert effects.rule("codecs", "encode") is None
    assert effects.rule("tokenize", "generate_tokens") is None
    assert effects.rule("linecache", "clearcache") is None
    assert effects.rule("site", "getsitepackages") is None
    assert effects.rule("logging", "getLogger") is None


def test_the_page_says_what_is_covered_and_what_is_not():
    page = (Path(__file__).parents[2] / "docs" / "errors" / "S019.md").read_text("utf-8")
    for name in ("timeit", "cProfile", "pdb", "asyncio.create_subprocess", "zipfile", "tarfile"):
        assert f"`{name}" in page, name
    for name in ("doctest", "pydoc", "site", "zipimport", "logging.config", "linecache"):
        assert f"`{name}`" in page, name
    for name in ("pkgutil.resolve_name", "_pyio.open", "codecs.open", "tokenize.open"):
        assert f"`{name}`" in page, name
    assert "`zipfile.ZipFile`" in page
    assert "`tarfile.open`" in page


RESPONSE = """record Response:
    reason: trusted[str]
extern python "urllib.request":
    @source(untrusted, public)
    @sink(external)
    def urlopen(url: dest[str]) -> Response
"""
WHY_FIELD = "the other party controls the response, including its fields"


@pytest.mark.parametrize(
    ("text", "path"),
    [
        (RESPONSE, "reason"),
        (
            "record Envelope:\n    inner: list[Response]\n"
            + RESPONSE.replace("-> Response", "-> Envelope"),
            "inner.reason",
        ),
        (
            'record Process:\n    stdout: trusted[str]\nextern python "subprocess":\n    @source(untrusted, private)\n    @sink(dangerous)\n    def run(args: str) -> Process\n',
            "stdout",
        ),
    ],
)
def test_untrusted_result_fields(text, path):
    diag = one(text)
    assert diag.label == f"field `{path}` of the result must not be `trusted[...]`"
    assert WHY_FIELD in diag.help


def test_reexported_response_fields(reexports):
    result, stdout = run(RESPONSE.replace("urllib.request", "reexports") + 'print("started")\n')
    assert stdout == ""
    diag = result.error.diagnostic
    assert (diag.code, diag.message, diag.label) == (
        "S019",
        TITLE,
        "`reexports.urlopen` is `urllib.request.urlopen`: field `reason` of the result must not be `trusted[...]`",
    )
    assert WHY_FIELD in diag.help
