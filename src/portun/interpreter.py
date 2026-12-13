"""Tree-walking interpreter for the Portun core language.

The interpreter executes a module that has already been parsed and resolved. It is only ever
reached through :func:`portun.driver.run_source` (or tests), which runs the checker first and
refuses to execute a program with errors (invariant I9, ADR-0017).

Defense in depth: the static rules that keep value semantics sound (``E202``/``E203``) and the
ban on imports (``S010``, invariant I6) are checked again here, so a program that somehow
skipped the checker still fails closed (``R312``, ``PortunSecurityError``).
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final, TextIO

from portun import ast as A
from portun.diagnostics import Diagnostic
from portun.errors import PortunRuntimeError, PortunSecurityError
from portun.names import MUTATING_METHODS, NAMESPACE_FUNCTIONS
from portun.resolver import Resolution, place_root
from portun.runtime.builtins import BUILTINS, arity_message, find_method
from portun.runtime.values import (
    Builtin,
    Fault,
    Function,
    Record,
    RecordType,
    binary_op,
    check_key,
    compare,
    copy_value,
    format_value,
    get_item,
    loop_items,
    make_slice,
    set_item,
    to_repr,
    to_str,
    type_name,
    unary_op,
    unpack,
)
from portun.source import Source, Span

MAX_CALL_DEPTH: Final = 500
"""Maximum depth of nested Portun calls (ADR-0020); deeper recursion is ``R308``."""

_PYTHON_FRAMES_PER_CALL: Final = 50
_STACK_NOTES: Final = 10


class _Break(Exception):
    pass


class _Continue(Exception):
    pass


class _Return(Exception):
    def __init__(self, value: Any) -> None:
        super().__init__()
        self.value = value


@dataclass(eq=False, slots=True)
class Frame:
    """Variables of one scope. ``local_names`` is None for the module scope."""

    variables: dict[str, Any]
    local_names: frozenset[str] | None
    parent: Frame | None


class Interpreter:
    def __init__(self, source: Source, resolution: Resolution, stdout: TextIO) -> None:
        self.source = source
        self.resolution = resolution
        self.stdout = stdout
        self.module_frame = Frame({}, None, None)
        self.stack: list[tuple[str, int | None]] = []
        self._statements: dict[type, Callable[[Any, Frame], None]] = {
            A.ExprStmt: self._expr_stmt,
            A.Assign: self._assign_stmt,
            A.AugAssign: self._aug_assign,
            A.If: self._if,
            A.While: self._while,
            A.For: self._for,
            A.Break: self._break,
            A.Continue: self._continue,
            A.Pass: self._pass,
            A.Return: self._return,
            A.FunctionDef: self._function_def,
            A.Import: self._import,
            A.Assert: self._assert,
            A.RecordDef: self._record_def,
            A.ExternBlock: self._extern_block,
        }
        self._expressions: dict[type, Callable[[Any, Frame], Any]] = {
            A.Constant: self._constant,
            A.Name: self._name,
            A.FString: self._fstring,
            A.ListExpr: self._list,
            A.TupleExpr: self._tuple,
            A.DictExpr: self._dict,
            A.UnaryOp: self._unary,
            A.BinOp: self._binary,
            A.BoolOp: self._bool_op,
            A.Compare: self._compare,
            A.IfExp: self._if_exp,
            A.Call: self._call,
            A.Attribute: self._attribute,
            A.Subscript: self._subscript,
            A.Slice: self._slice,
        }

    # ------------------------------------------------------------------ entry point

    def run(self, module: A.Module) -> None:
        old_limit = sys.getrecursionlimit()
        needed = MAX_CALL_DEPTH * _PYTHON_FRAMES_PER_CALL + old_limit
        sys.setrecursionlimit(max(old_limit, needed))
        try:
            for stmt in module.body:
                try:
                    self.exec(stmt, self.module_frame)
                except RecursionError:
                    message = f"maximum call depth of {MAX_CALL_DEPTH} exceeded"
                    raise self.error("R308", message, stmt.span) from None
        finally:
            sys.setrecursionlimit(old_limit)

    # ------------------------------------------------------------------ errors

    def error(self, code: str, message: str, span: Span, help: list[str] | None = None) -> Any:
        notes = [
            f"in `{name}`" + (f" (called at line {line})" if line is not None else "")
            for name, line in reversed(self.stack)
        ]
        if len(notes) > _STACK_NOTES:
            notes = [*notes[:_STACK_NOTES], f"... and {len(notes) - _STACK_NOTES} more calls"]
        diagnostic = Diagnostic(
            code=code,
            message=message,
            file=self.source.path,
            span=span,
            notes=notes,
            help=help or [],
        )
        return PortunRuntimeError(diagnostic)

    def _fault_at(self, fault: Fault, span: Span) -> PortunRuntimeError:
        return self.error(fault.code, fault.message, span, fault.help)  # type: ignore[no-any-return]

    # ------------------------------------------------------------------ Caller protocol

    def write(self, text: str) -> None:
        self.stdout.write(text)

    def call(
        self, callee: Any, args: list[Any], kwargs: dict[str, Any], line: int | None = None
    ) -> Any:
        if type(callee) is Builtin:
            return callee.function(self, args, kwargs)
        if type(callee) is Function:
            return self._call_function(callee, args, kwargs, line)
        if type(callee) is RecordType:
            return _construct(callee, args, kwargs)
        raise Fault("R303", f"a value of type {type_name(callee)} cannot be called")

    def _call_function(
        self, function: Function, args: list[Any], kwargs: dict[str, Any], line: int | None
    ) -> Any:
        if len(self.stack) >= MAX_CALL_DEPTH:
            raise Fault("R308", f"maximum call depth of {MAX_CALL_DEPTH} exceeded")
        definition = function.definition
        params = definition.params
        name = function.name
        if len(args) > len(params):
            required = sum(1 for p in params if p.default is None)
            raise Fault("R311", arity_message(name, required, len(params), len(args)))
        variables = {p.name: copy_value(arg) for p, arg in zip(params, args, strict=False)}
        names = {p.name for p in params}
        for key, value in kwargs.items():
            if key not in names:
                raise Fault("R311", f"{name}() got an unexpected keyword argument '{key}'")
            if key in variables:
                raise Fault("R311", f"{name}() got multiple values for argument '{key}'")
            variables[key] = copy_value(value)
        for param in params:
            if param.name not in variables:
                if param.name not in function.defaults:
                    raise Fault("R311", f"{name}() missing required argument '{param.name}'")
                variables[param.name] = copy_value(function.defaults[param.name])
        frame = Frame(variables, self.resolution.function_locals[definition], function.closure)
        self.stack.append((name, line))
        try:
            self.block(definition.body, frame)
        except _Return as result:
            return result.value
        finally:
            self.stack.pop()
        return None

    # ------------------------------------------------------------------ statements

    def block(self, body: list[A.Stmt], frame: Frame) -> None:
        for stmt in body:
            self.exec(stmt, frame)

    def exec(self, stmt: A.Stmt, frame: Frame) -> None:
        try:
            self._statements[type(stmt)](stmt, frame)
        except Fault as fault:
            raise self._fault_at(fault, stmt.span) from None

    def _expr_stmt(self, stmt: A.ExprStmt, frame: Frame) -> None:
        self.eval(stmt.value, frame)

    def _assign_stmt(self, stmt: A.Assign, frame: Frame) -> None:
        value = self.eval(stmt.value, frame)
        for target in stmt.targets:
            self.assign(target, value, frame)

    def assign(self, target: A.Expr, value: Any, frame: Frame, *, fresh: bool = False) -> None:
        """Store ``value`` into ``target``, copying it unless it is already a private copy."""
        match target:
            case A.Name(id=name):
                frame.variables[name] = value if fresh else copy_value(value)
            case A.TupleExpr(elts=elts) | A.ListExpr(elts=elts):
                for elt, item in zip(elts, unpack(value, len(elts)), strict=True):
                    self.assign(elt, item, frame, fresh=fresh)
            case A.Subscript(value=container_expr, index=index_expr):
                self._check_mutation(target, frame, "with an assignment")
                container = self.eval(container_expr, frame)
                set_item(container, self.eval(index_expr, frame), value)
            case A.Attribute(value=obj_expr, attr=attr):
                self._check_mutation(target, frame, "with an assignment")
                obj = self.eval(obj_expr, frame)
                _check_field(obj, attr)
                obj.fields[attr] = value if fresh else copy_value(value)
            case _:
                raise Fault("R303", "invalid assignment target")

    def _aug_assign(self, stmt: A.AugAssign, frame: Frame) -> None:
        value = self.eval(stmt.value, frame)
        target = stmt.target
        match target:
            case A.Name(id=name):
                current = self._lookup(name, frame)
                frame.variables[name] = copy_value(binary_op(stmt.op, current, value))
            case A.Subscript(value=container_expr, index=index_expr):
                self._check_mutation(target, frame, "with an assignment")
                container = self.eval(container_expr, frame)
                index = self.eval(index_expr, frame)
                result = binary_op(stmt.op, get_item(container, index), value)
                set_item(container, index, result)
            case A.Attribute(value=obj_expr, attr=attr):
                self._check_mutation(target, frame, "with an assignment")
                obj = self.eval(obj_expr, frame)
                _check_field(obj, attr)
                obj.fields[attr] = copy_value(binary_op(stmt.op, obj.fields[attr], value))
            case _:
                raise Fault("R303", "invalid assignment target")

    def _if(self, stmt: A.If, frame: Frame) -> None:
        if self.eval(stmt.test, frame):
            self.block(stmt.body, frame)
        else:
            self.block(stmt.orelse, frame)

    def _while(self, stmt: A.While, frame: Frame) -> None:
        while self.eval(stmt.test, frame):
            try:
                self.block(stmt.body, frame)
            except _Break:
                break
            except _Continue:
                continue

    def _for(self, stmt: A.For, frame: Frame) -> None:
        iterable = self.eval(stmt.iter, frame)
        try:
            items = loop_items(iterable)
        except Fault as fault:
            raise self._fault_at(fault, stmt.iter.span) from None
        for item in items:
            self.assign(stmt.target, item, frame, fresh=True)
            try:
                self.block(stmt.body, frame)
            except _Break:
                break
            except _Continue:
                continue

    def _break(self, stmt: A.Break, frame: Frame) -> None:
        raise _Break

    def _continue(self, stmt: A.Continue, frame: Frame) -> None:
        raise _Continue

    def _pass(self, stmt: A.Pass, frame: Frame) -> None:
        pass

    def _return(self, stmt: A.Return, frame: Frame) -> None:
        raise _Return(None if stmt.value is None else self.eval(stmt.value, frame))

    def _function_def(self, stmt: A.FunctionDef, frame: Frame) -> None:
        defaults = {
            p.name: copy_value(self.eval(p.default, frame))
            for p in stmt.params
            if p.default is not None
        }
        frame.variables[stmt.name] = Function(stmt, frame, defaults)

    def _import(self, stmt: A.Import, frame: Frame) -> None:
        # Invariant I6: undeclared Python modules can never be imported. Fail closed even if
        # the checker was somehow bypassed.
        diagnostic = Diagnostic(
            code="S010",
            message=f"Python module '{stmt.module}' is not declared as a pure module",
            file=self.source.path,
            span=stmt.span,
        )
        raise PortunSecurityError(diagnostic)

    def _record_def(self, stmt: A.RecordDef, frame: Frame) -> None:
        frame.variables[stmt.name] = RecordType(stmt.name, tuple(f.name for f in stmt.fields))

    def _extern_block(self, stmt: A.ExternBlock, frame: Frame) -> None:
        # ADR-0033: the Python bridge (and its runtime label checks) arrives in Phase 4. Until
        # then an extern call stops the program instead of running unenforced.
        for function in stmt.functions:
            frame.variables[function.name] = Builtin(function.name, _not_supported(function.name))

    def _assert(self, stmt: A.Assert, frame: Frame) -> None:
        if not self.eval(stmt.test, frame):
            if stmt.msg is None:
                raise Fault("R307", "assertion failed")
            raise Fault("R307", f"assertion failed: {to_str(self.eval(stmt.msg, frame))}")

    # ------------------------------------------------------------------ value semantics

    def _check_mutation(self, place: A.Expr, frame: Frame, what: str) -> None:
        """Runtime re-check of E202/E203: only places owned by this scope may change."""
        root = place_root(place)
        if root is None:
            raise Fault("R312", f"cannot modify a temporary value {what}")
        if frame.local_names is not None and root.id not in frame.local_names:
            message = f"cannot modify '{root.id}' here: it belongs to an enclosing scope"
            raise Fault("R312", message)

    # ------------------------------------------------------------------ expressions

    def eval(self, expr: A.Expr, frame: Frame) -> Any:
        try:
            return self._expressions[type(expr)](expr, frame)
        except Fault as fault:
            raise self._fault_at(fault, expr.span) from None

    def _constant(self, expr: A.Constant, frame: Frame) -> Any:
        return expr.value

    def _lookup(self, name: str, frame: Frame) -> Any:
        scope: Frame | None = frame
        while scope is not None:
            if name in scope.variables:
                return scope.variables[name]
            if scope.local_names is not None and name in scope.local_names:
                raise Fault("R302", f"variable '{name}' is used before it is assigned")
            scope = scope.parent
        if name in BUILTINS:
            return BUILTINS[name]
        if name in self.resolution.module_names:
            raise Fault("R302", f"variable '{name}' is used before it is assigned")
        raise Fault("R302", f"name '{name}' is not defined")

    def _name(self, expr: A.Name, frame: Frame) -> Any:
        return self._lookup(expr.id, frame)

    def _fstring(self, expr: A.FString, frame: Frame) -> str:
        pieces: list[str] = []
        for part in expr.parts:
            if isinstance(part, str):
                pieces.append(part)
                continue
            value = self.eval(part.value, frame)
            try:
                if part.conversion == "r":
                    value = to_repr(value)
                elif part.conversion == "s":
                    value = to_str(value)
                pieces.append(
                    to_str(value) if part.spec is None else format_value(value, part.spec)
                )
            except Fault as fault:
                raise self._fault_at(fault, part.value.span) from None
        return "".join(pieces)

    def _list(self, expr: A.ListExpr, frame: Frame) -> list[Any]:
        return [copy_value(self.eval(elt, frame)) for elt in expr.elts]

    def _tuple(self, expr: A.TupleExpr, frame: Frame) -> tuple[Any, ...]:
        return tuple(copy_value(self.eval(elt, frame)) for elt in expr.elts)

    def _dict(self, expr: A.DictExpr, frame: Frame) -> dict[Any, Any]:
        result: dict[Any, Any] = {}
        for key_expr, value_expr in zip(expr.keys, expr.values, strict=True):
            key = self.eval(key_expr, frame)
            try:
                check_key(key)
            except Fault as fault:
                raise self._fault_at(fault, key_expr.span) from None
            result[key] = copy_value(self.eval(value_expr, frame))
        return result

    def _unary(self, expr: A.UnaryOp, frame: Frame) -> Any:
        return unary_op(expr.op, self.eval(expr.operand, frame))

    def _binary(self, expr: A.BinOp, frame: Frame) -> Any:
        return binary_op(expr.op, self.eval(expr.left, frame), self.eval(expr.right, frame))

    def _bool_op(self, expr: A.BoolOp, frame: Frame) -> Any:
        value = None
        for operand in expr.values:
            value = self.eval(operand, frame)
            if (expr.op == "or") == bool(value):
                return value
        return value

    def _compare(self, expr: A.Compare, frame: Frame) -> bool:
        left = self.eval(expr.left, frame)
        for op, comparator in zip(expr.ops, expr.comparators, strict=True):
            right = self.eval(comparator, frame)
            if not compare(op, left, right):
                return False
            left = right
        return True

    def _if_exp(self, expr: A.IfExp, frame: Frame) -> Any:
        if self.eval(expr.test, frame):
            return self.eval(expr.body, frame)
        return self.eval(expr.orelse, frame)

    def _arguments(self, expr: A.Call, frame: Frame) -> tuple[list[Any], dict[str, Any]]:
        args = [self.eval(arg, frame) for arg in expr.args]
        kwargs = {kw.name: self.eval(kw.value, frame) for kw in expr.keywords}
        return args, kwargs

    def _call(self, expr: A.Call, frame: Frame) -> Any:
        func = expr.func
        if (
            isinstance(func, A.Attribute)
            and isinstance(func.value, A.Name)
            and func.value.id in NAMESPACE_FUNCTIONS
        ):
            # ADR-0033: declassifiers and LLM calls arrive in Phases 3 and 5. The names can
            # never be rebound (E205), so this is always the namespace.
            name = f"{func.value.id}.{func.attr}"
            raise Fault("R313", f"calling `{name}` is not supported yet", help=[_LATER])
        if isinstance(func, A.Attribute):
            receiver = self.eval(func.value, frame)
            method = find_method(receiver, func.attr)
            if method is None:
                raise Fault("R310", f"{type_name(receiver)} has no method '{func.attr}'")
            if func.attr in MUTATING_METHODS:
                self._check_mutation(func.value, frame, f"with '.{func.attr}()'")
            args, kwargs = self._arguments(expr, frame)
            return method(self, receiver, args, kwargs)
        callee = self.eval(func, frame)
        args, kwargs = self._arguments(expr, frame)
        return self.call(callee, args, kwargs, expr.span.line)

    def _attribute(self, expr: A.Attribute, frame: Frame) -> Any:
        # Methods are not values: a bound method would let another scope change a collection
        # it does not own (ADR-0015). Records and module attributes arrive in Phase 4.
        obj = self.eval(expr.value, frame)
        if type(obj) is Record:
            _check_field(obj, expr.attr)
            return obj.fields[expr.attr]
        if find_method(obj, expr.attr) is not None:
            message = f"methods cannot be used as values; call `.{expr.attr}(...)` directly"
            raise Fault("R310", message)
        raise Fault("R310", f"{type_name(obj)} has no attribute '{expr.attr}'")

    def _subscript(self, expr: A.Subscript, frame: Frame) -> Any:
        return get_item(self.eval(expr.value, frame), self.eval(expr.index, frame))

    def _slice(self, expr: A.Slice, frame: Frame) -> slice:
        parts = [
            None if part is None else self.eval(part, frame)
            for part in (expr.lower, expr.upper, expr.step)
        ]
        return make_slice(*parts)


def execute(
    module: A.Module, resolution: Resolution, source: Source, *, stdout: TextIO | None = None
) -> None:
    """Run a parsed and resolved module. Callers must have checked it first (I9)."""
    Interpreter(source, resolution, stdout if stdout is not None else sys.stdout).run(module)


_LATER: Final = "this version can check the program but cannot run this call yet"


def _not_supported(name: str) -> Callable[[Any, list[Any], dict[str, Any]], Any]:
    def call(caller: Any, args: list[Any], kwargs: dict[str, Any]) -> Any:
        raise Fault("R313", f"calling extern function '{name}' is not supported yet", [_LATER])

    return call


def _check_field(obj: Any, attr: str) -> None:
    if type(obj) is not Record:
        raise Fault("R303", f"cannot set attribute '{attr}' on a {type_name(obj)}")
    if attr not in obj.fields:
        raise Fault("R310", f"record '{obj.type_name}' has no field '{attr}'")


def _construct(record: RecordType, args: list[Any], kwargs: dict[str, Any]) -> Record:
    """``Name(field=value, ...)``: keyword arguments only, every field exactly once."""
    if args:
        raise Fault("R311", f"record '{record.name}' takes keyword arguments only")
    for key in kwargs:
        if key not in record.field_names:
            raise Fault("R311", f"record '{record.name}' has no field '{key}'")
    for key in record.field_names:
        if key not in kwargs:
            raise Fault("R311", f"missing field '{key}' for record '{record.name}'")
    return Record(record.name, {key: copy_value(kwargs[key]) for key in record.field_names})
