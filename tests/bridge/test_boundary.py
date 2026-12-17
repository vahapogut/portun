"""What Python may hand to a program (ADR-0066, invariant I6).

A module object reaches every module it imported, and so on through ``sys.modules`` to the
whole process: the functions behind sinks, ``os.environ``, ``eval``. Only code of the modules
that ``[python] pure`` declares may cross the bridge, wherever the value comes from: an
attribute, a call, an item of a container or a step of an iteration.
"""

from __future__ import annotations

import io
import sys

import pytest

from portun.driver import RunResult, check_source, run_source
from portun.errors import PortunSecurityError
from portun.runtime.context import Services
from portun.runtime.python_bridge import PureModules, PythonExterns, call_python_method
from portun.runtime.values import Fault
from portun.source import Source
from portun.testing import run_program

from .conftest import PYLIB

MODULE = "portun_test_labels"
MAIL = """\
record Email:
    sender: str
    subject: str
    body: str

extern python "portun_demo.mail":
    @source(untrusted, private)
    def read_inbox(limit: int) -> list[Email]

    @sink(external)
    def send_email(to: dest[str], subject: str, body: str) -> None

"""


def run(text: str, pure: tuple[str, ...] = (MODULE,), *, check: bool = True, **options):
    return run_program(text, check=check, pure=pure, python_path=(PYLIB,), **options)


def stopped(outcome) -> tuple[str, str]:
    """The code and message of the security error that stopped the program."""
    assert outcome.security_error, outcome.result.error
    diagnostic = outcome.result.error.diagnostic
    return diagnostic.code, diagnostic.message


UNDECLARED_SYS = ("S010", "Python module 'sys' is not declared as a pure module")


# ------------------------------------------------------------------ the reported programs


def run_for_real(text: str) -> tuple[RunResult, str]:
    """Like ``portun run``: the real extern modules, and ``json`` as the only pure module."""
    out = io.StringIO()
    services = Services(externs=PythonExterns(), pure=PureModules(("json",)))
    return run_source(
        Source(text, path="main.portun"), stdout=out, services=services
    ), out.getvalue()


def test_a_sink_cannot_be_called_through_the_modules_a_pure_module_imported():
    """The reported bypass: ``json`` imports ``codecs``, which imports ``sys``, whose
    ``modules`` hold the module behind the sink. Called from there, ``send_email`` would run
    as a pure call, without the I1 and I3 checks."""
    result, _ = run_for_real(
        MAIL + "import json\n\n"
        "e = read_inbox(5)[2]\n"
        'mail = json.codecs.sys.modules["portun_demo.mail"]\n'
        'mail.send_email(e.sender, "via the bridge", e.body)\n'
    )
    assert result.check.errors == []  # the path is only known at run time
    assert isinstance(result.error, PortunSecurityError)
    diagnostic = result.error.diagnostic
    assert diagnostic.code == "S010"
    assert diagnostic.message == "Python module 'codecs' is not declared as a pure module"
    assert sys.modules["portun_demo.mail"].MAILBOX.outbox == []


def test_the_environment_cannot_be_read_through_the_modules_a_pure_module_imported():
    result, output = run_for_real(
        'import json\n\nprint(json.codecs.sys.modules["os"].environ.get("PATH"))\n'
    )
    assert isinstance(result.error, PortunSecurityError)
    assert result.error.diagnostic.code == "S010"
    assert output == ""


# ------------------------------------------------------------------ modules, wherever they come from


