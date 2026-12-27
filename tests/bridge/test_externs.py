"""Extern modules (SPEC §8.1): imported normally, called outside the window, results mapped
onto the declared types (records by field name), errors reported as R301/R303/R316/R317."""

from __future__ import annotations

import io
import textwrap
from pathlib import Path

import pytest

from portun.driver import run_source
from portun.errors import PortunRuntimeError
from portun.runtime.context import Services
from portun.runtime.python_bridge import PythonExterns
from portun.source import Source

MODULE = """\
from dataclasses import dataclass

CALLS = []


@dataclass
class Point:
    x: int
    y: int


class Box:
    def __init__(self):
        self.x = 5
        self.y = 6


def as_dict():
    return {"x": 1, "y": 2, "extra": "ignored"}


def as_dataclass():
    return Point(3, 4)


def as_object():
    return Box()


def points():
    return [{"x": 1, "y": 1}, Point(2, 2)]


def missing_field():
    return {"x": 1}


def wrong_type():
    return "not a number"


def store(p, tags):
    CALLS.append((p, tags))
    return len(CALLS)


def fail():
    raise ValueError("broken \\x1b[2J")


def leave():
    raise SystemExit(4)


def write(path):
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("written by an extern")


def greet(name, greeting):
    return f"{greeting}, {name}"


def scale(x, factor=100):
    return x * factor


not_a_function = 3
"""

HEADER = """\
record Point:
    x: int
    y: int

extern python "{module}":
    @source(trusted, public)
    def as_dict() -> Point
    @source(trusted, public)
    def as_dataclass() -> Point
    @source(trusted, public)
    def as_object() -> Point
    @source(trusted, public)
    def points() -> list[Point]
    @source(trusted, public)
    def missing_field() -> Point
    @source(trusted, public)
    def wrong_type() -> int
    @sink(local)
    @source(trusted, public)
    def store(p: Point, tags: list[str]) -> int
    def fail() -> None
    def leave() -> None
    @sink(local)
    def write(path: str) -> None
    @source(trusted, public)
    def greet(name: str, greeting: str = "Hello") -> str
    @source(trusted, public)
    def scale(x: int, factor: int = -2) -> int

"""


@pytest.fixture
def module(tmp_path, request):
    name = f"portun_test_ext_{request.node.name.split('[')[0]}"
    (tmp_path / f"{name}.py").write_text(MODULE, encoding="utf-8")
    return name, tmp_path


def run(module, text: str):
    name, path = module
    out = io.StringIO()
    source = Source(HEADER.format(module=name) + textwrap.dedent(text), path="main.portun")
    result = run_source(source, stdout=out, services=Services(externs=PythonExterns([path])))
    return result, out.getvalue()


def test_results_are_mapped_onto_records_by_field_name(module):
    result, out = run(
        module,
        """\
        a = as_dict()
        b = as_dataclass()
        c = as_object()
        print(a.x, a.y, b.x, b.y, c.x, c.y)
        print(points())
        """,
    )
    assert result.error is None
    assert out == "1 2 3 4 5 6\n[Point(x=1, y=1), Point(x=2, y=2)]\n"


def test_records_and_lists_are_unwrapped_to_python_values(module):
    import sys

    result, out = run(module, 'print(store(Point(x=1, y=2), ["a", "b"]))\n')
    assert result.error is None
    assert out == "1\n"
    calls = sys.modules[module[0]].CALLS
    assert calls == [({"x": 1, "y": 2}, ["a", "b"])]


def test_a_missing_field_is_r301(module):
    result, _ = run(module, "p = missing_field()\n")
    assert result.error.diagnostic.code == "R301"


def test_a_result_of_the_wrong_type_is_r303(module):
    result, _ = run(module, "n = wrong_type()\n")
    assert result.error.diagnostic.code == "R303"


