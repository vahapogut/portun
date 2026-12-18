"""Scope resolution and static name checks.

Portun follows Python's scoping: a name assigned anywhere in a function body is local to that
function; other names are looked up in enclosing functions, then at module level, then among
the built-ins. On top of that, value semantics (ADR-0015) add two rules that keep every
change to a collection visible at the variable that owns it:

* ``E202``: a function may read, but not modify, a variable of an enclosing scope;
* ``E203``: a temporary value (for example a call result) cannot be modified in place.

Imports (invariant I6, ADR-0049): a module may only be imported if ``portun.toml`` declares it
under ``[python] pure``, otherwise ``S010``; and only at the top level of a program (``E114``),
so a module handle is bound exactly once, before any code that depends on data.
A module that declares sources or sinks can never be reached as a pure module as well
(``S015``, ADR-0066): see :func:`labelled_conflicts`.
Calling a name that is defined nowhere is ``E211``: only functions defined with ``def`` or
declared in an ``extern python`` block can be called (SPEC §4.2).
"""

from __future__ import annotations

import difflib
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field

from portun import ast as A
from portun.config import declares_pure
from portun.diagnostics import Diagnostic
from portun.names import BUILTIN_FUNCTIONS, MUTATING_METHODS, NAMESPACE_FUNCTIONS
from portun.shipped import own_module
from portun.source import Source, Span


@dataclass(slots=True)
class Resolution:
    """Scope information for the interpreter and checker, plus any diagnostics."""

    module_names: frozenset[str]
    function_locals: dict[A.FunctionDef, frozenset[str]]
    diagnostics: list[Diagnostic] = field(default_factory=list)


def bound_names(body: list[A.Stmt]) -> set[str]:
    """Names bound directly in ``body`` (not inside nested function bodies)."""
    names: set[str] = set()
    for stmt in body:
        match stmt:
            case A.Assign(targets=targets):
                for target in targets:
                    names.update(_target_names(target))
            case A.AugAssign(target=target):
                names.update(_target_names(target))
            case A.For(target=target, body=inner):
                names.update(_target_names(target))
                names.update(bound_names(inner))
            case A.If(body=inner, orelse=orelse):
                names.update(bound_names(inner))
                names.update(bound_names(orelse))
            case A.While(body=inner):
                names.update(bound_names(inner))
            case A.FunctionDef(name=name):
                names.add(name)
            case A.Import(module=module, alias=alias):
                names.add(alias or module.split(".")[0])
            case A.RecordDef(name=name):
                names.add(name)
            case A.ExternBlock(functions=functions):
                names.update(fn.name for fn in functions)
    return names


def _target_names(target: A.Expr) -> Iterator[str]:
    if isinstance(target, A.Name):
        yield target.id
    elif isinstance(target, A.TupleExpr | A.ListExpr):
        for elt in target.elts:
            yield from _target_names(elt)


def comprehension_names(expr: A.ListComp | A.DictComp) -> frozenset[str]:
    """The variables of a comprehension: every name its ``for`` clauses bind (ADR-0062)."""
    names: set[str] = set()
    for gen in expr.generators:
        names.update(_target_names(gen.target))
    return frozenset(names)


def place_root(expr: A.Expr) -> A.Name | None:
    """The variable at the root of a place such as ``d["k"].items[0]``, or None."""
    while isinstance(expr, A.Attribute | A.Subscript):
        expr = expr.value
    return expr if isinstance(expr, A.Name) else None


_PREDEFINED = BUILTIN_FUNCTIONS | NAMESPACE_FUNCTIONS.keys()


@dataclass(slots=True)
class _Scope:
    names: frozenset[str]
    is_function: bool
    comprehension: bool = False