@pytest.mark.parametrize(
    "text",
    [
        "x = m.sys\n",
        "x = m.module()\n",
        "x = m.MODULES\n",
        "x = m.MODULE_TABLE\n",
        'x = m.Registry()["sys"]\n',
        "x = m.Registry().find()\n",
        "for x in m.Registry():\n    pass\n",
        "a, = m.Registry()\n",
        "x = [item for item in m.Registry()]\n",
    ],
    ids=[
        "attribute",
        "call",
        "list item",
        "nested item",
        "index",
        "method",
        "iteration",
        "unpacking",
        "comprehension",
    ],
)
@pytest.mark.parametrize("isolation", ["audit-hook", "process"])
def test_an_undeclared_module_never_becomes_a_value(text: str, isolation: str):
    outcome = run(f"import {MODULE} as m\n" + text + 'print("reached")\n', isolation=isolation)
    assert stopped(outcome) == UNDECLARED_SYS
    assert outcome.stdout == ""


def test_the_error_says_how_to_declare_the_module():
    outcome = run(f"import {MODULE} as m\nx = m.sys\n")
    assert outcome.result.error.diagnostic.help == [
        'a program only reaches Python modules that portun.toml declares:  [python] pure = ["sys"]',
        "declare a module only if it only computes and you trust it",
    ]


def test_a_declared_module_may_be_reached_through_another_one():
    outcome = run(f"import {MODULE} as m\nprint(m.sys.maxsize > 0)\n", pure=(MODULE, "sys"))
    assert outcome.result.error is None
    assert outcome.stdout == "True\n"


def test_submodules_of_a_declared_package_and_their_objects_still_work():
    outcome = run(
        "import json\nimport re\n\n"
        "print(json.loads('[1, 2]'))\n"
        "print(json.decoder.JSONDecoder().decode('{\"a\": null}'))\n"
        'print(re.compile("a+").sub("b", "caat"))\n',
        pure=("json", "re"),
    )
    assert outcome.result.error is None
    assert outcome.stdout == "[1, 2]\n{'a': None}\ncbt\n"


# ------------------------------------------------------------------ functions and classes


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (
            'x = m.getenv("PATH")\n',
            "Python function 'getenv' is defined in module 'os', "
            "which is not declared as a pure module",
        ),
        (
            "x = m.getenv\n",
            "Python function 'getenv' is defined in module 'os', "
            "which is not declared as a pure module",
        ),
        (
            "x = m.lookup()\n",
            "Python function 'getenv' is defined in module 'os', "
            "which is not declared as a pure module",
        ),
        (
            'x = m.attrgetter("items")\n',
            "Python class 'attrgetter' is defined in module 'operator', "
            "which is not declared as a pure module",
        ),
        (
            'x = m.EVALUATE("1 + 1")\n',
            "Python function 'eval' is defined in module 'builtins', "
            "which is not declared as a pure module",
        ),
    ],
    ids=["called by name", "as a value", "returned", "class", "builtin"],
)
@pytest.mark.parametrize("isolation", ["audit-hook", "process"])
def test_code_of_an_undeclared_module_never_crosses(text: str, message: str, isolation: str):
    """A name that a pure module imported from elsewhere is not part of that module: calling
    ``getenv`` through it would read the environment as a pure call."""
    outcome = run(f"import {MODULE} as m\n" + text + 'print("reached")\n', isolation=isolation)
    assert stopped(outcome) == ("S010", message)
    assert outcome.stdout == ""


def test_the_code_of_a_declared_module_crosses_under_any_name():
    outcome = run(
        f"import {MODULE} as m\n"
        'print(m.attrgetter("limit")(m.Stream(3)))\n'
        'print(m.getenv("PORTUN_TEST_NOT_SET") is None)\n',
        pure=(MODULE, "operator", "os"),
    )
    assert outcome.result.error is None
    assert outcome.stdout == "3\nTrue\n"


def test_private_implementation_modules_belong_to_the_module_that_shows_them():
    """``functools.reduce`` is defined in ``_functools``, ``json``'s scanner in ``_json``: a
    name starting with ``_`` is how Python marks the implementation of a public module."""
    outcome = run(f"import {MODULE} as m\nreduce = m.reduce\nprint('ok')\n")
    assert outcome.result.error is None
    assert outcome.stdout == "ok\n"


