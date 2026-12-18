"""``use``: loading declarations instead of copying them (ADR-0077).

``use std.http`` loads a definition file that ships with Portun, ``use "defs/crm.portun"``
a file of the project. :func:`load` puts the declarations of each loaded file in the place of
its ``use`` line, so that every later stage sees one program.

Security reasoning. The labels of a program are only as true as its declarations, so what is
loaded must be exactly what the program text names, and nothing else:

* the name is program text: a plain string or ``std.<name>`` / ``demo.<name>``, never a
  value (the parser refuses anything else);
* ``std`` and ``demo`` are read from the installed package and from nowhere else, so a file
  of the project cannot stand in for a shipped definition, and an upgrade of the package
  changes what every program is checked against;
* a path stays inside the project: no absolute path, no ``..``, no symbolic link or junction
  on the way, and the real location is compared with the project root once more;
* a loaded file only declares: no statement of it ever runs;
* nothing replaces anything: declaring a loaded name again is ``E204``, loading a file twice
  is ``E215``;
* every file is read once, and the interpreter gets the module the checker saw (I9).

``S017`` and ``S018`` apply to loaded declarations as to written ones.
"""

from __future__ import annotations

import dataclasses
import os
import posixpath
from collections.abc import Callable
from pathlib import Path
from typing import Any

from portun import FILE_EXTENSION
from portun import ast as A
from portun.config import find_config
from portun.diagnostics import Diagnostic
from portun.errors import PortunSyntaxError
from portun.parser import parse
from portun.shipped import shipped
from portun.source import Source, Span

SHIPPED: dict[str, tuple[str, ...]] = {
    "std": ("files", "http", "markdown", "shell"),
    "demo": ("issues", "mail"),
}
"""The definition files that ship with Portun, by the name ``use`` gives them. ``std`` is for
modules that act on the real world; ``demo`` for the in-memory mailbox and issue tracker."""

SHIPPED_HELP = [f"{space} has: {', '.join(names)}" for space, names in SHIPPED.items()]

_CONTENT = "a loaded file only declares records and extern functions"


class Refused(Exception):
    """A ``use`` that cannot be followed; ``str()`` is the message."""

    def __init__(self, message: str, *, label: str = "", help: list[str] | None = None) -> None:
        super().__init__(message)
        self.label = label
        self.help = help or []


def read_program(path: str | Path) -> Source:
    """The program at ``path``, with the project root that ``use`` may not leave: the folder
    of the nearest ``portun.toml``. Without one the root is the folder of the program."""
    source = Source.from_file(path)
    config = find_config(Path(path).parent)
    source.root = None if config is None else config.parent
    return source


def used_files(path: Path) -> set[Path]:
    """The project files that the program at ``path`` names with ``use``, resolved. Only to
    say what a check covered: nothing is refused here, and a program that cannot be read
    or parsed names none."""
    try:
        module = parse(Source.from_file(path))
    except (OSError, UnicodeDecodeError, PortunSyntaxError):
        return set()
    found = set()
    for stmt in module.body:
        if isinstance(stmt, A.Use) and stmt.namespace is None:
            try:
                found.add((path.parent / stmt.target).resolve())
            except (OSError, ValueError):
                continue
    return found


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig")


def shipped_text(namespace: str, name: str) -> str:
    """The text of ``std.<name>`` or ``demo.<name>``. Only ever read from the package."""
    shown = f"{namespace}.{name}"
    if name not in SHIPPED.get(namespace, ()):
        raise Refused(f"'{shown}' does not ship with Portun", help=SHIPPED_HELP)
    found = shipped(f"defs/{name}{FILE_EXTENSION}")
    if found is None or not found.is_file():
        raise Refused(
            f"cannot load '{shown}': the definitions that ship with Portun cannot be found",
            help=["install Portun again; the definitions are part of the package"],
        )
    return found.read_text(encoding="utf-8")


def _project_file(written: str, source: Source) -> tuple[str, str, str]:
    """``(shown name, identity, text)`` of the project file that ``written`` names."""

    def refuse(reason: str) -> Refused:
        return Refused(f"cannot load '{written}': {reason}")

    if not written:
        raise refuse("the path is empty")
    if any(ord(char) < 32 or ord(char) == 127 for char in written):
        raise refuse("the path has a control character")
    if "\\" in written:
        raise refuse("folders are separated by '/', not by '\\'")
    if written.startswith("/") or ":" in written:
        # A drive, a share, or a second stream of a file on Windows.
        raise refuse("the path must be relative to the file that loads it")
    parts = written.split("/")
    if ".." in parts:
        raise refuse("'..' is not allowed in the path")
    if "" in parts or "." in parts:
        raise refuse("the path has an empty part or a '.'")
    if not written.endswith(FILE_EXTENSION) or parts[-1] == FILE_EXTENSION:
        raise refuse(f"the name must end in '{FILE_EXTENSION}'")
    if source.folder is None:
        raise refuse("this program is not a file, so there is no folder to look in")
    try:
        return _open(written, parts, source.folder, source.root, refuse, source.path)
    except (OSError, ValueError) as exc:
        # A name the system cannot even look up. Never a crash: a refusal (fail closed).
        raise refuse(f"it cannot be read: {getattr(exc, 'strerror', None) or exc}") from None