class _Resolver:
    def __init__(self, source: Source, pure_modules: tuple[str, ...]) -> None:
        self.source = source
        self.pure_modules = pure_modules
        self.scopes: list[_Scope] = []
        self.function_locals: dict[A.FunctionDef, frozenset[str]] = {}
        self.diagnostics: list[Diagnostic] = []

    # ------------------------------------------------------------------ helpers

    def _report(self, code: str, message: str, span: Span, help: list[str] | None = None) -> None:
        self.diagnostics.append(
            Diagnostic(
                code=code, message=message, file=self.source.path, span=span, help=help or []
            )
        )

    def _defining_scope(self, name: str) -> _Scope | None:
        for scope in reversed(self.scopes):
            if name in scope.names:
                return scope
        return None

    def _visible_names(self) -> set[str]:
        names: set[str] = set(_PREDEFINED)
        for scope in self.scopes:
            names.update(scope.names)
        return names

    def _check_mutation(self, place: A.Expr, span: Span, what: str) -> None:
        """Report E202/E203 if modifying ``place`` would break value semantics."""
        root = place_root(place)
        if root is None:
            self._report(
                "E203",
                f"cannot modify a temporary value {what}",
                span,
                help=["store the value in a variable first"],
            )
            return
        current = self.scopes[-1]
        if current.comprehension:
            # ADR-0062: nothing changes inside a comprehension. Its variables are not the
            # enclosing scope's, so a change could not reach the label of the variable it
            # changes; the first iterable runs in the enclosing scope and is not checked here.
            if self._defining_scope(root.id) is not None:
                self._report(
                    "E202",
                    f"cannot modify '{root.id}' inside a comprehension",
                    span,
                    help=["use a for loop to change it"],
                )
            return
        if not current.is_function or root.id in current.names:
            return
        if self._defining_scope(root.id) is None:
            return  # reported as an undefined name instead
        self._report(
            "E202",
            f"cannot modify '{root.id}' here: it belongs to an enclosing scope",
            span,
            help=["pass it to the function as an argument and return the new value"],
        )

    # ------------------------------------------------------------------ statements

    def module(self, module: A.Module) -> frozenset[str]:
        names = frozenset(bound_names(module.body))
        self.scopes.append(_Scope(names, is_function=False))
        for stmt in module.body:
            if isinstance(stmt, A.Import):
                self._import(stmt)
            else:
                self.statement(stmt)
        self.scopes.pop()
        return names

    def _import(self, stmt: A.Import) -> None:
        # ``import a.b`` binds ``a`` (like Python), so ``a`` itself must be declared.
        bound = stmt.module if stmt.alias else stmt.module.split(".")[0]
        if own_module(stmt.module):
            # Whatever [python] pure says (ADR-0073): a handle on one of Portun's modules
            # would call its sources and sinks as pure calls, and reach Portun's own code.
            self.diagnostics.append(
                Diagnostic(
                    code="S017",
                    message=f"'{stmt.module}' is one of Portun's own modules and cannot be "
                    "imported",
                    file=self.source.path,
                    span=stmt.span,
                    label="imported, its functions would run without labels and sink checks",
                    help=[
                        "load its declarations instead, for example `use std.http` "
                        "(see `portun explain std.http`)"
                    ],
                )
            )
            return
        if declares_pure(self.pure_modules, bound):
            return
        self._report(
            "S010",
            f"Python module '{stmt.module}' is not declared as a pure module",
            stmt.span,
            help=[
                "only pure modules declared in portun.toml may be imported:  "
                f'[python] pure = ["{bound}"]'
            ],
        )

    def block(self, body: list[A.Stmt]) -> None:
        for stmt in body:
            self.statement(stmt)

    def statement(self, stmt: A.Stmt) -> None:
        match stmt:
            case A.ExprStmt(value=value):
                self.expr(value)
            case A.Assign(targets=targets, value=value):
                self.expr(value)
                for target in targets:
                    self.target(target)
            case A.AugAssign(target=target, value=value):
                self.expr(value)
                self.expr(target)
                if not isinstance(target, A.Name):
                    self._check_mutation(target, target.span, "with an assignment")
            case A.If(test=test, body=body, orelse=orelse):
                self.expr(test)
                self.block(body)
                self.block(orelse)
            case A.While(test=test, body=body):
                self.expr(test)
                self.block(body)
            case A.For(iter=iterable, body=body):
                self.expr(iterable)
                self.block(body)
            case A.Return(value=value):
                if value is not None:
                    self.expr(value)
            case A.Assert(test=test, msg=msg):
                self.expr(test)
                if msg is not None:
                    self.expr(msg)
            case A.FunctionDef():
                self.function(stmt)
            case A.Import():
                self._report(
                    "E114",
                    "import is only allowed at the top level of a program",
                    stmt.span,
                    help=["move the import to the top of the program"],
                )
            case A.ExternBlock(functions=functions):
                for fn in functions:
                    for param in fn.params:
                        if param.default is not None:
                            self.expr(param.default)
            case A.Break() | A.Continue() | A.Pass() | A.RecordDef():
                pass

    def target(self, target: A.Expr) -> None:
        match target:
            case A.Name():
                pass
            case A.TupleExpr(elts=elts) | A.ListExpr(elts=elts):
                for elt in elts:
                    self.target(elt)
            case A.Subscript(value=value, index=index):
                self.expr(value)
                self.expr(index)
                self._check_mutation(target, target.span, "with an assignment")
            case A.Attribute(value=value):
                self.expr(value)
                self._check_mutation(target, target.span, "with an assignment")

    def function(self, fn: A.FunctionDef) -> None:
        for param in fn.params:
            if param.default is not None:
                self.expr(param.default)
        local = frozenset({p.name for p in fn.params} | bound_names(fn.body))
        self.function_locals[fn] = local
        self.scopes.append(_Scope(local, is_function=True))
        self.block(fn.body)
        self.scopes.pop()

    # ------------------------------------------------------------------ expressions

    def _is_defined(self, name: str) -> bool:
        return self._defining_scope(name) is not None or name in _PREDEFINED

    def _suggestion(self, name: str) -> list[str]:
        close = difflib.get_close_matches(name, sorted(self._visible_names()), n=1)
        return [f"did you mean `{close[0]}`?"] if close else []

    def expr(self, expr: A.Expr) -> None:
        match expr:
            case A.Name(id=name):
                if not self._is_defined(name):
                    hint = self._suggestion(name)
                    self._report("E201", f"name '{name}' is not defined", expr.span, hint)
            case A.Call(func=func, args=args, keywords=keywords):
                if isinstance(func, A.Attribute) and func.attr in MUTATING_METHODS:
                    self._check_mutation(func.value, expr.span, f"with '.{func.attr}()'")
                if isinstance(func, A.Name) and not self._is_defined(func.id):
                    hint = self._suggestion(func.id) or [
                        "declare it in an `extern python` block or define it with `def`"
                    ]
                    self._report("E211", f"function '{func.id}' is not declared", expr.span, hint)
                else:
                    self.expr(func)
                for arg in args:
                    self.expr(arg)
                for kw in keywords:
                    self.expr(kw.value)
            case A.Attribute(value=value):
                self.expr(value)
            case A.Subscript(value=value, index=index):
                self.expr(value)
                self.expr(index)
            case A.Slice(lower=lower, upper=upper, step=step):
                for part in (lower, upper, step):
                    if part is not None:
                        self.expr(part)
            case A.BinOp(left=left, right=right):
                self.expr(left)
                self.expr(right)
            case A.UnaryOp(operand=operand):
                self.expr(operand)
            case A.BoolOp(values=values):
                for value in values:
                    self.expr(value)
            case A.Compare(left=left, comparators=comparators):
                self.expr(left)
                for comparator in comparators:
                    self.expr(comparator)
            case A.IfExp(test=test, body=body, orelse=orelse):
                self.expr(test)
                self.expr(body)
                self.expr(orelse)
            case A.ListExpr(elts=elts) | A.TupleExpr(elts=elts):
                for elt in elts:
                    self.expr(elt)
            case A.DictExpr(keys=keys, values=values):
                for item in (*keys, *values):
                    self.expr(item)
            case A.FString(parts=parts):
                for part in parts:
                    if isinstance(part, A.FormattedValue):
                        self.expr(part.value)
            case A.ListComp() | A.DictComp():
                self._comprehension(expr)
            case A.Constant():
                pass

    def _comprehension(self, expr: A.ListComp | A.DictComp) -> None:
        """Python 3 scoping (ADR-0062): the first iterable is evaluated in the enclosing scope;
        the rest sees the comprehension's own variables."""
        generators = expr.generators
        self.expr(generators[0].iter)
        self.scopes.append(_Scope(comprehension_names(expr), is_function=False, comprehension=True))
        try:
            for index, gen in enumerate(generators):
                if index:
                    self.expr(gen.iter)
                for cond in gen.ifs:
                    self.expr(cond)
            if isinstance(expr, A.ListComp):
                self.expr(expr.elt)
            else:
                self.expr(expr.key)
                self.expr(expr.value)
        finally:
            self.scopes.pop()


