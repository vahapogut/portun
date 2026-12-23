"""The static label checker (SPEC §5, §6): invariants I1-I4 are enforced before a program runs.

The checker is an abstract interpreter over the AST. It walks the program like the runtime
does, but with :class:`~portun.abstract.AValue` instead of values: every variable holds one
label (sound because collections have value semantics, ADR-0015), plus a shape that tells
which functions and records a value can be.

Labels follow §6:

* **explicit flows** (§6.1): results of operators, built-ins, f-strings and methods join their
  operands; ``container[index]`` joins both; mutation joins the collection with the new
  value, the key and ``data_pc``; ``@source`` results carry their declared label;
* **implicit flows** (§6.2): ``data_pc`` joins the labels of enclosing ``if``/``while``
  conditions and every assignment stores ``value ⊔ data_pc``; after a conditional
  ``continue``, ``break`` or ``return`` the rest of the block runs under the raised label; a
  loop over untrusted data taints its loop variable and the variables it carries, and every
  variable assigned in its body at loop exit;
* **parameters** (ADR-0070): a parameter is a variable written when the call happens, so it
  holds ``argument ⊔ data_pc`` of the call. How deep a recursion went is decided by its
  control flow, loops included, so a function that may be called while one of its calls is
  still running (``blocks.recursive_functions``) gets ``argument ⊔ control_pc`` instead;
* **control** (§6.3): ``control_pc`` joins every enclosing condition and iterable, through
  calls, and sinks under untrusted control are ``S003`` unless declared otherwise;
* **declassifiers** (§6.4) and **sink checks** (§6.5): ``S001``, ``S002``, ``S003``,
  ``S012``, ``S013``;
* **Python objects** (§8.2, ADR-0050): every operation that may run code of a Python object
  (a *handle*) adds its inputs and ``control_pc`` to one program-wide *handle label*, and every
  value that comes out of such an operation carries it. The analysis is repeated until that
  label is stable (at most three runs: the lattice has height two). The runtime uses the same
  label as a floor, so both agree on operations that did not run (I8).

* **asserts** (ADR-0068): an ``assert`` is an exit of the whole program, so the label of its
  test and the control label around it join the *abort label*, which every later sink check
  adds to ``control_pc``: in the same block, after the call that asserted, and in functions
  called later. Data labels are not changed. The runtime keeps the same label
  (``Interpreter.abort``) with the same rules (I8).

* **fakes that answer in order** (ADR-0059): with a scripted model or person, which answer a
  call gets depends on every call before it. Each such call then adds both pcs to the
  program-wide handle label, and every answer carries it, so a call under untrusted control
  makes every later answer untrusted (test programs always; ``run_source`` when its services
  answer in order).

``data_pc`` and ``control_pc`` also carry confidentiality, so private data that steers a
branch makes the values assigned in it private, and a public sink called under private
control is ``S002`` (ADR-0035, the more secure reading of §6.2).

Functions are analysed per call context (argument values, both pcs and everything the
function can observe through its closure), memoized, with fixed-point iteration for
recursion. Loops iterate to a fixed point as well. If an analysis does not converge, the
affected values fall back to ``(untrusted, private)``.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field, replace

from portun import ast as A
from portun.abstract import (
    BOOL,
    BOTTOM_VALUE,
    EMPTY,
    FLOAT,
    INT,
    NONE,
    NUMBER,
    STR,
    TOP_SHAPE,
    AValue,
    Flow,
    Shape,
    Step,
    Target,
    combined,
    container,
    join_values,
    kind_shape,
    labels_only,
)
from portun.allowlists import named_list_text
from portun.blocks import (
    field_writes,
    has_assert,
    mutated_names,
    recursive_functions,
    sub_nodes,
    written_names,
)
from portun.declarations import (
    Declarations,
    ExternInfo,
    RecordInfo,
    SinkKind,
    match_call,
    private_argument,
    type_text,
)
from portun.diagnostics import (
    ASSEMBLED_LABEL,
    ERROR_CODES,
    FILTER_LIMIT_HELP,
    FILTER_LIMIT_UNTRUSTED,
    Diagnostic,
    FlowStep,
    after_assert,
    assembled_help,
    call_decided_by_untrusted_data,
)
from portun.fields import labels_for, private_write, source_fields
from portun.labels import (
    BOTTOM,
    TOP,
    Choice,
    Confidentiality,
    Integrity,
    Label,
    SourceRef,
    combine,
)
from portun.names import BUILTIN_FUNCTIONS, MUTATING_METHODS, NAMESPACE_FUNCTIONS, TEST_FUNCTIONS
from portun.resolver import Resolution, comprehension_names, place_root
from portun.source import Source, Span

MAX_LOOP_ROUNDS = 20
MAX_RECURSION_ROUNDS = 10
MAX_FALLBACK_ROUNDS = 50
"""Rounds after the ``(untrusted, private)`` fallback, where only shapes can still grow; a loop
or recursion that does not settle within them is rejected (S014, ADR-0039)."""
MAX_CALL_DEPTH = 100
"""Nested call contexts under analysis; deeper programs are rejected (S014, ADR-0039)."""
MAX_FLOW_DISPLAY = 6
_TOO_COMPLEX_HELP = [
    "functions created anew on each pass cannot be followed",
    "define them once, at the top level",
]
_RECURSION_LIMIT = 20_000
MAX_HANDLE_ROUNDS = 5
"""Runs of the whole analysis until the handle label is stable; five always suffice."""
PICK = Label(choice=Choice.PICKED)
SEVERAL = Label(choice=Choice.SEVERAL)
"""What ``allowlist.filter`` adds to its result in the same case (ADR-0079)."""
"""What ``allowlist.match`` adds to its result when the matched value is not the program's own
(ADR-0067)."""
HANDLE_SHAPE = kind_shape("handle")
"""A Python object, such as an imported module."""
PY_SHAPE = Shape(
    kinds=frozenset({"handle", "str", "int", "float", "bool", "none", "list", "tuple", "dict"}),
    deep=True,
)
"""What an operation on a Python object can return: a handle, or plain data copied from
Python, nested in any way (runtime/python_bridge.py)."""
_HELP_WIDTH = 34

_STR_TO_STR = frozenset(
    {"lower", "upper", "title", "capitalize", "strip", "lstrip", "rstrip", "replace", "join"}
)
_TO_BOOL = frozenset({"startswith", "endswith", "isdigit", "isalpha", "isalnum", "isspace"})
_TO_INT = frozenset({"find", "count", "index"})
_TO_NONE = frozenset({"append", "extend", "insert", "remove", "reverse", "sort", "clear", "update"})


# ---------------------------------------------------------------------- analysis state


@dataclass(slots=True)
class Scope:
    """One activation of a function (or the module) as seen by the analysis."""

    id: int
    defn: A.FunctionDef | None
    parent: Scope | None
    local_names: frozenset[str]
    current: dict[str, AValue] | None = None
    """The environment at the point where this scope is suspended (while it is active)."""
    exit_env: dict[str, AValue] = field(default_factory=dict)
    """The environment when the scope finished, for closures that outlive it."""


@dataclass(slots=True)
class State:
    env: dict[str, AValue]
    data_pc: AValue
    control_pc: AValue
    iter_pc: AValue
    """Iteration labels of the loops around this point in the current function: a ``return``
    inside a loop over untrusted data reveals that the loop ran."""

    def copy(self) -> State:
        return State(dict(self.env), self.data_pc, self.control_pc, self.iter_pc)

    def raised(self, value: AValue) -> State:
        """The same environment under pcs raised by ``value`` (short-circuit operands)."""
        return State(
            self.env, self.data_pc.taint(value), self.control_pc.taint(value), self.iter_pc
        )


def _operation(*operands: AValue) -> AValue:
    """The result of one operation: the joined shape, and the label of
    :func:`portun.labels.combine` (ADR-0067)."""
    return join_values(operands).with_label(combine(operand.label for operand in operands))


def _join_pc(a: AValue | None, b: AValue | None) -> AValue | None:
    if a is None:
        return b
    if b is None:
        return a
    return a.taint(b)


@dataclass(slots=True)
class Outcome:
    """How a statement can finish: normally (``state``), or by an early exit."""

    state: State | None
    breaks: list[State] = field(default_factory=list)
    continues: list[State] = field(default_factory=list)
    returns: list[AValue] = field(default_factory=list)
    return_envs: list[dict[str, AValue]] = field(default_factory=list)
    break_pc: AValue | None = None
    continue_pc: AValue | None = None
    return_pc: AValue | None = None

    def merge_exits(self, other: Outcome) -> None:
        self.breaks += other.breaks
        self.continues += other.continues
        self.returns += other.returns
        self.return_envs += other.return_envs
        self.break_pc = _join_pc(self.break_pc, other.break_pc)
        self.continue_pc = _join_pc(self.continue_pc, other.continue_pc)
        self.return_pc = _join_pc(self.return_pc, other.return_pc)

    def exit_pc(self) -> AValue | None:
        return _join_pc(_join_pc(self.break_pc, self.continue_pc), self.return_pc)


_Round = tuple[Outcome, dict[str, AValue], AValue, dict[str, AValue]]
"""One loop round: its outcome, the next loop head, the next iteration label, the exit env."""


@dataclass(slots=True)
class _Context:
    key: tuple[object, ...]
    result: AValue = BOTTOM_VALUE
    recursive: bool = False
    unstable: bool = False


def join_envs(envs: list[dict[str, AValue]]) -> dict[str, AValue]:
    if not envs:
        return {}
    result = dict(envs[0])
    for env in envs[1:]:
        for name, value in env.items():
            old = result.get(name)
            result[name] = value if old is None else old | value
    return result


# ---------------------------------------------------------------------- syntactic helpers


def names_read_in_functions(body: list[A.Stmt]) -> frozenset[str]:
    """Every name that appears inside the body of some function (a superset of the enclosing
    variables that functions can read)."""
    names: set[str] = set()
    for fn in _function_defs(body):
        stack: list[A.Node] = list(fn.body)
        while stack:
            node = stack.pop()
            if isinstance(node, A.Name):
                names.add(node.id)
            stack.extend(sub_nodes(node))
    return frozenset(names)


def _function_defs(body: list[A.Stmt]) -> Iterator[A.FunctionDef]:
    for stmt in body:
        match stmt:
            case A.FunctionDef(body=inner):
                yield stmt
                yield from _function_defs(inner)
            case A.If(body=inner, orelse=orelse):
                yield from _function_defs(inner)
                yield from _function_defs(orelse)
            case A.While(body=inner) | A.For(body=inner):
                yield from _function_defs(inner)


def _starts_with_name(expr: str, name: str) -> bool:
    return expr == name or expr.startswith((f"{name}.", f"{name}["))


# ---------------------------------------------------------------------- the checker


class Checker:
    def __init__(
        self,
        module: A.Module,
        source: Source,
        resolution: Resolution,
        decls: Declarations,
        handle_label: AValue = BOTTOM_VALUE,
        *,
        ordered_llm: bool = False,
        ordered_human: bool = False,
        script_labels: dict[str, AValue] | None = None,
        variables: Mapping[str, object] | None = None,
    ) -> None:
        self.module = module
        self.variables = variables if variables is not None else {}
        """``[vars]`` of ``portun.toml`` (ADR-0083): only the types are used here."""
        self.script_labels = script_labels if script_labels is not None else {}
        """ADR-0080: the assumed label of the scripted answers of each extern function."""
        self.script_seen: dict[str, AValue] = {}
        """What decides, for each scripted function, whether a call or a script happens."""
        self._ordered_llm = ordered_llm
        """The model answers in order (``llm.script``, a scripted fixture): ADR-0059."""
        self._ordered_human = ordered_human
        """The person answers in order (``human.script``): ADR-0059."""
        self.handle_label = handle_label.with_shape(PY_SHAPE)
        """The assumed label of every value that comes out of a Python object."""
        self.handle_seen = BOTTOM_VALUE
        """The join of the inputs and control pcs of every operation on a Python object."""
        self.abort = BOTTOM_VALUE
        """ADR-0068: the join of every ``assert`` that may have run before the point under
        analysis (the label of its test and its control label). Sink checks add it to
        ``control_pc``. It only grows while the program is walked in execution order; a loop or
        a recursive function is walked again when it grew, and a function summary is kept per
        abort label, with the label the call leaves behind."""
        self._python = any(isinstance(stmt, A.Import) for stmt in module.body)
        self._recursive = recursive_functions(module.body)
        """ADR-0070: functions whose parameters are bound under the control label."""
        self.source = source
        self.resolution = resolution
        self.decls = decls
        self.diagnostics: dict[tuple[str, Span, str], Diagnostic] = {}
        self.module_scope = Scope(0, None, None, resolution.module_names)
        self.scopes: dict[int, Scope] = {0: self.module_scope}
        self.scope = self.module_scope
        self._scope_ids: dict[tuple[object, ...], int] = {}
        self._summaries: dict[tuple[object, ...], tuple[AValue, AValue]] = {}
        """Per call context: the result, and the abort label after the call (ADR-0068)."""
        self._stack: list[_Context] = []
        self._analyzed: set[A.FunctionDef] = set()
        self._def_scopes: dict[A.FunctionDef, Scope] = {}
        self._written_cache: dict[int, frozenset[str]] = {}
        self._assert_cache: dict[int | tuple[int, int], bool] = {}
        self._read_in_functions = names_read_in_functions(module.body)

    # ------------------------------------------------------------------ entry point

    def run(self) -> list[Diagnostic]:
        state = State({}, BOTTOM_VALUE, BOTTOM_VALUE, BOTTOM_VALUE)
        self.module_scope.current = state.env
        out = self._block(self.module.body, state)
        final = out.state.env if out.state is not None else state.env
        self.module_scope.current = final
        self.module_scope.exit_env = final
        self._analyze_uncalled()
        return sorted(self.diagnostics.values(), key=lambda d: (d.span.line, d.span.col, d.code))

    def _analyze_uncalled(self) -> None:
        """Functions that are never called are still checked, with unknown trusted inputs."""
        pending = True
        while pending:
            pending = False
            for fn in _function_defs(self.module.body):
                parent = self._def_scopes.get(fn)
                if fn in self._analyzed or parent is None:
                    continue
                self._analyzed.add(fn)
                args = {p.name: AValue(shape=TOP_SHAPE) for p in fn.params}
                caller = State(dict(self.module_scope.exit_env), *[BOTTOM_VALUE] * 3)
                self.scope = self.module_scope
                # A call that nobody makes comes after no ``assert`` (ADR-0068).
                self.abort = BOTTOM_VALUE
                self._call_function(Target(fn, parent.id), args, None, caller, BOTTOM_VALUE)
                pending = True

    # ------------------------------------------------------------------ helpers

    def _text(self, node: A.Node) -> str:
        span = node.span
        line = self.source.of(span).line_text(span.line)
        if span.end_line != span.line:
            return line[span.col - 1 :].rstrip() + " ..."
        return line[span.col - 1 : span.end_col - 1]

    def _written(self, body: list[A.Stmt]) -> frozenset[str]:
        key = id(body)
        names = self._written_cache.get(key)
        if names is None:
            names = self._written_cache[key] = written_names(body)
        return names

    def _has_assert(self, body: list[A.Stmt]) -> bool:
        key = id(body)
        found = self._assert_cache.get(key)
        if found is None:
            found = self._assert_cache[key] = has_assert(body)
        return found

    def _rest_has_assert(self, body: list[A.Stmt], index: int) -> bool:
        """Whether a statement after ``body[index]`` is, or holds, an ``assert``."""
        key = (id(body), index)
        found = self._assert_cache.get(key)
        if found is None:
            found = self._assert_cache[key] = has_assert(body[index + 1 :])
        return found

    def _aborts(self, reason: AValue) -> None:
        """ADR-0068: an ``assert`` ran, or could have run, under ``reason``: what follows only
        runs because it did not stop the program."""
        reason = reason.without_choice()  # the abort label only decides S002 and S003
        if not reason.label.flows_to(self.abort.label):
            self.abort = self.abort.taint(reason)

    def _ref(self, name: str, line: int) -> SourceRef:
        return SourceRef(name, self.source.path, line)

    def _origin(self, label: Label, shape: Shape, expr: str, line: int) -> AValue:
        """A value that enters the program here (a source call, a private field)."""
        step = (Step(expr, line, label.describe(), "source"),)
        return AValue(
            label,
            shape,
            step if label.untrusted else (),
            step if label.private else (),
        )

    def _fallback(self, value: AValue, what: str, line: int) -> AValue:
        """``(untrusted, private)`` when an analysis does not converge (SPEC Phase 2)."""
        # The row-content bit is unreachable without a trusted field declaration.
        # Keep ordinary fallback diagnostics stable for those programs.
        top = (
            TOP
            if any(r.split_integrity for r in self.decls.records.values())
            else replace(TOP, row_control=False)
        )
        origin = self._origin(top, value.shape, f"{what} (too complex to analyze)", line)
        return value.join(origin)

    def _lookup(self, name: str, state: State) -> AValue:
        scope: Scope | None = self.scope
        if name in self.scope.local_names:
            return state.env.get(name, BOTTOM_VALUE)
        scope = self.scope.parent
        while scope is not None:
            if name in scope.local_names:
                env = scope.current if scope.current is not None else scope.exit_env
                return env.get(name, BOTTOM_VALUE)
            scope = scope.parent
        if name in BUILTIN_FUNCTIONS:
            return AValue(
                shape=Shape(funcs=frozenset({Target(builtin=name)}), kinds=frozenset({"func"}))
            )
        return BOTTOM_VALUE

    # ------------------------------------------------------------------ Python objects

    def _may_be_handle(self, value: AValue) -> bool:
        return self._python and (value.shape.top or "handle" in value.shape.kinds)

    def _may_hold_handle(self, value: AValue) -> bool:
        """A handle at any nesting level (the runtime's ``find_handles``)."""
        if not self._python:
            return False
        node: Shape | None = value.shape
        while node is not None:
            if node.top or "handle" in node.kinds:
                return True
            node = None if node.deep else node.items
        return False

    def _python_op(self, inputs: list[AValue], control_pc: AValue, node: A.Node) -> AValue:
        """An operation that may run code of a Python object (§8.2, ADR-0050).

        The code may store any input in the objects, or change them under ``control_pc``, so
        all of them flow into the program-wide handle label; the result carries that label.
        The runtime's ``Interpreter._touch`` is the same rule, per alias group."""
        # ADR-0067: picks that meet in a Python object may be joined there, so any
        # dependence on a pick makes the shared label assembled.
        contribution = labels_only(inputs).taint(control_pc).pooled()
        if not contribution.label.flows_to(self.handle_seen.label):
            contribution = contribution.step(self._text(node), node.span.line, "call")
            self.handle_seen = self.handle_seen.taint(contribution)
        return self.handle_label

    def _truth(self, value: AValue, state: State, node: A.Node) -> AValue:
        """Testing a value (``if``, ``while``, ``and``...): for a Python object, a call of its
        ``__bool__``."""
        if not self._may_be_handle(value):
            return value
        return value.taint(self._python_op([value], state.control_pc, node))

    # ------------------------------------------------------------------ diagnostics

    def _report(
        self,
        code: str,
        span: Span,
        *,
        label: str,
        value: AValue | None = None,
        component: str = "integrity",
        final: str = "",
        help: list[str] | None = None,
        message: str | None = None,
    ) -> None:
        flow: list[FlowStep] = []
        tag = ""
        if value is not None:
            steps, tag = {
                "integrity": (value.integrity_flow, "untrusted"),
                "privacy": (value.privacy_flow, "private"),
                "choice": (value.choice_flow, "chosen"),
            }[component]
            if steps:
                flow = self._flow(steps, final, span.line, value.label.describe())
            else:
                tag = ""
        text = message or ERROR_CODES[code]
        self.diagnostics[(code, span, text)] = Diagnostic(
            code=code,
            message=text,
            file=self.source.path,
            span=span,
            label=label,
            help=help or [],
            flow=flow,
            flow_tag=tag,
        )

    def _flow(self, steps: Flow, final: str, line: int, label: str) -> list[FlowStep]:
        items = [*steps, Step(final, line, label, "final")] if final else list(steps)
        kept: list[Step] = []
        for index, step in enumerate(items):
            after = items[index + 1] if index + 1 < len(items) else None
            if (
                step.kind == "var"
                and after is not None
                and _starts_with_name(after.expr, step.expr)
            ):
                continue
            kept.append(step)
        if len(kept) > MAX_FLOW_DISPLAY:
            kept = [kept[0], Step("...", 0, "", "gap"), *kept[-(MAX_FLOW_DISPLAY - 2) :]]
        return [FlowStep(s.expr, self.source.path, s.line, s.label) for s in kept]

    def _trusted_lists(self, state: State, exclude: str) -> list[str]:
        """Trusted lists of strings in scope, to suggest as ``allowlist.match`` options."""
        found: list[str] = []
        envs = [state.env]
        scope = self.scope.parent
        while scope is not None:
            envs.append(scope.current if scope.current is not None else scope.exit_env)
            scope = scope.parent
        for env in envs:
            for name in sorted(env):
                value = env[name]
                shape = value.shape
                if (
                    name != exclude
                    and not value.label.untrusted
                    and shape.kinds == frozenset({"list"})
                    and shape.items is not None
                    and shape.items.kinds == frozenset({"str"})
                    and name not in found
                ):
                    found.append(name)
        return found

    def _trusted_help(self, expr: A.Expr, state: State) -> list[str]:
        text = self._text(expr)
        root = place_root(expr)
        options = self._trusted_lists(state, root.id if root is not None else "")
        choice = options[0] if options else "<trusted list>"
        return [
            f"{'check it against a trusted list:':<{_HELP_WIDTH}}allowlist.match({text}, {choice})",
            f'{"or ask a person:":<{_HELP_WIDTH}}human.approve({text}, reason="...")',
        ]

    # ------------------------------------------------------------------ statements

    def _block(self, body: list[A.Stmt], state: State) -> Outcome:
        out = Outcome(state)
        for index, stmt in enumerate(body):
            current = out.state
            if current is None:
                break
            result = self._statement(stmt, current)
            if result.continue_pc is not None and self._rest_has_assert(body, index):
                # ADR-0068: a ``continue`` in this statement skips the asserts after it (the
                # runtime's ``Interpreter.block``). Those that are analysed below see the
                # raised control label anyway; one that can never run is only found here.
                self._aborts(result.continue_pc)
            out.merge_exits(result)
            out.state = result.state
            exit_pc = result.exit_pc()
            if out.state is not None and exit_pc is not None:
                # §6.2 early exits: the rest of the block only runs if the exit did not happen.
                out.state.data_pc = out.state.data_pc.taint(exit_pc)
                out.state.control_pc = out.state.control_pc.taint(exit_pc)
        return out

    def _statement(self, stmt: A.Stmt, state: State) -> Outcome:
        match stmt:
            case A.ExprStmt(value=value):
                self._eval(value, state)
            case A.Assign(targets=targets, value=value):
                result = self._eval(value, state)
                for target in targets:
                    self._assign(target, result, state, stmt.span.line)
            case A.AugAssign():
                self._aug_assign(stmt, state)
            case A.If():
                return self._if(stmt, state)
            case A.While():
                return self._while(stmt, state)
            case A.For():
                return self._for(stmt, state)
            case A.Break():
                return Outcome(None, breaks=[state], break_pc=state.data_pc)
            case A.Continue():
                return Outcome(None, continues=[state], continue_pc=state.data_pc)
            case A.Return(value=value):
                result = AValue(shape=NONE) if value is None else self._eval(value, state)
                exit_pc = state.data_pc.taint(state.iter_pc)
                return Outcome(
                    None,
                    returns=[result.stored(exit_pc)],
                    return_envs=[state.env],
                    return_pc=exit_pc,
                )
            case A.Assert(test=test, msg=msg):
                outcome = self._truth(self._eval(test, state), state, test)
                if msg is not None:
                    # The message is evaluated only when the test fails (ADR-0040).
                    self._eval(msg, state.raised(outcome))
                # ADR-0068: a failed assert stops the whole program, so everything after it
                # runs only if the test held, wherever this statement was reached from.
                held = labels_only([outcome, state.control_pc])
                self._aborts(held.step(f"assert {self._text(test)}", stmt.span.line, "cond"))
            case A.FunctionDef():
                self._function_def(stmt, state)
            case A.Import(module=name, alias=alias):
                # §8.2: a pure module is a Python object (top level only, E114).
                bound = alias or name.split(".")[0]
                module = AValue(shape=HANDLE_SHAPE).stored(state.data_pc)
                state.env[bound] = module.step(bound, stmt.span.line, "var")
        return Outcome(state)

    def _function_def(self, stmt: A.FunctionDef, state: State) -> None:
        defaults: list[AValue] = []
        for param in stmt.params:
            if param.default is None:
                continue
            # A default is stored when the function is defined, like an assignment, so it
            # carries the data-pc of that point (ADR-0040).
            value = self._eval(param.default, state).stored(state.data_pc)
            defaults.append(value)
            if _is_trusted_param(param) and not value.label.untrusted and value.label.assembled:
                self._assembled(
                    param.default,
                    f"parameter `{param.name}: {type_text(param.annotation)}` {ASSEMBLED_LABEL}",
                    value,
                )
            if _is_trusted_param(param) and value.label.untrusted:
                self._report(
                    "S001",
                    param.default.span,
                    label=f"parameter `{param.name}: {type_text(param.annotation)}` "
                    "requires a trusted value",
                    value=value,
                    final=self._text(param.default),
                    help=self._trusted_help(param.default, state),
                )
        self._def_scopes.setdefault(stmt, self.scope)
        target = Target(stmt, self.scope.id, tuple(defaults))
        function = AValue(shape=Shape(funcs=frozenset({target}), kinds=frozenset({"func"})))
        state.env[stmt.name] = function.stored(state.data_pc).step(stmt.name, stmt.span.line, "var")

    def _assign(self, target: A.Expr, value: AValue, state: State, line: int) -> None:
        match target:
            case A.Name(id=name):
                # The one place where a value is stored: the other targets end here (the
                # items of a tuple) or in ``_mutate``.
                state.env[name] = value.stored(state.data_pc).step(name, line, "var")
            case A.TupleExpr(elts=elts) | A.ListExpr(elts=elts):
                if self._may_be_handle(value):  # unpacking a Python object iterates it
                    value = value | self._python_op([value], state.control_pc, target)
                element = value.element().operated()
                for elt in elts:
                    self._assign(elt, element, state, line)
            case _:
                root = place_root(target)
                if root is not None:
                    keys = self._place_keys(target, state)
                    if isinstance(target, A.Subscript):
                        container = self._eval(target.value, state)
                        if self._may_be_handle(container):  # ``obj[k] = v`` runs Python code
                            self._python_op([container, keys, value], state.control_pc, target)
                    self._mutate(root.id, value.operated(keys), state, line, value.shape, target)

    def _place_keys(self, target: A.Expr, state: State) -> AValue:
        """The labels of the indexes along a place such as ``d[k].items[i]``."""
        keys = []
        node = target
        while isinstance(node, A.Attribute | A.Subscript):
            if isinstance(node, A.Subscript):
                keys.append(self._eval(node.index, state))
            node = node.value
        return combined(keys) if len(keys) > 1 else labels_only(keys)

    def _mutate(
        self,
        name: str,
        delta: AValue,
        state: State,
        line: int,
        item: Shape | None = None,
        target: A.Expr | None = None,
        *,
        indirect: bool = False,
    ) -> None:
        """§6.1: mutating a collection joins it with the value, the key and ``data_pc``."""
        old = state.env.get(name, BOTTOM_VALUE)
        # A field can be used in this iteration before the loop's back edge.
        pc = state.control_pc if isinstance(target, A.Attribute) else state.data_pc
        new = old.operated(delta).stored(pc)
        if item is not None:
            new = new.with_shape(old.shape.join(Shape(items=item)))
        if (
            not indirect
            and old.fields
            and isinstance(target, A.Attribute)
            and isinstance(target.value, A.Name)
        ):
            fields = old.fields.replace(target.attr, delta.label.stored(pc.label))
            if target.attr in fields.private:
                new = new.taint(
                    self._origin(
                        Label(confidentiality=Confidentiality.PRIVATE), EMPTY, target.attr, line
                    )
                )
            new = new.with_fields(fields)
        elif target and private_write(self.decls, target):
            new = new.taint(
                self._origin(
                    Label(confidentiality=Confidentiality.PRIVATE), EMPTY, self._text(target), line
                )
            )
        state.env[name] = new.step(name, line, "var")

    def _aug_assign(self, stmt: A.AugAssign, state: State) -> None:
        value = self._eval(stmt.value, state)
        target = stmt.target
        line = stmt.span.line
        if isinstance(target, A.Name):
            old = self._lookup(target.id, state)
            result = _operation(old, value)
            if self._may_be_handle(old) or self._may_be_handle(value):
                result = result | self._python_op([old, value], state.control_pc, stmt)
            self._assign(target, result, state, line)
            return
        root = place_root(target)
        if root is not None:
            current = self._eval(target, state)
            keys = self._place_keys(target, state)
            if isinstance(target, A.Subscript):
                container = self._eval(target.value, state)
                parts = [container, current, value]
                if any(self._may_be_handle(part) for part in parts):
                    extra = self._python_op([*parts, keys], state.control_pc, stmt)
                    current = current.taint(extra)
            self._mutate(root.id, value.operated(current, keys), state, line, value.shape, target)

    def _if(self, stmt: A.If, state: State) -> Outcome:
        cond = self._truth(self._eval(stmt.test, state), state, stmt.test).step(
            f"if {self._text(stmt.test)}", stmt.span.line, "cond"
        )
        then_state = state.copy()
        then_state.data_pc = then_state.data_pc.taint(cond)
        then_state.control_pc = then_state.control_pc.taint(cond)
        else_state = state.copy()
        else_state.data_pc = then_state.data_pc
        else_state.control_pc = then_state.control_pc
        if self._has_assert(stmt.body) or self._has_assert(stmt.orelse):
            # ADR-0068: an assert in the branch that does not run could have stopped the
            # program (the runtime's ``Interpreter._if``).
            self._aborts(then_state.control_pc)
        then_out = self._block(stmt.body, then_state)
        else_out = self._block(stmt.orelse, else_state)
        out = Outcome(None)
        out.merge_exits(then_out)
        out.merge_exits(else_out)
        live = [s for s in (then_out.state, else_out.state) if s is not None]
        if live:
            env = join_envs([s.env for s in live])
            for name in self._written(stmt.body) | self._written(stmt.orelse):
                if name in env:
                    # What a branch wrote was stored under ``cond`` there; what the other
                    # branch left alone only shows which branch ran.
                    env[name] = env[name].revealed(
                        cond, field_writes(stmt, name) if env[name].fields else None
                    )
            out.state = State(env, state.data_pc, state.control_pc, state.iter_pc)
        return out

    def _while(self, stmt: A.While, state: State) -> Outcome:
        # The test runs before every iteration, so what it changes is loop-carried too.
        written = self._written(stmt.body) | mutated_names(stmt.test)
        text = f"while {self._text(stmt.test)}"
        line = stmt.span.line

        def run(head: dict[str, AValue], iteration: AValue) -> _Round:
            # Whether the test runs again depends on the earlier tests, breaks and returns.
            test_state = State(
                dict(head),
                state.data_pc.taint(iteration),
                state.control_pc.taint(iteration),
                state.iter_pc.taint(iteration),
            )
            for name in written & test_state.env.keys():
                test_state.env[name] = test_state.env[name].revealed(
                    iteration, field_writes(stmt, name) if test_state.env[name].fields else None
                )
            cond = self._truth(self._eval(stmt.test, test_state), test_state, stmt.test)
            cond = cond.step(text, line, "cond")
            current = iteration.taint(cond)
            body_env = dict(test_state.env)
            # Values that come from an earlier iteration (or from before the loop) reveal how
            # many iterations ran.
            for name in written & body_env.keys():
                body_env[name] = body_env[name].revealed(
                    current, field_writes(stmt, name) if body_env[name].fields else None
                )
            body_state = State(
                body_env,
                state.data_pc.taint(current),
                state.control_pc.taint(current),
                state.iter_pc.taint(current),
            )
            body_out = self._block(stmt.body, body_state)
            # The loop ends after a test that fails, with what the test changed.
            return (
                body_out,
                self._back_edge(head, body_out),
                self._following(current, body_out),
                test_state.env,
            )

        exit_env, iteration, body_out = self._fixed_point(
            stmt.span.to(stmt.test.span), dict(state.env), BOTTOM_VALUE, written, run
        )
        return self._loop_exit(stmt, state, exit_env, iteration, written, body_out)

    def _for(self, stmt: A.For, state: State) -> Outcome:
        iterable = self._eval(stmt.iter, state)
        python = self._may_be_handle(iterable)
        if python:  # iterating a Python object runs its code (§8.2)
            iterable = iterable | self._python_op([iterable], state.control_pc, stmt.iter)
        element = iterable.one().element()
        row = iterable.fields.iteration_row() if iterable.fields else None
        aggregate = labels_only([iterable])
        membership = aggregate.with_label(aggregate.label.iteration_control(row))
        body_written = self._written(stmt.body)
        # Not cached: the cache is keyed by ``id`` of persistent AST lists only.
        written = body_written | written_names(
            [A.Assign(span=stmt.span, targets=[stmt.target], value=stmt.iter)]
        )
        line = stmt.span.line
        loop_text = f"for {self._text(stmt.target)} in {self._text(stmt.iter)}"

        def run(head: dict[str, AValue], selection: AValue) -> _Round:
            # Keep back-edge decisions separate even when the list itself
            # is already untrusted. I3 still sees the full aggregate.
            iteration = membership.taint(selection) if row else selection
            body_state = State(
                dict(head),
                state.data_pc,
                state.control_pc.taint(iteration),
                state.iter_pc.taint(iteration),
            )
            for name in body_written & body_state.env.keys():
                body_state.env[name] = body_state.env[name].stored(
                    iteration, field_writes(stmt, name) if body_state.env[name].fields else None
                )
            if python:  # each step of the iterator, under the loop's pcs
                self._python_op([iteration], body_state.control_pc, stmt.iter)
            # An item is computed from the iterable; which item it is, the position decides.
            item = element.operated().revealed(iteration)
            if row:
                item = item.with_fields(row.select(selection.label))
            self._assign(stmt.target, item, body_state, line)
            body_out = self._block(stmt.body, body_state)
            return (
                body_out,
                self._back_edge(head, body_out),
                self._following(selection, body_out),
                head,
            )

        initial = (aggregate.with_label(row.selector) if row else aggregate).step(
            loop_text, line, "cond"
        )
        exit_env, iteration, body_out = self._fixed_point(
            stmt.span.to(stmt.iter.span), dict(state.env), initial, written, run
        )
        if row:
            iteration = aggregate.taint(iteration)
        return self._loop_exit(stmt, state, exit_env, iteration, written, body_out)

    @staticmethod
    def _back_edge(head: dict[str, AValue], body_out: Outcome) -> dict[str, AValue]:
        """The loop head of the next iteration: joined with every path that goes back to it."""
        back = [s.env for s in ([body_out.state] if body_out.state else []) + body_out.continues]
        return join_envs([head, *back])

    @staticmethod
    def _following(iteration: AValue, body_out: Outcome) -> AValue:
        """The next iteration label: a ``break`` or ``return`` decides whether it runs."""
        following = iteration
        for pc in (body_out.break_pc, body_out.return_pc):
            if pc is not None:
                following = following.taint(pc)
        return following

    def _fixed_point(
        self,
        header: Span,
        head: dict[str, AValue],
        iteration: AValue,
        written: frozenset[str],
        run: Callable[[dict[str, AValue], AValue], _Round],
    ) -> tuple[dict[str, AValue], AValue, Outcome]:
        """Iterate a loop to a fixed point and return its exit environment, its iteration label
        and the outcome of the last round.

        SPEC Phase 2: when the labels do not converge within ``MAX_LOOP_ROUNDS`` rounds, every
        value the loop carries and its iteration label fall back to ``(untrusted, private)``,
        and the body is analysed again under them, so no sink in the body is judged by a label
        that had not converged yet. Only shapes can grow after that; if they still do not
        settle, the program is rejected (S014): an analysis that does not finish never accepts
        a program (ADR-0039).

        A round in which the abort label grew is not the last one: an ``assert`` at the end of
        the body decides whether the sinks at its start run in the next iteration (ADR-0068).
        The label can grow three times at most."""
        line = header.line
        body_out = Outcome(None)
        exit_env = head
        for number in range(MAX_LOOP_ROUNDS + MAX_FALLBACK_ROUNDS):
            if number == MAX_LOOP_ROUNDS:
                head = {
                    name: self._fallback(value, "loop", line) if name in written else value
                    for name, value in head.items()
                }
                iteration = self._fallback(iteration, "loop", line)
            abort = self.abort.label
            body_out, new_head, following, exit_env = run(head, iteration)
            if new_head == head and following == iteration and self.abort.label == abort:
                return exit_env, iteration, body_out
            head, iteration = new_head, following
        self._report(
            "S014",
            header,
            label="the checker cannot finish analyzing this loop",
            help=_TOO_COMPLEX_HELP,
        )
        return exit_env, iteration, body_out

    def _loop_exit(
        self,
        stmt: A.While | A.For,
        state: State,
        exit_env: dict[str, AValue],
        iteration: AValue,
        written: frozenset[str],
        body_out: Outcome,
    ) -> Outcome:
        if self._has_assert(stmt.body):
            # ADR-0068: how often the loop ran decides which of its asserts ran (the
            # runtime's ``Interpreter._loop_exit``).
            self._aborts(state.control_pc.taint(iteration))
        env = join_envs([exit_env, *(s.env for s in body_out.breaks)])
        # ADR-0067: the body of a ``while`` stores under the iteration label, so here a
        # variable only shows how often it ran. The body of a ``for`` does not (its data-pc
        # is not raised), so what it carries is stored under that label here and at its head.
        selected = isinstance(stmt, A.For)
        for name in written:
            if name in env:
                value = env[name]
                names = field_writes(stmt, name) if value.fields else None
                env[name] = (
                    value.stored(iteration, names) if selected else value.revealed(iteration, names)
                )
        out = Outcome(State(env, state.data_pc, state.control_pc, state.iter_pc))
        out.returns = body_out.returns
        out.return_envs = body_out.return_envs
        out.return_pc = body_out.return_pc
        return out

    # ------------------------------------------------------------------ expressions

    def _eval(self, expr: A.Expr, state: State) -> AValue:
        match expr:
            case A.Constant(value=value):
                return AValue(shape=_constant_shape(value))
            case A.Name(id=name):
                return self._lookup(name, state)
            case A.FString(parts=parts):
                values = []
                for part in parts:
                    if isinstance(part, A.FormattedValue):
                        value = self._eval(part.value, state)
                        values.append(value)
                        if self._may_hold_handle(value):  # formatting runs ``__format__``
                            values.append(self._python_op([value], state.control_pc, part.value))
                return combined(values).with_shape(STR)
            case A.ListExpr(elts=elts) | A.TupleExpr(elts=elts):
                values = [self._eval(elt, state) for elt in elts]
                kind = "list" if isinstance(expr, A.ListExpr) else "tuple"
                items = join_values(values).shape if values else None
                return combined(values).with_shape(container(kind, items))
            case A.DictExpr(keys=keys, values=items):
                values = [self._eval(node, state) for node in (*keys, *items)]
                shape = container("dict", join_values(values).shape if values else None)
                return combined(values).with_shape(shape)
            case A.UnaryOp(op=op, operand=operand):
                value = self._eval(operand, state)
                result = (value.with_shape(BOOL) if op == "not" else value).operated()
                if self._may_be_handle(value):
                    extra = self._python_op([value], state.control_pc, expr)
                    result = result.taint(extra) if op == "not" else result | extra
                return result
            case A.BinOp(left=left, right=right):
                left_value = self._eval(left, state)
                right_value = self._eval(right, state)
                result = _operation(left_value, right_value)
                if self._may_be_handle(left_value) or self._may_be_handle(right_value):
                    result = result | self._python_op(
                        [left_value, right_value], state.control_pc, expr
                    )
                return result
            case A.BoolOp(values=operands):
                return self._bool_op(operands, state)
            case A.Compare():
                return self._compare(expr, state)
            case A.IfExp(test=test, body=body, orelse=orelse):
                cond = self._truth(self._eval(test, state), state, test)
                branch = state.raised(cond)
                # The condition selects the branch: `"a" if picked else "b"` is a pick.
                return (self._eval(body, branch) | self._eval(orelse, branch)).stored(cond)
            case A.Call():
                return self._call(expr, state)
            case A.Attribute():
                return self._attribute(expr, state)
            case A.Subscript(value=value, index=index):
                container_value = self._eval(value, state)
                key = self._eval(index, state)
                if isinstance(index, A.Slice):
                    result = container_value.operated(key)
                else:
                    result = container_value.one().element().operated(key)
                if self._may_be_handle(container_value):
                    result = result | self._python_op(
                        [container_value, key], state.control_pc, expr
                    )
                return result
            case A.Slice(lower=lower, upper=upper, step=step):
                parts = [self._eval(p, state) for p in (lower, upper, step) if p is not None]
                return combined(parts) if len(parts) > 1 else labels_only(parts)
            case A.ListComp() | A.DictComp():
                return self._comprehension(expr, state)
        # Fail closed: an expression the checker does not know must never pass as trusted.
        raise TypeError(f"unexpected expression {type(expr).__name__}")

    def _comprehension(self, expr: A.ListComp | A.DictComp, state: State) -> AValue:
        """A comprehension, with the rule of the runtime's ``_comprehension`` (ADR-0062).

        The first iterable is evaluated in the enclosing scope, the rest in a scope of the
        comprehension's own variables. One pass is enough for the variables: nothing inside a
        comprehension can change one (E202), so every iteration sees the same abstract values;
        Python objects and fakes that answer in order go through the program-wide handle
        label. The abort label is the exception (ADR-0068): a function called for one item
        may assert, and its sinks then run for the next item only if that assert held, so the
        pass is repeated while that label grows."""
        first = self._eval(expr.generators[0].iter, state)
        outer = self.scope
        outer.current = state.env  # what a lookup from inside sees of the enclosing scope
        env: dict[str, AValue] = {}
        scope = Scope(-1, None, outer, comprehension_names(expr), current=env)
        inner = State(env, state.data_pc, state.control_pc, state.iter_pc)
        self.scope = scope
        try:
            while True:
                abort = self.abort.label
                result, items = self._generate(expr, 0, first, inner)
                if self.abort.label == abort:
                    break
        finally:
            self.scope = outer
        kind = "list" if isinstance(expr, A.ListComp) else "dict"
        return result.with_shape(container(kind, items))

    def _generate(
        self, expr: A.ListComp | A.DictComp, index: int, iterable: AValue, state: State
    ) -> tuple[AValue, Shape | None]:
        """The ``for`` clause number ``index``, as ``_for`` analyses a loop: the label the
        result carries, and the shape of its items."""
        gen = expr.generators[index]
        python = self._may_be_handle(iterable)
        if python:  # iterating a Python object runs its code (§8.2)
            iterable = iterable | self._python_op([iterable], state.control_pc, gen.iter)
        line = gen.span.line
        loop_text = f"for {self._text(gen.target)} in {self._text(gen.iter)}"
        iteration = labels_only([iterable]).step(loop_text, line, "cond")
        row = None
        if (
            isinstance(expr, A.ListComp)
            and len(expr.generators) == 1
            and not gen.ifs
            and iterable.fields
        ):
            row = iterable.fields.iteration_row()
        control = iteration.with_label(iteration.label.iteration_control(row))
        body = State(state.env, state.data_pc, state.control_pc.taint(control), state.iter_pc)
        if python:  # each step of the iterator, under the loop's pcs
            self._python_op([iteration], body.control_pc, gen.iter)
        item = iterable.one().element().operated().revealed(iteration)
        item = item.with_fields(row)
        self._assign(gen.target, item, body, line)
        # ADR-0067: the result is computed from the first iterable (one operation on it).
        # Everything else is decided or computed once per item, so a pick in a later
        # iterable, a filter or an element makes the result a collection of several picks.
        result = iteration.operated() if index == 0 else iteration.pooled()
        for cond in gen.ifs:
            # Tested whether it holds or not: the result reveals it, and the rest runs under it.
            value = self._truth(self._eval(cond, body), body, cond)
            result = result.taint(value.pooled())
            body = body.raised(value)
        if index + 1 < len(expr.generators):
            following = self._eval(expr.generators[index + 1].iter, body)
            inner, items = self._generate(expr, index + 1, following, body)
            return result.taint(inner), items
        if isinstance(expr, A.ListComp):
            values = [self._eval(expr.elt, body)]
        else:
            values = [self._eval(expr.key, body), self._eval(expr.value, body)]
        pooled = [value.pooled() for value in values]
        return labels_only([result, *pooled]), join_values(values).shape

    def _bool_op(self, operands: list[A.Expr], state: State) -> AValue:
        result = BOTTOM_VALUE
        guard = BOTTOM_VALUE
        last = len(operands) - 1
        for index, operand in enumerate(operands):
            inner = state.raised(guard) if guard is not BOTTOM_VALUE else state
            value = self._eval(operand, inner)
            if index < last:  # the last operand is the result, without a truth test
                value = self._truth(value, inner, operand)
            # Any operand can be the result, selected by the ones tested before it.
            result = result | value.stored(guard)
            guard = guard.taint(value)
        return result.with_fields(None) if result.fields else result

    def _compare(self, expr: A.Compare, state: State) -> AValue:
        # ``a < b < c`` evaluates ``c`` only when ``a < b`` holds, like ``and``.
        left = self._eval(expr.left, state)
        values = [left]
        python = False
        last = len(expr.ops) - 1
        for index, (op, comparator) in enumerate(zip(expr.ops, expr.comparators, strict=True)):
            inner = state.raised(labels_only(values)) if index > 0 else state
            right = self._eval(comparator, inner)
            values.append(right)
            if op not in ("is", "is not") and (
                self._may_be_handle(left) or self._may_be_handle(right)
            ):
                # Python decides the result (and may return an object, which is then tested).
                values.append(self._python_op([left, right], inner.control_pc, expr))
                if index < last:
                    values.append(self._python_op(values, inner.control_pc, expr))
                python = True
            left = right
        return combined(values).with_shape(BOOL.join(PY_SHAPE) if python else BOOL)

    def _attribute(self, expr: A.Attribute, state: State) -> AValue:
        obj = self._eval(expr.value, state)
        value = obj.element().operated()
        if self._may_be_handle(obj):
            value = value | self._python_op([obj], state.control_pc, expr)
        if obj.fields:
            value = value.with_label(obj.fields.project(expr.attr, obj.label))
            if obj.fields.row:
                value = value.stored(state.data_pc)
        records = self._records_of(obj.shape)
        line = expr.span.line
        for record in records:
            info = record.fields.get(expr.attr)
            if info is not None and info.private and obj.fields is None:
                label = Label(
                    confidentiality=Confidentiality.PRIVATE,
                    provenance=frozenset({self._ref(f"{record.name}.{expr.attr}", line)}),
                )
                value = value.taint(self._origin(label, EMPTY, f"{record.name}.{expr.attr}", line))
                break
        shape = obj.shape
        if shape.records and not shape.top and shape.kinds == frozenset({"record"}):
            known = [
                self.decls.records[r] for r in sorted(shape.records) if r in self.decls.records
            ]
            if known and all(expr.attr not in r.fields for r in known):
                names = " or ".join(f"'{r.name}'" for r in known)
                self._report(
                    "E207",
                    expr.attr_span,
                    label="",
                    message=f"record {names} has no field '{expr.attr}'",
                )
        return value

    def _records_of(self, shape: Shape) -> list[RecordInfo]:
        """Records a value may be; all of them when the shape does not say (sound for
        ``private[...]`` fields)."""
        if shape.records and not shape.top:
            return [self.decls.records[r] for r in sorted(shape.records) if r in self.decls.records]
        return list(self.decls.records.values())

    def _arguments(self, call: A.Call, state: State) -> tuple[list[AValue], dict[str, AValue]]:
        positional = [self._eval(arg, state) for arg in call.args]
        keywords = {kw.name: self._eval(kw.value, state) for kw in call.keywords}
        return positional, keywords

    def _call(self, call: A.Call, state: State) -> AValue:
        self.scope.current = state.env
        func = call.func
        if isinstance(func, A.Name):
            if func.id in self.decls.records:
                return self._record_call(call, self.decls.records[func.id], state)
            if func.id in self.decls.externs:
                return self._extern_call(call, self.decls.externs[func.id], state)
        if isinstance(func, A.Attribute):
            if isinstance(func.value, A.Name) and func.value.id in NAMESPACE_FUNCTIONS:
                return self._namespace_call(call, func.value.id, func.attr, state)
            return self._method_call(call, func, state)
        callee = self._eval(func, state)
        positional, keywords = self._arguments(call, state)
        return self._call_value(callee, positional, keywords, call, state)

    # ------------------------------------------------------------------ declared calls

    def _record_call(self, call: A.Call, record: RecordInfo, state: State) -> AValue:
        positional, keywords = self._arguments(call, state)
        value = combined([*positional, *keywords.values()])
        line = call.span.line
        private = next((f for f in record.fields.values() if f.private), None)
        if record.private_fields:
            name = f"{record.name}.{private.name}" if private is not None else f"{record.name}(...)"
            label = Label(
                confidentiality=Confidentiality.PRIVATE,
                provenance=frozenset({self._ref(name, line)}),
            )
            value = value.taint(self._origin(label, EMPTY, name, line))
        items = join_values(keywords.values()).shape if keywords else None
        shape = Shape(records=frozenset({record.name}), kinds=frozenset({"record"}), items=items)
        result = value.with_shape(shape)
        if not positional and record.fields.keys() == keywords.keys():
            fields = labels_for(record, values={k: v.label for k, v in keywords.items()})
            if fields:
                result = result.with_fields(fields)
        return result

    def _bind_declared(
        self, name: str, params: list[tuple[str, bool]], call: A.Call, state: State
    ) -> tuple[dict[str, AValue], dict[str, A.Expr]]:
        positional, keywords = self._arguments(call, state)
        exprs, _ = match_call(name, params, call)
        values: dict[str, AValue] = {}
        for index, value in enumerate(positional):
            if index < len(params):
                values[params[index][0]] = value
        values.update(keywords)
        return values, exprs

    def _extern_call(self, call: A.Call, info: ExternInfo, state: State) -> AValue:
        params = [(p.name, p.has_default) for p in info.params]
        values, exprs = self._bind_declared(info.name, params, call, state)
        sink = info.sink
        for param in info.params:
            value, expr = values.get(param.name), exprs.get(param.name)
            if value is None or expr is None:
                continue
            ptype = f"`{param.name}: {type_text(param.annotation)}`"
            if param.requires_trusted and value.label.untrusted:  # I1
                if param.qualifier is None:
                    text = f"parameter {ptype} of a dangerous sink requires a trusted value"
                else:
                    text = f"parameter {ptype} requires a trusted value"
                self._report(
                    "S001",
                    expr.span,
                    label=text,
                    value=value,
                    final=self._text(expr),
                    help=self._trusted_help(expr, state),
                )
            elif param.requires_trusted and value.label.assembled:  # I1, ADR-0067
                if param.qualifier is None:
                    text = f"parameter {ptype} of a dangerous sink"
                else:
                    text = f"parameter {ptype}"
                self._assembled(expr, f"{text} {ASSEMBLED_LABEL}", value)
            if sink is not None and sink.kind is SinkKind.PUBLIC and value.label.private:  # I2
                text = self._text(expr)
                self._report(
                    "S002",
                    expr.span,
                    label=f"parameter {ptype} of a public sink cannot receive private data",
                    value=value,
                    component="privacy",
                    final=text,
                    help=[
                        "publish only public data, or ask a person:  "
                        f'human.approve({text}, reason="...", publish=True)'
                    ],
                )
            if info.read_only and not param.accepts_private and value.label.private:  # ADR-0086
                label, help = private_argument(param)
                self._report(
                    "S021",
                    expr.span,
                    label=label,
                    value=value,
                    component="privacy",
                    final=self._text(expr),
                    help=help,
                )
        name_span = call.func.span
        if sink is not None:
            # ADR-0068: the call also depends on every assert that may have run before it.
            here = state.control_pc
            control = here.taint(self.abort)
            if sink.kind is SinkKind.PUBLIC and control.label.private:  # I2 through control flow
                label = "called only when private data allows it"
                help = ["call it outside of branches and loops that depend on private data"]
                if not here.label.private:
                    label, help = after_assert("S002")
                self._report(
                    "S002",
                    name_span,
                    label=label,
                    value=control,
                    component="privacy",
                    final=f"{info.name}(...)",
                    message="public sink called under private control flow",
                    help=help,
                )
            if (
                not sink.allow_untrusted_control or control.label.row_control
            ) and control.label.untrusted:  # I3
                label = "called while the control flow depends on untrusted data"
                help = [
                    "call it outside of branches and loops that depend on untrusted data",
                    "or decide with trusted data first, for example allowlist.match(...) "
                    "or human.confirm(...)",
                ]
                if not here.label.untrusted:
                    label, help = after_assert("S003")
                self._report(
                    "S003",
                    name_span,
                    label=label,
                    value=control,
                    final=f"{info.name}(...)",
                    help=help,
                )
        result = self._extern_result(info, values, call)
        if info.name in self.decls.scripted:
            result = result.taint(self._scripted(info.name, state, call))
        return result

    def _scripted(self, name: str, state: State, call: A.Call) -> AValue:
        """A call that takes the next scripted answer of extern function ``name``, or a
        script that adds answers (ADR-0080).

        Whether it happens depends on both pcs, and so does the position of every later
        answer of that function: the rule of :meth:`_queue`, with one label per function
        instead of one for the program, because each function has its own answers. A test
        that sends mail inside a loop over untrusted data can still script a trusted
        source that is read once, outside the loop."""
        contribution = labels_only([state.data_pc]).taint(state.control_pc).pooled()
        seen = self.script_seen.get(name, BOTTOM_VALUE)
        if not contribution.label.flows_to(seen.label):
            contribution = contribution.step(self._text(call), call.span.line, "call")
            self.script_seen[name] = seen.taint(contribution)
        return self.script_labels.get(name, BOTTOM_VALUE)

    def _assembled(self, expr: A.Expr, label: str, value: AValue, *, given: bool = True) -> None:
        """``S016``: a trusted value that several picks of ``allowlist.match`` may have put
        together reaches a parameter that needs a trusted value (ADR-0067)."""
        text = self._text(expr)
        self._report(
            "S016",
            expr.span,
            label=label,
            value=value,
            component="choice",
            final=text,
            help=assembled_help(text, given=given),
        )

    def _extern_result(self, info: ExternInfo, values: dict[str, AValue], call: A.Call) -> AValue:
        arguments = combined(values.values())
        shape = self._type_shape(info.returns)
        line = call.span.line
        ref = self._ref(f"{info.name}()", line)
        label, fields = source_fields(self.decls, info, ref)
        if label.provenance:
            return self._origin(label, shape, ref.name, line).with_fields(fields).taint(arguments)
        return (
            arguments.with_shape(shape)
            .step(f"{info.name}(...)", line, "call")
            .with_fields(fields.select(arguments.label) if fields else None)
        )

    def _type_shape(
        self, annotation: A.TypeExpr | None, seen: frozenset[str] = frozenset()
    ) -> Shape:
        if annotation is None:
            return NONE
        name, args = annotation.name, annotation.args
        if name in ("trusted", "dest", "private") and args:
            return self._type_shape(args[0], seen)
        simple = {"str": STR, "int": INT, "float": FLOAT, "bool": BOOL, "None": NONE}
        if name in simple:
            return simple[name]
        if name in ("list", "tuple", "dict"):
            items = None
            for arg in args:
                part = self._type_shape(arg, seen)
                items = part if items is None else items.join(part)
            return container(name, items)
        record = self.decls.records.get(name)
        if record is not None:
            items = None
            if name not in seen:
                for info in record.fields.values():
                    part = self._type_shape(info.annotation, seen | {name})
                    items = part if items is None else items.join(part)
            return Shape(records=frozenset({name}), kinds=frozenset({"record"}), items=items)
        return kind_shape("str", "int", "float", "bool", "none", "list", "dict", "tuple", "record")

    def _queue(self, state: State, call: A.Call) -> AValue:
        """A call that takes the next answer of a fake that answers in order (ADR-0059).

        Whether the call happens depends on both pcs, and so does the position of every later
        answer: like an operation on a shared Python object, the pcs go into the program-wide
        handle label, and the answers that come out carry it."""
        return self._python_op([state.data_pc], state.control_pc, call)

    def _namespace_call(self, call: A.Call, ns: str, attr: str, state: State) -> AValue:
        name = f"{ns}.{attr}"
        if name == "extern.script":
            # ADR-0080: whether a script is queued depends on both pcs, like a call that
            # takes an answer. The function is a name and the answers are literals (E208).
            mapping, _ = match_call(name, NAMESPACE_FUNCTIONS[ns][attr], call)
            function = mapping.get("function")
            if isinstance(function, A.Name) and function.id in self.decls.scripted:
                self._scripted(function.id, state, call)
            return AValue(shape=NONE)
        params = list(NAMESPACE_FUNCTIONS[ns][attr])
        values, exprs = self._bind_declared(name, params, call, state)
        line = call.span.line
        if ns == "vars":
            return self._project_value(attr, exprs.get("name"), line)
        if name == "allowlist.named":
            return self._named_list(exprs.get("name"), line)
        floor = BOTTOM_VALUE
        if (ns == "llm" and self._ordered_llm) or (ns == "human" and self._ordered_human):
            floor = self._queue(state, call)
        if ns == "llm" and name not in TEST_FUNCTIONS:
            self._check_model(name, values.get("model"), exprs.get("model"), state)
        if name == "llm.ask":
            # I4: the output is the join of every input plus data_pc.
            result = combined(values.values()).stored(state.data_pc).taint(floor)
            return result.with_shape(STR).step("llm.ask(...)", line, "call")
        if name == "llm.extract":
            record_expr = exprs.get("record_type")
            record_name = record_expr.id if isinstance(record_expr, A.Name) else ""
            inputs = [v for k, v in values.items() if k != "record_type"]
            result = combined(inputs).stored(state.data_pc).taint(floor)
            record = A.TypeExpr(span=call.span, name=record_name, args=[])
            fields = (
                labels_for(self.decls.records[record_name], selector=result.label)
                if record_name in self.decls.records
                else None
            )
            if self.decls.type_is_private(record):
                label = Label(
                    confidentiality=Confidentiality.PRIVATE,
                    provenance=frozenset({self._ref(f"{record_name}(...)", line)}),
                )
                result = result.taint(self._origin(label, EMPTY, f"{record_name}(...)", line))
            return (
                result.with_shape(self._type_shape(record))
                .with_fields(fields)
                .step("llm.extract(...)", line, "call")
            )
        if name == "human.choose":
            self._check_prompt(values.get("reason"), exprs.get("reason"), "reason")
            other = values.get("other")
            if other is not None and other.label.untrusted:
                expr = exprs["other"]
                self._report(
                    "S024",
                    expr.span,
                    label="the other flag must be trusted",
                    value=other,
                    final=self._text(expr),
                    help=["write other=True or other=False in the program"],
                )
            options = values.get("options", BOTTOM_VALUE)
            return AValue(options.label.endorsed(), STR, privacy_flow=options.privacy_flow)
        if name == "human.approve":
            self._check_prompt(values.get("reason"), exprs.get("reason"), "reason")
            value = values.get("value", BOTTOM_VALUE)
            flag = values.get("publish")
            expr = exprs.get("publish")
            if flag is not None and expr is not None:
                # A dynamic flag may authorize publication only on some paths.
                policy = flag
                if not (isinstance(expr, A.Constant) and expr.value is False):
                    policy = policy.taint(state.control_pc).taint(self.abort)
                if policy.label.untrusted:
                    self._report(
                        "S025",
                        expr.span,
                        label="publication must be trusted",
                        value=policy,
                        final=self._text(expr),
                        help=["use publish=True outside untrusted control flow"],
                    )
                elif isinstance(expr, A.Constant) and expr.value is True:
                    return AValue(
                        shape=value.shape,
                        fields=value.fields.approved(True) if value.fields else None,
                    )
            return AValue(
                value.label.endorsed(),
                value.shape,
                privacy_flow=value.privacy_flow,
                fields=value.fields.approved(False) if value.fields else None,
            )
        if name == "human.confirm":
            self._check_prompt(values.get("question"), exprs.get("question"), "question")
            return AValue(shape=BOOL).taint(floor)  # a trusted answer, unless answered in order
        if name in TEST_FUNCTIONS:
            # Literal answers only (E208): they add no label to what the model or the person
            # later answers (ADR-0058).
            return AValue(shape=NONE)
        if name == "allowlist.filter":
            return self._allowlist_filter(values, exprs, line)
        return self._allowlist_match(values, exprs, line)

    def _project_value(self, attr: str, name: A.Expr | None, line: int) -> AValue:
        """``vars.get`` and ``vars.project_dir`` (ADR-0083).

        A value of ``[vars]`` is ``(trusted, public)``: the developer wrote it into
        ``portun.toml``, or the person who runs the program replaced it on the command
        line, and both already decide everything the program does. The name is a literal
        (``E208``), so no data chooses among the values. Reading one lowers nothing: the
        result is a new value, and the data-pc reaches it where it is stored, as for any
        literal.

        The project folder is trusted for the same reason and private: a path on the
        machine names the user and the layout of the disk (I2)."""
        if attr == "project_dir":
            label = Label(
                confidentiality=Confidentiality.PRIVATE,
                provenance=frozenset({self._ref("vars.project_dir()", line)}),
            )
            return self._origin(label, STR, "vars.project_dir()", line)
        value = None
        if isinstance(name, A.Constant) and isinstance(name.value, str):
            value = self.variables.get(name.value)
        if isinstance(value, list):
            items = EMPTY
            for item in value:
                items = items.join(_constant_shape(item))
            return AValue(shape=container("list", items))
        return AValue(shape=_constant_shape(value) if value is not None else TOP_SHAPE)

    def _named_list(self, name: A.Expr | None, line: int) -> AValue:
        """``allowlist.named("payees")`` (ADR-0090): a list of strings, ``(trusted, private)``.

        The developer wrote the file and named it in ``portun.toml``, so its values are
        trusted like a literal; the program cannot change the list, and the name is a literal
        (``E208``), so no data chooses it. They are private because such lists hold people and
        accounts (I2). Reading one lowers nothing: ``allowlist.match`` and ``allowlist.filter``
        still decide which value a line gets, with the rules of any trusted options."""
        text = named_list_text(name.value if isinstance(name, A.Constant) else "")
        label = Label(
            confidentiality=Confidentiality.PRIVATE,
            provenance=frozenset({self._ref(text, line)}),
        )
        return self._origin(label, container("list", STR), text, line)

    def _check_model(
        self, name: str, value: AValue | None, expr: A.Expr | None, state: State
    ) -> None:
        """``S001``: the program names the model of a call. The name decides which model
        reads the data and what that costs, it is sent to the provider outside the prompt,
        and it is shown where a person reads it (``run --verbose``, the audit log). So it
        is held to the rule of a ``trusted[str]`` parameter, ``S016`` included."""
        if value is None or expr is None:
            return
        label = f"parameter `model` of {name}"
        if value.label.untrusted:
            self._report(
                "S001",
                expr.span,
                label=f"{label} requires a trusted value",
                value=value,
                final=self._text(expr),
                help=self._trusted_help(expr, state),
            )
        elif value.label.assembled:
            self._assembled(expr, f"{label} {ASSEMBLED_LABEL}", value)

    def _check_prompt(self, value: AValue | None, expr: A.Expr | None, what: str) -> None:
        """``S013``: the text shown to the person must come from the developer."""
        if value is None or expr is None or not value.label.untrusted:
            return
        self._report(
            "S013",
            expr.span,
            label=f"the {what} must be trusted",
            value=value,
            final=self._text(expr),
            help=[f"write the {what} as a string literal in the program"],
            message="confirmation question is not trusted" if what == "question" else None,
        )

    def _allowlist_match(
        self, values: dict[str, AValue], exprs: dict[str, A.Expr], line: int
    ) -> AValue:
        """Bounded endorsement (§6.4): the result is one of ``options`` or ``None``."""
        options = values.get("options", BOTTOM_VALUE)
        options_expr = exprs.get("options")
        if options.label.untrusted and options_expr is not None:
            self._report(
                "S012",
                options_expr.span,
                label="the options must be trusted",
                value=options,
                final=self._text(options_expr),
                help=["use options written in the program or returned by a trusted source"],
            )
        # Integrity comes from the options only. Which option matched still depends on the
        # value, so the value's confidentiality is kept (ADR-0031).
        result = options.element().with_shape(options.shape.element().join(NONE))
        picked = False
        for key in ("value", "ignore_case"):
            other = values.get(key)
            if other is None:
                continue
            # ADR-0067: with a value that untrusted data or an earlier pick decides, the
            # result is a pick: one of the options, whatever the value was assembled from.
            picked = picked or other.label.untrusted or other.label.influenced
            if other.label.private:
                private = AValue(
                    Label(
                        confidentiality=Confidentiality.PRIVATE, provenance=other.label.provenance
                    ),
                    privacy_flow=other.privacy_flow,
                )
                result = result.taint(private)
        result = result.step("allowlist.match(...)", line, "call")
        if picked:
            origin = Step("allowlist.match(...)", line, result.label.describe(), "source")
            result = AValue(
                result.label.stored(PICK),
                result.shape,
                result.integrity_flow,
                result.privacy_flow,
                result.choice_flow or (origin,),
            )
        return result

    def _allowlist_filter(
        self, values: dict[str, AValue], exprs: dict[str, A.Expr], line: int
    ) -> AValue:
        """ADR-0079: the options that ``values`` names, in the order of the options, at
        most ``limit``. Untrusted data chooses a subset of the options and nothing else, as
        with ``limit`` calls of ``allowlist.match``.

        Integrity comes from the options. The result is as private as the options, the
        values and the limit: which options came back says something about each. With
        values that untrusted data or a pick decides, the list is ``several`` picks: one
        item is one pick, the list as a whole is refused where a trusted value is needed."""
        options = values.get("options", BOTTOM_VALUE)
        options_expr = exprs.get("options")
        if options.label.untrusted and options_expr is not None:
            self._report(
                "S012",
                options_expr.span,
                label="the options must be trusted",
                value=options,
                final=self._text(options_expr),
                help=["use options written in the program or returned by a trusted source"],
            )
        limit, limit_expr = values.get("limit", BOTTOM_VALUE), exprs.get("limit")
        if limit.label.untrusted and limit_expr is not None:
            self._report(
                "S012",
                limit_expr.span,
                label="the limit must be trusted",
                value=limit,
                final=self._text(limit_expr),
                help=[FILTER_LIMIT_HELP],
                message=FILTER_LIMIT_UNTRUSTED,
            )
        result = options.with_shape(container("list", options.shape.element()))
        picked = False
        for key in ("values", "limit"):
            other = values.get(key)
            if other is None:
                continue
            picked = picked or other.label.untrusted or other.label.influenced
            if other.label.private:
                private = AValue(
                    Label(
                        confidentiality=Confidentiality.PRIVATE, provenance=other.label.provenance
                    ),
                    privacy_flow=other.privacy_flow,
                )
                result = result.taint(private)
        result = result.step("allowlist.filter(...)", line, "call")
        if picked:
            origin = Step("allowlist.filter(...)", line, result.label.describe(), "source")
            result = AValue(
                result.label | SEVERAL,
                result.shape,
                result.integrity_flow,
                result.privacy_flow,
                result.choice_flow or (origin,),
            )
        return result

    # ------------------------------------------------------------------ values and methods

    def _method_call(self, call: A.Call, func: A.Attribute, state: State) -> AValue:
        receiver = self._eval(func.value, state)
        positional, keywords = self._arguments(call, state)
        attr = func.attr
        inputs = [receiver, *positional, *keywords.values()]
        python = BOTTOM_VALUE
        if any(self._may_hold_handle(v) for v in inputs):
            # A Python method, or a method of a Portun value that may run code of Python
            # objects inside it (``items.sort()``, ``items.extend(obj)``).
            python = self._python_op(inputs, state.control_pc, call)
        arguments = combined([*positional, *keywords.values()]).taint(python)
        extra = BOTTOM_VALUE
        key = _argument(positional, keywords, 0, "key") if attr == "sort" else None
        if key is not None:
            extra = self._key_results(key, receiver, call, state)
        result = receiver.operated(arguments, extra).with_shape(
            _method_shape(receiver.shape, attr, positional, keywords)
        )
        if self._may_be_handle(receiver):
            result = result | python
        if attr in MUTATING_METHODS:
            root = place_root(func.value)
            if root is not None:
                keys = self._place_keys(func.value, state)
                item = _stored_shape(attr, positional, keywords)
                self._mutate(
                    root.id,
                    arguments.operated(extra, keys),
                    state,
                    call.span.line,
                    item,
                    func.value,
                    indirect=True,
                )
        return result

    def _key_results(self, key: AValue, items: AValue, call: A.Call, state: State) -> AValue:
        """Call a ``key=`` function on the elements, like a loop over ``items``.

        The function runs once per element: when it asserts, its sinks run for the next
        element only if that assert held, so the call is analysed again while the abort label
        grows (ADR-0068)."""
        loop = labels_only([items])
        inner = State(
            state.env, state.data_pc, state.control_pc.taint(loop), state.iter_pc.taint(loop)
        )
        while True:
            abort = self.abort.label
            result = self._call_value(key, [items.element()], {}, call, inner, implicit=True)
            if self.abort.label == abort:
                break
        if self._may_hold_handle(result):  # key results are compared: Python code may run
            result = result.taint(self._python_op([result], inner.control_pc, call))
        # One result per element decides the order: several picks may meet in it.
        return labels_only([result]).pooled()

    def _call_value(
        self,
        callee: AValue,
        positional: list[AValue],
        keywords: dict[str, AValue],
        call: A.Call,
        state: State,
        *,
        implicit: bool = False,
    ) -> AValue:
        arguments = combined([*positional, *keywords.values(), callee])
        if self._may_be_handle(callee):
            inner = state.raised(callee)
            python = self._python_op([arguments], inner.control_pc, call)
            arguments = arguments.taint(python)
        if callee.shape.top:
            return arguments.with_shape(TOP_SHAPE)
        results: list[AValue] = []
        for target in sorted(_callable(callee.shape), key=_target_order):
            if target.builtin is not None:
                # ADR-0029: a built-in chosen by untrusted data runs its ``key=`` function
                # under that label, like a Portun function.
                inner = state.raised(callee)
                results.append(self._builtin(target.builtin, positional, keywords, call, inner))
            else:
                result = self._user_call(
                    target, positional, keywords, call, state, callee, implicit=implicit
                )
                if result is not None:
                    results.append(result)
        if self._may_be_handle(callee):
            results.append(arguments.with_shape(PY_SHAPE))
        if not results:
            return arguments
        # The callee's label selects the function that ran, and so its result.
        return join_values(results).stored(callee)

    def _builtin(
        self,
        name: str,
        positional: list[AValue],
        keywords: dict[str, AValue],
        call: A.Call,
        state: State,
    ) -> AValue:
        given = [*positional, *keywords.values()]
        if any(self._may_hold_handle(value) for value in given):
            # A built-in may run code of any Python object in its arguments (``str``, ``len``,
            # ``sorted``...): the runtime taints every argument with the result.
            extra = self._python_op(given, state.control_pc, call)
            positional = [value.taint(extra) for value in positional]
            keywords = {key: value.taint(extra) for key, value in keywords.items()}
        arguments = combined([*positional, *keywords.values()])
        if name == "print":
            return AValue(shape=NONE)  # a local sink: accepts any data under any control (§6.5)
        # Arguments are bound by position or by name exactly as ``bind`` in runtime/builtins.py
        # does, so no function value is lost on the way (ADR-0040).
        first = _bound(positional, keywords, 0, "iterable").shape
        if name in ("min", "max", "sorted"):
            key: AValue | None
            if name == "sorted":
                items = _bound(positional, keywords, 0, "iterable")
                key = _argument(positional, keywords, 1, "key")
            else:
                items = (
                    positional[0]
                    if len(positional) == 1
                    else combined(positional).with_shape(
                        container("list", join_values(positional).shape)
                    )
                )
                key = keywords.get("key")
            extra = BOTTOM_VALUE
            if key is not None:
                extra = self._key_results(key, items, call, state)
            element = items.shape.element()
            if "default" in keywords:
                element = element.join(keywords["default"].shape)
            shape = container("list", element) if name == "sorted" else element
            return arguments.operated(extra).with_shape(shape)
        start = _argument(positional, keywords, 1, "start")
        shapes = {
            "len": INT,
            "str": STR,
            "int": INT,
            "float": FLOAT,
            "bool": BOOL,
            "abs": NUMBER,
            "round": NUMBER,
            "range": container("list", INT),
            "list": container("list", first.element()),
            # dict(other_dict) or dict(pairs): both readings, so no function is lost.
            "dict": container(
                "dict",
                join_values(
                    [
                        *(p.element() for p in positional),
                        *(p.element().element() for p in positional),
                        *keywords.values(),
                    ]
                ).shape,
            ),
            "sum": first.element().join(start.shape if start is not None else NUMBER),
            "enumerate": container("list", container("tuple", INT.join(first.element()))),
            "zip": container(
                "list", container("tuple", join_values([p.element() for p in positional]).shape)
            ),
        }
        return arguments.with_shape(shapes.get(name, EMPTY))

    def _user_call(
        self,
        target: Target,
        positional: list[AValue],
        keywords: dict[str, AValue],
        call: A.Call,
        state: State,
        callee: AValue,
        *,
        implicit: bool = False,
    ) -> AValue | None:
        """``implicit``: the arguments are supplied by a built-in (``key=`` functions), not
        written at ``call``."""
        fn = target.defn
        if fn is None:
            return None
        params = fn.params
        if len(positional) > len(params):
            return None  # R311 at run time: the call never happens
        args: dict[str, AValue] = {params[i].name: v for i, v in enumerate(positional)}
        exprs: dict[str, A.Expr] = {}
        if not implicit:
            exprs = {params[i].name: e for i, e in enumerate(call.args)}
            exprs.update((kw.name, kw.value) for kw in call.keywords)
        for name, value in keywords.items():
            if name in args or all(p.name != name for p in params):
                return None
            args[name] = value
        defaults = iter(target.defaults)
        for param in params:
            default = next(defaults) if param.default is not None else None
            if param.name not in args:
                if default is None:
                    return None
                args[param.name] = default
        # ADR-0070: a parameter is a variable written when the call happens, so it carries the
        # decisions that led to the call, like any assignment (§6.2). For a function that may
        # be running already, that is the whole control label: loops decide how deep the
        # recursion goes without raising the data label. ADR-0029: so does the callee's label.
        reached = state.control_pc if fn in self._recursive else state.data_pc
        bound = labels_only([reached, callee])
        given = args
        args = {name: value.stored(bound) for name, value in given.items()}
        for param in params:
            value = args[param.name]
            if not _is_trusted_param(param):
                continue
            expr = exprs.get(param.name)
            if not value.label.untrusted:
                if value.label.assembled:  # ADR-0067
                    self._assembled(
                        expr if expr is not None else call,
                        f"parameter `{param.name}: {type_text(param.annotation)}` "
                        f"{ASSEMBLED_LABEL}",
                        value,
                        given=expr is None or given[param.name].label.assembled,
                    )
                    args[param.name] = _endorsed(value)
                continue
            if expr is None:
                help = []
            elif given[param.name].label.untrusted:
                help = self._trusted_help(expr, state)
            else:
                help = call_decided_by_untrusted_data()
            self._report(
                "S001",
                expr.span if expr is not None else call.span,
                label=f"parameter `{param.name}: {type_text(param.annotation)}` "
                "requires a trusted value",
                value=value,
                final=self._text(expr if expr is not None else call),
                help=help,
            )
            # The call was reported, and the runtime refuses it before the body runs, so the
            # body is analysed under its contract (no cascading reports).
            args[param.name] = _endorsed(value)
        return self._call_function(target, args, call, state, callee)

    # ------------------------------------------------------------------ function contexts

    def _call_function(
        self,
        target: Target,
        args: dict[str, AValue],
        call: A.Call | None,
        state: State,
        callee: AValue,
    ) -> AValue:
        fn = target.defn
        if fn is None:
            return BOTTOM_VALUE
        parent = self.scopes[target.scope]
        # ADR-0029: a function chosen by untrusted data runs under that label.
        data_pc = labels_only([state.data_pc, callee])
        control_pc = labels_only([state.control_pc, callee])
        line = call.span.line if call is not None else None
        if line is not None:
            # The flow of a diagnostic inside ``fn`` shows the call it came through.
            args = {
                name: value.step(f"{fn.name}(...)", line, "call") for name, value in args.items()
            }
            data_pc = data_pc.step(f"{fn.name}(...)", line, "call")
            control_pc = control_pc.step(f"{fn.name}(...)", line, "call")
        key = (
            fn,
            target.scope,
            target.defaults,
            tuple(args[p.name] for p in fn.params),
            data_pc,
            control_pc,
            self._snapshot(parent, args),
            # ADR-0068: the sinks in the body are judged by the asserts before this call.
            self.abort.label,
        )
        cached = self._summaries.get(key)
        if cached is not None:
            result, left = cached
            self._aborts(left)
            return result
        for index, context in enumerate(self._stack):
            if context.key == key:
                context.recursive = True
                for later in self._stack[index + 1 :]:
                    later.unstable = True
                return context.result
        if len(self._stack) >= MAX_CALL_DEPTH:
            # Each new context can create new functions, so the nesting need not end.
            self._too_complex(fn)
            return self._fallback(AValue(shape=TOP_SHAPE), f"{fn.name}(...)", fn.span.line)
        context = _Context(key)
        self._stack.append(context)
        scope = self._scope_for(key, fn, parent)
        try:
            for number in range(MAX_RECURSION_ROUNDS + MAX_FALLBACK_ROUNDS):
                if number == MAX_RECURSION_ROUNDS:
                    # SPEC Phase 2 fallback, then the body is analysed again under it (ADR-0039).
                    context.result = self._fallback(context.result, f"{fn.name}(...)", fn.span.line)
                context.recursive = False
                abort = self.abort.label
                result = self._run_function(fn, scope, args, data_pc, control_pc)
                joined = context.result | result
                # A recursive call returned the summary so far without its asserts
                # (ADR-0068): if the body has any, the next round sees them from the start,
                # and its recursive calls are contexts of their own (the abort label is
                # part of the key).
                settled = joined == context.result and self.abort.label == abort
                done = not context.recursive or settled
                context.result = joined
                if done:
                    break
            else:
                self._too_complex(fn)
        finally:
            self._stack.pop()
        if not context.unstable:
            self._summaries[key] = (context.result, self.abort)
        return context.result

    def _too_complex(self, fn: A.FunctionDef) -> None:
        """Fail closed: an analysis that cannot finish never accepts a program (ADR-0039)."""
        self._report(
            "S014",
            fn.name_span,
            label=f"the checker cannot finish analyzing calls of `{fn.name}`",
            help=_TOO_COMPLEX_HELP,
        )

    def _scope_for(self, key: tuple[object, ...], fn: A.FunctionDef, parent: Scope) -> Scope:
        sid = self._scope_ids.get(key)
        if sid is None:
            sid = len(self.scopes)
            self._scope_ids[key] = sid
            local = self.resolution.function_locals.get(fn, frozenset())
            self.scopes[sid] = Scope(sid, fn, parent, local)
        return self.scopes[sid]

    def _snapshot(self, parent: Scope, args: dict[str, AValue]) -> tuple[object, ...]:
        """Everything a call can observe besides its arguments: the environments of the scopes
        it closes over, and of the scopes of closures it can reach."""
        seen: dict[int, frozenset[tuple[str, AValue]]] = {}
        pending: list[Scope] = [parent]
        for value in args.values():
            pending += self._closure_scopes(value.shape)
        while pending:
            scope: Scope | None = pending.pop()
            while scope is not None and scope.id not in seen:
                env = scope.current if scope.current is not None else scope.exit_env
                # A function observes an enclosing variable only by reading its name, so
                # variables that no function body reads cannot change what a call does.
                visible = frozenset(
                    (name, value) for name, value in env.items() if name in self._read_in_functions
                )
                seen[scope.id] = visible
                for _, value in visible:
                    pending += self._closure_scopes(value.shape)
                scope = scope.parent
        return tuple(sorted(seen.items(), key=lambda item: item[0]))

    def _closure_scopes(self, shape: Shape) -> list[Scope]:
        found: list[Scope] = []
        node: Shape | None = shape
        depth = 0
        while node is not None and depth <= 8:
            found += [self.scopes[t.scope] for t in node.funcs if t.defn is not None]
            node = None if node.deep else node.items
            depth += 1
        return found

    def _run_function(
        self,
        fn: A.FunctionDef,
        scope: Scope,
        args: dict[str, AValue],
        data_pc: AValue,
        control_pc: AValue,
    ) -> AValue:
        env = {p.name: args[p.name].step(p.name, fn.span.line, "var") for p in fn.params}
        state = State(env, data_pc, control_pc, BOTTOM_VALUE)
        saved = self.scope
        self.scope = scope
        scope.current = env
        self._analyzed.add(fn)
        try:
            out = self._block(fn.body, state)
        finally:
            self.scope = saved
        returns = list(out.returns)
        envs = list(out.return_envs)
        if out.state is not None:
            returns.append(AValue(shape=NONE).stored(out.state.data_pc))
            envs.append(out.state.env)
        if self._has_assert(fn.body):
            # ADR-0068: the function may have returned before one of its asserts. The runtime
            # adds the control label at the point where the call ended
            # (``Interpreter._call_function``); that label is never above the one the call
            # started with, joined with the ``return_pc`` (data-pc and iteration label of
            # every return) and the control label at the end of the body.
            left = [control_pc]
            if out.return_pc is not None:
                left.append(out.return_pc)
            if out.state is not None:
                left.append(out.state.control_pc)
            self._aborts(labels_only(left))
        scope.exit_env = join_envs(envs)
        scope.current = None
        return join_values(returns)


def _is_trusted_param(param: A.Param) -> bool:
    annotation = param.annotation
    return annotation is not None and annotation.name == "trusted" and len(annotation.args) == 1


def _callable(shape: Shape) -> frozenset[Target]:
    """Every function in ``shape``, at any nesting level. Only the outer level can really be
    called; the rest is a safety net so that an imprecise shape never hides a call."""
    funcs = set(shape.funcs)
    node = shape
    while node.items is not None and not node.deep:
        node = node.items
        funcs |= node.funcs
    return frozenset(funcs)


def _endorsed(value: AValue) -> AValue:
    label = Label(Integrity.TRUSTED, value.label.confidentiality, value.label.provenance)
    return AValue(label, value.shape, (), value.privacy_flow)


def _target_order(target: Target) -> tuple[str, int, int]:
    line = target.defn.span.line if target.defn is not None else 0
    return (target.name, line, target.scope)


def _constant_shape(value: object) -> Shape:
    if isinstance(value, bool):
        return BOOL
    if isinstance(value, int):
        return INT
    if isinstance(value, float):
        return FLOAT
    if isinstance(value, str):
        return STR
    return NONE


def _argument(
    positional: list[AValue], keywords: dict[str, AValue], index: int, name: str
) -> AValue | None:
    """The argument bound to parameter number ``index`` called ``name``, as ``bind`` in
    runtime/builtins.py binds it. Given both ways, the call fails at run time; joining them
    keeps the analysis sound either way."""
    found = [v for v in [*positional[index : index + 1], keywords.get(name)] if v is not None]
    return join_values(found) if found else None


def _bound(positional: list[AValue], keywords: dict[str, AValue], index: int, name: str) -> AValue:
    value = _argument(positional, keywords, index, name)
    return value if value is not None else BOTTOM_VALUE


def _stored_shape(attr: str, positional: list[AValue], keywords: dict[str, AValue]) -> Shape | None:
    """The shape of what a mutating method stores into its receiver."""
    if attr == "append":
        value = _argument(positional, keywords, 0, "value")
        return value.shape if value is not None else None
    if attr == "insert":
        value = _argument(positional, keywords, 1, "value")
        return value.shape if value is not None else None
    if attr == "extend":
        value = _argument(positional, keywords, 0, "items")
        return value.shape.element() if value is not None else None
    if attr == "update":
        # dict.update(other_dict), dict.update(pairs) and dict.update(name=value): every
        # reading, so no function is lost.
        shape = EMPTY
        for value in positional:
            shape = shape.join(value.shape.element()).join(value.shape.element().element())
        for value in keywords.values():
            shape = shape.join(value.shape)
        return shape
    return None


def _method_shape(
    receiver: Shape, attr: str, positional: list[AValue], keywords: dict[str, AValue]
) -> Shape:
    if attr in _STR_TO_STR:
        return STR
    if attr in ("split", "splitlines"):
        return container("list", STR)
    if attr in _TO_BOOL:
        return BOOL
    if attr in _TO_INT:
        return INT
    if attr in _TO_NONE:
        return NONE
    if attr in ("pop", "get"):
        default = _argument(positional, keywords, 1, "default")
        fallback = NONE if attr == "get" else EMPTY
        return receiver.element().join(default.shape if default is not None else fallback)
    if attr in ("keys", "values"):
        return container("list", receiver.element())
    if attr == "items":
        return container("list", container("tuple", receiver.element()))
    if attr == "copy":
        return receiver
    return EMPTY


@dataclass(frozen=True, slots=True)
class LabelAnalysis:
    diagnostics: list[Diagnostic]
    handle_label: Label = BOTTOM
    """The label of every value that comes out of a Python object; the runtime uses it as a
    floor (ADR-0050)."""


def analyze_labels(
    module: A.Module,
    source: Source,
    resolution: Resolution,
    decls: Declarations,
    *,
    ordered_llm: bool = False,
    ordered_human: bool = False,
    variables: Mapping[str, object] | None = None,
) -> LabelAnalysis:
    """Run the label checker on a program without name, type or declaration errors.

    ``ordered_llm`` and ``ordered_human`` say that the model or the person answer in order
    (ADR-0059).

    With pure modules, the analysis runs again until the handle label it assumed covers every
    operation on a Python object it found: a least fixed point. The label of the objects
    has four decision components with two values each (the choice level is ``none`` or ``assembled``
    there, ADR-0067), so five runs always suffice; ``TOP`` is a fixed point for any
    program."""
    ordered: dict[str, object] = {
        "ordered_llm": ordered_llm,
        "ordered_human": ordered_human,
        "variables": variables,
    }
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(max(limit, _RECURSION_LIMIT))
    try:
        handle = BOTTOM_VALUE
        # ADR-0080: the answers of each scripted extern function have a label of their own,
        # found the same way. A round that is not the last raises one of these labels, and
        # each can be raised four times.
        scripts: dict[str, AValue] = {}
        for _ in range(MAX_HANDLE_ROUNDS + 4 * len(decls.scripted)):
            checker = Checker(
                module, source, resolution, decls, handle, script_labels=scripts, **ordered
            )
            diagnostics = checker.run()
            if checker.handle_seen.label.flows_to(handle.label) and all(
                seen.label.flows_to(scripts.get(name, BOTTOM_VALUE).label)
                for name, seen in checker.script_seen.items()
            ):
                for name in decls.scripted:
                    decls.scripted[name] = scripts.get(name, BOTTOM_VALUE).label
                return LabelAnalysis(diagnostics, handle.label)
            handle = handle.taint(checker.handle_seen)
            for name, seen in checker.script_seen.items():
                scripts[name] = scripts.get(name, BOTTOM_VALUE).taint(seen)
        handle = handle.taint(AValue(TOP))  # pragma: no cover - unreachable, see above
        scripts = dict.fromkeys(decls.scripted, AValue(TOP))  # pragma: no cover
        checker = Checker(  # pragma: no cover
            module, source, resolution, decls, handle, script_labels=scripts, **ordered
        )
        return LabelAnalysis(checker.run(), handle.label)  # pragma: no cover
    finally:
        sys.setrecursionlimit(limit)


def check_labels(
    module: A.Module, source: Source, resolution: Resolution, decls: Declarations
) -> list[Diagnostic]:
    """Run the label checker on a program without name, type or declaration errors."""
    return analyze_labels(module, source, resolution, decls).diagnostics
