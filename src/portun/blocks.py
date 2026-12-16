"""Syntactic facts about blocks, shared by the label checker and the interpreter.

The implicit-flow rules of SPEC §6.2 depend on *where* a block could write or leave, not only
on what one execution did: after an ``if`` every variable assigned in either branch carries the
condition's label, and an early exit that did not happen still reveals the condition that
prevented it. The checker and the interpreter must agree on these sets exactly, otherwise a
program the checker accepts could be stopped at run time (invariant I8), so both use the
functions below.
"""

from __future__ import annotations

from typing import Final

from portun import ast as A
from portun.declarations import children
from portun.names import MUTATING_METHODS
from portun.resolver import place_root

BREAK: Final = "break"
CONTINUE: Final = "continue"
RETURN: Final = "return"


def written_names(body: list[A.Stmt]) -> frozenset[str]:
    """Variables assigned or mutated in ``body``, not counting nested function bodies."""
    names: set[str] = set()
    for stmt in body:
        _written(stmt, names)
    return frozenset(names)


def mutated_names(expr: A.Expr) -> frozenset[str]:
    """Variables mutated by method calls inside ``expr`` (``while items.pop():``)."""
    names: set[str] = set()
    _mutations(expr, names)
    return frozenset(names)


def _written(stmt: A.Stmt, names: set[str]) -> None:
    match stmt:
        case A.Assign(targets=targets, value=value):
            for target in targets:
                _written_target(target, names)
            _mutations(value, names)
        case A.AugAssign(target=target, value=value):
            _written_target(target, names)
            _mutations(value, names)
        case A.For(target=target, iter=iterable, body=body):
            _written_target(target, names)
            _mutations(iterable, names)
            for inner in body:
                _written(inner, names)
        case A.If(test=test, body=body, orelse=orelse):
            _mutations(test, names)
            for inner in (*body, *orelse):
                _written(inner, names)
        case A.While(test=test, body=body):
            _mutations(test, names)
            for inner in body:
                _written(inner, names)
        case A.FunctionDef(name=name, params=params):
            names.add(name)
            for param in params:
                if param.default is not None:
                    _mutations(param.default, names)
        case A.ExprStmt(value=value):
            _mutations(value, names)
        case A.Return(value=value) if value is not None:
            _mutations(value, names)
        case A.Assert(test=test, msg=msg):
            _mutations(test, names)
            if msg is not None:
                _mutations(msg, names)


def _written_target(target: A.Expr, names: set[str]) -> None:
    match target:
        case A.Name(id=name):
            names.add(name)
        case A.TupleExpr(elts=elts) | A.ListExpr(elts=elts):
            for elt in elts:
                _written_target(elt, names)
        case _:
            root = place_root(target)
            if root is not None:
                names.add(root.id)
            _mutations(target, names)


def _mutations(expr: A.Expr, names: set[str]) -> None:
    stack = [expr]
    while stack:
        node = stack.pop()
        if isinstance(node, A.ListComp | A.DictComp):
            # Only the first iterable runs in the enclosing scope: nothing else inside a
            # comprehension may change a variable (E202, ADR-0062).
            stack.append(node.generators[0].iter)
            continue
        if (
            isinstance(node, A.Call)
            and isinstance(node.func, A.Attribute)
            and node.func.attr in MUTATING_METHODS
        ):
            root = place_root(node.func.value)
            if root is not None:
                names.add(root.id)
        stack.extend(children(node))


def exit_kinds(body: list[A.Stmt]) -> frozenset[str]:
    """The early exits that ``body`` contains and that leave it: ``break`` and ``continue``
    outside nested loops, and ``return`` outside nested functions.

    The interpreter uses this for the branch of an ``if`` that did not run: one of these exits
    could have happened there, so the rest of the enclosing block depends on the condition
    (SPEC §6.2, early exits). The checker finds the same exits by analysing both branches."""
    kinds: set[str] = set()
    _exits(body, kinds, in_loop=False)
    return frozenset(kinds)


def has_assert(body: list[A.Stmt]) -> bool:
    """Whether ``body`` contains an ``assert``, not counting nested function bodies.

    An ``assert`` is an exit of the whole program (ADR-0068). One that did not run, in the
    branch of an ``if`` that was not taken, in a loop that ended before reaching it or in a
    function that returned first, could have stopped the program, so what runs afterwards
    depends on the decision that skipped it. The checker and the interpreter both raise the
    abort label wherever this function says so, on top of the ``assert`` statements they reach:
    it also counts an ``assert`` in code that can never run, which neither of them reaches,
    so that both stay in step (I8)."""
    for stmt in body:
        match stmt:
            case A.Assert():
                return True
            case A.If(body=inner, orelse=orelse):
                if has_assert(inner) or has_assert(orelse):
                    return True
            case A.While(body=inner) | A.For(body=inner):
                if has_assert(inner):
                    return True
    return False


def _exits(body: list[A.Stmt], kinds: set[str], *, in_loop: bool) -> None:
    for stmt in body:
        match stmt:
            case A.Break():
                if not in_loop:
                    kinds.add(BREAK)
            case A.Continue():
                if not in_loop:
                    kinds.add(CONTINUE)
            case A.Return():
                kinds.add(RETURN)
            case A.If(body=inner, orelse=orelse):
                _exits(inner, kinds, in_loop=in_loop)
                _exits(orelse, kinds, in_loop=in_loop)
            case A.While(body=inner) | A.For(body=inner):
                _exits(inner, kinds, in_loop=True)