def test_a_class_made_for_the_program_by_a_pure_module_can_be_used():
    """``namedtuple`` names the caller as the module of the class it builds, and the caller
    of a call from Portun is the bridge."""
    outcome = run(
        "import collections\n\n"
        'Point = collections.namedtuple("Point", ["x", "y"])\n'
        "print(Point(1, 2).y)\n",
        pure=("collections",),
    )
    assert outcome.result.error is None
    assert outcome.stdout == "2\n"


# ------------------------------------------------------------------ frames


@pytest.mark.parametrize("isolation", ["audit-hook", "process"])
def test_a_frame_never_becomes_a_value(isolation: str):
    """A generator's frame holds the built-ins (``eval``, ``getattr``, ``__import__``) and the
    globals of its module; ``getattr`` alone would undo the rule about private names."""
    outcome = run(
        f"import {MODULE} as m\n"
        "frame = m.countdown().gi_frame\n"
        'print(frame.f_builtins["eval"]("1 + 1"))\n',
        isolation=isolation,
    )
    assert stopped(outcome) == (
        "S010",
        "a Python frame cannot be used in a program: it leads to every module",
    )
    assert outcome.stdout == ""


def test_a_private_module_written_in_python_is_a_module_like_any_other():
    """Only compiled modules are taken as the implementation of a public one: a project
    could keep the functions behind its sinks in a module called ``_mail``."""
    outcome = run(f"import {MODULE} as m\nx = m.PrivateSet()\n")
    assert stopped(outcome) == (
        "S010",
        "Python class 'WeakSet' is defined in module '_weakrefset', "
        "which is not declared as a pure module",
    )
    outcome = run(f"import {MODULE} as m\nx = m.PrivateSet()\n", pure=(MODULE, "weakref"))
    assert outcome.result.error is None  # `weakref` exports the same class


def test_what_a_declared_module_exports_is_part_of_it():
    """``__all__`` is a module's own list of what it offers; a name it merely imported is not
    on it."""
    pure = ("portun_test_exports",)
    program = "import portun_test_exports as e\n"
    outcome = run(program + 'print(e.getenv("PORTUN_TEST_NOT_SET") is None)\n', pure)
    assert outcome.result.error is None
    assert outcome.stdout == "True\n"
    outcome = run(program + 'print(e.fsencode("a"))\n', pure)
    assert stopped(outcome) == (
        "S010",
        "Python function 'fsencode' is defined in module 'os', "
        "which is not declared as a pure module",
    )


def test_a_module_is_declared_under_every_name_it_is_imported_as():
    """``os.path`` is the module ``ntpath`` or ``posixpath``, and some of its functions are
    defined in ``genericpath``."""
    program = "import os.path as p\n"
    outcome = run(
        program + 'print(p.basename("a/b.txt"))\nprint(p.commonprefix(["ab", "ac"]))\n',
        ("os.path",),
    )
    assert outcome.result.error is None
    assert outcome.stdout == "b.txt\na\n"
    outcome = run(program + "x = p.os\n", ("os.path",))
    assert stopped(outcome) == ("S010", "Python module 'os' is not declared as a pure module")


def test_built_ins_are_not_offered_for_declaration():
    outcome = run(f'import {MODULE} as m\nx = m.EVALUATE("1 + 1")\n')
    assert outcome.result.error.diagnostic.help == [
        "built-in functions and classes such as eval, getattr and type reach every module",
        "use them inside a function of your own pure module instead",
    ]


def test_a_method_is_only_called_through_the_bridge():
    """The operation is checked by the bridge that runs it; on its own it refuses."""
    with pytest.raises(Fault, match="internal error"):
        call_python_method(sys, "getrecursionlimit", [], {})


# ------------------------------------------------------- labelled modules are never pure (S015)

