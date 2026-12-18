"""Abstract syntax tree for Portun.

Every node records the :class:`~portun.source.Span` it came from, so that the checker and the
runtime can point at the exact source text in diagnostics. Nodes compare by identity
(``eq=False``): analyses keep side tables keyed by node.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import EllipsisType

from portun.source import Span

ConstantValue = int | float | str | bool | None | EllipsisType


@dataclass(eq=False, slots=True, kw_only=True)
class Node:
    span: Span


# ---------------------------------------------------------------------- expressions


@dataclass(eq=False, slots=True, kw_only=True)
class Expr(Node):
    pass


@dataclass(eq=False, slots=True, kw_only=True)
class Constant(Expr):
    value: ConstantValue


@dataclass(eq=False, slots=True, kw_only=True)
class FormattedValue(Node):
    """One ``{value!conversion:spec}`` field of an f-string."""

    value: Expr
    conversion: str | None
    spec: str | None


@dataclass(eq=False, slots=True, kw_only=True)
class FString(Expr):
    parts: list[str | FormattedValue]


@dataclass(eq=False, slots=True, kw_only=True)
class Name(Expr):
    id: str


@dataclass(eq=False, slots=True, kw_only=True)
class ListExpr(Expr):
    elts: list[Expr]


@dataclass(eq=False, slots=True, kw_only=True)
class TupleExpr(Expr):
    elts: list[Expr]


@dataclass(eq=False, slots=True, kw_only=True)
class DictExpr(Expr):
    keys: list[Expr]
    values: list[Expr]


@dataclass(eq=False, slots=True, kw_only=True)
class Comprehension(Node):
    """One ``for target in iter if cond ...`` clause of a comprehension (ADR-0062)."""

    target: Expr
    iter: Expr
    ifs: list[Expr]


@dataclass(eq=False, slots=True, kw_only=True)
class ListComp(Expr):
    elt: Expr
    generators: list[Comprehension]


@dataclass(eq=False, slots=True, kw_only=True)
class DictComp(Expr):
    key: Expr
    value: Expr
    generators: list[Comprehension]


@dataclass(eq=False, slots=True, kw_only=True)
class UnaryOp(Expr):
    op: str  # "-", "+", "not"
    operand: Expr


@dataclass(eq=False, slots=True, kw_only=True)
class BinOp(Expr):
    left: Expr
    op: str  # "+", "-", "*", "/", "//", "%", "**"
    right: Expr


@dataclass(eq=False, slots=True, kw_only=True)
class BoolOp(Expr):
    op: str  # "and", "or"
    values: list[Expr]


@dataclass(eq=False, slots=True, kw_only=True)
class Compare(Expr):
    left: Expr
    ops: list[str]  # "<", ">", "==", ">=", "<=", "!=", "in", "not in", "is", "is not"
    comparators: list[Expr]


@dataclass(eq=False, slots=True, kw_only=True)
class IfExp(Expr):
    test: Expr
    body: Expr
    orelse: Expr


@dataclass(eq=False, slots=True, kw_only=True)
class Keyword(Node):
    name: str
    value: Expr


@dataclass(eq=False, slots=True, kw_only=True)
class Call(Expr):
    func: Expr
    args: list[Expr]
    keywords: list[Keyword]


@dataclass(eq=False, slots=True, kw_only=True)
class Attribute(Expr):
    value: Expr
    attr: str
    attr_span: Span


@dataclass(eq=False, slots=True, kw_only=True)
class Slice(Expr):
    lower: Expr | None
    upper: Expr | None
    step: Expr | None


@dataclass(eq=False, slots=True, kw_only=True)
class Subscript(Expr):
    value: Expr
    index: Expr


# ---------------------------------------------------------------------- types


@dataclass(eq=False, slots=True, kw_only=True)
class TypeExpr(Node):
    """A type annotation such as ``str``, ``list[Email]`` or ``dest[str]``."""

    name: str
    args: list[TypeExpr]


# ---------------------------------------------------------------------- statements


@dataclass(eq=False, slots=True, kw_only=True)
class Stmt(Node):
    pass


@dataclass(eq=False, slots=True, kw_only=True)
class ExprStmt(Stmt):
    value: Expr


@dataclass(eq=False, slots=True, kw_only=True)
class Assign(Stmt):
    targets: list[Expr]  # `a = b = value` has two targets
    value: Expr


@dataclass(eq=False, slots=True, kw_only=True)
class AugAssign(Stmt):
    target: Expr
    op: str  # "+", "-", "*", "/"
    value: Expr


@dataclass(eq=False, slots=True, kw_only=True)
class If(Stmt):
    test: Expr
    body: list[Stmt]
    orelse: list[Stmt]  # an `elif` is a nested If here


@dataclass(eq=False, slots=True, kw_only=True)
class While(Stmt):
    test: Expr
    body: list[Stmt]


@dataclass(eq=False, slots=True, kw_only=True)
class For(Stmt):
    target: Expr
    iter: Expr
    body: list[Stmt]


@dataclass(eq=False, slots=True, kw_only=True)
class Break(Stmt):
    pass


@dataclass(eq=False, slots=True, kw_only=True)
class Continue(Stmt):
    pass


@dataclass(eq=False, slots=True, kw_only=True)
class Pass(Stmt):
    pass


@dataclass(eq=False, slots=True, kw_only=True)
class Return(Stmt):
    value: Expr | None


@dataclass(eq=False, slots=True, kw_only=True)
class Param(Node):
    name: str
    annotation: TypeExpr | None
    default: Expr | None


@dataclass(eq=False, slots=True, kw_only=True)
class FunctionDef(Stmt):
    name: str
    name_span: Span
    params: list[Param]
    returns: TypeExpr | None
    body: list[Stmt]
    test_name: str | None = None
    """Set when this function holds the body of a ``test`` block (``portun.testblocks``)."""


@dataclass(eq=False, slots=True, kw_only=True)
class Import(Stmt):
    module: str
    alias: str | None


@dataclass(eq=False, slots=True, kw_only=True)
class Assert(Stmt):
    test: Expr
    msg: Expr | None


@dataclass(eq=False, slots=True, kw_only=True)
class RecordField(Node):
    name: str
    annotation: TypeExpr


@dataclass(eq=False, slots=True, kw_only=True)
class RecordDef(Stmt):
    """``record Name:`` with typed fields (SPEC §4.2)."""

    name: str
    name_span: Span
    fields: list[RecordField]


@dataclass(eq=False, slots=True, kw_only=True)
class Decorator(Node):
    """``@source(...)`` or ``@sink(...)`` on an extern function; validated after parsing."""

    name: str
    name_span: Span
    args: list[Expr]
    keywords: list[Keyword]


@dataclass(eq=False, slots=True, kw_only=True)
class ExternFunc(Node):
    """A function signature without a body inside an ``extern`` block."""

    name: str
    name_span: Span
    decorators: list[Decorator]
    params: list[Param]
    returns: TypeExpr | None


@dataclass(eq=False, slots=True, kw_only=True)
class ExternBlock(Stmt):
    """``extern python "module":`` declaring the functions Portun may call (SPEC §4.2), or
    ``extern mcp "server":`` declaring the tools of an MCP server (ADR-0085). For an MCP
    block ``module`` is the server's name."""

    module: str
    module_span: Span
    functions: list[ExternFunc]
    kind: str = "python"
    """``"python"`` or ``"mcp"``."""


@dataclass(eq=False, slots=True, kw_only=True)
class Use(Stmt):
    """``use std.http`` or ``use "defs/crm.portun"``: load declarations (ADR-0077).

    ``namespace`` is ``std`` or ``demo`` for definitions that ship with Portun and ``None``
    for a file of the project. Only the parser creates it: :func:`portun.loading.load` puts
    the loaded declarations in its place before any other stage sees the module."""

    namespace: str | None
    target: str
    target_span: Span


@dataclass(eq=False, slots=True, kw_only=True)
class TestDef(Stmt):
    """``test "name":`` at the top level, run by ``portun test`` (SPEC §4.2, ADR-0058).

    Only the parser creates it: :func:`portun.testblocks.split_tests` takes every test out of the
    program before any other stage sees the module."""

    name: str
    name_span: Span
    body: list[Stmt]


@dataclass(eq=False, slots=True, kw_only=True)
class Module(Node):
    body: list[Stmt]