def resolve(module: A.Module, source: Source, pure_modules: tuple[str, ...] = ()) -> Resolution:
    """Resolve scopes and report undefined names, illegal mutations and imports.

    ``pure_modules`` is ``[python] pure`` from ``portun.toml``."""
    resolver = _Resolver(source, tuple(pure_modules))
    module_names = resolver.module(module)
    resolver.diagnostics += labelled_conflicts(module, pure_modules, source.path)
    diagnostics = sorted(resolver.diagnostics, key=lambda d: (d.span.line, d.span.col))
    return Resolution(module_names, resolver.function_locals, diagnostics)


def labelled_conflicts(
    module: A.Module, pure_modules: Sequence[str], path: str
) -> list[Diagnostic]:
    """``S015``: extern blocks with sources or sinks whose module is also a pure module.

    Invariants I1 to I3 (ADR-0066). A source gets its labels and a sink its checks only when
    it is called as an extern function. If the same Python module can be imported, the
    program reaches those functions as attributes of a handle and calls them as pure calls:
    private data would arrive without a label and a sink would run unchecked. So the two
    declarations exclude each other, in both directions (a package holds its submodules, and
    a package's own functions are often defined in a submodule), and for every pure module
    the program imports, not only for the one named: any of them may hold a reference.

    A program that imports nothing holds no Python object at all, so nothing can conflict.
    The checker and the interpreter both call this, the interpreter before the first
    statement runs."""
    if not any(isinstance(stmt, A.Import) for stmt in module.body):
        return []
    found: list[Diagnostic] = []
    for stmt in module.body:
        if not isinstance(stmt, A.ExternBlock) or stmt.kind != "python":
            continue  # an MCP tool is no Python object a pure module could reach
        decorators = {d.name for function in stmt.functions for d in function.decorators}
        declared = " and ".join(f"{kind}s" for kind in ("source", "sink") if kind in decorators)
        reached = _reached_as_pure(stmt.module, pure_modules)
        if not declared or reached is None:
            continue
        found.append(
            Diagnostic(
                code="S015",
                message=f"{declared} are declared in a module that is also a pure module",
                file=path,
                span=stmt.module_span,
                label=f"`[python] pure` in portun.toml allows importing '{reached}'",
                help=[
                    "sources and sinks are only labelled and checked when they are called as "
                    "extern functions; imported, the same functions would run as pure calls",
                    "remove the module from [python] pure, or move its pure functions to a "
                    "module of their own",
                ],
            )
        )
    return found


def _reached_as_pure(extern: str, pure_modules: Sequence[str]) -> str | None:
    """The pure module through which the extern module ``extern`` can be reached: itself,
    if it or a package around it is declared, or a declared module inside it."""
    if declares_pure(pure_modules, extern):
        return extern
    return next((name for name in pure_modules if name.startswith(extern + ".")), None)
