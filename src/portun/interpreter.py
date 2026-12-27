"""Tree-walking interpreter for the Portun core language, with runtime labels.

The interpreter executes a module that has already been parsed and resolved. It is only ever
reached through :func:`portun.driver.run_source` (or tests), which runs the checker first and
refuses to execute a program with errors (invariant I9, ADR-0017).

Runtime enforcement (Phase 3, ADR-0041). Every expression evaluates to a
:class:`~portun.runtime.values.Labeled` value, and every activation tracks the same three
program counters as the checker: ``data_pc`` (§6.2), ``control_pc`` (§6.3) and ``iter_pc``.
The rules mirror the checker's transfer functions step by step, including the parts of a
program that did *not* run (the other branch of an ``if``, an early exit that was not taken),
so that

* a runtime label is never higher than the label the checker computed for the same point,
  and a program the checker accepts never stops with an I1-I3 violation (invariant I8);
* a program run without the checker (tests only, :mod:`portun.testing`) is still stopped by
  :class:`~portun.errors.PortunSecurityError` before any violating call happens (I7).

Sink calls, declassifiers and LLM calls are checked here again (§6.4, §6.5) and written to the
audit log (I5). Defense in depth: the value-semantics rules (``E202``/``E203``) and the rule
that only declared pure modules can be imported (``S010``, invariant I6) are checked again too.

Parameters (ADR-0070). Binding a parameter is an assignment: it stores the argument joined
with the data-pc of the call. A function that may be called while one of its calls is still
running (``blocks.recursive_functions``, the same answer the checker uses) stores it joined
with the control-pc, because loops decide how deep a recursion goes.

Asserts (ADR-0068). An ``assert`` is an exit of the whole program: its label joins
``Interpreter.abort``, which every later sink check adds to the control label. An assert that
did not run counts where it is written: in the branch of an ``if`` that was not taken, in a
loop that ended, after a ``continue`` that ran and in a function that returned. One inside a
function that was not called is only seen by the checker.

Python objects (§8.2, ADR-0050). Every operation that may run code of a
:class:`~portun.runtime.values.Handle` goes through :meth:`Interpreter._touch`: the handles
involved join one alias group, the group's label absorbs the inputs and the control pc (the
operation may have changed the objects), and the result carries the group's label plus the
program-wide *handle label* the checker computed. That static floor covers operations that did
not run (the other branch of an ``if``), exactly as the checker's fixed point does.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Generator
from dataclasses import dataclass, replace
from typing import Any, Final, TextIO

from portun import ast as A
from portun import nesting
from portun.allowlists import NamedList, named_list_text, remember, remember_problem
from portun.blocks import (
    BREAK,
    CONTINUE,
    RETURN,
    exit_kinds,
    field_writes,
    has_assert,
    mutated_names,
    recursive_functions,
    written_names,
)
from portun.declarations import (
    FILTER_LIMIT,
    Declarations,
    ExternInfo,
    SinkKind,
    check_declarations,
    invalid_list,
    match_call,
    private_argument,
    type_text,
    unknown_list,
    unknown_value,
)
from portun.diagnostics import (
    ASSEMBLED_LABEL,
    ERROR_CODES,
    FILTER_LIMIT_HELP,
    FILTER_LIMIT_UNTRUSTED,
    Diagnostic,
    after_assert,
    assembled_help,
    call_decided_by_untrusted_data,
)
from portun.errors import (
    PortunApprovalDenied,
    PortunLLMError,
    PortunRuntimeError,
    PortunSecurityError,
)
from portun.fields import labels_for, private_write, source_fields
from portun.labels import (
    BOTTOM,
    TOP,
    Choice,
    Confidentiality,
    Label,
    SourceRef,
    combine,
)
from portun.loading import first_line
from portun.names import MUTATING_METHODS, NAMESPACE_FUNCTIONS, TEST_FUNCTIONS
from portun.operator import Meter, forbidden
from portun.plan.constants import HELP
from portun.plan.guard import RULE5_NOTE
from portun.plan.named import model_problem
from portun.resolver import Resolution, comprehension_names, labelled_conflicts, place_root
from portun.runtime import extern_effects
from portun.runtime.approval import ApprovalRequest, Decision, Shown, ask
from portun.runtime.audit import AuditLog, label_json, value_text
from portun.runtime.builtins import BUILTINS, arity_message, find_method
from portun.runtime.choice import INVALID_CHOICE, MENU_LIMIT, fits_menu, visible
from portun.runtime.context import Services, answers_in_order
from portun.runtime.externs import to_portun
from portun.runtime.llm import CALL_FAILED, INVALID_ANSWER, run_extract
from portun.runtime.progress import PRIVATE_MODEL
from portun.runtime.python_bridge import (
    call_python,
    call_python_method,
    reject_handles,
    to_python,
)
from portun.runtime.terminal import escape, untrusted_text
from portun.runtime.values import (
    Builtin,
    Fault,
    Function,
    Group,
    Handle,
    Labeled,
    Record,
    RecordType,
    binary_op,
    check_key,
    compare,
    copy_value,
    find_handles,
    format_value,
    get_item,
    loop_items,
    make_slice,
    set_item,
    to_repr,
    to_str,
    truth,
    type_name,
    unary_op,
    unpack,
)
from portun.source import Source, Span

MAX_CALL_DEPTH: Final = 500
"""Maximum depth of nested Portun calls (ADR-0020); deeper recursion is ``R308``."""

_PYTHON_FRAMES_PER_CALL: Final = 50
_STACK_NOTES: Final = 10
_ORIGIN_NOTES: Final = 5
_HELP_WIDTH: Final = 34
_BUILTIN_VALUES: Final = {name: Labeled(value, BOTTOM) for name, value in BUILTINS.items()}
_NONE: Final = Labeled(None, BOTTOM)


class _Break(Exception):
    def __init__(self, pc: Label) -> None:
        super().__init__()
        self.pc = pc
        """The data-pc at the ``break``: whether it ran decides how many iterations ran."""


class _Continue(Exception):
    def __init__(self, pc: Label) -> None:
        super().__init__()
        self.pc = pc
        """The data-pc at the ``continue``: whether it ran decides what the iteration skipped."""


class _Return(Exception):
    def __init__(self, value: Labeled) -> None:
        super().__init__()
        self.value = value


@dataclass(eq=False, slots=True)
class Frame:
    """Variables and program counters of one activation. ``local_names`` is None for the
    module scope.

    ``brk``, ``cont`` and ``ret`` collect the labels of early exits that *could* have happened
    in the current loop iteration (or function body) but did not: the code after them only
    runs because they did not happen (§6.2). They correspond to the checker's
    ``Outcome.break_pc``, ``continue_pc`` and ``return_pc``."""

    variables: dict[str, Labeled]
    local_names: frozenset[str] | None
    parent: Frame | None
    data_pc: Label = BOTTOM
    control_pc: Label = BOTTOM
    iter_pc: Label = BOTTOM
    brk: Label = BOTTOM
    cont: Label = BOTTOM
    ret: Label = BOTTOM
    comprehension: bool = False
    """The frame of a comprehension's own variables (ADR-0062): nothing may change here."""


class _Caller:
    """What a built-in may ask of the interpreter (the ``Caller`` protocol).

    Built-ins call ``key=`` functions on the elements of a collection: like a loop over it, the
    call gets the collection's label as argument label and runs under a control-pc raised by
    it, and the labels of its results flow into the built-in's result (ADR-0038)."""

    def __init__(
        self,
        interpreter: Interpreter,
        items: Label,
        key: Label,
        data_pc: Label,
        control_pc: Label,
        call: A.Call | None,
    ) -> None:
        self.interpreter = interpreter
        self.items = items
        self.key = key
        self.data_pc = data_pc
        self.control_pc = control_pc
        self.call_node = call
        self.results = BOTTOM

    def call(self, callee: Any, args: list[Any], kwargs: dict[str, Any]) -> Any:
        result = self.interpreter.call_value(
            Labeled(callee, self.key),
            [Labeled(arg, self.items) for arg in args],
            {name: Labeled(value, self.items) for name, value in kwargs.items()},
            self.data_pc,
            self.control_pc | self.items,
            self.call_node,
            implicit=True,
        )
        # Key results are compared with each other: on Python objects, that runs their code.
        extra = self.interpreter._touch(
            [result], control_pc=self.control_pc | self.items, deep=True
        )
        # ADR-0067: one result per element decides the order, so several picks may meet.
        self.results = self.results | (result.label | extra).pooled()
        return result.value

    def write(self, text: str) -> None:
        self.interpreter.write(text)


