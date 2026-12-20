"""Rule 5 and rule 6 of ADR-0084, statically (``S022``, ``S023``; ADR-0093, ADR-0095).

Rule 5: a value that a generated plan passes to a ``dest[...]`` or ``trusted[...]``
parameter, or to any parameter of a ``dangerous`` sink, must be a value the person named:
a constant of the request (ADR-0092), a value of ``[vars]`` or an element of one, an element
of a named list, a value chosen by ``allowlist.match`` or ``allowlist.filter`` from such
values, or a value a person approved or chose. The labels cannot decide this: a literal
the plan wrote is trusted, but the plan's author is the model.

This analysis is separate from the label analysis (ADR-0093, 4) and small on purpose. For
every variable it keeps a :class:`Status`: where each of its possible values comes from
(:class:`Origin`), whether it may be ``None``, and the same for its elements when it is known
to be a list, tuple, dict or record. It follows assignments, mutations (values are copied,
ADR-0015, so a change is visible at the variable), branches, loops to a fixed point and
comprehensions; ``x is None``, ``x is not None`` and ``if x:`` narrow ``x``. Everything it
does not model is "computed by the plan", which rule 5 refuses: the analysis may refuse a
plan the runtime would let run, never the reverse (I8). The runtime check
(:mod:`portun.plan.guard`) decides on the value itself, with the same functions
(:mod:`portun.plan.named`).

Rule 6: ``model=`` of ``llm.ask`` and ``llm.extract`` is left out, or is the configured
model written as text.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Final

from portun import ast as A
from portun.declarations import Declarations, ExternInfo, ParamInfo, match_call, type_text
from portun.diagnostics import ERROR_CODES, Diagnostic, FlowStep
from portun.names import BUILTIN_FUNCTIONS, MUTATING_METHODS, NAMESPACE_FUNCTIONS
from portun.plan import named as N
from portun.plan.rules import PlanRules
from portun.source import Source, Span

MAX_ROUNDS: Final = 64
"""Rounds of a loop before the analysis gives up (``S014``): statuses only grow and have a
bounded depth, so a loop reaches its fixed point long before."""
MAX_DEPTH: Final = 8
"""How deeply nested containers are followed; deeper parts count as not named."""

HELP: Final = (
    'write the value as the request gives it, or read it with vars.get("...")',
    'or choose it from a list of the person: allowlist.match(value, allowlist.named("..."))',
    'or ask a person: human.approve(value, reason="...")',
)
NAMED_HOW: Final = (
    "takes only values the person named: in the request, in [vars], in a named list, "
    "or approved with human.approve"
)
MAYBE_NONE: Final = "may be None: allowlist.match gives None when nothing matches"
TOO_DEEP: Final = "nested too deeply to follow"
FOREIGN_OPTIONS: Final = "chosen from options that the person did not name"


@dataclass(frozen=True, slots=True, order=True)
class Origin:
    """Where a possible value comes from: an expression of the plan, and why it is (or is
    not) a value the person named."""

    line: int
    col: int
    text: str
    why: str
    named: bool
    kind: str = ""
    """``"match"`` for the ``None`` of ``allowlist.match``, which has its own help."""
    excerpts: tuple[str, ...] = field(default=(), compare=False)
    """For a value of the request, the sentence of each place it is in, with the value marked
    (ADR-0097): the rule sees that the value is there, the person reads what the request says
    about it."""


@dataclass(frozen=True, slots=True)
class Status:
    """What the analysis knows about a value."""

    own: frozenset[Origin] = frozenset()
    """Where the value as a whole comes from. Empty for a list, tuple, dict or record that
    the plan writes: such a value is named when all its parts are."""
    none: Origin | None = None
    """Where a ``None`` may come from; ``None`` when the value cannot be ``None``."""
    items: Status | None = None
    """The elements of a list or tuple, the values of a dict, the fields of a record;
    ``None`` when the value is not known to be one of those."""
    keys: Status | None = None
    """The keys of a dict."""


BOTTOM: Final = Status()


@dataclass(frozen=True, slots=True)
class GuardedValue:
    """A value that reaches a parameter rule 5 guards, with where it comes from."""

    line: int
    col: int
    order: int
    function: str
    parameter: str
    argument: str
    origins: tuple[Origin, ...]


@dataclass(frozen=True, slots=True)
class SinkUse:
    function: str
    kind: str
    asks: bool
    lines: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class PlanAnalysis:
    """What the checker found in a generated plan, and what the summary shows."""

    diagnostics: list[Diagnostic] = field(default_factory=list)
    values: tuple[GuardedValue, ...] = ()
    sinks: tuple[SinkUse, ...] = ()
    approvals: int = 0
    confirmations: int = 0
    choices: int = 0


# ---------------------------------------------------------------------------- the lattice


def join(a: Status, b: Status) -> Status:
    if a == b or b == BOTTOM:
        return a
    if a == BOTTOM:
        return b
    nones = [n for n in (a.none, b.none) if n is not None]
    items = None
    if a.items is not None or b.items is not None:
        items = join(parts(a), parts(b))
    keys = None
    if a.keys is not None or b.keys is not None:
        keys = join(a.keys or BOTTOM, b.keys or BOTTOM)
    return Status(a.own | b.own, min(nones) if nones else None, items, keys)


def join_all(statuses: Iterable[Status]) -> Status:
    result = BOTTOM
    for status in statuses:
        result = join(result, status)
    return result


def parts(status: Status) -> Status:
    """The status of an element (a field, a value of a dict) of a value with ``status``.

    Only a list, tuple, dict or record has parts that can be named: the characters of a
    named text are not named (ADR-0093, 4), and neither are the parts of a value whose
    shape the analysis does not know."""
    if status.items is not None:
        return status.items
    if not status.own:
        return BOTTOM
    return Status(
        frozenset(
            replace(o, why=N.LABEL_PART, named=False, kind="", excerpts=()) if o.named else o
            for o in status.own
        )
    )


def iter_parts(status: Status) -> Status:
    """What a loop over a value with ``status`` gets: the keys of a dict, the elements of
    anything else (both, when the value may be either)."""
    if status.keys is None:
        return parts(status)
    return join(status.keys, parts(status))


def problems(status: Status) -> list[Origin]:
    """The origins that make a value not one the person named, the ``None`` ones last."""
    bad: set[Origin] = set()
    nones: set[Origin] = set()
    _collect(status, bad, nones, top=True)
    return [*sorted(bad), *sorted(nones)]


def _collect(status: Status, bad: set[Origin], nones: set[Origin], *, top: bool) -> None:
    bad.update(o for o in status.own if not o.named)
    if status.none is not None:
        nones.add(status.none)
    for inner in (status.items, status.keys):
        if inner is not None:
            _collect(inner, bad, nones, top=False)


def named_origins(status: Status) -> tuple[Origin, ...]:
    found: set[Origin] = set()

    def visit(s: Status) -> None:
        found.update(o for o in s.own if o.named)
        for inner in (s.items, s.keys):
            if inner is not None:
                visit(inner)

    visit(status)
    return tuple(sorted(found))


def cap(status: Status, room: int = MAX_DEPTH) -> Status:
    """``status`` with its parts followed ``room`` levels deep; below that, nothing counts
    as named. This bounds the statuses, so every loop reaches a fixed point."""
    if status.items is None and status.keys is None:
        return status
    if room == 0:
        flat: set[Origin] = set()
        nones: set[Origin] = set()
        _all(status, flat, nones)
        own = frozenset(
            replace(o, why=TOO_DEEP, named=False, excerpts=()) if o.named else o for o in flat
        )
        return Status(own, min(nones) if nones else None)
    return replace(
        status,
        items=None if status.items is None else cap(status.items, room - 1),
        keys=None if status.keys is None else cap(status.keys, room - 1),
    )


def _all(status: Status, found: set[Origin], nones: set[Origin]) -> None:
    found.update(status.own)
    if status.none is not None:
        nones.add(status.none)
    for inner in (status.items, status.keys):
        if inner is not None:
            _all(inner, found, nones)


def approved(status: Status, origin: Origin) -> Status:
    """What ``human.approve`` returns: the person saw the whole value, so every part of it
    that the analysis knows is a part (an element, a key, a field) is approved too."""
    return Status(
        frozenset({origin}),
        None,
        None if status.items is None else approved(status.items, origin),
        None if status.keys is None else approved(status.keys, origin),
    )


Env = dict[str, Status]


def join_envs(envs: Iterable[Env | None]) -> Env | None:
    found = [env for env in envs if env is not None]
    if not found:
        return None
    result = dict(found[0])
    for env in found[1:]:
        for name in result.keys() | env.keys():
            result[name] = join(result.get(name, BOTTOM), env.get(name, BOTTOM))
    return result


# ---------------------------------------------------------------------------- the analysis


class TooComplex(Exception):
    def __init__(self, span: Span) -> None:
        super().__init__("too complex")
        self.span = span


class _Analysis:
    def __init__(
        self,
        source: Source,
        declarations: Declarations,
        rules: PlanRules,
        variables: Mapping[str, Any],
    ) -> None:
        self.source = source
        self.decls = declarations
        self.rules = rules
        self.variables = variables
        self.reports: dict[tuple[str, Span], Diagnostic] = {}
        self.values: dict[tuple[int, str], GuardedValue] = {}
        self.sink_lines: dict[str, set[int]] = {}
        self.loops: list[tuple[list[Env], list[Env]]] = []
        self.ever: list[Env] = [{}]
        """For each scope being analysed, every status each of its variables ever had: what
        a function defined there sees, whenever it is called."""
        self.functions: list[A.FunctionDef] = []

    # -------------------------------------------------------------- entry

    def run(self, module: A.Module) -> PlanAnalysis:
        try:
            self.block(module.body, {})
            for fn in self.functions:
                self.function(fn, dict(self.ever[0]))
        except TooComplex as error:
            self.reports[("S014", error.span)] = Diagnostic(
                code="S014",
                message=ERROR_CODES["S014"],
                file=self.source.path,
                span=error.span,
                label="the values of this loop are too complex to follow (rule 5 of a plan)",
            )
        approvals, confirmations, choices = _counts(module)
        sinks = []
        for name, lines in self.sink_lines.items():
            sink = self.decls.externs[name].sink
            if sink is None:
                continue
            asks = sink.kind == "dangerous" or sink.require_approval
            sinks.append(SinkUse(name, str(sink.kind), asks, tuple(sorted(lines))))
        sinks.sort(key=lambda s: (s.lines[0] if s.lines else 0, s.function))
        values = sorted(self.values.values(), key=lambda v: (v.line, v.col, v.order))
        return PlanAnalysis(
            list(self.reports.values()),
            tuple(values),
            tuple(sinks),
            approvals,
            confirmations,
            choices,
        )

    def function(self, fn: A.FunctionDef, outer: Env) -> None:
        """A function of the plan, with ``outer`` as the variables it can read. Its
        parameters and its result count as computed (ADR-0093, 4)."""
        env = dict(outer)
        why = f"a parameter of {fn.name}(): values that functions receive count as computed"
        for param in fn.params:
            origin = Origin(param.span.line, param.span.col, param.name, why, False)
            env[param.name] = Status(frozenset({origin}))
        self.ever.append({})
        saved = self.loops, self.functions
        self.loops, self.functions = [], []
        self.block(fn.body, env)
        nested = self.functions
        self.loops, self.functions = saved
        mine = self.ever.pop()
        # A function defined inside this one sees its variables as they may ever be.
        inner = join_envs([outer, mine]) or {}
        for each in nested:
            self.function(each, dict(inner))

    # -------------------------------------------------------------- statements

    def block(self, body: list[A.Stmt], env: Env | None) -> Env | None:
        for stmt in body:
            if env is None:
                return None
            env = self.stmt(stmt, env)
        return env

    def stmt(self, stmt: A.Stmt, env: Env) -> Env | None:
        match stmt:
            case A.ExprStmt(value=value):
                self.expr(value, env)
            case A.Assign(targets=targets, value=value):
                status = self.expr(value, env)
                for target in targets:
                    self.assign(target, status, env)
            case A.AugAssign(target=target, value=value):
                self.expr(value, env)
                computed = self.computed(stmt)
                if isinstance(target, A.Name):
                    self.bind(env, target.id, computed)
                else:
                    self.assign(target, computed, env)
            case A.If():
                return self.if_stmt(stmt, env)
            case A.While():
                return self.while_stmt(stmt, env)
            case A.For():
                return self.for_stmt(stmt, env)
            case A.Break():
                if self.loops:
                    self.loops[-1][0].append(dict(env))
                return None
            case A.Continue():
                if self.loops:
                    self.loops[-1][1].append(dict(env))
                return None
            case A.Return(value=value):
                if value is not None:
                    self.expr(value, env)
                return None
            case A.Assert(test=test, msg=msg):
                self.expr(test, env)
                if msg is not None:
                    self.expr(msg, env)
                return self.narrow(test, True, env)
            case A.FunctionDef(params=params):
                for param in params:
                    if param.default is not None:
                        self.expr(param.default, env)
                self.functions.append(stmt)
        return env

    def if_stmt(self, stmt: A.If, env: Env) -> Env | None:
        self.expr(stmt.test, env)
        then = self.block(stmt.body, self.narrow(stmt.test, True, dict(env)))
        other = self.block(stmt.orelse, self.narrow(stmt.test, False, dict(env)))
        return join_envs([then, other])

    def loop(self, stmt: A.Stmt, env: Env, body: Any) -> tuple[Env, list[Env]]:
        """Run ``body(state)`` until the state at the head of the loop stops changing.
        Returns that state and the states at every ``break``."""
        state = env
        for _ in range(MAX_ROUNDS):
            breaks: list[Env] = []
            continues: list[Env] = []
            self.loops.append((breaks, continues))
            out = body(dict(state))
            self.loops.pop()
            after = join_envs([env, out, *continues]) or env
            if after == state:
                return state, breaks
            state = after
        raise TooComplex(_first_line(stmt.span, self.source))

    def while_stmt(self, stmt: A.While, env: Env) -> Env | None:
        def body(state: Env) -> Env | None:
            self.expr(stmt.test, state)
            return self.block(stmt.body, self.narrow(stmt.test, True, state))

        state, breaks = self.loop(stmt, env, body)
        return join_envs([self.narrow(stmt.test, False, dict(state)), *breaks])

    def for_stmt(self, stmt: A.For, env: Env) -> Env | None:
        element = iter_parts(self.expr(stmt.iter, env))

        def body(state: Env) -> Env | None:
            self.assign(stmt.target, element, state)
            return self.block(stmt.body, state)

        state, breaks = self.loop(stmt, env, body)
        return join_envs([state, *breaks])

    def narrow(self, test: A.Expr, truth: bool, env: Env) -> Env:
        """``env`` where ``test`` was ``truth``: a variable tested against ``None`` (or for
        truth) cannot be ``None`` on the branch where the test says so."""
        match test:
            case A.Compare(left=A.Name(id=name), ops=[op], comparators=[A.Constant(value=None)]):
                if op in ("is not", "!=", "is", "==") and (op in ("is not", "!=")) == truth:
                    self._not_none(env, name)
            case A.Name(id=name):
                if truth:
                    self._not_none(env, name)
            case A.UnaryOp(op="not", operand=operand):
                self.narrow(operand, not truth, env)
            case A.BoolOp(op="and", values=values) if truth:
                for value in values:
                    self.narrow(value, True, env)
            case A.BoolOp(op="or", values=values) if not truth:
                for value in values:
                    self.narrow(value, False, env)
        return env

    def _not_none(self, env: Env, name: str) -> None:
        if name in env and env[name].none is not None:
            env[name] = replace(env[name], none=None)

    def bind(self, env: Env, name: str, status: Status) -> None:
        env[name] = status
        scope = self.ever[-1]
        scope[name] = join(scope.get(name, BOTTOM), status)

    def assign(self, target: A.Expr, status: Status, env: Env) -> None:
        match target:
            case A.Name(id=name):
                self.bind(env, name, status)
            case A.TupleExpr(elts=elts) | A.ListExpr(elts=elts):
                element = parts(status)
                for elt in elts:
                    self.assign(elt, element, env)
            case A.Subscript(value=container, index=index):
                key = self.expr(index, env)
                self.place(container, env, status, key)
            case A.Attribute(value=container):
                self.place(container, env, status, None)

    def place(self, container: A.Expr, env: Env, item: Status, key: Status | None) -> None:
        """``item`` (with ``key``, for a dict) was stored into the value at ``container``."""
        depth = 0
        root: A.Expr = container
        while isinstance(root, A.Subscript | A.Attribute):
            if isinstance(root, A.Subscript):
                self.expr(root.index, env)
            root = root.value
            depth += 1
        if not isinstance(root, A.Name) or root.id not in env:
            return
        self.bind(env, root.id, cap(_stored(env[root.id], depth, item, key)))

    # -------------------------------------------------------------- expressions

    def expr(self, expr: A.Expr, env: Env) -> Status:
        match expr:
            case A.Constant(value=value):
                return self.constant(expr, value)
            case A.UnaryOp(op="-" | "+", operand=A.Constant(value=value)) if N.is_number(value):
                return self.constant(expr, -value if expr.op == "-" else value)
            case A.Name(id=name):
                return env.get(name, BOTTOM)
            case A.FString(parts=pieces):
                for piece in pieces:
                    if isinstance(piece, A.FormattedValue):
                        self.expr(piece.value, env)
                return self.computed(expr)
            case A.ListExpr(elts=elts) | A.TupleExpr(elts=elts):
                return cap(Status(items=join_all([self.expr(e, env) for e in elts])))
            case A.DictExpr(keys=keys, values=values):
                found_keys, found_values = BOTTOM, BOTTOM
                for key, value in zip(keys, values, strict=True):
                    found_keys = join(found_keys, self.expr(key, env))
                    found_values = join(found_values, self.expr(value, env))
                return cap(Status(items=found_values, keys=found_keys))
            case A.ListComp() | A.DictComp():
                return self.comprehension(expr, env)
            case A.IfExp(test=test, body=body, orelse=orelse):
                self.expr(test, env)
                then_env = self.narrow(test, True, dict(env))
                else_env = self.narrow(test, False, dict(env))
                result = join(self.expr(body, then_env), self.expr(orelse, else_env))
                self._merge_back(env, [then_env, else_env])
                return result
            case A.Call():
                return self.call(expr, env)
            case A.Attribute(value=value):
                return parts(self.expr(value, env))
            case A.Subscript(value=value, index=A.Slice() as piece):
                status = self.expr(value, env)
                for bound in (piece.lower, piece.upper, piece.step):
                    if bound is not None:
                        self.expr(bound, env)
                part = Origin(*self._at(expr), N.LABEL_PART, False)
                return Status(frozenset({part}), None, status.items, None)
            case A.Subscript(value=value, index=index):
                status = self.expr(value, env)
                self.expr(index, env)
                return parts(status)
            case A.UnaryOp(operand=operand):
                self.expr(operand, env)
            case A.BinOp(left=left, right=right):
                self.expr(left, env)
                self.expr(right, env)
            case A.BoolOp(values=values):
                for value in values:
                    self.expr(value, env)
            case A.Compare(left=left, comparators=comparators):
                self.expr(left, env)
                for comparator in comparators:
                    self.expr(comparator, env)
        return self.computed(expr)

    def constant(self, expr: A.Expr, value: Any) -> Status:
        if value is None:
            return Status(none=Origin(*self._at(expr), N.LABEL_NONE, False))
        why = N.literal_why(value, self.rules.request, self.variables)
        if why is None:
            return Status(frozenset({Origin(*self._at(expr), N.literal_label(value), False)}))
        excerpts = self.rules.request.excerpts(value) if why == N.REQUEST_WHY else ()
        return Status(frozenset({Origin(*self._at(expr), why, True, excerpts=excerpts)}))

    def computed(self, node: A.Node) -> Status:
        return Status(frozenset({Origin(*self._at(node), N.LABEL_COMPUTED, False)}))

    def comprehension(self, expr: A.ListComp | A.DictComp, env: Env) -> Status:
        own = {n for gen in expr.generators for n in _target_names(gen.target)}
        result = BOTTOM
        for _ in range(MAX_ROUNDS):
            inner = dict(env)
            for gen in expr.generators:
                self.assign(gen.target, iter_parts(self.expr(gen.iter, inner)), inner)
                for cond in gen.ifs:
                    self.expr(cond, inner)
                    self.narrow(cond, True, inner)
            if isinstance(expr, A.ListComp):
                result = cap(Status(items=self.expr(expr.elt, inner)))
            else:
                key = self.expr(expr.key, inner)
                result = cap(Status(items=self.expr(expr.value, inner), keys=key))
            before = dict(env)
            self._merge_back(env, [inner], skip=own)
            if env == before:
                return result
        raise TooComplex(expr.span)

    def _merge_back(self, env: Env, others: list[Env], skip: set[str] | None = None) -> None:
        """Changes made to variables while evaluating a part of an expression (a mutation in
        a comprehension or a branch of ``... if ... else ...``) count for the variable."""
        for name in list(env):
            if skip and name in skip:
                continue
            for other in others:
                if name in other and other[name] != env[name]:
                    env[name] = join(env[name], other[name])

    # -------------------------------------------------------------- calls

    def call(self, call: A.Call, env: Env) -> Status:
        func = call.func
        if isinstance(func, A.Attribute) and isinstance(func.value, A.Name):
            namespace = func.value.id
            if namespace in NAMESPACE_FUNCTIONS and func.attr in NAMESPACE_FUNCTIONS[namespace]:
                return self.namespace(call, namespace, func.attr, env)
        if isinstance(func, A.Attribute):
            self.expr(func.value, env)
            statuses = self.arguments(call, env)
            if func.attr in MUTATING_METHODS:
                self.mutate(func.value, func.attr, call, statuses, env)
            return self.computed(call)
        statuses = self.arguments(call, env)
        if isinstance(func, A.Name):
            name = func.id
            info = self.decls.externs.get(name)
            if info is not None:
                return self.extern(call, info, statuses)
            if name in self.decls.records:
                return cap(Status(items=join_all(statuses.values())))
            if name in BUILTIN_FUNCTIONS:
                return self.computed(call)
            why = "the result of a function of the plan"
            return Status(frozenset({Origin(*self._at(call), why, False)}))
        self.expr(func, env)
        return self.computed(call)

    def arguments(self, call: A.Call, env: Env) -> dict[int, Status]:
        found: dict[int, Status] = {}
        for arg in call.args:
            found[id(arg)] = self.expr(arg, env)
        for keyword in call.keywords:
            found[id(keyword.value)] = self.expr(keyword.value, env)
        return found

    def mutate(
        self,
        receiver: A.Expr,
        method: str,
        call: A.Call,
        statuses: dict[int, Status],
        env: Env,
    ) -> None:
        args = [statuses[id(arg)] for arg in call.args]
        if method == "append" and args:
            self.place(receiver, env, args[0], None)
        elif method == "insert" and len(args) >= 2:
            self.place(receiver, env, args[1], None)
        elif method == "extend" and args:
            self.place(receiver, env, iter_parts(args[0]), None)
        elif method == "update" and args:
            other = args[0]
            keys = other.keys if other.keys is not None else iter_parts(other)
            self.place(receiver, env, parts(other), keys)

    def extern(self, call: A.Call, info: ExternInfo, statuses: dict[int, Status]) -> Status:
        params = [(p.name, p.has_default) for p in info.params]
        mapping, error = match_call(info.name, params, call)
        if error is None:
            for order, param in enumerate(info.params):
                arg = mapping.get(param.name)
                if param.requires_trusted and arg is not None:
                    self.guard(call, info, param, order, arg, statuses[id(arg)])
        if info.sink is not None:
            self.sink_lines.setdefault(info.name, set()).add(call.span.line)
        why = f"the result of {info.name}(), not a value the person named"
        return _shape(info.returns, Origin(*self._at(call), why, False), self.decls, 0)

    def guard(
        self,
        call: A.Call,
        info: ExternInfo,
        param: ParamInfo,
        order: int,
        arg: A.Expr,
        status: Status,
    ) -> None:
        """Rule 5 at one argument: every possible value is one the person named."""
        key = (id(call), param.name)
        found = problems(status)
        if not found:
            self.reports.pop(("S022", arg.span), None)
            self.values[key] = GuardedValue(
                call.span.line,
                call.span.col,
                order,
                info.name,
                param.name,
                self._text(arg),
                named_origins(status),
            )
            return
        self.values.pop(key, None)
        origin = found[0]
        text = self._text(arg)
        flow: list[FlowStep] = []
        if origin.text != text:
            flow = [
                FlowStep(origin.text, self.source.path, origin.line, ""),
                FlowStep(text, self.source.path, arg.span.line, ""),
            ]
        ptype = f"`{param.name}: {type_text(param.annotation)}`"
        if param.qualifier is None:
            note = f"parameter {ptype} of {info.name}(), a dangerous sink, {NAMED_HOW}"
        else:
            note = f"parameter {ptype} of {info.name}() {NAMED_HOW}"
        if origin.kind == "match":
            help = [f"test it before the call, for example: if {text} is None: continue"]
        else:
            help = list(HELP)
        self.reports[("S022", arg.span)] = Diagnostic(
            code="S022",
            message=ERROR_CODES["S022"],
            file=self.source.path,
            span=arg.span,
            label=origin.why,
            notes=[note],
            help=help,
            flow=flow,
        )

    def namespace(self, call: A.Call, namespace: str, name: str, env: Env) -> Status:
        statuses = self.arguments(call, env)
        params = NAMESPACE_FUNCTIONS[namespace][name]
        mapping, _ = match_call(f"{namespace}.{name}", params, call)

        def given(param: str) -> Status:
            arg = mapping.get(param)
            return BOTTOM if arg is None else statuses[id(arg)]

        def origin(why: str, named: bool, kind: str = "") -> Origin:
            return Origin(*self._at(call), why, named, kind)

        if namespace == "vars" and name == "get":
            arg = mapping.get("name")
            if isinstance(arg, A.Constant) and type(arg.value) is str:
                if arg.value in self.variables:
                    return _vars_status(origin, arg.value, self.variables[arg.value])
                return BOTTOM  # E217 says the name is unknown; nothing runs
            if not self.variables:
                return BOTTOM
            return join_all(_vars_status(origin, n, v) for n, v in self.variables.items())
        if namespace == "vars" and name == "project_dir":
            return Status(
                frozenset({origin("the folder of the project, not a value of [vars]", False)})
            )
        if namespace == "allowlist" and name == "named":
            arg = mapping.get("name")
            list_name = arg.value if isinstance(arg, A.Constant) else "?"
            whole = origin(f"the named list {list_name}", True)
            element = origin(f"on the named list {list_name}", True)
            return Status(frozenset({whole}), items=Status(frozenset({element})))
        if namespace == "allowlist" and name in ("match", "filter"):
            options = mapping.get("options")
            # What a choice can be: an element of the options (a key, if they were a dict).
            choices = iter_parts(given("options"))
            if problems(choices) and options is not None:
                chosen = Origin(*self._at(options), FOREIGN_OPTIONS, False)
            else:
                why = f"chosen by allowlist.{name} among values the person named"
                chosen = origin(why, True)
            if name == "match":
                return Status(frozenset({chosen}), origin(MAYBE_NONE, False, "match"))
            return Status(items=Status(frozenset({chosen})))
        if namespace == "human" and name == "choose":
            return Status(frozenset({origin("chosen by a person", True)}))
        if namespace == "human" and name == "approve":
            return approved(given("value"), origin("approved by a person", True))
        if namespace == "human" and name == "confirm":
            return Status(
                frozenset({origin("an answer of human.confirm, which names no value", False)})
            )
        if namespace == "llm" and name in ("ask", "extract"):
            model = mapping.get("model")
            if model is not None:
                self.model(model)
            return Status(frozenset({origin("an answer of the model", False)}))
        return self.computed(call)

    def model(self, expr: A.Expr) -> None:
        """Rule 6 (``S023``): the model is the configured one, written as text."""
        configured = self.rules.model
        if (
            configured is not None
            and isinstance(expr, A.Constant)
            and type(expr.value) is str
            and expr.value == configured
        ):
            return
        label, help = N.model_problem(configured)
        self.reports[("S023", expr.span)] = Diagnostic(
            code="S023",
            message=ERROR_CODES["S023"],
            file=self.source.path,
            span=expr.span,
            label=label,
            help=[help],
        )

    # -------------------------------------------------------------- helpers

    def _at(self, node: A.Node) -> tuple[int, int, str]:
        return node.span.line, node.span.col, self._text(node)

    def _text(self, node: A.Node) -> str:
        span = node.span
        line = self.source.of(span).line_text(span.line)
        if span.end_line != span.line:
            return line[span.col - 1 :].rstrip() + " ..."
        return line[span.col - 1 : span.end_col - 1]


def _stored(status: Status, depth: int, item: Status, key: Status | None) -> Status:
    """``status`` after ``item`` was stored ``depth`` levels inside it (weakly: the old
    parts stay possible)."""
    if depth == 0:
        items = join(parts(status), item)
        keys = status.keys
        if key is not None and keys is not None:
            keys = join(keys, key)
        return replace(status, items=items, keys=keys)
    inner = _stored(parts(status), depth - 1, item, key)
    return replace(status, items=join(parts(status), inner))


def _vars_status(origin: Any, name: str, value: Any) -> Status:
    """A value of ``[vars]``: named, and so is each element of a list (ADR-0083: a value is
    text, a number, a boolean or a list of those, so the elements have no parts)."""
    found = origin(f"[vars] {name}", True)
    if type(value) is list:
        return Status(frozenset({found}), items=Status(frozenset({found})))
    return Status(frozenset({found}))


def _shape(
    annotation: A.TypeExpr | None, origin: Origin, decls: Declarations, depth: int
) -> Status:
    """The status of a value of the declared type ``annotation`` that comes from ``origin``:
    its parts come from there too."""
    own = frozenset({origin})
    if annotation is None or depth > MAX_DEPTH:
        return Status(own)
    name, args = annotation.name, annotation.args
    if name in ("private", "trusted", "dest", "untrusted", "public") and args:
        return _shape(args[0], origin, decls, depth)
    if name in ("list", "tuple") and args:
        items = join_all(_shape(arg, origin, decls, depth + 1) for arg in args)
        return Status(own, items=items)
    if name == "dict" and len(args) == 2:
        return Status(
            own,
            items=_shape(args[1], origin, decls, depth + 1),
            keys=_shape(args[0], origin, decls, depth + 1),
        )
    record = decls.records.get(name)
    if record is not None:
        fields = [_shape(f.annotation, origin, decls, depth + 1) for f in record.fields.values()]
        return Status(own, items=join_all(fields) if fields else BOTTOM)
    return Status(own)


def _target_names(target: A.Expr) -> set[str]:
    match target:
        case A.Name(id=name):
            return {name}
        case A.TupleExpr(elts=elts) | A.ListExpr(elts=elts):
            return {n for elt in elts for n in _target_names(elt)}
    return set()


def _counts(module: A.Module) -> tuple[int, int, int]:
    """Count each human call site once, including calls inside loops (ADR-0104)."""
    counts = {"approve": 0, "confirm": 0, "choose": 0}

    def visit(node: object) -> None:
        if isinstance(node, A.Call):
            func = node.func
            if (
                isinstance(func, A.Attribute)
                and isinstance(func.value, A.Name)
                and func.value.id == "human"
                and func.attr in counts
            ):
                counts[func.attr] += 1
        if isinstance(node, A.Node):
            for name in node.__dataclass_fields__:
                visit(getattr(node, name))
        elif isinstance(node, list):
            for value in node:
                visit(value)

    visit(module)
    return counts["approve"], counts["confirm"], counts["choose"]


def _first_line(span: Span, source: Source) -> Span:
    if span.end_line == span.line:
        return span
    end = len(source.of(span).line_text(span.line)) + 1
    return Span(span.line, span.col, span.line, max(end, span.col + 1), span.file)


def analyze_plan(
    module: A.Module,
    source: Source,
    declarations: Declarations,
    rules: PlanRules,
    variables: Mapping[str, Any],
) -> PlanAnalysis:
    """Check rule 5 and rule 6 in a generated plan that has no other errors."""
    return _Analysis(source, declarations, rules, variables).run(module)