def _open(
    written: str,
    parts: list[str],
    start: Path,
    project: Path | None,
    refuse: Callable[[str], Refused],
    program: str,
) -> tuple[str, str, str]:
    folder = Path(os.path.realpath(start))
    path = folder.joinpath(*parts)
    # A link is refused wherever it points: what the program text names is then what is
    # read. `realpath` also resolves junctions, which `is_symlink` does not see.
    walked = folder
    for part in parts:
        walked = walked / part
        if walked.is_symlink():
            raise refuse("it is reached through a symbolic link")
    real = Path(os.path.realpath(path))
    if os.path.normcase(real) != os.path.normcase(path):
        raise refuse("it is reached through a symbolic link")
    root = Path(os.path.realpath(project if project is not None else start))
    if not real.is_relative_to(root):
        raise refuse("it is outside the project")
    if not real.exists():
        raise refuse("there is no such file")
    if not real.is_file():
        raise refuse("it is not a file")
    try:
        text = read_text(real)
    except UnicodeDecodeError:
        raise refuse("it is not valid UTF-8") from None
    except OSError as exc:
        raise refuse(f"it cannot be read: {exc.strerror or exc}") from None
    shown = posixpath.join(posixpath.dirname(program), written)
    return shown, os.path.normcase(real), text


def _resolve(use: A.Use, source: Source) -> tuple[str, str, str]:
    if use.namespace is None:
        return _project_file(use.target, source)
    shown = f"{use.namespace}.{use.target}"
    return shown, shown, shipped_text(use.namespace, use.target)


def load(module: A.Module, source: Source) -> list[Diagnostic]:
    """Replace every ``use`` of ``module`` by the declarations it names.

    Returns the problems (``E215``, or the syntax error of a loaded file). With any problem
    the program must not be checked further or run: its declarations are incomplete."""
    problems: list[Diagnostic] = []
    seen: dict[str, int] = {}
    body: list[A.Stmt] = []
    for stmt in module.body:
        if not isinstance(stmt, A.Use):
            body.append(stmt)
            continue
        try:
            shown, identity, text = _resolve(stmt, source)
            if identity in seen:
                written = shown if stmt.namespace else stmt.target
                raise Refused(
                    f"'{written}' is loaded twice", label=f"already loaded on line {seen[identity]}"
                )
        except Refused as refused:
            problems.append(
                Diagnostic(
                    code="E215",
                    message=str(refused),
                    file=source.path,
                    span=stmt.target_span,
                    label=refused.label,
                    help=refused.help,
                )
            )
            continue
        seen[identity] = stmt.span.line
        loaded = Source(text, path=shown)
        source.loaded[shown] = loaded
        source.loaded_spans[shown] = stmt.target_span
        try:
            declarations = parse(loaded)
        except PortunSyntaxError as error:
            problems.append(_in_file(error.diagnostic, shown))
            continue
        _mark(declarations, shown)
        for inner in declarations.body:
            if isinstance(inner, A.RecordDef | A.ExternBlock):
                body.append(inner)
                continue
            problems.append(
                Diagnostic(
                    code="E215",
                    message=_CONTENT,
                    file=shown,
                    span=_first_line(inner.span, loaded),
                    label=f"this is {_kind(inner)}",
                )
            )
    module.body = body
    return annotate(problems, source)


def annotate(diagnostics: list[Diagnostic], source: Source) -> list[Diagnostic]:
    """Say which line of the program loaded the file a problem is in."""
    for diagnostic in diagnostics:
        span = source.loaded_spans.get(diagnostic.file)
        if span is None or diagnostic.file == source.path:
            continue
        note = f"loaded by {source.path}, line {span.line}"
        if note not in diagnostic.notes:
            diagnostic.notes = [*diagnostic.notes, note]
    return diagnostics


def _kind(stmt: A.Stmt) -> str:
    if isinstance(stmt, A.Use):
        return "another `use`"
    if isinstance(stmt, A.TestDef):
        return "a test"
    if isinstance(stmt, A.FunctionDef):
        return "a function"
    return "a statement"


def _first_line(span: Span, source: Source) -> Span:
    if span.end_line == span.line:
        return span
    end = len(source.line_text(span.line)) + 1
    return Span(span.line, span.col, span.line, max(end, span.col + 1), span.file)


def _in_file(diagnostic: Diagnostic, shown: str) -> Diagnostic:
    span = dataclasses.replace(diagnostic.span, file=shown)
    return dataclasses.replace(diagnostic, span=span)


def _mark(value: Any, shown: str) -> Any:
    """Give every position below ``value`` the name of its file, so that a diagnostic made
    from it anywhere later shows the loaded file and not the program."""
    if isinstance(value, Span):
        return dataclasses.replace(value, file=shown)
    if isinstance(value, A.Node):
        for item in dataclasses.fields(value):
            current = getattr(value, item.name)
            marked = _mark(current, shown)
            if marked is not current:
                setattr(value, item.name, marked)
        return value
    if isinstance(value, list):
        for index, element in enumerate(value):
            value[index] = _mark(element, shown)
        return value
    if isinstance(value, tuple):
        return tuple(_mark(element, shown) for element in value)
    return value