LABELLED = MAIL.replace("portun_demo", "acme")
"""The mail declarations in a module of the developer's own: Portun's modules are refused
earlier, with ``S017`` (tests/security/test_shipped_conflicts.py)."""
CONFLICT = "sources and sinks are declared in a module that is also a pure module"
SOURCES = """\
extern python "acme.mail":
    @source(trusted, private)
    def my_contacts() -> list[str]

"""
SINKS = """\
extern python "acme.issues":
    @sink(public)
    def post_comment(issue_id: trusted[int], text: str) -> None

"""
PLAIN = """\
extern python "portun_test_exports":
    def reset() -> None

"""


def conflicts(text: str, pure: tuple[str, ...]) -> list[tuple[str, str, int]]:
    result = check_source(Source(text, path="main.portun"), pure_modules=pure)
    return [(d.code, d.message, d.span.line) for d in result.diagnostics]


@pytest.mark.parametrize(
    ("imported", "pure"),
    [
        ("import acme.mail as mail\n", ("acme.mail",)),
        ("import acme.mail\n", ("acme",)),
        ("import acme\n", ("acme",)),
        ("import json\n", ("json", "acme")),
        ("import json\n", ("json", "acme.mail")),
    ],
    ids=["the module", "its package, by a dotted import", "its package", "unused", "listed"],
)
def test_a_module_with_sources_or_sinks_cannot_be_a_pure_module(
    imported: str, pure: tuple[str, ...]
):
    """Once the module behind a sink can be reached as a Python object, its functions can be
    called without the sink checks, and the ones behind sources without their labels. The
    declaration is refused, whatever is imported: a pure module may hold a reference to it."""
    assert conflicts(LABELLED + imported, pure) == [("S015", CONFLICT, 6)]
    outcome = run(LABELLED + imported, pure, check=False)
    assert stopped(outcome) == ("S015", CONFLICT)


@pytest.mark.parametrize(
    ("block", "module", "declared"),
    [(SOURCES, "acme.mail", "sources"), (SINKS, "acme.issues", "sinks")],
    ids=["sources", "sinks"],
)
def test_the_message_names_what_the_module_declares(block: str, module: str, declared: str):
    message = f"{declared} are declared in a module that is also a pure module"
    text = block + "import json\n"
    assert conflicts(text, ("json", module)) == [("S015", message, 1)]
    assert stopped(run(text, ("json", module), check=False)) == ("S015", message)


def test_a_submodule_of_a_module_with_sinks_cannot_be_imported_as_pure():
    text = LABELLED.replace('"acme.mail"', '"acme"') + "import acme.mail as m\n"
    assert conflicts(text, ("acme.mail",)) == [("S015", CONFLICT, 6)]
    assert stopped(run(text, ("acme.mail",), check=False)) == ("S015", CONFLICT)


def test_the_conflict_is_explained():
    result = check_source(
        Source(LABELLED + "import acme.mail as mail\n", path="main.portun"),
        pure_modules=("acme.mail",),
    )
    [diagnostic] = result.diagnostics
    assert diagnostic.label == "`[python] pure` in portun.toml allows importing 'acme.mail'"
    assert diagnostic.help == [
        "sources and sinks are only labelled and checked when they are called as extern "
        "functions; imported, the same functions would run as pure calls",
        "remove the module from [python] pure, or move its pure functions to a module of their own",
    ]


@pytest.mark.parametrize(
    ("text", "pure"),
    [
        (LABELLED, ("acme",)),
        (LABELLED + "import json\n", ("json", "acmex", "acme.mailbox")),
        (PLAIN + "import portun_test_exports as exports\n", ("portun_test_exports",)),
    ],
    ids=["no import", "similar names", "neither a source nor a sink"],
)
def test_no_conflict_without_an_import_or_without_labels(text: str, pure: tuple[str, ...]):
    """A program that imports nothing holds no Python object at all, and a function that is
    neither a source nor a sink has no label and no check to lose."""
    assert conflicts(text, pure) == []
    outcome = run(text, pure, check=False)
    assert outcome.result.error is None