def test_python_exceptions_are_r317_with_escaped_text(module):
    result, _ = run(module, "fail()\n")
    assert isinstance(result.error, PortunRuntimeError)
    assert result.error.diagnostic.code == "R317"
    assert result.error.diagnostic.message == "fail() raised ValueError: broken \\x1b[2J"


def test_system_exit_is_r317(module):
    result, _ = run(module, "leave()\n")
    assert result.error.diagnostic.code == "R317"
    assert result.error.diagnostic.message == "leave() raised SystemExit: 4"


def test_extern_functions_run_outside_the_window(module, tmp_path):
    target = tmp_path / "out.txt"
    result, _ = run(module, f"write({str(target)!r})\n")
    assert result.error is None
    assert target.read_text(encoding="utf-8") == "written by an extern"


@pytest.mark.parametrize(
    ("call", "message"),
    [
        ("absent()", "has no function 'absent'"),
        ("not_a_function()", "has no function 'not_a_function'"),
    ],
)
def test_missing_functions_are_r316(module, call, message):
    """Since ADR-0074 before the program starts, at the declaration: a function that cannot
    be loaded cannot be compared with its declaration."""
    name = call.removesuffix("()")
    declared = HEADER.replace(
        "    def fail() -> None\n",
        f"    def fail() -> None\n    @source(trusted, public)\n    def {name}() -> int\n",
    )
    out = io.StringIO()
    source = Source(
        declared.format(module=module[0]) + f'print("started")\nn = {call}\n', path="main.portun"
    )
    result = run_source(source, stdout=out, services=Services(externs=PythonExterns([module[1]])))
    assert result.error.diagnostic.code == "R316"
    assert message in result.error.diagnostic.message
    assert source.line_text(result.error.diagnostic.span.line).strip() == f"def {name}() -> int"
    assert out.getvalue() == ""


def test_a_missing_module_is_r316(tmp_path):
    text = 'extern python "portun_test_nowhere":\n    @source(trusted, public)\n    def f() -> int\n\nprint("started")\nn = f()\n'
    result = run_source(
        Source(text, path="main.portun"),
        stdout=io.StringIO(),
        services=Services(externs=PythonExterns([tmp_path])),
    )
    assert result.error.diagnostic.code == "R316"
    assert result.error.diagnostic.message.startswith(
        "cannot import Python module 'portun_test_nowhere': ModuleNotFoundError"
    )


def test_a_part_of_a_package_that_cannot_be_loaded_is_r316(tmp_path, monkeypatch):
    """A package may load a part of it only when somebody asks for a name of that part. Where
    that fails, the module could not be loaded, and the program must end with an error of its
    own and not with one of Python."""
    import sys

    package = tmp_path / "portun_test_lazy"
    package.mkdir()
    (package / "__init__.py").write_text(
        "def __getattr__(name):\n    from portun_test_lazy.part import f\n    return f\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "path", [*sys.path])
    text = 'extern python "portun_test_lazy":\n    @source(trusted, public)\n    def f() -> int\n\nprint("started")\nn = f()\n'
    result = run_source(
        Source(text, path="main.portun"),
        stdout=(out := io.StringIO()),
        services=Services(externs=PythonExterns([tmp_path])),
    )
    assert result.error.diagnostic.code == "R316"
    assert result.error.diagnostic.message == (
        "cannot import Python module 'portun_test_lazy': "
        "ModuleNotFoundError: No module named 'portun_test_lazy.part'"
    )
    assert out.getvalue() == ""


def test_the_path_is_appended_after_installed_modules(tmp_path, monkeypatch):
    import sys

    PythonExterns([tmp_path]).resolve("json", "dumps")
    assert sys.path[-1] == str(Path(tmp_path).resolve())


def test_declared_defaults_are_passed_to_python(module):
    """The value written in the declaration is the one used, never the Python default."""
    result, out = run(module, 'print(greet("Ada"), scale(3), scale(3, factor=5))\n')
    assert result.error is None
    assert out == "Hello, Ada -6 15\n"
