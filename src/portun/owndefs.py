"""``S017``: a program may not weaken a definition that ships with Portun (ADR-0073).

The files in ``defs/`` are never loaded. A program copies the ``extern python`` blocks it
needs, and from then on its own copy is what the checker and the runtime believe. So a
correction of a shipped definition did not reach a program that still carried the old one:
0.1.2 labelled ``read_text`` untrusted, and accepted every program that declared it the way
0.1.1 had.

For the modules that ship with Portun there is something to compare a declaration with. This
module does that. It protects invariants I1 to I3, which hold only as far as the
declarations are true:

* a result may not lose ``untrusted`` or ``private``;
* a sink may not stop being one, change its kind, or lose a required approval;
* a ``trusted[...]`` or ``dest[...]`` parameter may not lose its qualifier;
* the parameters must have the shipped names in the shipped order, because an argument
  given by name is passed to the Python parameter of that name: with two names swapped,
  the checked value and the unchecked one change places;
* a function that no shipped definition declares may not be declared at all: nothing says
  what it is, and Python modules hold more than their definitions name (``load`` of the demo
  mailbox replaces the contacts that ``my_contacts`` returns as trusted);
* a module of Portun that has no definitions (``portun.cli``) is not an extern module.

A program may always ask for more: add a label, a qualifier, a sink or an approval.
``allow_untrusted_control`` is not compared. It is a decision the program writes out, not a
statement about the function. A developer who wants other labels for the same Python code
declares it in a module of their own, under their own name.

The comparison is made against the shipped files themselves, so there is no second table to
keep in step. If they cannot be found, the check fails closed.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import cache

from portun import FILE_EXTENSION
from portun import ast as A
from portun.declarations import Declarations, ExternInfo, check_declarations, type_text
from portun.diagnostics import Diagnostic
from portun.errors import PortunSyntaxError
from portun.loading import SHIPPED
from portun.parser import parse
from portun.shipped import own_module, shipped
from portun.source import Source, Span

MISMATCH = "declaration does not match the definition that ships with Portun"


@dataclass(frozen=True, slots=True)
class Shipped:
    """The shipped definitions: for every module its functions, and the file they are in."""

    modules: dict[str, dict[str, ExternInfo]] = field(default_factory=dict)
    files: dict[str, str] = field(default_factory=dict)


def collect(definitions: Iterable[tuple[str, Declarations]]) -> Shipped:
    """The table for definition files given as ``(file name without extension, declarations)``."""
    found = Shipped()
    for stem, declarations in definitions:
        for info in declarations.externs.values():
            found.modules.setdefault(info.module, {})[info.name] = info
            found.files[info.module] = stem
    return found


@cache
def shipped_definitions() -> Shipped | None:
    """The definitions in the package (or the checkout), or ``None`` if they are not there or
    cannot be read: the caller then refuses every declaration of a Portun module."""
    folder = shipped("defs")
    if folder is None or not folder.is_dir():
        return None
    definitions = []
    for item in sorted(folder.iterdir(), key=lambda entry: entry.name):
        if not item.name.endswith(FILE_EXTENSION):
            continue
        source = Source(item.read_text(encoding="utf-8"), path=f"defs/{item.name}")
        try:
            declarations = check_declarations(parse(source), source)
        except PortunSyntaxError:
            return None
        if declarations.diagnostics:
            return None
        definitions.append((item.name.removesuffix(FILE_EXTENSION), declarations))
    found = collect(definitions)
    return found if found.modules else None


def conflicts(
    module: A.Module, declarations: Declarations, source: Source, shipped: Shipped | None
) -> list[Diagnostic]:
    """Every ``S017`` of the extern blocks of ``module``. ``shipped`` is ``None`` when the
    definitions cannot be found."""
    found: list[Diagnostic] = []
    invalid = {(d.span.file, d.span.line) for d in declarations.diagnostics}

    def report(message: str, span: Span, label: str, help: list[str]) -> None:
        found.append(
            Diagnostic(
                code="S017",
                message=message,
                file=source.path,
                span=span,
                label=label,
                help=help,
            )
        )

    for block in module.body:
        if not isinstance(block, A.ExternBlock) or block.kind != "python":
            continue  # a server name is not a Python module (ADR-0085)
        if not own_module(block.module):
            continue
        if shipped is None:
            report(
                "the definitions that ship with Portun cannot be found",
                block.module_span,
                f"'{block.module}' cannot be compared with its shipped definition",
                ["install Portun again; the definitions are part of the package"],
            )
            continue
        functions = shipped.modules.get(block.module)
        if functions is None:
            report(
                f"'{block.module}' is one of Portun's own modules and has no definitions",
                block.module_span,
                "it cannot be declared as an extern module",
                ["the modules with shipped definitions are: " + ", ".join(sorted(shipped.modules))],
            )
            continue
        use = use_line(shipped.files[block.module])
        for function in block.functions:
            reference = functions.get(function.name)
            if reference is None:
                report(
                    f"'{function.name}' of '{block.module}' has no definition that ships "
                    "with Portun",
                    function.name_span,
                    "nothing says what its result is or what it may be given",
                    [
                        f"`{use}` declares: " + ", ".join(sorted(functions)),
                        "to use another function of a Python module, declare it in a module "
                        "of your own",
                    ],
                )
                continue
            mine = declarations.externs.get(function.name)
            if mine is None or mine.node is not function:
                continue  # not collected: another error says why (E204, E205)
            lines = range(function.span.line, function.span.end_line + 1)
            if any((function.span.file, line) in invalid for line in lines):
                continue  # one error at a time: the declaration is refused as it is (E2xx)
            differences = _differences(mine, reference)
            if differences:
                report(
                    MISMATCH,
                    function.name_span,
                    "; ".join(differences),
                    [
                        f"load the shipped definition instead of writing it:  {use}",
                        f"it declares:  {signature(reference)}",
                        "a block you write may ask for more than it does, never for less",
                        "to label this Python function differently, declare it in a module "
                        "of your own",
                    ],
                )
    return found


def use_line(stem: str) -> str:
    """``use std.files`` for the definition file ``files`` (ADR-0077): what a program writes
    to get a shipped definition, instead of a copy that goes stale."""
    for namespace, names in SHIPPED.items():
        if stem in names:
            return f"use {namespace}.{stem}"
    return f"use std.{stem}"


def _private(info: ExternInfo) -> bool:
    return info.source_private or info.returns_private


def _differences(mine: ExternInfo, reference: ExternInfo) -> list[str]:
    """What ``mine`` lacks of ``reference``, in words. Empty when it asks for as much."""
    found: list[str] = []
    flags = [
        flag
        for flag, wanted, given in (
            ("untrusted", reference.source_untrusted, mine.source_untrusted),
            ("private", _private(reference), _private(mine)),
        )
        if wanted and not given
    ]
    if flags:
        found.append("the result must be " + " and ".join(f"`{flag}`" for flag in flags))
    if reference.source_untrusted:
        for path in sorted(mine.trusted_fields - reference.trusted_fields):
            found.append(f"field `{path}` of the result must not be `trusted[...]`")
    if reference.sink is not None:
        kind = reference.sink.kind.value
        article = "an" if kind[0] in "aeiou" else "a"
        if mine.sink is None:
            found.append(f"it must be {article} `{kind}` sink")
        elif mine.sink.kind is not reference.sink.kind:
            other = mine.sink.kind.value
            other_article = "an" if other[0] in "aeiou" else "a"
            found.append(f"it must be {article} `{kind}` sink, not {other_article} `{other}` one")
        elif reference.sink.require_approval and not mine.sink.require_approval:
            found.append("every call must be approved: `require_approval=True`")
    names = [param.name for param in reference.params]
    if [param.name for param in mine.params] != names:
        found.append(
            f"the parameters must be `({', '.join(names)})`, with these names and in this order"
        )
        return found
    for given, wanted in zip(mine.params, reference.params, strict=True):
        if wanted.qualifier is None or given.qualifier == wanted.qualifier:
            continue
        if wanted.qualifier == "trusted" and given.qualifier == "dest":
            continue  # a destination is checked like a trusted parameter (I1)
        found.append(f"parameter `{wanted.name}` must be `{wanted.qualifier}[...]`")
    return found


def signature(info: ExternInfo) -> str:
    """One line that can be read as the declaration: decorators, then the ``def``."""
    parts = []
    if info.returns is not None and info.returns.name != "None":
        # Both words, as a declaration writes them (ADR-0072): `trusted` is a claim to read.
        trust = "untrusted" if info.source_untrusted else "trusted"
        readers = "private" if info.source_private else "public"
        parts.append(f"@source({trust}, {readers})")
    elif info.is_source:
        flags = [
            flag
            for flag, given in (
                ("untrusted", info.source_untrusted),
                ("private", info.source_private),
            )
            if given
        ]
        parts.append(f"@source({', '.join(flags)})")
    if info.sink is not None:
        kind = info.sink.kind.value
        options = [kind]
        if info.sink.allow_untrusted_control != (kind == "local"):
            options.append(f"allow_untrusted_control={info.sink.allow_untrusted_control}")
        if info.sink.require_approval != (kind == "dangerous"):
            options.append(f"require_approval={info.sink.require_approval}")
        parts.append(f"@sink({', '.join(options)})")
    params = ", ".join(f"{param.name}: {type_text(param.annotation)}" for param in info.params)
    parts.append(f"def {info.name}({params}) -> {type_text(info.returns)}")
    return " ".join(parts)