class Interpreter:
    def __init__(
        self,
        source: Source,
        resolution: Resolution,
        stdout: TextIO,
        declarations: Declarations,
        services: Services,
        handle_label: Label = BOTTOM,
    ) -> None:
        self.source = source
        self.resolution = resolution
        self.stdout = stdout
        self.decls = declarations
        self.services = services
        self.plan = services.plan
        self.meter = Meter(services.operator, services.planning_calls)
        """The rules of a generated plan (ADR-0084), checked at run time; None otherwise."""
        self.handle_label = handle_label
        """The checker's label of every value that comes out of a Python object (ADR-0050)."""
        self._python_used = False
        self.abort: Label = BOTTOM
        """ADR-0068: the join of every ``assert`` that ran or could have run so far (the label
        of its test and its control label). Every sink check adds it to the control label:
        whatever runs after an assert runs only because it did not stop the program. It
        follows the checker's ``Checker.abort`` rule by rule and is never above it (I8)."""
        self.module_frame = Frame({}, None, None)
        self._recursive: frozenset[A.FunctionDef] = frozenset()
        """ADR-0070: functions whose parameters are bound under the control-pc (set by
        ``run``, from the program text)."""
        self.stack: list[tuple[str, int | None]] = []
        self._observed: list[Generator[Any]] = []  # the extern call that is going on
        self._written_cache: dict[int, frozenset[str]] = {}
        self._exit_cache: dict[int, frozenset[str]] = {}
        self._assert_cache: dict[int | tuple[int, int], bool] = {}
        self._mutated_cache: dict[int, frozenset[str]] = {}
        self._rest_cache: dict[tuple[int, int], frozenset[str]] = {}
        self._comprehension_cache: dict[int, frozenset[str]] = {}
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
        self._expressions: dict[type, Callable[[Any, Frame], Labeled]] = {
            A.Constant: self._constant,
            A.Name: self._name,
            A.FString: self._fstring,
            A.ListExpr: self._list,
            A.TupleExpr: self._tuple,
            A.DictExpr: self._dict,
            A.ListComp: self._list_comp,
            A.DictComp: self._dict_comp,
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
        # The limit of nested calls belongs to the whole process. It is put back whatever ends the
        # program, also before its first statement: a host may run many programs.
        room = nesting.room(MAX_CALL_DEPTH * _PYTHON_FRAMES_PER_CALL)
        back, done = nesting.giving_back(), []
        try:
            room.__next__()
            frame = self.module_frame
            self._recursive = recursive_functions(module.body)
            # Fail closed without the checker too (I7): no statement runs in a program that could
            # reach its sources and sinks as pure functions (ADR-0066).
            declared = self.services.pure.declared
            for conflict in labelled_conflicts(module, declared, self.source.path):
                raise PortunSecurityError(conflict)
            self._verify_externs()
            self._announce_replaced_values()
            for stmt in module.body:
                try:
                    self.exec(stmt, frame)
                except RecursionError:
                    message = f"maximum call depth of {MAX_CALL_DEPTH} exceeded"
                    raise self.error("R308", message, stmt.span) from None
                self._after_statement(frame)
        finally:
            # A call that had no room to end where it ran ends here. Python 3.11 may have no room
            # here either, not even to call a function written in C. Then the call ends when the
            # error is let go. The interpreter goes later, with the garbage collector, so it
            # gives the call up.
            left, self._observed = self._observed, []
            done += back
            while left:
                left.pop().close()
            room.close()

    def _verify_externs(self) -> None:
        """ADR-0074: before the first statement, compare every declared extern function with
        the Python function behind it (``S018``), in the order of the declarations. Not at
        the first call: a program must not stop in the middle because a declaration it
        reaches later does not match. A module or function that cannot be loaded cannot be
        compared, so the program does not start either (``R316``).

        The comparison belongs to the bridge (``PythonExterns.verify``). The resolvers of
        tests, which answer by the declared names, have nothing to compare with.

        ADR-0085: an MCP tool is compared with the tool its server lists (``S020``); a
        server that cannot be started or read stops the run here too (``R320``). Once all
        tools of a server are compared, one ``mcp`` entry records the server, the protocol
        and the tools, so a log shows what each later call was compared with."""
        verify = getattr(self.services.externs, "verify", None)
        verify_tool = getattr(self.services.mcp, "verify", None)
        compared: dict[str, list[str]] = {}
        for info in self.decls.externs.values():
            span = info.node.name_span
            check = verify if info.server is None else verify_tool
            if check is None:
                continue
            try:
                if info.server is None:
                    mismatch = check(info)
                else:
                    mismatch = check(info, self.decls.records)
                    compared.setdefault(info.server, []).append(info.tool)
            except Fault as fault:
                raise self._fault_at(fault, span) from None
            if mismatch is not None:
                raise self._security(mismatch.code, span, mismatch.label, help=mismatch.help)
        origin_of = getattr(self.services.mcp, "origin", None)
        for server, tools in compared.items():
            entry: dict[str, object] = {"event": "mcp", "decision": "compared", "server": server}
            # ADR-0087: a server at a url adds its origin, never its path, query or key.
            origin = origin_of(server) if origin_of is not None else None
            if origin is not None:
                entry["origin"] = origin
            entry["protocol"] = self.services.mcp.protocol(server)  # type: ignore[union-attr]
            entry["tools"] = tools
            self.services.audit.write(entry)

    # ------------------------------------------------------------------ errors

    def _stack_notes(self) -> list[str]:
        notes = [
            f"in {name}" + (f" (called at line {line})" if line is not None else "")
            for name, line in reversed(self.stack)
        ]
        if len(notes) > _STACK_NOTES:
            notes = [*notes[:_STACK_NOTES], f"... and {len(notes) - _STACK_NOTES} more calls"]
        return notes

    def error(self, code: str, message: str, span: Span, help: list[str] | None = None) -> Any:
        # Messages can quote untrusted values (an assert message, a missing key): escape them
        # before they reach a terminal (§6.5).
        diagnostic = Diagnostic(
            code=code,
            message=escape(message, keep=""),
            file=self.source.path,
            span=span,
            notes=self._stack_notes(),
            help=[escape(h, keep="") for h in help or []],
        )
        if code in (INVALID_ANSWER, CALL_FAILED):
            return PortunLLMError(diagnostic)
        return PortunRuntimeError(diagnostic)

    def _fault_at(self, fault: Fault, span: Span) -> PortunRuntimeError | PortunSecurityError:
        if fault.code.startswith("S"):
            # A security violation found below the interpreter: a pure module tried a blocked
            # effect (S011) or an undeclared import (S010). Fail closed (I7).
            return self._security(
                fault.code,
                span,
                "blocked here",
                message=escape(fault.message, keep=""),
                help=[escape(h, keep="") for h in fault.help],
            )
        return self.error(fault.code, fault.message, span, fault.help)  # type: ignore[no-any-return]

    # ------------------------------------------------------------------ Python objects

    def _touch(
        self,
        trigger: list[Labeled],
        inputs: list[Labeled] | None = None,
        control_pc: Label = BOTTOM,
        *,
        deep: bool = False,
    ) -> Label:
        """An operation that may run code of a Python object (§8.2, ADR-0050).

        It counts as a handle operation when a ``trigger`` value is a handle (or, with
        ``deep``, contains one). Then every handle among the ``inputs`` (which include the
        triggers) joins one alias group, and the group absorbs the labels of all inputs and the
        control pc, because the operation may have changed the objects. The returned label
        (the group's label plus the static handle label) goes onto the result; it is BOTTOM
        when no Python object is involved. The checker's ``_python_op`` is the same rule."""
        if not self._python_used:
            return BOTTOM
        if deep:
            triggered = any(find_handles(item.value) for item in trigger)
        else:
            triggered = any(type(item.value) is Handle for item in trigger)
        if not triggered:
            return BOTTOM
        group: Group | None = None
        delta = control_pc
        for item in trigger if inputs is None else inputs:
            delta = delta | item.label
            for handle in find_handles(item.value):
                group = handle.group.find() if group is None else group.merge(handle.group)
        if group is None:  # pragma: no cover - a trigger is always among the inputs
            return self.handle_label
        # ADR-0067: picks that meet in a Python object may be joined there.
        group.label = group.label | delta.pooled()
        return group.label | self.handle_label

    def _condition(self, item: Labeled, frame: Frame) -> tuple[bool, Labeled]:
        """The truth of a tested value; testing a Python object is a handle operation."""
        extra = self._touch([item], control_pc=frame.control_pc)
        if extra is BOTTOM:
            return truth(item.value), item
        return truth(item.value), Labeled(item.value, item.label | extra)

    def _origin(self, label: Label, what: str) -> str:
        """``the value is untrusted, private: it comes from read_inbox() (line 3)``."""
        text = f"{what} is {label.describe()}"
        refs = sorted(label.provenance)
        if not refs:
            return text
        shown = [
            f"{r.name} (line {r.line})"
            if r.file == self.source.path
            else f"{r.name} ({r.file}:{r.line})"
            for r in refs[:_ORIGIN_NOTES]
        ]
        if len(refs) > _ORIGIN_NOTES:
            shown.append(f"{len(refs) - _ORIGIN_NOTES} more")
        return f"{text}: it comes from {', '.join(shown)}"

    def _security(
        self,
        code: str,
        span: Span,
        label: str,
        *,
        origin: Label | None = None,
        what: str = "the value",
        message: str | None = None,
        help: list[str] | None = None,
    ) -> PortunSecurityError:
        notes = [self._origin(origin, what)] if origin is not None else []
        diagnostic = Diagnostic(
            code=code,
            message=message or ERROR_CODES[code],
            file=self.source.path,
            span=span,
            label=label,
            notes=[*notes, *self._stack_notes()],
            help=help or [],
        )
        return PortunSecurityError(diagnostic)

    def _denied(self, span: Span, answer: Decision | None = None) -> PortunApprovalDenied:
        """``R314``. A request denied without a person's answer says why: the approval
        command's answer could not be used, or there was no terminal to ask (ADR-0089)."""
        problem = answer.problem if answer is not None else None
        diagnostic = Diagnostic(
            code="R314",
            message=ERROR_CODES["R314"],
            file=self.source.path,
            span=span,
            label=(
                "a person denied this request"
                if problem is None
                else "no valid answer came for this request"
            ),
            notes=self._stack_notes(),
            help=[] if problem is None else [f"denied because {problem}"],
        )
        return PortunApprovalDenied(diagnostic)

    def _operator_limit(self, reason: str | None, span: Span, name: str) -> None:
        if reason:
            self._audit(
                "operator",
                span,
                name,
                "blocked",
                {},
                reason=reason,
                counters=self.meter.counters(),
                code="R324",
            )
            raise PortunSecurityError(
                Diagnostic(
                    "R324",
                    ERROR_CODES["R324"],
                    self.source.path,
                    span,
                    reason,
                    notes=self._stack_notes(),
                )
            )

    def _plan_limit(self, reached: tuple[str, str, str], span: Span) -> PortunRuntimeError:
        """``R321``: a generated plan reached a limit of ``[plan]`` (rule 9 of ADR-0084)."""
        message, label, help = reached
        diagnostic = Diagnostic(
            code="R321",
            message=message,
            file=self.source.path,
            span=span,
            label=label,
            notes=self._stack_notes(),
            help=[help],
        )
        return PortunRuntimeError(diagnostic)

    def _text(self, node: A.Node) -> str:
        span = node.span
        line = self.source.of(span).line_text(span.line)
        if span.end_line != span.line:
            return line[span.col - 1 :].rstrip() + " ..."
        return line[span.col - 1 : span.end_col - 1]

    def _trusted_help(self, expr: A.Expr) -> list[str]:
        text = self._text(expr)
        return [
            f"{'check it against a trusted list:':<{_HELP_WIDTH}}"
            f"allowlist.match({text}, <trusted list>)",
            f'{"or ask a person:":<{_HELP_WIDTH}}human.approve({text}, reason="...")',
        ]

    # ------------------------------------------------------------------ audit log

    def _audit(
        self,
        event: str,
        span: Span,
        function: str,
        decision: str,
        labels: dict[str, Label],
        values: dict[str, Any] | None = None,
        full: frozenset[str] = frozenset(),
        **extra: Any,
    ) -> None:
        """Write one audit entry (I5). A failure raises ``R315`` before the action happens.

        ``full`` names the values that are never cut to a preview (ADR-0076): where a call
        sends, writes or runs something is what the log is read for after an incident, and
        a preview hides the end of an address, which is the part an attacker chooses."""
        audit = self.services.audit
        entry: dict[str, Any] = {
            "event": event,
            "decision": decision,
            "function": function,
            "location": {"file": self.source.path, "line": span.line, "col": span.col},
            "labels": {name: label_json(label) for name, label in labels.items()},
        }
        if values is not None:
            entry["values"] = {
                name: value_text(value, content=audit.content or name in full)
                for name, value in values.items()
            }
        entry.update(extra)
        audit.write(entry)
        if self.services.progress is not None:
            self.services.progress.entry(entry)

    def _blocked(
        self,
        error: PortunSecurityError,
        span: Span,
        function: str,
        values: dict[str, Labeled],
        event: str = "sink",
        full: frozenset[str] = frozenset(),
        **extra: Any,
    ) -> PortunSecurityError:
        """Record a blocked call (a sink, or a declassifier refused with ``S012``/``S013``),
        then return the error to raise. The call is refused even if the log cannot be
        written; the diagnostic says so."""
        try:
            self._audit(
                event,
                span,
                function,
                "blocked",
                {name: v.label for name, v in values.items()},
                {name: v.value for name, v in values.items()},
                full,
                code=error.diagnostic.code,
                **extra,
            )
        except Fault as fault:
            error.diagnostic.notes.append(f"the audit log could not be written: {fault.message}")
        return error

    def _location(self, span: Span) -> str:
        return f"{self.source.path}:{span.line}"

    # ------------------------------------------------------------------ calls

    def write(self, text: str) -> None:
        self.stdout.write(text)

    def call_value(
        self,
        callee: Labeled,
        args: list[Labeled],
        kwargs: dict[str, Labeled],
        data_pc: Label,
        control_pc: Label,
        call: A.Call | None,
        *,
        implicit: bool = False,
    ) -> Labeled:
        """Call a function value. ADR-0029: a function chosen by untrusted data runs under
        that label, and its result carries it."""
        fn = callee.value
        kind = type(fn)
        if kind is Function:
            line = call.span.line if call is not None else None
            result = self._call_function(
                fn,
                args,
                kwargs,
                data_pc | callee.label,
                control_pc | callee.label,
                call,
                line,
                implicit=implicit,
            )
            # The callee's label selects the function that ran, and so its result.
            return result.stored(callee.label)
        if kind is Builtin:
            return self._call_builtin(
                fn,
                callee.label,
                args,
                kwargs,
                data_pc | callee.label,
                control_pc | callee.label,
                call,
            )
        if kind is RecordType:
            result = self._construct(fn, args, kwargs, call)
            return result.stored(callee.label)
        if kind is Handle:
            inputs = [callee, *args, *kwargs.values()]
            extra = self._touch([callee], inputs, control_pc)
            value = fn.apply(
                call_python, fn, [a.value for a in args], {k: v.value for k, v in kwargs.items()}
            )
            return Labeled(value, _combined(inputs) | extra)
        raise Fault("R303", f"a value of type {type_name(fn)} cannot be called")

    def _call_function(
        self,
        function: Function,
        args: list[Labeled],
        kwargs: dict[str, Labeled],
        data_pc: Label,
        control_pc: Label,
        call: A.Call | None,
        line: int | None,
        *,
        implicit: bool,
    ) -> Labeled:
        if len(self.stack) >= MAX_CALL_DEPTH:
            raise Fault("R308", f"maximum call depth of {MAX_CALL_DEPTH} exceeded")
        definition = function.definition
        params = definition.params
        name = function.name
        if len(args) > len(params):
            required = sum(1 for p in params if p.default is None)
            raise Fault("R311", arity_message(name, required, len(params), len(args)))
        # ADR-0070: a parameter is a variable written when the call happens, so it carries the
        # decisions that led to the call, like any assignment (§6.2). For a function that may
        # be running already, that is the whole control-pc: loops decide how deep the recursion
        # goes without raising the data-pc. (Both pcs already hold the callee's label.)
        bound = control_pc if definition in self._recursive else data_pc
        given = {p.name: arg.label for p, arg in zip(params, args, strict=False)}
        given.update((key, value.label) for key, value in kwargs.items())
        variables = {
            p.name: arg.stored(bound, copy=True) for p, arg in zip(params, args, strict=False)
        }
        names = {p.name for p in params}
        for key, value in kwargs.items():
            if key not in names:
                raise Fault("R311", f"{name}() got an unexpected keyword argument '{key}'")
            if key in variables:
                raise Fault("R311", f"{name}() got multiple values for argument '{key}'")
            variables[key] = value.stored(bound, copy=True)
        for param in params:
            if param.name not in variables:
                if param.name not in function.defaults:
                    raise Fault("R311", f"{name}() missing required argument '{param.name}'")
                default = function.defaults[param.name]
                given[param.name] = default.label
                variables[param.name] = default.stored(bound, copy=True)
        for index, param in enumerate(params):
            # I1 for Portun functions: the body runs only under its declared contract.
            if not _is_trusted_param(param):
                continue
            held = variables[param.name].label
            if not held.untrusted and not held.assembled:
                continue
            expr = _argument_expr(call, index, param.name) if not implicit else None
            span = expr.span if expr is not None else (call.span if call else definition.span)
            if not held.untrusted:  # ADR-0067
                shown = self._text(expr) if expr is not None else f"{name}(...)"
                raise self._security(
                    "S016",
                    span,
                    f"parameter `{param.name}: {type_text(param.annotation)}` {ASSEMBLED_LABEL}",
                    help=assembled_help(shown, given=expr is None or given[param.name].assembled),
                )
            if expr is None:
                help = []
            elif given[param.name].untrusted:
                help = self._trusted_help(expr)
            else:
                help = call_decided_by_untrusted_data()
            raise self._security(
                "S001",
                span,
                f"parameter `{param.name}: {type_text(param.annotation)}` requires a trusted value",
                origin=variables[param.name].label,
                help=help,
            )
        frame = Frame(
            variables,
            self.resolution.function_locals[definition],
            function.closure,
            data_pc,
            control_pc,
        )
        if definition.test_name is not None:
            # The function is the body of a test block (ADR-0058): name the test, not `<test>`.
            self.stack.append((f'test "{definition.test_name}"', None))
        else:
            self.stack.append((f"`{name}`", line))
        try:
            self.block(definition.body, frame)
        except _Return as result:
            self._left(definition, frame)
            return result.value
        finally:
            self.stack.pop()
        self._left(definition, frame)
        return Labeled(None, BOTTOM.stored(frame.data_pc))

    def _left(self, definition: A.FunctionDef, frame: Frame) -> None:
        """ADR-0068: a function with an ``assert`` returned. Whether its asserts ran depends
        on the decisions that led to this return: the control label at this point (the pcs of
        a frame stay raised when a ``return`` leaves its blocks)."""
        if self._has_assert(definition.body):
            self.abort = self.abort | frame.control_pc

    def _call_builtin(
        self,
        builtin: Builtin,
        callee: Label,
        args: list[Labeled],
        kwargs: dict[str, Labeled],
        data_pc: Label,
        control_pc: Label,
        call: A.Call | None,
    ) -> Labeled:
        name = builtin.name
        inputs = [*args, *kwargs.values()]
        # A built-in may run code of any Python object inside its arguments (str of a list of
        # handles, for example): a handle operation on all of them.
        extra = self._touch(inputs, control_pc=control_pc, deep=True)
        if extra is not BOTTOM:
            args = [Labeled(a.value, a.label | extra) for a in args]
            kwargs = {k: Labeled(v.value, v.label | extra) for k, v in kwargs.items()}
        items, key = _callback_labels(name, args, kwargs)
        caller = _Caller(self, items, key, data_pc, control_pc, call)
        if name == "print":
            self._print(caller, args, kwargs)
            return Labeled(None, BOTTOM.stored(callee))
        value = builtin.function(
            caller, [a.value for a in args], {k: v.value for k, v in kwargs.items()}
        )
        label = combine([_combined([*args, *kwargs.values()]), caller.results])
        return Labeled(value, label.stored(callee))

    def _print(self, caller: _Caller, args: list[Labeled], kwargs: dict[str, Labeled]) -> None:
        """``print`` is a local sink (§6.5): it accepts any data, but untrusted text is
        escaped so it cannot send control sequences to the terminal."""

        def display(value: Labeled, text: str) -> str:
            if not value.label.untrusted:
                return text
            return untrusted_text(text, value.label, self.stdout, self.services.mark_untrusted)

        texts = [display(a, to_str(a.value)) for a in args]
        options = {
            key: display(v, v.value) if type(v.value) is str else v.value
            for key, v in kwargs.items()
        }
        BUILTINS["print"].function(caller, texts, options)

    def _construct(
        self,
        record: RecordType,
        args: list[Labeled],
        kwargs: dict[str, Labeled],
        call: A.Call | None,
    ) -> Labeled:
        """``Name(field=value, ...)``: keyword arguments only, every field exactly once."""
        if args:
            raise Fault("R311", f"record '{record.name}' takes keyword arguments only")
        for key in kwargs:
            if key not in record.field_names:
                raise Fault("R311", f"record '{record.name}' has no field '{key}'")
        for key in record.field_names:
            if key not in kwargs:
                raise Fault("R311", f"missing field '{key}' for record '{record.name}'")
        reject_handles((v.value for v in kwargs.values()), "a record")
        label = _combined(kwargs.values())
        info = self.decls.records.get(record.name)
        if info and info.private_fields:
            private = next((f for f in info.fields.values() if f.private), None)
            ref = f"{record.name}.{private.name}" if private else f"{record.name}(...)"
            label = label | self._private(ref, call.span.line if call else info.node.span.line)
        fields = {key: copy_value(kwargs[key].value) for key in record.field_names}
        details = (
            labels_for(info, values={k: v.label for k, v in kwargs.items()})
            if info and (info.split_integrity or info.private_fields)
            else None
        )
        return Labeled(Record(record.name, fields), label, details)

    def _private(self, name: str, line: int) -> Label:
        return Label(
            confidentiality=Confidentiality.PRIVATE,
            provenance=frozenset({SourceRef(name, self.source.path, line)}),
        )

    # ------------------------------------------------------------------ statements

    def block(self, body: list[A.Stmt], frame: Frame) -> None:
        for index, stmt in enumerate(body):
            try:
                self.exec(stmt, frame)
            except _Continue as skip:
                # §6.2: the rest of the block did not run because the ``continue`` did; what
                # it would have written now reveals that (the checker analyses it under the
                # raised data-pc).
                self._reveal(frame, self._rest_written(body, index), skip.pc, body[index + 1 :])
                if self._rest_has_assert(body, index):
                    # ADR-0068: an assert in the rest of the block did not get to stop the
                    # program, because the ``continue`` ran.
                    self.abort = self.abort | skip.pc
                raise
            self._after_statement(frame)

    def _rest_written(self, body: list[A.Stmt], index: int) -> frozenset[str]:
        key = (id(body), index)
        names = self._rest_cache.get(key)
        if names is None:
            names = self._rest_cache[key] = written_names(body[index + 1 :])
        return names

    @staticmethod
    def _after_statement(frame: Frame) -> None:
        exits = frame.brk | frame.cont | frame.ret
        if exits is not BOTTOM:
            # §6.2 early exits: the rest of the block only runs if they did not happen.
            frame.data_pc = frame.data_pc | exits
            frame.control_pc = frame.control_pc | exits

    def exec(self, stmt: A.Stmt, frame: Frame) -> None:
        try:
            if not isinstance(stmt, A.ExternBlock | A.RecordDef):
                self._operator_limit(self.meter.step(), stmt.span, "step")
                if self.plan is not None:
                    # Rule 9 counts the same steps against a separate allowance.
                    reached = self.plan.step()
                    if reached is not None:
                        raise self._plan_limit(reached, first_line(stmt.span, self.source))
            self._statements[type(stmt)](stmt, frame)
        except Fault as fault:
            raise self._fault_at(fault, stmt.span) from None

    def _expr_stmt(self, stmt: A.ExprStmt, frame: Frame) -> None:
        self.eval(stmt.value, frame)

    def _assign_stmt(self, stmt: A.Assign, frame: Frame) -> None:
        value = self.eval(stmt.value, frame)
        for target in stmt.targets:
            self.assign(target, value, frame)

    def assign(self, target: A.Expr, value: Labeled, frame: Frame, *, fresh: bool = False) -> None:
        """Store ``value`` into ``target`` (§6.2: every assignment joins the data-pc), copying
        it unless it is already a private copy."""
        match target:
            case A.Name(id=name):
                frame.variables[name] = value.stored(frame.data_pc, copy=not fresh)
            case A.TupleExpr(elts=elts) | A.ListExpr(elts=elts):
                extra = self._touch([value], control_pc=frame.control_pc)
                if extra is not BOTTOM:  # unpacking a Python object iterates it
                    value = Labeled(value.value, value.label | extra)
                part = combine([value.label])  # an item is computed from the whole
                for elt, item in zip(elts, unpack(value.value, len(elts)), strict=True):
                    self.assign(elt, Labeled(item, part), frame, fresh=fresh)
            case A.Subscript(value=container_expr, index=index_expr):
                self._check_mutation(target, frame, "with an assignment")
                container, keys = self._place(container_expr, frame)
                index = self.eval(index_expr, frame)
                self._touch([container], [container, index, value], frame.control_pc)
                set_item(container.value, index.value, value.value)
                self._mutated(target, combine([value.label, keys, index.label]), frame)
            case A.Attribute(value=obj_expr, attr=attr):
                self._check_mutation(target, frame, "with an assignment")
                obj, keys = self._place(obj_expr, frame)
                _check_field(obj.value, attr)
                obj.value.fields[attr] = value.value if fresh else copy_value(value.value)
                self._mutated(target, combine([value.label, keys]), frame)
            case _:
                raise Fault("R303", "invalid assignment target")

    def _mutated(
        self, place: A.Expr, delta: Label, frame: Frame, *, indirect: bool = False
    ) -> None:
        """§6.1: changing a collection joins its variable with the value, the keys and the
        data-pc."""
        root = place_root(place)
        if root is None or root.id not in frame.variables:
            return
        old = frame.variables[root.id]
        pc = frame.control_pc if isinstance(place, A.Attribute) else frame.data_pc
        label = combine([old.label, delta]).stored(pc)
        fields = None
        if (
            not indirect
            and old.fields
            and isinstance(place, A.Attribute)
            and isinstance(place.value, A.Name)
        ):
            fields = old.fields.replace(place.attr, delta.stored(pc))
            if place.attr in fields.private:
                label = label | self._private(place.attr, place.span.line)
        elif private_write(self.decls, place):
            label = label | self._private(self._text(place), place.span.line)
        frame.variables[root.id] = Labeled(old.value, label, fields)

    def _aug_assign(self, stmt: A.AugAssign, frame: Frame) -> None:
        value = self.eval(stmt.value, frame)
        target = stmt.target
        match target:
            case A.Name(id=name):
                current = self._lookup(name, frame)
                extra = self._touch([current, value], control_pc=frame.control_pc)
                result = copy_value(binary_op(stmt.op, current.value, value.value))
                label = (combine([current.label, value.label]) | extra).stored(frame.data_pc)
                frame.variables[name] = Labeled(result, label)
            case A.Subscript(value=container_expr, index=index_expr):
                self._check_mutation(target, frame, "with an assignment")
                container, keys = self._place(container_expr, frame)
                index = self.eval(index_expr, frame)
                extra = self._touch([container], [container, index, value], frame.control_pc)
                current_value = get_item(container.value, index.value)
                held = combine([container.label, index.label])
                read = Labeled(current_value, held | extra)
                extra = extra | self._touch([read, value], control_pc=frame.control_pc)
                result = binary_op(stmt.op, current_value, value.value)
                set_item(container.value, index.value, result)
                delta = combine([value.label, held | extra, keys, index.label])
                self._mutated(target, delta, frame)
            case A.Attribute(value=obj_expr, attr=attr):
                self._check_mutation(target, frame, "with an assignment")
                obj, keys = self._place(obj_expr, frame)
                _check_field(obj.value, attr)
                current = self._field(obj, target)
                result = binary_op(stmt.op, current.value, value.value)
                obj.value.fields[attr] = copy_value(result)
                self._mutated(target, combine([value.label, current.label, keys]), frame)
            case _:
                raise Fault("R303", "invalid assignment target")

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

    def _exits(self, body: list[A.Stmt]) -> frozenset[str]:
        key = id(body)
        kinds = self._exit_cache.get(key)
        if kinds is None:
            kinds = self._exit_cache[key] = exit_kinds(body)
        return kinds

    def _loop_written(self, stmt: A.While | A.For) -> frozenset[str]:
        """Variables a loop carries: written in the body, by the test or as the target."""
        key = id(stmt)
        names = self._written_cache.get(key)
        if names is None:
            if isinstance(stmt, A.While):
                names = self._written(stmt.body) | mutated_names(stmt.test)
            else:
                header = A.Assign(span=stmt.span, targets=[stmt.target], value=stmt.iter)
                names = self._written(stmt.body) | written_names([header])
            self._written_cache[key] = names
        return names

    @staticmethod
    def _reveal(
        frame: Frame, names: frozenset[str], label: Label, stmt: A.Stmt | list[A.Stmt] | None = None
    ) -> None:
        """Variables that another path would have written under ``label``: they show how the
        decision went (``Label.revealed``; the checker's ``AValue.revealed``)."""
        if label is BOTTOM:
            return
        variables = frame.variables
        for name in names:
            old = variables.get(name)
            if old is not None:
                keys = field_writes(stmt, name) if stmt and old.fields else None
                variables[name] = Labeled(
                    old.value,
                    old.label.revealed(label),
                    old.fields.select(label, keys) if old.fields else None,
                )

    @staticmethod
    def _carry(
        frame: Frame, names: frozenset[str], label: Label, stmt: A.Stmt | None = None
    ) -> None:
        """Variables a ``for`` loop carries: its body does not run under the iteration label
        (the data-pc is not raised), so what the loop writes is stored under it here
        (``Label.stored``, ADR-0067)."""
        if label is BOTTOM:
            return
        variables = frame.variables
        for name in names:
            old = variables.get(name)
            if old is not None:
                keys = field_writes(stmt, name) if stmt and old.fields else None
                variables[name] = Labeled(
                    old.value,
                    old.label.stored(label),
                    old.fields.select(label, keys) if old.fields else None,
                )

    def _skipped(self, frame: Frame, exprs: list[A.Expr], label: Label) -> None:
        """Operands that did not run because of ``label`` (short-circuit, the other branch of
        a conditional expression, an assert message): a collection they would have changed
        now reveals ``label`` by being unchanged (§6.2, like the other branch of an ``if``)."""
        if label is BOTTOM:
            return
        for expr in exprs:
            key = id(expr)
            names = self._mutated_cache.get(key)
            if names is None:
                names = self._mutated_cache[key] = mutated_names(expr)
            self._reveal(frame, names, label)

    def _if(self, stmt: A.If, frame: Frame) -> None:
        holds, cond = self._condition(self.eval(stmt.test, frame), frame)
        data_pc, control_pc = frame.data_pc, frame.control_pc
        frame.data_pc = data_pc | cond.label
        frame.control_pc = control_pc | cond.label
        taken, other = (stmt.body, stmt.orelse) if holds else (stmt.orelse, stmt.body)
        written = self._written(stmt.body) | self._written(stmt.orelse)
        if self._has_assert(other):
            # ADR-0068: an assert in the branch that does not run could have stopped the
            # program, so what runs from here on depends on the condition.
            self.abort = self.abort | frame.control_pc
        try:
            self.block(taken, frame)
        except (_Break, _Continue):
            # The merge below still describes what the loop sees next (as in the checker).
            self._reveal(frame, written, cond.label, stmt)
            raise
        kinds = self._exits(other)
        if kinds:
            # An exit in the branch that did not run could have happened: the code after
            # this ``if`` runs because the condition went the other way (§6.2).
            pc = data_pc | cond.label
            if BREAK in kinds:
                frame.brk = frame.brk | pc
            if CONTINUE in kinds:
                frame.cont = frame.cont | pc
            if RETURN in kinds:
                frame.ret = frame.ret | pc | frame.iter_pc
        # §6.2: at the merge point every variable assigned in either branch carries the
        # condition, whichever branch ran.
        self._reveal(frame, written, cond.label, stmt)
        frame.data_pc, frame.control_pc = data_pc, control_pc

    def _while(self, stmt: A.While, frame: Frame) -> None:
        written = self._loop_written(stmt)
        data_pc, control_pc, iter_pc = frame.data_pc, frame.control_pc, frame.iter_pc
        outer = (frame.brk, frame.cont, frame.ret)
        iteration = BOTTOM
        returns = BOTTOM
        while True:
            # Whether the test runs again depends on the earlier tests, breaks and returns;
            # values from earlier iterations reveal how many ran.
            frame.data_pc = data_pc | iteration
            frame.control_pc = control_pc | iteration
            frame.iter_pc = iter_pc | iteration
            self._reveal(frame, written, iteration, stmt)
            holds, cond = self._condition(self.eval(stmt.test, frame), frame)
            current = iteration | cond.label
            if not holds:
                iteration = current
                break
            self._reveal(frame, written, current, stmt)
            frame.data_pc = data_pc | current
            frame.control_pc = control_pc | current
            frame.iter_pc = iter_pc | current
            frame.brk = frame.cont = frame.ret = BOTTOM
            try:
                self.block(stmt.body, frame)
            except _Break as stop:
                returns = returns | frame.ret
                iteration = current | stop.pc
                break
            except _Continue:
                pass
            returns = returns | frame.ret
            iteration = current | frame.brk | frame.ret
        self._loop_exit(
            stmt, frame, written, iteration, returns, outer, data_pc, control_pc, iter_pc
        )

    def _for(self, stmt: A.For, frame: Frame) -> None:
        iterable = self.eval(stmt.iter, frame)
        python = type(iterable.value) is Handle
        if python:  # iterating a Python object runs its code (§8.2)
            extra = self._touch([iterable], control_pc=frame.control_pc)
            iterable = Labeled(iterable.value, iterable.label | extra)
        try:
            items = loop_items(iterable.value)
        except Fault as fault:
            raise self._fault_at(fault, stmt.iter.span) from None
        body_written = self._written(stmt.body)
        written = self._loop_written(stmt)
        data_pc, control_pc, iter_pc = frame.data_pc, frame.control_pc, frame.iter_pc
        outer = (frame.brk, frame.cont, frame.ret)
        row = iterable.fields.iteration_row() if iterable.fields else None
        iteration = iterable.label
        element = combine([iterable.label.one()])  # an item is computed from the iterable
        returns = BOTTOM
        iterator = iter(items)
        while True:
            if python:
                # Each step of a Python iterator (the last one too, which ends the loop) runs
                # its code under the loop's pcs: a handle operation.
                iteration = iteration | self._touch(
                    [iterable], [Labeled(iterable.value, iteration)], control_pc | iteration
                )
            try:
                item = next(iterator)
            except StopIteration:
                break
            except Fault as fault:
                raise self._fault_at(fault, stmt.iter.span) from None
            # §6.2: the loop variable gets the iterable's label; loop-carried variables join
            # the iteration label; the data-pc is not raised, so each iteration is independent.
            frame.data_pc = data_pc
            frame.control_pc = control_pc | iteration
            frame.iter_pc = iter_pc | iteration
            self._carry(frame, body_written, iteration, stmt)
            self.assign(
                stmt.target, Labeled(item, element.revealed(iteration), row), frame, fresh=True
            )
            frame.brk = frame.cont = frame.ret = BOTTOM
            try:
                self.block(stmt.body, frame)
            except _Break as stop:
                returns = returns | frame.ret
                iteration = iteration | stop.pc
                break
            except _Continue:
                pass
            returns = returns | frame.ret
            iteration = iteration | frame.brk | frame.ret
            if row:
                row = row.select(frame.brk | frame.ret)
        self._loop_exit(
            stmt, frame, written, iteration, returns, outer, data_pc, control_pc, iter_pc
        )

    def _loop_exit(
        self,
        stmt: A.While | A.For,
        frame: Frame,
        written: frozenset[str],
        iteration: Label,
        returns: Label,
        outer: tuple[Label, Label, Label],
        data_pc: Label,
        control_pc: Label,
        iter_pc: Label,
    ) -> None:
        """§6.2 loop exit: every variable the loop writes carries the iteration label. A
        ``return`` in the body that did not happen is an early exit of the enclosing block."""
        if isinstance(stmt, A.For):
            self._carry(frame, written, iteration, stmt)
        else:  # the body of a ``while`` stored under the iteration label already
            self._reveal(frame, written, iteration, stmt)
        frame.data_pc, frame.control_pc, frame.iter_pc = data_pc, control_pc, iter_pc
        if self._has_assert(stmt.body):
            # ADR-0068: how often the loop ran decides which of its asserts ran.
            self.abort = self.abort | control_pc | iteration
        ret = outer[2] | returns
        if RETURN in self._exits(stmt.body):
            ret = ret | data_pc | iter_pc | iteration
        frame.brk, frame.cont, frame.ret = outer[0], outer[1], ret

    def _break(self, stmt: A.Break, frame: Frame) -> None:
        raise _Break(frame.data_pc)

    def _continue(self, stmt: A.Continue, frame: Frame) -> None:
        raise _Continue(frame.data_pc)

    def _pass(self, stmt: A.Pass, frame: Frame) -> None:
        pass

    def _return(self, stmt: A.Return, frame: Frame) -> None:
        value = _NONE if stmt.value is None else self.eval(stmt.value, frame)
        # §6.2: a return value carries the decisions that led to this return.
        raise _Return(value.stored(frame.data_pc | frame.iter_pc))

    def _function_def(self, stmt: A.FunctionDef, frame: Frame) -> None:
        defaults: dict[str, Labeled] = {}
        for param in stmt.params:
            if param.default is not None:
                # A default is stored when the function is defined, like an assignment, so it
                # carries the data-pc of that point (ADR-0040).
                value = self.eval(param.default, frame)
                defaults[param.name] = value.stored(frame.data_pc, copy=True)
        function = Function(stmt, frame, defaults)
        frame.variables[stmt.name] = Labeled(function, BOTTOM.stored(frame.data_pc))

    def _import(self, stmt: A.Import, frame: Frame) -> None:
        """``import m`` / ``import m as x`` (§8.2): the module runs inside the window and is
        bound as a handle. Invariant I6: undeclared modules can never be imported; fail closed
        even if the checker was somehow bypassed."""
        top = stmt.module.split(".")[0]
        bound = stmt.module if stmt.alias else top
        pure = self.services.pure
        if not pure.allows(bound):
            diagnostic = Diagnostic(
                code="S010",
                message=f"Python module '{stmt.module}' is not declared as a pure module",
                file=self.source.path,
                span=stmt.span,
            )
            raise PortunSecurityError(diagnostic)
        handle = pure.load(stmt.module)
        if not stmt.alias and bound != stmt.module:
            handle = pure.load(bound)  # ``import a.b`` binds ``a``, like Python
        self._python_used = True
        frame.variables[stmt.alias or top] = Labeled(handle, BOTTOM.stored(frame.data_pc))

    def _record_def(self, stmt: A.RecordDef, frame: Frame) -> None:
        record = RecordType(stmt.name, tuple(f.name for f in stmt.fields))
        frame.variables[stmt.name] = Labeled(record, BOTTOM.stored(frame.data_pc))

    def _extern_block(self, stmt: A.ExternBlock, frame: Frame) -> None:
        # Extern functions can only be called directly by name (E209): those calls are checked
        # in ``_extern_call``. The names are bound to guards so no other path reaches them.
        for function in stmt.functions:
            guard = Builtin(function.name, _direct_only(function.name))
            frame.variables[function.name] = Labeled(guard, BOTTOM)

    def _assert(self, stmt: A.Assert, frame: Frame) -> None:
        holds, test = self._condition(self.eval(stmt.test, frame), frame)
        if holds:
            if stmt.msg is not None:
                self._skipped(frame, [stmt.msg], test.label)
            # ADR-0068: everything after this statement runs only because the test held.
            self.abort = self.abort | test.label | frame.control_pc
            return
        if stmt.msg is None:
            raise Fault("R307", "assertion failed")
        data_pc, control_pc = frame.data_pc, frame.control_pc
        frame.data_pc, frame.control_pc = data_pc | test.label, control_pc | test.label
        message = self.eval(stmt.msg, frame)
        frame.data_pc, frame.control_pc = data_pc, control_pc
        raise Fault("R307", f"assertion failed: {to_str(message.value)}")

    # ------------------------------------------------------------------ value semantics

    def _check_mutation(self, place: A.Expr, frame: Frame, what: str) -> None:
        """Runtime re-check of E202/E203: only places owned by this scope may change."""
        root = place_root(place)
        if root is None:
            raise Fault("R312", f"cannot modify a temporary value {what}")
        if frame.comprehension:
            raise Fault("R312", f"cannot modify '{root.id}' inside a comprehension")
        if frame.local_names is not None and root.id not in frame.local_names:
            message = f"cannot modify '{root.id}' here: it belongs to an enclosing scope"
            raise Fault("R312", message)

    def _place(self, expr: A.Expr, frame: Frame) -> tuple[Labeled, Label]:
        """Evaluate a place such as ``d[k].items`` to the stored object (not a copy), with the
        join of the labels of its indexes (the checker's ``_place_keys``)."""
        if isinstance(expr, A.Subscript):
            inner, keys = self._place(expr.value, frame)
            index = self.eval(expr.index, frame)
            try:
                extra = self._touch([inner], [inner, index], frame.control_pc)
                value = get_item(inner.value, index.value)
            except Fault as fault:
                raise self._fault_at(fault, expr.span) from None
            part = Labeled(value, combine([inner.label, index.label]) | extra)
            return self._changeable(part, inner, expr), combine([keys, index.label])
        if isinstance(expr, A.Attribute):
            inner, keys = self._place(expr.value, frame)
            try:
                part = self._field(inner, expr, frame.control_pc)
            except Fault as fault:
                raise self._fault_at(fault, expr.span) from None
            return self._changeable(part, inner, expr), keys
        return self.eval(expr, frame), BOTTOM

    def _changeable(self, part: Labeled, inner: Labeled, expr: A.Expr) -> Labeled:
        """A part read from a Python object can be changed only if it is a Python object
        itself: plain data (a list, a dict) arrives as a copy, and the change would be lost."""
        if type(inner.value) is Handle and type(part.value) is not Handle:
            raise self._fault_at(
                Fault(
                    "R303",
                    f"cannot change a {type_name(part.value)} read from a Python object",
                    help=["it is a copy; call a method of the Python object to change it"],
                ),
                expr.span,
            )
        return part

    # ------------------------------------------------------------------ expressions

    def eval(self, expr: A.Expr, frame: Frame) -> Labeled:
        try:
            return self._expressions[type(expr)](expr, frame)
        except Fault as fault:
            raise self._fault_at(fault, expr.span) from None

    def _constant(self, expr: A.Constant, frame: Frame) -> Labeled:
        return Labeled(expr.value, BOTTOM)  # literals are (trusted, public)

    def _lookup(self, name: str, frame: Frame) -> Labeled:
        scope: Frame | None = frame
        while scope is not None:
            value = scope.variables.get(name)
            if value is not None:
                return value
            if scope.local_names is not None and name in scope.local_names:
                raise Fault("R302", f"variable '{name}' is used before it is assigned")
            scope = scope.parent
        builtin = _BUILTIN_VALUES.get(name)
        if builtin is not None:
            return builtin
        if name in self.resolution.module_names:
            raise Fault("R302", f"variable '{name}' is used before it is assigned")
        raise Fault("R302", f"name '{name}' is not defined")

    def _name(self, expr: A.Name, frame: Frame) -> Labeled:
        return self._lookup(expr.id, frame)

    def _fstring(self, expr: A.FString, frame: Frame) -> Labeled:
        pieces: list[str] = []
        labels: list[Label] = []
        extra = BOTTOM
        for part in expr.parts:
            if isinstance(part, str):
                pieces.append(part)
                continue
            item = self.eval(part.value, frame)
            labels.append(item.label)
            extra = extra | self._touch([item], control_pc=frame.control_pc, deep=True)
            value = item.value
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
        return Labeled("".join(pieces), combine(labels) | extra)

    def _items(self, elts: list[A.Expr], frame: Frame) -> tuple[list[Any], Label]:
        values: list[Any] = []
        labels: list[Label] = []
        for elt in elts:
            item = self.eval(elt, frame)
            values.append(copy_value(item.value))
            labels.append(item.label)
        return values, combine(labels)

    def _list(self, expr: A.ListExpr, frame: Frame) -> Labeled:
        values, label = self._items(expr.elts, frame)
        return Labeled(values, label)

    def _tuple(self, expr: A.TupleExpr, frame: Frame) -> Labeled:
        values, label = self._items(expr.elts, frame)
        return Labeled(tuple(values), label)

    def _dict(self, expr: A.DictExpr, frame: Frame) -> Labeled:
        result: dict[Any, Any] = {}
        labels: list[Label] = []
        for key_expr, value_expr in zip(expr.keys, expr.values, strict=True):
            key = self.eval(key_expr, frame)
            try:
                check_key(key.value)
            except Fault as fault:
                raise self._fault_at(fault, key_expr.span) from None
            value = self.eval(value_expr, frame)
            result[key.value] = copy_value(value.value)
            labels += [key.label, value.label]
        return Labeled(result, combine(labels))

    def _list_comp(self, expr: A.ListComp, frame: Frame) -> Labeled:
        values: list[Any] = []

        def emit(inner: Frame) -> Label:
            item = self.eval(expr.elt, inner)
            values.append(copy_value(item.value))
            return item.label.pooled()

        label = self._comprehension(expr, frame, emit)
        return Labeled(values, label)

    def _dict_comp(self, expr: A.DictComp, frame: Frame) -> Labeled:
        result: dict[Any, Any] = {}

        def emit(inner: Frame) -> Label:
            key = self.eval(expr.key, inner)
            try:
                check_key(key.value)
            except Fault as fault:
                raise self._fault_at(fault, expr.key.span) from None
            value = self.eval(expr.value, inner)
            result[key.value] = copy_value(value.value)
            return key.label.pooled() | value.label.pooled()

        label = self._comprehension(expr, frame, emit)
        return Labeled(result, label)

    def _comprehension(
        self, expr: A.ListComp | A.DictComp, frame: Frame, emit: Callable[[Frame], Label]
    ) -> Label:
        """Run a comprehension and return the label of its result (ADR-0062).

        Python 3 semantics: the first iterable is evaluated in the enclosing scope, the rest in
        a frame of the comprehension's own variables. The labels follow the ``for`` loop and
        ``if`` statement it stands for (§6.2): a variable gets its iterable's label, everything
        inside runs under a control-pc raised by the iterables and the filters that led to it,
        and the result carries the iterables, every filter that was tested (whether it held
        or not: the result reveals it) and every element. ADR-0067: the result is computed
        from the first iterable; everything else is decided or computed once per item, so a
        pick in a later iterable, a filter or an element makes it a collection of several
        picks (``emit`` returns the pooled labels). The checker's ``_comprehension`` applies
        the same rule."""
        names = self._comprehension_cache.get(id(expr))
        if names is None:
            names = self._comprehension_cache[id(expr)] = comprehension_names(expr)
        iterable = self.eval(expr.generators[0].iter, frame)
        inner = Frame(
            {}, names, frame, frame.data_pc, frame.control_pc, frame.iter_pc, comprehension=True
        )
        return self._generate(expr, 0, iterable, inner, frame.data_pc, frame.control_pc, emit)

    def _generate(
        self,
        expr: A.ListComp | A.DictComp,
        index: int,
        iterable: Labeled,
        frame: Frame,
        data_pc: Label,
        control_pc: Label,
        emit: Callable[[Frame], Label],
    ) -> Label:
        """The ``for`` clause number ``index`` over ``iterable``, as ``_for`` runs a loop."""
        gen = expr.generators[index]
        python = type(iterable.value) is Handle
        if python:  # iterating a Python object runs its code (§8.2)
            extra = self._touch([iterable], control_pc=control_pc)
            iterable = Labeled(iterable.value, iterable.label | extra)
        try:
            items = loop_items(iterable.value)
        except Fault as fault:
            raise self._fault_at(fault, gen.iter.span) from None
        last = index + 1 == len(expr.generators)
        row = None
        if (
            isinstance(expr, A.ListComp)
            and len(expr.generators) == 1
            and not gen.ifs
            and iterable.fields
        ):
            row = iterable.fields.iteration_row()
        iteration = iterable.label
        element = combine([iterable.label.one()])
        result = BOTTOM
        iterator = iter(items)
        while True:
            if python:
                iteration = iteration | self._touch(
                    [iterable], [Labeled(iterable.value, iteration)], control_pc | iteration
                )
            try:
                item = next(iterator)
            except StopIteration:
                break
            except Fault as fault:
                raise self._fault_at(fault, gen.iter.span) from None
            self._operator_limit(self.meter.step(), expr.span, "step")
            if self.plan is not None:  # every iteration is a step of a plan (ADR-0095)
                reached = self.plan.step()
                if reached is not None:
                    raise self._plan_limit(reached, expr.span)
            # Like a loop: the variable gets the iterable's label, the data-pc is not raised.
            frame.data_pc, frame.control_pc = (
                data_pc,
                control_pc | iteration,
            )
            self.assign(
                gen.target, Labeled(item, element.revealed(iteration), row), frame, fresh=True
            )
            inner_data, inner_control = data_pc, frame.control_pc
            kept = True
            for cond in gen.ifs:
                # Like an ``if`` around the rest: what follows runs under its label.
                frame.data_pc, frame.control_pc = inner_data, inner_control
                kept, value = self._condition(self.eval(cond, frame), frame)
                result = result | value.label.pooled()
                inner_data = inner_data | value.label
                inner_control = inner_control | value.label
                if not kept:
                    break
            if not kept:
                continue
            frame.data_pc, frame.control_pc = inner_data, inner_control
            if last:
                result = result | emit(frame)
            else:
                following = self.eval(expr.generators[index + 1].iter, frame)
                result = result | self._generate(
                    expr, index + 1, following, frame, inner_data, inner_control, emit
                )
        return result | (combine([iteration]) if index == 0 else iteration.pooled())

    def _unary(self, expr: A.UnaryOp, frame: Frame) -> Labeled:
        operand = self.eval(expr.operand, frame)
        extra = self._touch([operand], control_pc=frame.control_pc)
        return Labeled(unary_op(expr.op, operand.value), combine([operand.label]) | extra)

    def _binary(self, expr: A.BinOp, frame: Frame) -> Labeled:
        left = self.eval(expr.left, frame)
        right = self.eval(expr.right, frame)
        extra = self._touch([left, right], control_pc=frame.control_pc)
        value = binary_op(expr.op, left.value, right.value)
        return Labeled(value, combine([left.label, right.label]) | extra)

    def _raised(self, frame: Frame, label: Label) -> tuple[Label, Label]:
        """Raise both pcs for an operand that only runs depending on ``label``; return the old
        pcs for the caller to restore (the checker's ``State.raised``)."""
        saved = (frame.data_pc, frame.control_pc)
        frame.data_pc = saved[0] | label
        frame.control_pc = saved[1] | label
        return saved

    def _bool_op(self, expr: A.BoolOp, frame: Frame) -> Labeled:
        # Whether a later operand runs, and which operand is the result, depends on every
        # operand evaluated so far: ``guard``. The result is selected under it.
        label = BOTTOM
        guard = BOTTOM
        value: Any = None
        saved = (frame.data_pc, frame.control_pc)
        try:
            last = len(expr.values) - 1
            for index, operand in enumerate(expr.values):
                if index > 0:
                    frame.data_pc, frame.control_pc = saved[0] | guard, saved[1] | guard
                item = self.eval(operand, frame)
                if index == last:  # the last operand is the result, without a truth test
                    label = label | item.label.stored(guard)
                    value = item.value
                    break
                holds, item = self._condition(item, frame)
                label = label | item.label.stored(guard)
                guard = guard | item.label
                value = item.value
                if (expr.op == "or") == holds:
                    self._skipped(frame, expr.values[index + 1 :], guard)
                    break
        finally:
            frame.data_pc, frame.control_pc = saved
        return Labeled(value, label)

    def _compare(self, expr: A.Compare, frame: Frame) -> Labeled:
        # ``a < b < c`` evaluates ``c`` only when ``a < b`` holds, like ``and`` (ADR-0040).
        left = self.eval(expr.left, frame)
        operands = [left.label]
        extra = BOTTOM  # what Python objects add to the operands
        label = left.label
        saved = (frame.data_pc, frame.control_pc)
        try:
            for index, (op, comparator) in enumerate(zip(expr.ops, expr.comparators, strict=True)):
                if index > 0:
                    frame.data_pc, frame.control_pc = saved[0] | label, saved[1] | label
                right = self.eval(comparator, frame)
                operands.append(right.label)
                if op not in ("is", "is not"):
                    extra = extra | self._touch([left, right], control_pc=frame.control_pc)
                label = combine(operands) | extra
                result = compare(op, left.value, right.value)
                if index == len(expr.ops) - 1:
                    return Labeled(result, label)
                holds, tested = self._condition(Labeled(result, label), frame)
                extra = extra | tested.label
                label = tested.label
                if not holds:
                    self._skipped(frame, expr.comparators[index + 1 :], label)
                    return Labeled(result, label)
                left = right
        finally:
            frame.data_pc, frame.control_pc = saved
        return Labeled(True, label)  # pragma: no cover - a comparison has at least one operator

    def _if_exp(self, expr: A.IfExp, frame: Frame) -> Labeled:
        holds, cond = self._condition(self.eval(expr.test, frame), frame)
        taken, other = (expr.body, expr.orelse) if holds else (expr.orelse, expr.body)
        saved = self._raised(frame, cond.label)
        try:
            branch = self.eval(taken, frame)
        finally:
            frame.data_pc, frame.control_pc = saved
        self._skipped(frame, [other], cond.label)
        # The condition selects the branch: `"a" if picked else "b"` is a pick.
        return branch.stored(cond.label)

    def _arguments(self, expr: A.Call, frame: Frame) -> tuple[list[Labeled], dict[str, Labeled]]:
        args = [self.eval(arg, frame) for arg in expr.args]
        kwargs = {kw.name: self.eval(kw.value, frame) for kw in expr.keywords}
        return args, kwargs

    def _call(self, expr: A.Call, frame: Frame) -> Labeled:
        func = expr.func
        if isinstance(func, A.Name) and func.id in self.decls.externs:
            # Extern names can never be rebound (E205), so this is always the declaration.
            return self._extern_call(expr, self.decls.externs[func.id], frame)
        if isinstance(func, A.Attribute):
            if isinstance(func.value, A.Name) and func.value.id in NAMESPACE_FUNCTIONS:
                return self._namespace_call(expr, func.value.id, func.attr, frame)
            return self._method_call(expr, func, frame)
        callee = self.eval(func, frame)
        args, kwargs = self._arguments(expr, frame)
        return self.call_value(callee, args, kwargs, frame.data_pc, frame.control_pc, expr)

    def _method_call(self, expr: A.Call, func: A.Attribute, frame: Frame) -> Labeled:
        attr = func.attr
        mutating = attr in MUTATING_METHODS
        receiver, keys = (
            self._place(func.value, frame)
            if mutating
            else (
                self.eval(func.value, frame),
                BOTTOM,
            )
        )
        if type(receiver.value) is Handle:
            return self._python_method(expr, receiver, attr, frame)
        method = find_method(receiver.value, attr)
        if method is None:
            raise Fault("R310", f"{type_name(receiver.value)} has no method '{attr}'")
        if mutating:
            self._check_mutation(func.value, frame, f"with '.{attr}()'")
        args, kwargs = self._arguments(expr, frame)
        # ``items.sort()``, ``items.extend(obj)``, ``sep.join(obj)``: a method of a Portun value
        # may run code of Python objects inside the receiver or the arguments.
        extra = self._touch(
            [receiver, *args, *kwargs.values()], control_pc=frame.control_pc, deep=True
        )
        key = BOTTOM
        if attr == "sort":
            key = _joined([*args[:1], *([kwargs["key"]] if "key" in kwargs else [])])
        caller = _Caller(self, receiver.label, key, frame.data_pc, frame.control_pc, expr)
        value = method(
            caller, receiver.value, [a.value for a in args], {k: v.value for k, v in kwargs.items()}
        )
        arguments = _combined([*args, *kwargs.values()]) | extra
        if mutating:
            self._mutated(
                func.value, combine([arguments, caller.results, keys]), frame, indirect=True
            )
        return Labeled(value, combine([receiver.label, arguments, caller.results]))

    def _python_method(self, expr: A.Call, receiver: Labeled, attr: str, frame: Frame) -> Labeled:
        """``obj.name(...)`` on a Python object: one handle operation inside the window."""
        _python_attribute_name(attr)
        args, kwargs = self._arguments(expr, frame)
        inputs = [receiver, *args, *kwargs.values()]
        extra = self._touch([receiver], inputs, frame.control_pc)
        handle = receiver.value
        value = handle.apply(
            call_python_method,
            handle,
            attr,
            [a.value for a in args],
            {k: v.value for k, v in kwargs.items()},
        )
        return Labeled(value, _combined(inputs) | extra)

    def _field(self, obj: Labeled, expr: A.Attribute, control_pc: Label = BOTTOM) -> Labeled:
        """Project a direct field with its selector, or use the aggregate when
        precision was lost. Python handles still use the control label."""
        value = obj.value
        if type(value) is Handle:
            _python_attribute_name(expr.attr)
            extra = self._touch([obj], control_pc=control_pc)
            return Labeled(value.apply(getattr, value, expr.attr), combine([obj.label]) | extra)
        if type(value) is Record:
            _check_field(value, expr.attr)
            if obj.fields:
                return Labeled(value.fields[expr.attr], obj.fields.project(expr.attr, obj.label))
            label = combine([obj.label])
            info = self.decls.records.get(value.type_name)
            field_info = info.fields.get(expr.attr) if info is not None else None
            if field_info is not None and field_info.private:
                label = label | self._private(f"{value.type_name}.{expr.attr}", expr.span.line)
            return Labeled(value.fields[expr.attr], label)
        # Methods are not values: a bound method would let another scope change a collection
        # it does not own (ADR-0015).
        if find_method(value, expr.attr) is not None:
            message = f"methods cannot be used as values; call `.{expr.attr}(...)` directly"
            raise Fault("R310", message)
        raise Fault("R310", f"{type_name(value)} has no attribute '{expr.attr}'")

    def _attribute(self, expr: A.Attribute, frame: Frame) -> Labeled:
        obj = self.eval(expr.value, frame)
        field = self._field(obj, expr, frame.control_pc)
        return (
            field.stored(frame.data_pc)
            if obj.fields and obj.fields.row and frame.data_pc is not BOTTOM
            else field
        )

    def _subscript(self, expr: A.Subscript, frame: Frame) -> Labeled:
        container = self.eval(expr.value, frame)
        index = self.eval(expr.index, frame)
        extra = self._touch([container], [container, index], frame.control_pc)
        value = get_item(container.value, index.value)
        # One item is taken out (ADR-0079); a slice is an operation on the whole list.
        held = container.label if isinstance(expr.index, A.Slice) else container.label.one()
        return Labeled(value, combine([held, index.label]) | extra)

    def _slice(self, expr: A.Slice, frame: Frame) -> Labeled:
        labels: list[Label] = []
        parts: list[Any] = []
        for part in (expr.lower, expr.upper, expr.step):
            if part is None:
                parts.append(None)
                continue
            item = self.eval(part, frame)
            parts.append(item.value)
            labels.append(item.label)
        return Labeled(make_slice(*parts), combine(labels))

    # ------------------------------------------------------------------ declared calls

    def _bind_declared(
        self, name: str, params: list[tuple[str, bool]], call: A.Call, frame: Frame
    ) -> tuple[dict[str, Labeled], dict[str, A.Expr]]:
        args, kwargs = self._arguments(call, frame)
        exprs, problem = match_call(name, params, call)
        if problem is not None:
            raise Fault("R311", problem)
        values = {params[i][0]: value for i, value in enumerate(args)}
        values.update(kwargs)
        return values, exprs

    def _current_tool(
        self, info: ExternInfo, call: A.Call, values: dict[str, Labeled], blocked: dict[str, Any]
    ) -> None:
        """ADR-0085: before an MCP tool runs (and before a person is asked about it), the
        tool must still be the one compared before the first statement. A tool that changed
        while the program ran is refused and logged as blocked (``S020``). A scripted tool
        of a test has no server to ask."""
        current = getattr(self.services.mcp, "current", None)
        if info.server is None or current is None:
            return
        is_scripted = getattr(self.services.externs, "scripted", None)
        if is_scripted is not None and is_scripted(info.module, info.name):
            return
        try:
            mismatch = current(info)
        except Fault as fault:
            raise self._fault_at(fault, call.span) from None
        if mismatch is not None:
            error = self._security(
                mismatch.code, call.func.span, mismatch.label, help=mismatch.help
            )
            raise self._blocked(error, call.span, info.name, values, **blocked)

    def _extern_call(self, call: A.Call, info: ExternInfo, frame: Frame) -> Labeled:
        """A call to a declared extern function (§6.5, §8.1): check, ask, log, then call."""
        params = [(p.name, p.has_default) for p in info.params]
        values, exprs = self._bind_declared(info.name, params, call, frame)
        for param in info.params:
            if param.has_default and param.name not in values:
                # The declared default is a literal: trusted and public, like the checker sees
                # it. It is passed explicitly, so the Python function's own default never runs.
                values[param.name] = Labeled(copy_value(param.default), BOTTOM)
        reject_handles((v.value for v in values.values()), "an extern function")
        # ADR-0080: a test may script this function. Every check below, the approval and
        # the audit entry are the same; only the Python function is not called.
        is_scripted = getattr(self.services.externs, "scripted", None)
        scripted = is_scripted is not None and is_scripted(info.module, info.name)
        mark: dict[str, Any] = {"scripted": True} if scripted else {}
        # ADR-0085: an MCP tool is called like any extern function, after the same checks.
        # Its entries name the server and the tool; a read-only tool gets a `read` entry.
        tool: dict[str, Any] = {}
        event = "read" if info.read_only else "sink"
        if info.server is not None:
            tool = {"server": info.server, "tool": info.tool}
            event = "sink" if info.sink is not None else "read"
        mark.update(tool)
        audit = self.services.audit
        if isinstance(audit, AuditLog) and (
            info.sink is not None or info.server is not None or info.read_only
        ):
            mark["call_id"] = audit.next_call_id()
        if (
            not scripted
            and info.sink is not None
            and getattr(self.services.externs, "no_real_effects", False)
        ):
            raise Fault(
                "R313",
                f"real call to {info.name}() disabled by --no-real-effects",
                [f"script this call in the test with extern.script({info.name})"],
            )
        reason = forbidden(self.meter.settings, info)
        if reason:
            error = self._security("S026", call.func.span, reason)
            raise self._blocked(error, call.span, info.name, values, event=event, **mark)
        implementation = None
        if not scripted and info.server is not None:
            implementation = self.services.mcp.resolve(info)
        elif not scripted:
            implementation = self.services.externs.resolve(info.module, info.name)
        sink = info.sink
        # ADR-0076: destinations, trusted parameters and every argument of a dangerous sink
        # are logged in full, for a call that is allowed and for one that is blocked.
        targets = frozenset(p.name for p in info.params if p.requires_trusted)
        blocked: dict[str, Any] = {"event": event, "full": targets, **mark}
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
                error = self._security(
                    "S001", expr.span, text, origin=value.label, help=self._trusted_help(expr)
                )
                raise self._blocked(error, call.span, info.name, values, **blocked)
            if param.requires_trusted and value.label.assembled:  # I1, ADR-0067
                if param.qualifier is None:
                    text = f"parameter {ptype} of a dangerous sink"
                else:
                    text = f"parameter {ptype}"
                error = self._security(
                    "S016",
                    expr.span,
                    f"{text} {ASSEMBLED_LABEL}",
                    help=assembled_help(self._text(expr)),
                )
                raise self._blocked(error, call.span, info.name, values, **blocked)
            if (
                param.requires_trusted
                and self.plan is not None
                and not self.plan.named(
                    value.value, self.services.project.values, self.services.allowlists
                )
            ):  # rule 5 of ADR-0084, on the value that arrives (ADR-0093)
                if param.qualifier is None:
                    text = f"parameter {ptype} of a dangerous sink"
                else:
                    text = f"parameter {ptype}"
                error = self._security(
                    "S022", expr.span, f"{text} takes only values the person named", help=list(HELP)
                )
                error.diagnostic.notes.insert(0, RULE5_NOTE)
                raise self._blocked(error, call.span, info.name, values, **blocked)
            if sink is not None and sink.kind is SinkKind.PUBLIC and value.label.private:  # I2
                text = self._text(expr)
                error = self._security(
                    "S002",
                    expr.span,
                    f"parameter {ptype} of a public sink cannot receive private data",
                    origin=value.label,
                    help=[
                        "publish only public data, or ask a person:  "
                        f'human.approve({text}, reason="...", publish=True)'
                    ],
                )
                raise self._blocked(error, call.span, info.name, values, **blocked)
            if info.read_only and not param.accepts_private and value.label.private:  # ADR-0086
                label, help = private_argument(param, mcp=info.server is not None)
                error = self._security("S021", expr.span, label, origin=value.label, help=help)
                raise self._blocked(error, call.span, info.name, values, **blocked)
        if sink is not None:
            # ADR-0068: the call also depends on every assert that ran or could have run.
            here = frame.control_pc
            control = here | self.abort
            if sink.kind is SinkKind.PUBLIC and control.private:  # I2 through control flow
                text = "called only when private data allows it"
                help = ["call it outside of branches and loops that depend on private data"]
                if not here.private:
                    text, help = after_assert("S002")
                error = self._security(
                    "S002",
                    call.func.span,
                    text,
                    origin=control,
                    what="the control flow",
                    message="public sink called under private control flow",
                    help=help,
                )
                raise self._blocked(error, call.span, info.name, values, **blocked)
            if not sink.allow_untrusted_control and control.untrusted:  # I3
                text = "called while the control flow depends on untrusted data"
                help = [
                    "call it outside of branches and loops that depend on untrusted data",
                    "or decide with trusted data first, for example allowlist.match(...) "
                    "or human.confirm(...)",
                ]
                if not here.untrusted:
                    text, help = after_assert("S003")
                error = self._security(
                    "S003",
                    call.func.span,
                    text,
                    origin=control,
                    what="the control flow",
                    help=help,
                )
                raise self._blocked(error, call.span, info.name, values, **blocked)
            labels = {name: v.label for name, v in values.items()}
            raw = {name: v.value for name, v in values.items()}
            self._operator_limit(self.meter.reserve(info, values), call.span, info.name)
            if self.plan is not None:  # rule 9: counted before a person is asked
                reached = self.plan.sink_call()
                if reached is not None:
                    self._audit(
                        "sink",
                        call.span,
                        info.name,
                        "blocked",
                        labels,
                        raw,
                        targets,
                        code="R321",
                        **mark,
                    )
                    raise self._plan_limit(reached, call.span)
            if sink.kind is SinkKind.DANGEROUS or sink.require_approval:
                self._current_tool(info, call, values, blocked)
                shown = tuple(
                    Shown(p.name, to_repr(values[p.name].value), values[p.name].label)
                    for p in info.params
                    if p.name in values
                )
                request = ApprovalRequest(
                    "sink", "allow this call to run?", self._location(call.span), shown, info.name
                )
                answer = ask(self.services.approvals, request)
                decision = "approved" if answer.approved else "denied"
                self._audit(
                    "approval",
                    call.span,
                    info.name,
                    decision,
                    labels,
                    raw,
                    targets,
                    answer=answer.audit(),
                    **mark,
                )
                if not answer.approved:
                    raise self._denied(call.func.span, answer)
            self._current_tool(info, call, values, blocked)
            self._audit("sink", call.span, info.name, "allowed", labels, raw, targets, **mark)
        else:
            self._operator_limit(self.meter.reserve(info, values), call.span, info.name)
        if sink is None and (info.server is not None or info.read_only):
            labels = {name: v.label for name, v in values.items()}
            raw = {name: v.value for name, v in values.items()}
            self._current_tool(info, call, values, blocked)
            self._audit("read", call.span, info.name, "allowed", labels, raw, targets, **mark)
        # ADR-0099: the decision above is written before the call; a `result` entry follows it.
        # `failed` is written only for a local function that raised before it returned. A
        # remote call, an interruption, or a function that returned a value of the wrong type
        # gives no evidence about the effect, so its outcome is `unknown`.
        returned = False
        window = None
        observed: dict[str, Any] = {}
        ours = not scripted and info.server is None  # a function in this process
        block = extern_effects.observe(info) if ours else None
        back, done = nesting.giving_back(), []
        try:
            try:
                if block is not None:
                    self._observed.append(block)
                    window = block.__next__()
                if implementation is None:
                    result = self.services.externs.answer(info.module, info.name)  # type: ignore[attr-defined]
                else:
                    result = implementation(
                        **{name: copy_value(v.value) for name, v in values.items()}
                    )
                returned = True
                value = to_portun(result, info.returns, self.decls.records, f"{info.name}()")
                result = None  # an object may act when it is released: still this call
            finally:
                if block is not None:
                    # Python drops a block that it has no room to close, and this thread would
                    # work for the call for good. So every program that runs gets its limit of
                    # nested calls back first. If this thread is deeper than the lower one,
                    # Python may refuse that as well, and `run` closes the block. No call comes
                    # before the end of the block: where one returns, Ctrl-C may arrive, or
                    # another thread may lower the limit again.
                    done += back
                    block.close()
                    self._observed.pop()
                if window is not None and window.blocked:  # whatever else ended the call
                    raise extern_effects.Violation(*window.blocked) from None
        except extern_effects.Violation as exc:
            error = self._security(
                "S027",
                call.func.span,
                f"{info.name}() attempted a forbidden effect: {exc.effect}",
                help=extern_effects.hints(info, exc),
            )
            raise self._blocked(
                error,
                call.span,
                info.name,
                {},
                event="result",
                effects=sorted(window.effects) if window else [exc.effect],
                **mark,
            ) from None
        except (Exception, KeyboardInterrupt) as exc:
            if window:
                observed["effects"] = sorted(window.effects)
            if "call_id" in mark:
                local = sink is not None and sink.kind is SinkKind.LOCAL and info.server is None
                raised = local and not returned and isinstance(exc, Fault)
                status = "failed" if raised else "unknown"
                code = {"code": exc.code} if isinstance(exc, Fault) else {}
                self._audit(
                    "result",
                    call.span,
                    info.name,
                    status,
                    {},
                    call_id=mark["call_id"],
                    **code,
                    **observed,
                )
            # A thrown fault already stops the run. Preserve the original diagnostic.
            reason = self.meter.finish(info, False)
            if reason:
                self._audit(
                    "operator",
                    call.span,
                    info.name,
                    "blocked",
                    {},
                    reason=reason,
                    counters=self.meter.counters(),
                    code="R324",
                )
            raise
        if "call_id" in mark:
            if window:
                observed["effects"] = sorted(window.effects)
            self._audit(
                "result", call.span, info.name, "succeeded", {}, call_id=mark["call_id"], **observed
            )
        self._operator_limit(self.meter.finish(info, value), call.span, info.name)
        label = _combined(values.values())
        if scripted:
            # Which answer this call got depends on every call of this function before it
            # (ADR-0059): the checker's label of this function's answers is the floor.
            label = label | self.decls.scripted.get(info.name, TOP)
        ref = SourceRef(f"{info.name}()", self.source.path, call.span.line)
        source, fields = source_fields(self.decls, info, ref)
        return Labeled(value, source | label, fields.select(label) if fields else None)

    def _namespace_call(self, call: A.Call, ns: str, attr: str, frame: Frame) -> Labeled:
        name = f"{ns}.{attr}"
        params = list(NAMESPACE_FUNCTIONS[ns][attr])
        if name == "extern.script":
            return self._extern_script(call, params, frame)
        values, exprs = self._bind_declared(name, params, call, frame)
        reject_handles((v.value for v in values.values()), f"{name}()")
        if ns == "vars":
            return self._project_value(call, attr, values)
        if name == "human.choose":
            return self._choose(call, values, exprs)
        if name == "human.approve":
            return self._approve(call, values, exprs, frame.control_pc | self.abort)
        if name == "human.confirm":
            return self._confirm(call, values, exprs)
        if name == "allowlist.match":
            return self._allowlist_match(call, values, exprs)
        if name == "allowlist.filter":
            return self._allowlist_filter(call, values, exprs)
        if name == "allowlist.named":
            what = "allowlist.named() takes the name of a list"
            named = self._named(values["name"], exprs.get("name"), what, call)
            text = named_list_text(named.name)
            return Labeled(list(named.values), self._private(text, call.span.line))
        if name in TEST_FUNCTIONS:
            return self._script(call, name, values["answers"])
        return self._llm(call, name, values, exprs, frame)

    def _named(self, name: Labeled, expr: A.Expr | None, what: str, call: A.Call) -> NamedList:
        """The list of ``[allowlists]`` that a literal names (ADR-0090), as the checker
        requires it, refused here on its own too: the name is a string literal of the program,
        never data's nor computed (``E208``), it is in the table (``E220``) and its file is a
        valid list (``E221``)."""
        literal = isinstance(expr, A.Constant) and isinstance(expr.value, str)
        if not literal or not isinstance(name.value, str) or name.label != BOTTOM:
            raise self._fault_at(Fault("R311", f"{what} as a string literal"), call.span)
        named = self.services.allowlists.get(name.value)
        if named is None:
            raise self._fault_at(Fault("R311", unknown_list(name.value)), call.span)
        if named.problem is not None:
            raise self._fault_at(Fault("R313", invalid_list(named)), call.span)
        return named

    def _project_value(self, call: A.Call, attr: str, values: dict[str, Labeled]) -> Labeled:
        """``vars.get`` and ``vars.project_dir`` (ADR-0083), as the checker labels them:
        a value of ``[vars]`` is ``(trusted, public)``, the project folder is
        ``(trusted, private)``. The program gets a copy, so nothing it does to a list it
        read changes what the next read returns."""
        project = self.services.project
        if attr == "project_dir":
            return Labeled(project.folder, self._private("vars.project_dir()", call.span.line))
        name = values["name"]
        # Without the checker too: the name is the program's own, never data's (E208).
        if not isinstance(name.value, str) or name.label != BOTTOM:
            raise self._fault_at(
                Fault("R311", "vars.get() takes the name of a value as a string literal"),
                call.span,
            )
        if name.value not in project.values:
            raise self._fault_at(Fault("R311", unknown_value(name.value)), call.span)
        return Labeled(copy_value(project.values[name.value]), BOTTOM)

    def _announce_replaced_values(self) -> None:
        """I5 is about labels being lowered; this is the same kind of record for a value
        that someone outside the program's files chose. Written before the first
        statement, so a log that cannot be written stops the run before anything happens."""
        project = self.services.project
        for name, declared in project.replaced.items():
            self.services.audit.write(
                {
                    "event": "var",
                    "decision": "set",
                    "name": name,
                    "value": project.values[name],
                    "declared": declared,
                    "by": "command line",
                }
            )

    def _extern_script(self, call: A.Call, params: list[tuple[str, bool]], frame: Frame) -> Labeled:
        """``extern.script`` (ADR-0080): only the extern resolver of ``portun test`` takes
        scripted answers, so a program that is run cannot skip a function this way."""
        script = getattr(self.services.externs, "script", None)
        if script is None:
            raise self._fault_at(
                Fault("R313", "`extern.script` can only be used in a test"), call.span
            )
        mapping, error = match_call("extern.script", params, call)
        function = mapping.get("function")
        info = self.decls.externs.get(function.id) if isinstance(function, A.Name) else None
        if error is not None or info is None:
            message = error or "extern.script() takes the name of a declared extern function"
            raise self._fault_at(Fault("R311", message), call.span)
        answers = mapping.get("answers")
        if answers is None:
            script(info.module, info.name, None)
            return Labeled(None, BOTTOM)
        given = self.eval(answers, frame).value
        if type(given) is not list:
            kind = type_name(given)
            raise self._fault_at(
                Fault("R303", f"extern.script() answers must be a list, not {kind}"), answers.span
            )
        script(info.module, info.name, to_python(given))
        return Labeled(None, BOTTOM)

    def _script(self, call: A.Call, name: str, answers: Labeled) -> Labeled:
        """``llm.script`` and ``human.script`` (ADR-0058): only the fakes of ``portun test``
        take scripted answers. The answers are literals (E208), so they carry no label."""
        fake = self.services.llm if name == "llm.script" else self.services.approvals
        script = getattr(fake, "script", None)
        if script is None:
            raise self._fault_at(Fault("R313", f"`{name}` can only be used in a test"), call.span)
        if name == "llm.script" and type(answers.value) is list:
            # The names of the answers' types, for the message of a script out of step:
            # a record is a plain dict once it is a Python value.
            script(to_python(answers.value), kinds=[type_name(item) for item in answers.value])
        else:
            script(to_python(answers.value))
        return Labeled(None, BOTTOM)

    def _check_prompt(
        self, value: Labeled, expr: A.Expr, what: str, call: A.Call, function: str
    ) -> None:
        """``S013``: the text shown to the person must come from the developer. A refused
        prompt is audited, and nobody is asked."""
        if not value.label.untrusted:
            return
        error = self._security(
            "S013",
            expr.span,
            f"the {what} must be trusted",
            origin=value.label,
            message="confirmation question is not trusted" if what == "question" else None,
            help=[f"write the {what} as a string literal in the program"],
        )
        raise self._blocked(error, call.span, function, {what: value}, event="approval")

    def _choose(
        self, call: A.Call, values: dict[str, Labeled], exprs: dict[str, A.Expr]
    ) -> Labeled:
        """I5: only the original row or an explicitly allowed entry crosses this boundary.
        Write the complete decision before making the selected string available to a plan.
        """
        options, reason = values["options"], values["reason"]
        other = values.get("other", Labeled(False, BOTTOM))
        self._check_prompt(reason, exprs["reason"], "reason", call, "human.choose")
        if other.label.untrusted:
            error = self._security(
                "S024",
                exprs["other"].span,
                "the other flag must be trusted",
                origin=other.label,
                help=["write other=True or other=False in the program"],
            )
            raise self._blocked(
                error, call.span, "human.choose", {"other": other}, event="approval"
            )
        items = options.value
        if (
            type(items) is not list
            or type(reason.value) is not str
            or type(other.value) is not bool
            or any(type(item) is not str for item in items)
        ):
            raise self._fault_at(Fault("R322", ERROR_CODES["R322"]), call.span)

        raw: dict[str, Any] = {}
        selected = None
        if fits_menu(items):
            raw["options"] = items
            shown = tuple(
                Shown(str(i), to_repr(item), options.label) for i, item in enumerate(items, 1)
            )
            request = ApprovalRequest(
                "choose",
                reason.value,
                self._location(call.span),
                shown,
                "human.choose",
                other=other.value,
            )
            answer = ask(self.services.approvals, request)
            if answer.answer == "choose" and answer.index is not None:
                selected = items[answer.index - 1]
            elif answer.answer == "other":
                selected = answer.value
            if selected is not None and not visible(selected):
                answer = replace(answer, answer="no", problem=INVALID_CHOICE)
                selected = None
        else:
            answer = Decision("no", "runtime", problem=MENU_LIMIT)

        extra: dict[str, Any] = {}
        if selected is not None:
            raw["selected"] = selected
            extra["output_label"] = label_json(options.label.endorsed())
        self._audit(
            "declassify",
            call.span,
            "human.choose",
            "approved" if selected is not None else "denied",
            {"options": options.label},
            raw,
            frozenset(raw),
            reason=reason.value,
            other=other.value,
            option_count=len(items),
            answer=answer.audit(),
            **extra,
        )
        if selected is None:
            raise self._denied(call.span, answer)
        if self.plan is not None:
            self.plan.approved(selected)
        return Labeled(selected, options.label.endorsed())

    def _approve(
        self, call: A.Call, values: dict[str, Labeled], exprs: dict[str, A.Expr], control: Label
    ) -> Labeled:
        """``human.approve`` (§6.4, I5): approval preserves privacy unless explicitly released.

        With ``remember="payees"`` the person may also answer "always" (ADR-0090): a yes for
        this run that adds the value to the list, for the runs after it. The entry that says
        so is written before the file is: what later runs trust because of this answer is in
        the audit log first. A value that would not read back as itself, or a file that
        cannot take it, turns "always" into a no."""
        value, reason = values["value"], values["reason"]
        self._check_prompt(reason, exprs["reason"], "reason", call, "human.approve")
        flag = values.get("publish", Labeled(False, BOTTOM))
        policy = flag.label | control if flag.value is True else flag.label
        if policy.untrusted:
            error = self._security(
                "S025",
                exprs["publish"].span,
                "publication must be trusted",
                origin=policy,
                help=["use publish=True outside untrusted control flow"],
            )
            raise self._blocked(
                error, call.span, "human.approve", {"publish": flag}, event="approval"
            )
        if type(flag.value) is not bool:
            raise self._fault_at(Fault("R323", ERROR_CODES["R323"]), call.span)
        output = BOTTOM if flag.value else value.label.endorsed()
        remember_into = values.get("remember")
        named = None
        if remember_into is not None:
            what = "human.approve() takes the name of a list in remember"
            named = self._named(remember_into, exprs.get("remember"), what, call)
        prompt = to_str(reason.value)
        shown = (Shown("value", to_repr(value.value), value.label),)
        request = ApprovalRequest(
            "approve",
            prompt,
            self._location(call.span),
            shown,
            "human.approve",
            named.name if named is not None else None,
            publish=flag.value,
        )
        answer = ask(self.services.approvals, request)
        if answer.answer == "always" and named is not None:
            problem = remember_problem(named, value.value)
            if problem is not None:
                answer = replace(answer, answer="no", problem=problem)
        approved = answer.approved
        extra: dict[str, Any] = {"reason": prompt, "answer": answer.audit()}
        if approved:
            extra["output_label"] = label_json(output)
            if flag.value:
                extra["made_public"] = True
        if answer.answer == "always" and named is not None:
            extra["remembered_into"] = named.name
        labels, raw = {"value": value.label}, {"value": value.value}
        self._audit(
            "declassify",
            call.span,
            "human.approve",
            "approved" if approved else "denied",
            labels,
            raw,
            # What a person let through is a destination from here on; what was refused
            # stays a preview (ADR-0076).
            frozenset({"value"}) if approved else frozenset(),
            **extra,
        )
        if answer.answer == "always" and named is not None:
            failure = remember(named, value.value)
            if failure is not None:
                answer = replace(answer, answer="no", problem=failure)
                self._audit(
                    "declassify",
                    call.span,
                    "human.approve",
                    "failed",
                    labels,
                    raw,
                    reason=prompt,
                    answer=answer.audit(),
                    remembered_into=named.name,
                )
                approved = False
        if not approved:
            raise self._denied(call.span, answer)
        if self.plan is not None:  # a value a person approved is one the person named
            self.plan.approved(value.value)
        return Labeled(
            copy_value(value.value),
            output,
            value.fields.approved(flag.value) if value.fields else None,
        )

    def _confirm(
        self, call: A.Call, values: dict[str, Labeled], exprs: dict[str, A.Expr]
    ) -> Labeled:
        """``human.confirm`` (§6.4): the answer is a trusted ``bool``."""
        question = values["question"]
        self._check_prompt(question, exprs["question"], "question", call, "human.confirm")
        show = values.get("show")
        shown = (Shown("show", to_repr(show.value), show.label),) if show is not None else ()
        prompt = to_str(question.value)
        request = ApprovalRequest(
            "confirm", prompt, self._location(call.span), shown, "human.confirm"
        )
        decision = ask(self.services.approvals, request)
        answer = decision.approved
        result_label = self.handle_label if answers_in_order(self.services.approvals) else BOTTOM
        labels = {"question": question.label}
        raw: dict[str, Any] = {"question": question.value}
        if show is not None:
            labels["show"] = show.label
            raw["show"] = show.value
        self._audit(
            "declassify",
            call.span,
            "human.confirm",
            "approved" if answer else "denied",
            labels,
            raw,
            output_label=label_json(result_label),
            answer=decision.audit(),
        )
        return Labeled(answer, result_label)

    def _allowlist_match(
        self, call: A.Call, values: dict[str, Labeled], exprs: dict[str, A.Expr]
    ) -> Labeled:
        """Bounded endorsement (§6.4): the result is one of ``options`` or ``None``."""
        value, options = values["value"], values["options"]
        if options.label.untrusted:
            error = self._security(
                "S012",
                exprs["options"].span,
                "the options must be trusted",
                origin=options.label,
                help=["use options written in the program or returned by a trusted source"],
            )
            refused = {"value": value, "options": options}
            raise self._blocked(error, call.span, "allowlist.match", refused, event="declassify")
        if type(options.value) not in (list, tuple):
            message = f"allowlist.match() options must be a list, not {type_name(options.value)}"
            raise Fault("R303", message)
        ignore = values.get("ignore_case")
        ignore_case = False
        if ignore is not None:
            if type(ignore.value) is not bool:
                found_type = type_name(ignore.value)
                message = f"allowlist.match() ignore_case must be bool, not {found_type}"
                raise Fault("R303", message)
            ignore_case = ignore.value
        found: Any = None
        for option in options.value:
            if _matches(value.value, option, ignore_case=ignore_case):
                found = option
                break
        # Integrity comes from the options only. Which option matched still depends on the
        # value, so the value's confidentiality is kept (ADR-0031).
        label = options.label
        picked = False
        for part in (value, ignore):
            if part is None:
                continue
            # ADR-0067: with a value that untrusted data or an earlier pick decides, the
            # result is a pick: one of the options, whatever the value was assembled from.
            picked = picked or part.label.untrusted or part.label.influenced
            if part.label.private:
                label = label | Label(
                    confidentiality=Confidentiality.PRIVATE, provenance=part.label.provenance
                )
        if picked:
            label = label.stored(_PICK)
        self._audit(
            "declassify",
            call.span,
            "allowlist.match",
            "allowed",
            {"value": value.label, "options": options.label},
            {"value": value.value},
            frozenset({"value"}) if found is not None else frozenset(),
            matched=found is not None,
            output_label=label_json(label),
        )
        return Labeled(copy_value(found), label)

    def _allowlist_filter(
        self, call: A.Call, values: dict[str, Labeled], exprs: dict[str, A.Expr]
    ) -> Labeled:
        """ADR-0079: the options that ``values`` names, without repeats, in the order of
        the options, at most ``limit``. One audit entry per call (I5), with the options
        that came back in full and only the number of values that named none."""
        given, options, limit = values["values"], values["options"], values["limit"]
        refused = {"values": given, "options": options, "limit": limit}
        if options.label.untrusted:
            error = self._security(
                "S012",
                exprs["options"].span,
                "the options must be trusted",
                origin=options.label,
                help=["use options written in the program or returned by a trusted source"],
            )
            raise self._blocked(error, call.span, "allowlist.filter", refused, event="declassify")
        if limit.label.untrusted:
            error = self._security(
                "S012",
                exprs["limit"].span,
                "the limit must be trusted",
                origin=limit.label,
                message=FILTER_LIMIT_UNTRUSTED,
                help=[FILTER_LIMIT_HELP],
            )
            raise self._blocked(error, call.span, "allowlist.filter", refused, event="declassify")
        if len(call.args) > 2:
            raise Fault("R311", "allowlist.filter() takes `limit` by keyword")
        for name, part in (("values", given), ("options", options)):
            if type(part.value) not in (list, tuple):
                kind = type_name(part.value)
                raise Fault("R303", f"allowlist.filter() {name} must be a list, not {kind}")
        if type(limit.value) is not int or limit.value < 1:
            raise Fault("R303", f"{FILTER_LIMIT}, not {to_repr(limit.value)}")
        matched: list[Any] = []
        for option in options.value:
            if any(_matches(option, seen, ignore_case=False) for seen in matched):
                continue
            if any(_matches(value, option, ignore_case=False) for value in given.value):
                matched.append(option)
        found = matched[: limit.value]
        unmatched = sum(
            1
            for value in given.value
            if not any(_matches(value, option, ignore_case=False) for option in matched)
        )
        # Integrity comes from the options only. Which options came back depends on the
        # values and on the limit, so their confidentiality is kept (ADR-0031).
        label = options.label
        picked = False
        for part in (given, limit):
            picked = picked or part.label.untrusted or part.label.influenced
            if part.label.private:
                label = label | Label(
                    confidentiality=Confidentiality.PRIVATE, provenance=part.label.provenance
                )
        if picked:
            label = label | _SEVERAL
        self._audit(
            "declassify",
            call.span,
            "allowlist.filter",
            "allowed",
            {name: part.label for name, part in refused.items()},
            picked=[value_text(option, content=True) for option in found],
            count=len(found),
            unmatched=unmatched,
            over_limit=len(matched) - len(found),
            limit=limit.value,
            output_label=label_json(label),
        )
        return Labeled([copy_value(option) for option in found], label)

    def _llm(
        self,
        call: A.Call,
        name: str,
        values: dict[str, Labeled],
        exprs: dict[str, A.Expr],
        frame: Frame,
    ) -> Labeled:
        """I4: the provider gets text (and a schema) and no tools. The output is the join of
        every input and the data-pc, so even a fully compromised model can only produce values
        that are already as untrusted as what it read (§7.2). Every call is audited, a failed
        one too.

        The name of the model is the program's to choose (``S001``, ``S016``): it decides
        which model reads the data, it is sent to the provider outside the prompt, and it is
        shown to a person. A private name is shown nowhere but in a log with content."""
        llm = self.services.llm
        model_value = values.get("model")
        if model_value is not None and "model" in exprs:
            code = "S001" if model_value.label.untrusted else "S016"
            if model_value.label.untrusted or model_value.label.assembled:
                text = f"parameter `model` of {name}"
                if code == "S001":
                    error = self._security(
                        code,
                        exprs["model"].span,
                        f"{text} requires a trusted value",
                        origin=model_value.label,
                        help=self._trusted_help(exprs["model"]),
                    )
                else:
                    error = self._security(
                        code,
                        exprs["model"].span,
                        f"{text} {ASSEMBLED_LABEL}",
                        help=assembled_help(self._text(exprs["model"])),
                    )
                refused = {k: v for k, v in values.items() if k != "record_type"}
                raise self._blocked(error, call.span, name, refused, event="llm")
        if self.plan is not None:
            if (
                model_value is not None
                and "model" in exprs
                and not self.plan.model_allowed(model_value.value)
            ):  # rule 6 of ADR-0084: refused before the model is asked
                label_text, hint = model_problem(self.plan.rules.model)
                error = self._security("S023", exprs["model"].span, label_text, help=[hint])
                refused = {k: v for k, v in values.items() if k != "record_type"}
                raise self._blocked(error, call.span, name, refused, event="llm")
            reached = self.plan.model_call()
            if reached is not None:
                raise self._plan_limit(reached, call.span)
        inputs = {k: v for k, v in values.items() if k != "record_type"}
        labels = {key: v.label for key, v in inputs.items()}
        label = _combined(inputs.values()).stored(frame.data_pc)
        if answers_in_order(llm):
            # ADR-0059: which answer comes next depends on every call before this one; the
            # checker's handle label covers the pcs of all of them.
            label = label | self.handle_label
        model = None
        if model_value is not None and model_value.value is not None:
            model = to_str(model_value.value)
        hidden = model is not None and model_value is not None and model_value.label.private
        logged = None if hidden and not self.services.audit.content else model or llm.default_model
        extra: dict[str, Any] = {"provider": llm.name, "model": logged}
        content: dict[str, Any] = {}
        value: Any
        progress, timer = self.services.progress, self.services.timer
        if progress is not None:
            shown = PRIVATE_MODEL if hidden else model or llm.default_model or llm.name
            progress.started(name, self.source.path, call.span.line, shown)
        tokens, started = getattr(llm, "tokens", None), timer()

        def cost() -> dict[str, int]:
            """What the call took: its duration, and the tokens the provider reported for
            it (every attempt of an extract). Never a prompt, an answer or a key."""
            spent: dict[str, int] = {"duration_ms": round((timer() - started) * 1000)}
            after = getattr(llm, "tokens", None)
            if after is not None:
                before = tokens or (0, 0)
                spent["input_tokens"] = after[0] - before[0]
                spent["output_tokens"] = after[1] - before[1]
            return spent

        fields = None
        try:
            if name == "llm.ask":
                content["prompt"] = to_str(values["prompt"].value)
                self._operator_limit(self.meter.model(), call.span, name)
                value = llm.ask(content["prompt"], model)
                if type(value) is not str:
                    raise Fault("R303", f"llm.ask() returned {type_name(value)} instead of str")
            else:
                record_type = values["record_type"].value
                if (
                    type(record_type) is not RecordType
                    or record_type.name not in self.decls.records
                ):
                    message = f"llm.extract() needs a record type, not {type_name(record_type)}"
                    raise Fault("R303", message)
                if self.decls.has_authority(record_type.name):
                    raise Fault("R325", ERROR_CODES["R325"])
                info = self.decls.records[record_type.name]
                fields = labels_for(info, selector=label)
                annotation = A.TypeExpr(span=call.span, name=record_type.name, args=[])
                if self.decls.type_is_private(annotation):
                    label = label | self._private(f"{record_type.name}(...)", call.span.line)
                instructions = values.get("instructions")
                content["data"] = to_str(values["data"].value)
                content["instructions"] = "" if instructions is None else to_str(instructions.value)
                value, extra["attempts"] = run_extract(
                    llm,
                    data=content["data"],
                    record=info,
                    records=self.decls.records,
                    annotation=annotation,
                    instructions=content["instructions"],
                    model=model,
                    max_retries=self.services.llm_max_retries,
                    before_attempt=lambda: self._operator_limit(
                        self.meter.model(), call.span, name
                    ),
                )
        except Fault as fault:
            self._audit(
                "llm",
                call.span,
                name,
                "failed",
                labels,
                content if self.services.audit.content else None,
                code=fault.code,
                reason=fault.message,
                **extra,
                **cost(),
            )
            raise
        content["response"] = value
        self._audit(
            "llm",
            call.span,
            name,
            "allowed",
            labels,
            content if self.services.audit.content else None,
            output_label=label_json(label),
            **extra,
            **cost(),
        )
        return Labeled(value, label, fields)


def execute(
    module: A.Module,
    resolution: Resolution,
    source: Source,
    *,
    stdout: TextIO | None = None,
    declarations: Declarations | None = None,
    services: Services | None = None,
    handle_label: Label = BOTTOM,
) -> None:
    """Run a parsed and resolved module. Callers must have checked it first (I9).

    ``handle_label`` is the checker's label of every value that comes out of a Python object
    (ADR-0050); the driver passes the value the checker computed."""
    if declarations is None:
        declarations = check_declarations(module, source)
    Interpreter(
        source,
        resolution,
        stdout if stdout is not None else sys.stdout,
        declarations,
        services if services is not None else Services(),
        handle_label,
    ).run(module)


def _direct_only(name: str) -> Callable[[Any, list[Any], dict[str, Any]], Any]:
    def call(caller: Any, args: list[Any], kwargs: dict[str, Any]) -> Any:
        message = f"extern function '{name}' can only be called directly by its name"
        raise Fault("R303", message)

    return call


def _joined(values: Any) -> Label:
    label = BOTTOM
    for value in values:
        label = label | value.label
    return label


def _combined(values: Any) -> Label:
    """The label of one operation on ``values`` (the checker's ``combined``, ADR-0067)."""
    return combine(value.label for value in values)


_PICK: Final = Label(choice=Choice.PICKED)
_SEVERAL: Final = Label(choice=Choice.SEVERAL)
"""What ``allowlist.match`` adds to its result when the matched value is not the program's own
(ADR-0067)."""


def _callback_labels(
    name: str, args: list[Labeled], kwargs: dict[str, Labeled]
) -> tuple[Label, Label]:
    """The labels of the collection and of the ``key=`` function a built-in calls back, bound
    as ``bind`` binds them (the checker's ``_builtin``)."""
    if name == "sorted":
        items = _joined([*args[:1], *([kwargs["iterable"]] if "iterable" in kwargs else [])])
        key = _joined([*args[1:2], *([kwargs["key"]] if "key" in kwargs else [])])
        return items, key
    if name in ("min", "max"):
        items = args[0].label if len(args) == 1 else _combined(args)
        return items, kwargs["key"].label if "key" in kwargs else BOTTOM
    return BOTTOM, BOTTOM


def _argument_expr(call: A.Call | None, index: int, name: str) -> A.Expr | None:
    if call is None:
        return None
    if index < len(call.args):
        return call.args[index]
    return next((kw.value for kw in call.keywords if kw.name == name), None)


def _is_trusted_param(param: A.Param) -> bool:
    annotation = param.annotation
    return annotation is not None and annotation.name == "trusted" and len(annotation.args) == 1


def _matches(value: Any, option: Any, *, ignore_case: bool) -> bool:
    if ignore_case and type(value) is str and type(option) is str:
        return value.casefold() == option.casefold()
    try:
        return compare("==", value, option)
    except Fault:
        return False


def _python_attribute_name(name: str) -> None:
    """Names starting with ``_`` are private to the Python module, and dunder attributes lead
    to the interpreter's internals (``__class__``, ``__globals__``): never reachable."""
    if name.startswith("_"):
        raise Fault(
            "R310",
            f"the Python attribute '{name}' is private",
            help=["only names that do not start with '_' can be used on Python objects"],
        )


def _check_field(obj: Any, attr: str) -> None:
    if type(obj) is not Record:
        raise Fault("R303", f"cannot set attribute '{attr}' on a {type_name(obj)}")
    if attr not in obj.fields:
        raise Fault("R310", f"record '{obj.type_name}' has no field '{attr}'")
