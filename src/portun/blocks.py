"""Syntactic facts about blocks, shared by the label checker and the interpreter.

The implicit-flow rules of SPEC §6.2 depend on *where* a block could write or leave, not only
on what one execution did: after an ``if`` every variable assigned in either branch carries the
condition's label, and an early exit that did not happen still reveals the condition that
prevented it. The checker and the interpreter must agree on these sets exactly, otherwise a
program the checker accepts could be stopped at run time (invariant I8), so both use the
functions below.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Final

from portun import ast as A
from portun.declarations import children
from portun.names import MUTATING_METHODS, NAMESPACE_FUNCTIONS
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


def sub_nodes(node: A.Node) -> list[A.Node]:
    """The statements and expressions directly inside ``node``."""
    match node:
        case A.ExprStmt(value=value):
            return [value]
        case A.Assign(targets=targets, value=value):
            return [*targets, value]
        case A.AugAssign(target=target, value=value):
            return [target, value]
        case A.If(test=test, body=body, orelse=orelse):
            return [test, *body, *orelse]
        case A.While(test=test, body=body):
            return [test, *body]
        case A.For(target=target, iter=iterable, body=body):
            return [target, iterable, *body]
        case A.Return(value=value):
            return [] if value is None else [value]
        case A.Assert(test=test, msg=msg):
            return [test] if msg is None else [test, msg]
        case A.FunctionDef(params=params, body=body):
            return [*(p.default for p in params if p.default is not None), *body]
        case A.Expr():
            return list(children(node))
        case A.Break() | A.Continue() | A.Pass() | A.Import() | A.RecordDef() | A.ExternBlock():
            return []
    # A new statement kind must be added here, or what is inside it would be missed.
    raise TypeError(f"unexpected node {type(node).__name__}")


_KEY_BUILTINS: Final = frozenset({"sorted", "min", "max"})
"""Built-in functions that call a ``key=`` function back (runtime/builtins.py)."""


def recursive_functions(body: list[A.Stmt]) -> frozenset[A.FunctionDef]:
    """Functions that may be called again while one of their calls is still running.

    Security reasoning (ADR-0070). A function that is not recursive is bound a fixed number of
    times on any path through the program text, so what its parameters hold is decided by the
    arguments and by the conditions around the calls, which the data label covers. A recursive
    function is different: *how deep* the recursion went is a value of its own, and a loop
    over untrusted data can decide it without testing any condition. Both the checker and the
    interpreter therefore bind the parameters of these functions under the control label of
    the call, and they must agree on which functions these are (I8), so the answer comes from
    the program text alone.

    The answer may name too many functions, never too few. A call by name reaches every
    function defined under that name. A call whose callee is anything else (a variable, a
    parameter, the result of an expression) and a call that hands a ``key=`` function to a
    built-in reach every function whose name is used as a value somewhere. Nothing else can
    call a function: methods other than ``sort`` call nothing back, and Portun functions never
    reach Python code (runtime/python_bridge.py)."""
    functions: list[A.FunctionDef] = []
    variables: set[str] = set()
    values: set[str] = set()
    stack: list[A.Node] = list(body)
    while stack:
        node = stack.pop()
        match node:
            case A.FunctionDef(params=params):
                functions.append(node)
                variables.update(p.name for p in params)
            case A.Assign(targets=targets):
                for target in targets:
                    variables.update(_names(target))
            case A.AugAssign(target=target) | A.For(target=target):
                variables.update(_names(target))
            case A.ListComp(generators=generators) | A.DictComp(generators=generators):
                for gen in generators:
                    variables.update(_names(gen.target))
            case A.Import(module=module, alias=alias):
                variables.add(alias or module.split(".")[0])
            case A.Name(id=name):
                values.add(name)
        stack.extend(_without_callee(node))
    by_name: dict[str, list[A.FunctionDef]] = {}
    for fn in functions:
        by_name.setdefault(fn.name, []).append(fn)
    given_away = [fn for fn in functions if fn.name in values]
    reached: dict[A.FunctionDef, list[A.FunctionDef]] = {}
    for fn in functions:
        called, unknown = _calls_of(fn, variables)
        targets = [target for name in sorted(called) for target in by_name.get(name, ())]
        reached[fn] = [*targets, *given_away] if unknown else targets
    recursive: set[A.FunctionDef] = set()
    for fn in functions:
        seen: set[A.FunctionDef] = set()
        pending = list(reached[fn])
        while pending:
            target = pending.pop()
            if target is fn:
                recursive.add(fn)
                break
            if target not in seen:
                seen.add(target)
                pending.extend(reached[target])
    return frozenset(recursive)


def _names(node: A.Node) -> Iterator[str]:
    """Every name inside an assignment target (more than it binds, which is the safe side)."""
    stack = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, A.Name):
            yield item.id
        stack.extend(sub_nodes(item))


def _without_callee(node: A.Node) -> list[A.Node]:
    """``sub_nodes`` without the name a call calls: that name is not used as a value."""
    if isinstance(node, A.Call) and isinstance(node.func, A.Name):
        return [*node.args, *(keyword.value for keyword in node.keywords)]
    return sub_nodes(node)


def _calls_of(fn: A.FunctionDef, variables: set[str]) -> tuple[set[str], bool]:
    """The names ``fn`` calls while it runs, and whether it also makes a call whose target the
    program text does not name. Nested function bodies run when *they* are called; their
    defaults run here, when the ``def`` statement does."""
    called: set[str] = set()
    unknown = False
    stack: list[A.Node] = list(fn.body)
    while stack:
        node = stack.pop()
        if isinstance(node, A.FunctionDef):
            stack.extend(p.default for p in node.params if p.default is not None)
            continue
        if isinstance(node, A.Call):
            if isinstance(node.func, A.Name):
                called.add(node.func.id)
            unknown = unknown or _calls_a_value(node, variables)
        stack.extend(sub_nodes(node))
    return called, unknown


def _calls_a_value(call: A.Call, variables: set[str]) -> bool:
    """Whether ``call`` may run a function that the program text does not name at the call."""
    func = call.func
    if isinstance(func, A.Name):
        if func.id in variables:
            return True  # a function value held by a variable or a parameter
        if func.id not in _KEY_BUILTINS:
            return False  # a function, a record, an extern or a built-in without callbacks
        by_position = func.id == "sorted" and len(call.args) > 1
        return by_position or any(keyword.name == "key" for keyword in call.keywords)
    if isinstance(func, A.Attribute):
        if isinstance(func.value, A.Name) and func.value.id in NAMESPACE_FUNCTIONS:
            return False  # llm, human and allowlist call nothing back
        return func.attr == "sort" and bool(call.args or call.keywords)
    return True  # the result of an expression: an item of a list, a call, ...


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


def field_writes(stmt: A.Stmt | list[A.Stmt], name: str) -> frozenset[str] | None:
    """Limit implicit flows to direct field writes only when every write is known.

    A replacement, unpacking, indirect mutation or unknown target uses the
    whole-record selection rule. Both evaluators inspect skipped paths too.
    """
    fields = set()
    pending: list[A.Node] = list(stmt) if isinstance(stmt, list) else [stmt]
    while pending:
        node = pending.pop()
        targets: list[A.Expr] = []
        if isinstance(node, A.Assign):
            targets = node.targets
        elif isinstance(node, A.AugAssign | A.For):
            targets = [node.target]
        elif isinstance(node, A.FunctionDef) and node.name == name:
            return None
        elif (
            isinstance(node, A.Call)
            and isinstance(node.func, A.Attribute)
            and node.func.attr in MUTATING_METHODS
        ):
            root = place_root(node.func.value)
            if root and root.id == name:
                return None
        for target in targets:
            if isinstance(target, A.Attribute) and isinstance(target.value, A.Name):
                if target.value.id == name:
                    fields.add(target.attr)
            else:
                written: set[str] = set()
                _written_target(target, written)
                if name in written:
                    return None
        pending.extend(sub_nodes(node))
    return frozenset(fields) if fields else None
