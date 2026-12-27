"""Declaration checks (SPEC §4.2): records, extern functions, decorators and type annotations.

This pass runs after scope resolution and before the label checker. It collects every
``record``, ``extern python`` and ``extern mcp`` declaration into a :class:`Declarations`
table and reports the ``E2xx`` errors that make declarations ambiguous or unsafe:

* ``E204`` duplicate declarations, ``E205`` declared or reserved names that are rebound,
* ``E206`` invalid type annotations, ``E207`` unknown record fields,
* ``E208`` wrong arguments in calls to records, extern functions and namespace functions,
* ``E209`` records, extern functions and namespaces used as values,
* ``E212`` invalid decorators, ``E213`` invalid sink declarations,
* ``E214`` ``llm.script`` and ``human.script`` outside a ``test`` block; ``E208`` when their
  answers are not literal values (ADR-0058),
* ``E218`` MCP tools that do not say what they do, ``E219`` MCP servers that ``portun.toml``
  does not configure (ADR-0085).

Security reasoning: the label checker can only enforce I1-I4 at calls it can see. ``E205``
and ``E209`` guarantee that every sink, source, declassifier and LLM call appears in the
program as a direct call by its declared name, never hidden behind a variable (ADR-0027).
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum

from portun import ast as A
from portun.allowlists import NamedList
from portun.diagnostics import ERROR_CODES, Diagnostic
from portun.labels import TOP, Label
from portun.names import (
    BUILTIN_FUNCTIONS,
    NAMESPACE_FUNCTIONS,
    QUALIFIERS,
    TEST_FUNCTIONS,
    TYPE_NAMES,
)
from portun.resolver import bound_names, comprehension_names
from portun.runtime.builtins import arity_message
from portun.source import Source, Span

SOURCE_FLAGS = ("trusted", "untrusted", "public", "private")
"""The words of ``@source``. A function that returns a value writes one of the first two and
one of the last two (ADR-0072): neither trust nor publicity is a default that a missing word
selects."""

SAY_BOTH = "say both above the function:  @source(<trusted or untrusted>, <public or private>)"
TRUST_HELP = (
    "`untrusted` claims nothing: the value cannot reach a trusted parameter until a person "
    "or an allow list has checked it",
    "`trusted` claims that nobody but you writes what it returns: not a file, a page, a "
    "command, a database, a model or another person",
    "if you are not the only one who writes what it returns, it is `untrusted`",
)
READER_HELP = (
    "`private` claims nothing: the value cannot reach a public sink",
    "`public` claims that anyone may read what it returns",
    "if you are not sure that anyone may read it, it is `private`",
)


class SinkKind(StrEnum):
    LOCAL = "local"
    EXTERNAL = "external"
    PUBLIC = "public"
    DANGEROUS = "dangerous"


SINK_OPTIONS = ("allow_untrusted_control", "require_approval")
MCP_TOOL_NAME = re.compile(r"[A-Za-z0-9_.-]{1,128}")
"""The name of an MCP tool (ADR-0085)."""
_MCP_DECORATORS = ("source", "sink", "read_only", "tool")
_FLAG_HELP = "the flags are `trusted` or `untrusted`, and `public` or `private`"

_RESERVED_FOR_DECLARATIONS = (
    BUILTIN_FUNCTIONS | TYPE_NAMES | QUALIFIERS | NAMESPACE_FUNCTIONS.keys()
)
FILTER_LIMIT = "the limit of allowlist.filter() must be a whole number, 1 or more"

_NAMESPACE_EXAMPLES = {
    "llm": "llm.ask(...)",
    "human": "human.approve(...)",
    "allowlist": "allowlist.match(...)",
    "extern": "extern.script(...)",
    "vars": 'vars.get("name")',
}


@dataclass(frozen=True, slots=True)
class FieldInfo:
    name: str
    annotation: A.TypeExpr
    """The declared type without its outer field qualifier."""
    private: bool
    span: Span
    trusted: bool = False


@dataclass(slots=True)
class RecordInfo:
    name: str
    node: A.RecordDef
    fields: dict[str, FieldInfo] = field(default_factory=dict)
    # Computed once after all record names are known, including forward references.
    private_fields: frozenset[str] = frozenset()
    split_integrity: bool = False

    @property
    def has_private_field(self) -> bool:
        return any(f.private for f in self.fields.values())


@dataclass(frozen=True, slots=True)
class SinkInfo:
    kind: SinkKind
    allow_untrusted_control: bool
    require_approval: bool


@dataclass(frozen=True, slots=True)
class ParamInfo:
    name: str
    annotation: A.TypeExpr | None
    qualifier: str | None
    """``"trusted"``, ``"dest"`` or None: the outermost qualifier of the annotation."""
    has_default: bool
    requires_trusted: bool
    """True for ``trusted[...]`` and ``dest[...]`` parameters and every parameter of a
    ``dangerous`` sink (invariant I1)."""
    default: object = None
    """The declared default (a literal, see ``parser.is_literal_default``), passed to Python
    when a call leaves the argument out."""
    accepts_private: bool = False
    """True for a ``private[...]`` parameter of a ``@read_only`` extern (ADR-0086). Any other
    parameter of such a tool refuses private data (``S021``): its arguments go to the server,
    which may pass them on."""


@dataclass(slots=True)
class ExternInfo:
    name: str
    module: str
    node: A.ExternFunc
    params: list[ParamInfo]
    returns: A.TypeExpr | None
    trusted_fields: frozenset[str] = frozenset()
    source_untrusted: bool = False
    source_private: bool = False
    returns_private: bool = False
    sink: SinkInfo | None = None
    server: str | None = None
    """The MCP server of a tool (ADR-0085); None for a Python function."""
    tool: str = ""
    """The name of the MCP tool: the function's name, or the one ``@tool("...")`` gives."""
    read_only: bool = False
    """``@read_only``: an extern that changes nothing and sends its arguments nowhere but
    to its server. A claim of the developer, like ``@source``."""

    @property
    def is_source(self) -> bool:
        return self.source_untrusted or self.source_private


@dataclass(slots=True)
class Declarations:
    records: dict[str, RecordInfo] = field(default_factory=dict)
    externs: dict[str, ExternInfo] = field(default_factory=dict)
    diagnostics: list[Diagnostic] = field(default_factory=list)
    scripted: dict[str, Label] = field(default_factory=dict)
    """The extern functions that an ``extern.script`` of this program names (ADR-0080),
    each with the label of its scripted answers: which answer a call gets depends on every
    call of that function before it (ADR-0059). The label analysis fills the labels in;
    until it has run they are ``TOP``, so a program that was not analysed fails closed."""

    def has_authority(self, name: str) -> bool:
        """Do not let a model populate even a nested server assertion (ADR-0116)."""
        pending = [name]
        seen = set()
        while pending:
            current = pending.pop()
            if current in seen or current not in self.records:
                continue
            seen.add(current)
            for info in self.records[current].fields.values():
                if info.trusted:
                    return True
                types = [info.annotation]
                while types:
                    item = types.pop()
                    pending.append(item.name)
                    types.extend(item.args)
        return False

    def type_is_private(
        self, annotation: A.TypeExpr | None, _seen: frozenset[str] = frozenset()
    ) -> bool:
        """True if values of this type contain private data: ``private[...]`` anywhere, or a
        record with a ``private[...]`` field (also nested, as in ``list[Email]``)."""
        if annotation is None:
            return False
        if annotation.name == "private":
            return True
        record = self.records.get(annotation.name)
        if record is not None and annotation.name not in _seen:
            seen = _seen | {annotation.name}
            if any(
                f.private or self.type_is_private(f.annotation, seen)
                for f in record.fields.values()
            ):
                return True
        return any(self.type_is_private(arg, _seen) for arg in annotation.args)


def type_text(annotation: A.TypeExpr | None) -> str:
    """``list[Email]``: an annotation as written; ``any`` when there is none."""
    if annotation is None:
        return "any"
    if not annotation.args:
        return annotation.name
    return f"{annotation.name}[{', '.join(type_text(arg) for arg in annotation.args)}]"


def name_span(span: Span, name: str) -> Span:
    """The span of ``name`` at the start of ``span`` (for parameters)."""
    return Span(span.line, span.col, span.line, span.col + len(name))


def match_call(
    name: str, params: Sequence[tuple[str, bool]], call: A.Call
) -> tuple[dict[str, A.Expr], str | None]:
    """Map the arguments of ``call`` to ``params`` like Python does.

    ``params`` holds ``(name, has_default)`` pairs. Returns the mapping from parameter names
    to argument expressions and an error message (``None`` if the call is valid).
    """
    names = [p for p, _ in params]
    if len(call.args) > len(params):
        required = sum(1 for _, has_default in params if not has_default)
        return {}, arity_message(name, required, len(params), len(call.args))
    mapping = {names[i]: arg for i, arg in enumerate(call.args)}
    for keyword in call.keywords:
        if keyword.name not in names:
            return mapping, f"{name}() got an unexpected keyword argument '{keyword.name}'"
        if keyword.name in mapping:
            return mapping, f"{name}() got multiple values for argument '{keyword.name}'"
        mapping[keyword.name] = keyword.value
    for param, has_default in params:
        if param not in mapping and not has_default:
            return mapping, f"{name}() missing required argument '{param}'"
    return mapping, None


def suggest(name: str, options: Sequence[str] | set[str] | frozenset[str]) -> list[str]:
    close = difflib.get_close_matches(name, sorted(options), n=1)
    return [f"did you mean `{close[0]}`?"] if close else []


class _DeclarationChecker:
    def __init__(
        self,
        source: Source,
        variables: Mapping[str, object] | None = None,
        mcp_servers: Collection[str] | None = None,
        allowlists: Mapping[str, NamedList] | None = None,
    ) -> None:
        self.source = source
        self.variables = variables
        self.allowlists = allowlists
        """``[allowlists]`` of ``portun.toml``, read; ``None`` when the caller did not look
        (``E220`` and ``E221`` are then left to the runtime)."""
        """``[vars]`` of ``portun.toml``; ``None`` when the caller did not look (``E217``
        is then left to the runtime, which refuses an unknown name itself)."""
        self.mcp_servers = mcp_servers
        """The servers of ``[mcp]``; ``None`` when the caller did not look (``E219`` is then
        left to the runtime, where an unknown server cannot be started)."""
        self._tools: dict[tuple[str, str], Span] = {}
        """Where each tool of each MCP server is declared (``E204``)."""
        self.decls = Declarations()
        self._record_spans: dict[str, Span] = {}
        self._rebound: set[str] = set()
        self._test_depth = 0
        """How many ``test`` bodies enclose the code being checked (0 or 1)."""

    def _report(self, code: str, message: str, span: Span, help: list[str] | None = None) -> None:
        self.decls.diagnostics.append(
            Diagnostic(
                code=code, message=message, file=self.source.path, span=span, help=help or []
            )
        )

    def _where(self, first: Span, second: Span) -> str:
        """Where the first of two declarations is; with its file if that is another one
        (a loaded file, ADR-0077)."""
        if first.file == second.file:
            return f"on line {first.line}"
        return f"in {first.file or self.source.path} on line {first.line}"

    def _text(self, node: A.Node) -> str:
        span = node.span
        line = self.source.of(span).line_text(span.line)
        end = span.end_col if span.end_line == span.line else len(line) + 1
        return line[span.col - 1 : end - 1]

    # ------------------------------------------------------------------ collection

    def run(self, module: A.Module) -> Declarations:
        for stmt in module.body:
            if isinstance(stmt, A.RecordDef):
                self._collect_record(stmt)
        for stmt in module.body:
            if isinstance(stmt, A.ExternBlock):
                if stmt.kind == "mcp":
                    self._check_server(stmt)
                for fn in stmt.functions:
                    self._collect_extern(stmt, fn)
        for record in self.decls.records.values():
            record.private_fields = frozenset(
                f.name
                for f in record.fields.values()
                if f.private or self.decls.type_is_private(f.annotation)
            )
            record.split_integrity = any(f.trusted for f in record.fields.values())
            for info in record.fields.values():
                self._check_type(
                    info.annotation, "field", outermost=not (info.private or info.trusted)
                )
        for extern in self.decls.externs.values():
            extern.trusted_fields = self._trusted_paths(extern.returns)
        self._rebound = _all_bindings(module.body)
        self._check_statements(module.body)
        return self.decls

    def _trusted_paths(self, result: A.TypeExpr | None) -> frozenset[str]:
        """Compare declared authority even under wrappers and nested records (ADR-0121)."""
        paths: set[str] = set()
        if not result:
            return frozenset()
        stack: list[tuple[A.TypeExpr, str, frozenset[str]]] = [(result, "", frozenset())]
        while stack:
            node, prefix, seen = stack.pop()
            record = self.decls.records.get(node.name)
            if not record:
                stack.extend((arg, prefix, seen) for arg in node.args)
            elif record.name not in seen:
                for field_info in record.fields.values():
                    path = prefix + field_info.name
                    if field_info.trusted:
                        paths.add(path)
                    stack.append((field_info.annotation, path + ".", seen | {record.name}))
        return frozenset(paths)

    def _collect_record(self, node: A.RecordDef) -> None:
        if node.name in _RESERVED_FOR_DECLARATIONS:
            self._report(
                "E205",
                f"'{node.name}' is a built-in name and cannot be used for a record",
                node.name_span,
            )
            return
        if node.name in self.decls.records:
            where = self._where(self._record_spans[node.name], node.name_span)
            self._report(
                "E204", f"record '{node.name}' is already declared {where}", node.name_span
            )
            return
        info = RecordInfo(node.name, node)
        for fld in node.fields:
            if fld.name in info.fields:
                self._report(
                    "E204",
                    f"duplicate field '{fld.name}' in record '{node.name}'",
                    name_span(fld.span, fld.name),
                )
                continue
            annotation = fld.annotation
            qualifier = annotation.name if len(annotation.args) == 1 else None
            if qualifier in ("private", "trusted"):
                annotation = annotation.args[0]
            info.fields[fld.name] = FieldInfo(
                fld.name, annotation, qualifier == "private", fld.span, qualifier == "trusted"
            )
        self.decls.records[node.name] = info
        self._record_spans[node.name] = node.name_span

    def _check_server(self, block: A.ExternBlock) -> None:
        """``E219``: the tools of a server that ``portun.toml`` does not configure can never
        be compared or called, so the program is refused before it runs."""
        if self.mcp_servers is None or block.module in self.mcp_servers:
            return
        help = [f"add a section [mcp.{block.module}] with the command that starts it"]
        if self.mcp_servers:
            help.append(f"portun.toml configures: {', '.join(sorted(self.mcp_servers))}")
        self._report(
            "E219",
            f"MCP server '{block.module}' is not configured in portun.toml",
            block.module_span,
            help=help,
        )

    def _collect_extern(self, block: A.ExternBlock, fn: A.ExternFunc) -> None:
        module = block.module
        if fn.name in _RESERVED_FOR_DECLARATIONS:
            self._report(
                "E205",
                f"'{fn.name}' is a built-in name and cannot be used for an extern function",
                fn.name_span,
            )
            return
        if fn.name in self.decls.records:
            where = self._where(self._record_spans[fn.name], fn.name_span)
            self._report(
                "E204", f"'{fn.name}' is already declared as a record {where}", fn.name_span
            )
            return
        if fn.name in self.decls.externs:
            where = self._where(self.decls.externs[fn.name].node.name_span, fn.name_span)
            self._report(
                "E204",
                f"extern function '{fn.name}' is already declared {where}",
                fn.name_span,
            )
            return
        info = ExternInfo(fn.name, module, fn, [], fn.returns)
        if block.kind == "mcp":
            info.server, info.tool = module, fn.name
        before = len(self.decls.diagnostics)
        flags = self._decorators(fn, info, block.kind)
        if block.kind == "mcp":
            self._check_effect(fn, info)
        elif info.read_only and info.sink is not None:
            where = next(item.name_span for item in fn.decorators if item.name == "read_only")
            self._report(
                "E218",
                f"Python extern '{fn.name}' is declared `@read_only` and a sink",
                where,
                help=["remove `@read_only`"],
            )
        if len(self.decls.diagnostics) == before:
            # One error for one mistake: a decorator that is wrong is reported as that.
            self._check_result_labels(fn, flags)
        for param in fn.params:
            if param.annotation is None:
                self._report(
                    "E206",
                    f"parameter '{param.name}' of extern function '{fn.name}' needs a type",
                    name_span(param.span, param.name),
                )
            else:
                where = "read_only_param" if info.read_only else "extern_param"
                self._check_type(param.annotation, where, outermost=True)
        if fn.returns is not None:
            self._check_type(fn.returns, "extern_return", outermost=True)
            info.returns_private = fn.returns.name == "private"
        self._check_dest_parameters(fn, info)
        dangerous = info.sink is not None and info.sink.kind is SinkKind.DANGEROUS
        for param in fn.params:
            qualifier = _qualifier(param.annotation, ("trusted", "dest"))
            info.params.append(
                ParamInfo(
                    name=param.name,
                    annotation=param.annotation,
                    qualifier=qualifier,
                    has_default=param.default is not None,
                    requires_trusted=dangerous or qualifier is not None,
                    default=_literal_value(param.default),
                    accepts_private=info.read_only
                    and _qualifier(param.annotation, ("private",)) == "private",
                )
            )
        self.decls.externs[fn.name] = info

    # ------------------------------------------------------------------ decorators (E212/E213)

    def _check_result_labels(self, fn: A.ExternFunc, flags: dict[str, Span]) -> None:
        """ADR-0072 (I1, I2): a function that returns a value says who decides the value and
        who may read it. The checker and the runtime believe these two words, so neither is
        ever taken from a word that is missing: an unlabelled result is an error, never a
        trusted or a public one. The help names what each word claims and does not print a
        declaration to copy; the claim is the developer's to make."""
        if fn.returns is None or fn.returns.name == "None":
            return
        public = flags.get("public")
        if (
            public is not None
            and fn.returns.name not in self.decls.records
            and self.decls.type_is_private(fn.returns)
        ):
            self._report(
                "E212",
                f"@source says `public`, and the return type `{type_text(fn.returns)}` is private",
                public,
            )
            return
        no_trust = "trusted" not in flags and "untrusted" not in flags
        no_reader = "public" not in flags and "private" not in flags
        if not no_trust and not no_reader:
            return
        if no_trust and no_reader:
            missing, label = (
                "who decides it or who may read it",
                ("trusted or untrusted? public or private?"),
            )
        elif no_trust:
            missing, label = "who decides it", "trusted or untrusted?"
        else:
            missing, label = "who may read it", "public or private?"
        help = [SAY_BOTH]
        help += TRUST_HELP if no_trust else ()
        help += READER_HELP if no_reader else ()
        self.decls.diagnostics.append(
            Diagnostic(
                code="E216",
                message=f"'{fn.name}' returns a value, and nothing says {missing}",
                file=self.source.path,
                span=fn.name_span,
                label=label,
                help=help,
            )
        )

    def _decorators(self, fn: A.ExternFunc, info: ExternInfo, kind: str) -> dict[str, Span]:
        """Check the decorators of ``fn``; returns the words of its ``@source`` with their
        positions."""
        flags: dict[str, Span] = {}
        seen: set[str] = set()
        mcp = kind == "mcp"
        for decorator in fn.decorators:
            if not mcp and decorator.name == "tool":
                self._report(
                    "E212",
                    f"@{decorator.name} is only for the tools of an `extern mcp` block",
                    decorator.name_span,
                )
                continue
            if decorator.name not in (_MCP_DECORATORS if mcp else ("source", "sink", "read_only")):
                usable = "@read_only, @sink(...), @source(...) or @tool(...)"
                self._report(
                    "E212",
                    f"unknown decorator '@{decorator.name}'",
                    decorator.name_span,
                    help=[f"use {usable}" if mcp else "use @read_only, @sink(...) or @source(...)"],
                )
                continue
            if decorator.name in seen:
                self._report(
                    "E212", f"duplicate decorator '@{decorator.name}'", decorator.name_span
                )
                continue
            seen.add(decorator.name)
            if decorator.name == "source":
                flags = self._source(decorator, info)
                if mcp and "trusted" in flags:
                    # ADR-0085: what a server returns comes from outside the program, like
                    # what is read back from a file (ADR-0071). Only `public` or `private`
                    # is the developer's claim.
                    self._report(
                        "E212",
                        "the result of an MCP tool comes from outside the program: it is "
                        "`untrusted`",
                        flags["trusted"],
                        help=[
                            "write `untrusted` in its place; `public` or `private` stays your "
                            "choice"
                        ],
                    )
            elif decorator.name == "sink":
                info.sink = self._sink(decorator)
            elif decorator.name == "read_only":
                info.read_only = True
                if decorator.args or decorator.keywords:
                    first = decorator.args[0] if decorator.args else decorator.keywords[0]
                    self._report("E212", "@read_only takes no arguments", first.span)
            else:
                self._tool_name(fn, decorator, info)
        return flags

    def _tool_name(self, fn: A.ExternFunc, decorator: A.Decorator, info: ExternInfo) -> None:
        """``@tool("name")``: the name of the tool on the server, when it is not a Portun
        name or two servers have a tool of the same name."""
        args = decorator.args
        given = args[0] if len(args) == 1 and not decorator.keywords else None
        if not isinstance(given, A.Constant) or not isinstance(given.value, str):
            self._report(
                "E212", "@tool takes the name of the tool as a string", decorator.name_span
            )
            return
        if not MCP_TOOL_NAME.fullmatch(given.value):
            self._report(
                "E212",
                f"invalid MCP tool name '{given.value}'",
                given.span,
                help=["a tool name is 1 to 128 of the characters A-Z a-z 0-9 _ . -"],
            )
            return
        info.tool = given.value

    def _check_effect(self, fn: A.ExternFunc, info: ExternInfo) -> None:
        """ADR-0085 (I1-I3): every MCP tool says what it does, and there is no default in
        either direction. A server's own hints (``readOnlyHint``) never decide it: they are
        data from the server, whose tools would then choose their own checks."""
        given = {d.name: d for d in fn.decorators}
        named = given.get("tool")
        where = fn.name_span
        if named is not None and named.args and info.tool != fn.name:
            where = named.args[0].span
        key = (info.server or "", info.tool)
        first = self._tools.get(key)
        if first is not None:
            self._report(
                "E204",
                f"tool '{info.tool}' of MCP server '{info.server}' is already declared "
                + self._where(first, where),
                where,
            )
        else:
            self._tools[key] = where
        read_only, sink = given.get("read_only"), given.get("sink")
        if read_only is not None and sink is not None:
            self._report(
                "E218",
                f"MCP tool '{fn.name}' is declared `@read_only` and a sink",
                read_only.name_span,
                help=[
                    "a tool that changes something or sends its arguments on is a sink: "
                    "remove `@read_only`"
                ],
            )
        elif read_only is None and sink is None:
            self._report(
                "E218",
                f"MCP tool '{fn.name}' does not say what it does",
                fn.name_span,
                help=[
                    "if it only reads, write `@read_only` above it",
                    "if it changes something or sends its arguments on, declare it a sink: "
                    "`@sink(local)`, `@sink(external)`, `@sink(public)` or `@sink(dangerous)`",
                ],
            )

    def _source(self, decorator: A.Decorator, info: ExternInfo) -> dict[str, Span]:
        if decorator.keywords:
            self._report("E212", "@source takes no options", decorator.keywords[0].span)
        if not decorator.args:
            self._report(
                "E212",
                "@source needs its flags: trusted or untrusted, and public or private",
                decorator.name_span,
            )
        flags: dict[str, Span] = {}
        for arg in decorator.args:
            if not isinstance(arg, A.Name) or arg.id not in SOURCE_FLAGS:
                self._report(
                    "E212",
                    f"unknown @source flag '{self._text(arg)}'",
                    arg.span,
                    help=[_FLAG_HELP],
                )
            elif arg.id in flags:
                self._report("E212", f"duplicate @source flag '{arg.id}'", arg.span)
            else:
                flags[arg.id] = arg.span
        for first, second in (("trusted", "untrusted"), ("public", "private")):
            if first in flags and second in flags:
                later = max(flags[first], flags[second], key=lambda span: (span.line, span.col))
                self._report("E212", f"@source says both `{first}` and `{second}`", later)
        # Fail closed: when both words of a pair are written, the stricter one counts.
        info.source_untrusted = "untrusted" in flags
        info.source_private = "private" in flags
        return flags

    def _sink(self, decorator: A.Decorator) -> SinkInfo | None:
        if not decorator.args:
            self._report(
                "E212",
                "@sink needs a kind: local, external, public or dangerous",
                decorator.name_span,
            )
            return None
        first = decorator.args[0]
        kinds = [k.value for k in SinkKind]
        if not isinstance(first, A.Name) or first.id not in kinds:
            self._report(
                "E212",
                f"unknown sink kind '{self._text(first)}'",
                first.span,
                help=["the kinds are local, external, public and dangerous"],
            )
            return None
        if len(decorator.args) > 1:
            self._report(
                "E212", f"@sink takes one kind, got {len(decorator.args)}", decorator.args[1].span
            )
        kind = SinkKind(first.id)
        allow = kind is SinkKind.LOCAL
        approval = kind is SinkKind.DANGEROUS
        for keyword in decorator.keywords:
            if keyword.name not in SINK_OPTIONS:
                self._report(
                    "E213",
                    f"unknown sink option '{keyword.name}'",
                    keyword.span,
                    help=["the options are allow_untrusted_control and require_approval"],
                )
                continue
            value = keyword.value
            if not isinstance(value, A.Constant) or not isinstance(value.value, bool):
                self._report(
                    "E213", f"sink option '{keyword.name}' must be True or False", value.span
                )
                continue
            if keyword.name == "allow_untrusted_control":
                if kind is SinkKind.DANGEROUS and value.value:
                    self._report(
                        "E213", "a `dangerous` sink can never allow untrusted control", keyword.span
                    )
                    continue
                allow = value.value
            else:
                if kind is SinkKind.DANGEROUS and not value.value:
                    self._report(
                        "E213", "a `dangerous` sink always requires approval", keyword.span
                    )
                    continue
                approval = value.value
        return SinkInfo(kind, allow_untrusted_control=allow, require_approval=approval)

    def _check_dest_parameters(self, fn: A.ExternFunc, info: ExternInfo) -> None:
        dests = [p for p in fn.params if _qualifier(p.annotation, ("dest",)) == "dest"]
        has_sink_decorator = any(d.name == "sink" for d in fn.decorators)
        if info.sink is not None and info.sink.kind is SinkKind.EXTERNAL:
            if len(dests) != 1:
                self._report(
                    "E213",
                    "an `external` sink needs exactly one `dest[...]` parameter, "
                    f"found {len(dests)}",
                    fn.name_span,
                )
        elif dests and (info.sink is not None or not has_sink_decorator):
            annotation = dests[0].annotation
            if annotation is not None:
                self._report(
                    "E213",
                    "`dest[...]` parameters are only allowed on `external` sinks",
                    annotation.span,
                )

    # ------------------------------------------------------------------ types (E206)

    def _check_type(self, node: A.TypeExpr, where: str, *, outermost: bool) -> None:
        name, count = node.name, len(node.args)
        if name in QUALIFIERS:
            if count != 1:
                self._report("E206", f"`{name}[...]` takes 1 type argument, got {count}", node.span)
                return
            message = self._qualifier_error(name, where, outermost)
            if message is not None:
                self._report("E206", message, node.span)
                return
        elif name == "list":
            if count > 1:
                self._report("E206", f"type 'list' takes 1 type argument, got {count}", node.span)
                return
        elif name == "dict":
            if count not in (0, 2):
                self._report("E206", f"type 'dict' takes 2 type arguments, got {count}", node.span)
                return
        elif name == "tuple":
            pass
        elif name in TYPE_NAMES or name in self.decls.records:
            if count:
                self._report("E206", f"type '{name}' takes no type arguments", node.span)
                return
        else:
            known = TYPE_NAMES | QUALIFIERS | self.decls.records.keys()
            self._report("E206", f"unknown type '{name}'", node.span, help=suggest(name, known))
            return
        for arg in node.args:
            self._check_type(arg, where, outermost=False)

    @staticmethod
    def _qualifier_error(name: str, where: str, outermost: bool) -> str | None:
        if not outermost:
            return f"`{name}[...]` must be the outermost type"
        if name == "trusted" and where not in ("param", "extern_param", "read_only_param"):
            return "`trusted[...]` is only allowed on function parameters and record fields"
        if name == "dest" and where not in ("extern_param", "read_only_param"):
            return "`dest[...]` is only allowed on a parameter of an `external` sink"
        if name == "private" and where not in ("field", "extern_return", "read_only_param"):
            # ADR-0086: on a parameter, `private[...]` says that a read-only extern may
            # receive private data. Anywhere else it would claim nothing a check could use.
            return (
                "`private[...]` is only allowed on record fields, extern return types and "
                "the parameters of `@read_only` externs"
            )
        return None

    # ------------------------------------------------------------------ statements

    def _check_statements(self, body: list[A.Stmt]) -> None:
        for stmt in body:
            self._statement(stmt)

    def _statement(self, stmt: A.Stmt) -> None:
        match stmt:
            case A.ExprStmt(value=value):
                self._use(value)
            case A.Assign(targets=targets, value=value):
                self._use(value)
                for target in targets:
                    self._target(target)
            case A.AugAssign(target=target, value=value):
                self._use(value)
                self._target(target)
            case A.If(test=test, body=body, orelse=orelse):
                self._use(test)
                self._check_statements(body)
                self._check_statements(orelse)
            case A.While(test=test, body=body):
                self._use(test)
                self._check_statements(body)
            case A.For(target=target, iter=iterable, body=body):
                self._use(iterable)
                self._target(target)
                self._check_statements(body)
            case A.Return(value=value) if value is not None:
                self._use(value)
            case A.Assert(test=test, msg=msg):
                self._use(test)
                if msg is not None:
                    self._use(msg)
            case A.FunctionDef():
                self._function(stmt)
            case A.Import(module=module, alias=alias):
                self._binding(alias or module.split(".")[0], stmt.span)
            case A.ExternBlock(functions=functions):
                for fn in functions:
                    for param in fn.params:
                        if param.default is not None:
                            self._use(param.default)

    def _function(self, fn: A.FunctionDef) -> None:
        self._binding(fn.name, fn.name_span)
        for param in fn.params:
            self._binding(param.name, name_span(param.span, param.name))
            if param.annotation is not None:
                self._check_type(param.annotation, "param", outermost=True)
            if param.default is not None:
                self._use(param.default)
        if fn.returns is not None:
            self._check_type(fn.returns, "return", outermost=True)
        is_test = fn.test_name is not None
        self._test_depth += is_test
        try:
            self._check_statements(fn.body)
        finally:
            self._test_depth -= is_test

    def _target(self, target: A.Expr) -> None:
        match target:
            case A.Name(id=name):
                self._binding(name, target.span)
            case A.TupleExpr(elts=elts) | A.ListExpr(elts=elts):
                for elt in elts:
                    self._target(elt)
            case _:
                self._use(target)

    def _binding(self, name: str, span: Span) -> None:
        """``E205``: records, extern functions and namespaces keep their meaning everywhere."""
        if name in self.decls.records:
            what = "a record"
        elif name in self.decls.externs:
            what = "an extern function"
        elif name in NAMESPACE_FUNCTIONS:
            what = "a built-in namespace"
        else:
            return
        self._report("E205", f"'{name}' is {what} and cannot be redefined", span)

    # ------------------------------------------------------------------ uses (E207/E208/E209)

    def _use(self, expr: A.Expr) -> None:
        match expr:
            case A.Name(id=name):
                self._value_name(expr, name)
            case A.Call(func=A.Name(id=name)) if name in self.decls.records:
                self._record_call(expr, self.decls.records[name])
            case A.Call(func=A.Name(id=name)) if name in self.decls.externs:
                info = self.decls.externs[name]
                params = [(p.name, p.has_default) for p in info.params]
                self._arguments(expr, name, params)
            case A.Call(func=A.Attribute(value=A.Name(id=ns), attr=attr) as func) if (
                ns in NAMESPACE_FUNCTIONS
            ):
                self._namespace_call(expr, func, ns, attr)
            case A.Attribute(value=A.Name(id=ns), attr=attr) if ns in NAMESPACE_FUNCTIONS:
                if attr in NAMESPACE_FUNCTIONS[ns]:
                    self._report("E209", f"`{ns}.{attr}` can only be called directly", expr.span)
                else:
                    self._unknown_namespace_function(expr, ns, attr)
            case A.ListComp(generators=generators) | A.DictComp(generators=generators):
                # The variables of a comprehension are bindings: E205 like a loop variable,
                # reported once (like the program-wide ``_rebound``).
                self._rebound.update(comprehension_names(expr))
                for gen in generators:
                    self._use(gen.iter)
                    self._target(gen.target)
                    for cond in gen.ifs:
                        self._use(cond)
                parts = [expr.elt] if isinstance(expr, A.ListComp) else [expr.key, expr.value]
                for part in parts:
                    self._use(part)
            case _:
                for child in children(expr):
                    self._use(child)

    def _value_name(self, expr: A.Name, name: str) -> None:
        if name in self._rebound:
            return  # already reported as E205 where it is rebound
        if name in self.decls.records:
            message = f"record '{name}' can only be called or passed to llm.extract()"
        elif name in self.decls.externs:
            message = f"extern function '{name}' can only be called directly"
        elif name in NAMESPACE_FUNCTIONS:
            example = _NAMESPACE_EXAMPLES[name]
            message = f"'{name}' can only be used to call its functions, for example `{example}`"
        else:
            return
        self._report("E209", message, expr.span)

    def _arguments(
        self,
        call: A.Call,
        name: str,
        params: Sequence[tuple[str, bool]],
        *,
        skip: A.Expr | None = None,
    ) -> dict[str, A.Expr]:
        mapping, error = match_call(name, params, call)
        if error is not None:
            self._report("E208", error, call.span)
        for arg in (*call.args, *(k.value for k in call.keywords)):
            if arg is not skip:
                self._use(arg)
        return mapping

    def _record_call(self, call: A.Call, record: RecordInfo) -> None:
        if call.args:
            self._report(
                "E208", f"record '{record.name}' takes keyword arguments only", call.args[0].span
            )
        else:
            unknown = False
            for keyword in call.keywords:
                if keyword.name not in record.fields:
                    unknown = True
                    self._report(
                        "E207",
                        f"record '{record.name}' has no field '{keyword.name}'",
                        keyword.span,
                        help=suggest(keyword.name, record.fields.keys()),
                    )
            given = {k.name for k in call.keywords}
            missing = [f for f in record.fields if f not in given]
            if missing and not unknown:
                self._report(
                    "E208", f"missing field '{missing[0]}' for record '{record.name}'", call.span
                )
        for arg in (*call.args, *(k.value for k in call.keywords)):
            self._use(arg)

    def _namespace_call(self, call: A.Call, func: A.Attribute, ns: str, attr: str) -> None:
        functions = NAMESPACE_FUNCTIONS[ns]
        if attr not in functions:
            self._unknown_namespace_function(func, ns, attr)
            for arg in (*call.args, *(k.value for k in call.keywords)):
                self._use(arg)
            return
        name = f"{ns}.{attr}"
        if name in TEST_FUNCTIONS:
            self._script_call(call, name, functions[attr])
            return
        if name == "allowlist.filter":
            self._filter_call(call, self._arguments(call, name, functions[attr]))
            return
        if name == "vars.get":
            self._value_call(call, self._arguments(call, name, functions[attr]))
            return
        if name == "allowlist.named":
            name_expr = self._arguments(call, name, functions[attr]).get("name")
            self._list_name(name_expr, "allowlist.named() takes the name of a list")
            return
        if name == "human.choose":
            args = self._arguments(call, name, functions[attr])
            for key, arg in args.items():
                if _wrong_human_literal(key, arg):
                    self._report("E223", ERROR_CODES["E223"], arg.span)
            return
        if name == "human.approve":
            args = self._arguments(call, name, functions[attr])
            publish = args.get("publish")
            if publish is not None and _wrong_human_literal("publish", publish):
                self._report("E224", ERROR_CODES["E224"], publish.span)
            remember = args.get("remember")
            self._list_name(remember, "human.approve() takes the name of a list in remember")
            return
        if name != "llm.extract":
            self._arguments(call, name, functions[attr])
            return
        mapping, _ = match_call(name, functions[attr], call)
        record_arg = mapping.get("record_type")
        self._arguments(call, name, functions[attr], skip=record_arg)
        if record_arg is not None and not (
            isinstance(record_arg, A.Name) and record_arg.id in self.decls.records
        ):
            self._report(
                "E208", "llm.extract() needs a record type as its second argument", record_arg.span
            )
        elif isinstance(record_arg, A.Name) and self.decls.has_authority(record_arg.id):
            self._report("E226", ERROR_CODES["E226"], record_arg.span)

    def _value_call(self, call: A.Call, mapping: dict[str, A.Expr]) -> None:
        """ADR-0083: which value a line reads is written in the program (``E208``), so
        data cannot choose among the values, and the name is one the table has (``E217``)."""
        name = mapping.get("name")
        if name is None:
            return
        if not (isinstance(name, A.Constant) and isinstance(name.value, str)):
            self._report(
                "E208", "vars.get() takes the name of a value as a string literal", name.span
            )
            return
        if self.variables is None or name.value in self.variables:
            return
        if self.variables:
            help = [f"[vars] has: {', '.join(sorted(self.variables))}"]
        else:
            help = [f'add it to portun.toml: a line `{name.value} = "..."` under `[vars]`']
        self._report("E217", unknown_value(name.value), name.span, help)

    def _list_name(self, name: A.Expr | None, what: str) -> None:
        """ADR-0090: which list a line reads or adds to is written in the program (``E208``),
        so data cannot choose the list; the name is one of ``[allowlists]`` (``E220``), and
        its file is a valid list (``E221``). A file is only an error where it is used."""
        if name is None:
            return
        if not (isinstance(name, A.Constant) and isinstance(name.value, str)):
            self._report("E208", f"{what} as a string literal", name.span)
            return
        if self.allowlists is None:
            return
        named = self.allowlists.get(name.value)
        if named is None:
            if self.allowlists:
                help = [f"[allowlists] has: {', '.join(sorted(self.allowlists))}"]
            else:
                line = f'{name.value} = "allow/{name.value}.txt"'
                help = [f"add it to portun.toml: a line `{line}` under `[allowlists]`"]
            self._report("E220", unknown_list(name.value), name.span, help)
        elif named.problem is not None:
            self._report("E221", invalid_list(named), name.span, list(named.help))

    def _filter_call(self, call: A.Call, mapping: dict[str, A.Expr]) -> None:
        """ADR-0079: how many options an untrusted list may name is written at the call,
        by name, so a reader sees how many requests or messages the line can cause."""
        limit = mapping.get("limit")
        if limit is None:
            return
        if len(call.args) > 2:
            span = limit.span
            line = self.source.of(span).line_text(span.line)
            text = line[span.col - 1 : span.end_col - 1] if span.end_line == span.line else "N"
            self._report(
                "E208", f"allowlist.filter() takes `limit` by keyword: limit={text}", limit.span
            )
            return
        value: object = limit
        if isinstance(limit, A.UnaryOp) and limit.op == "-":
            inner = limit.operand
            if isinstance(inner, A.Constant) and type(inner.value) in (int, float):
                value = A.Constant(span=limit.span, value=-inner.value)
        if isinstance(value, A.Constant) and not (type(value.value) is int and value.value >= 1):
            self._report("E208", FILTER_LIMIT, limit.span)

    def _script_call(self, call: A.Call, name: str, params: Sequence[tuple[str, bool]]) -> None:
        """``llm.script`` and ``human.script`` replace the model or the person with fixed
        answers. Outside a test that would let a program skip the model or a person (``E214``).
        Literal answers carry no label of their own, so the answer of a scripted model gets
        exactly the label a real model's answer would get (I4); a computed answer could
        launder the label of the data it was computed from (``E208``)."""
        if self._test_depth == 0:
            self._report(
                "E214",
                f"`{name}` can only be used in a test",
                call.func.span,
                help=['script the answers inside a `test "...":` block'],
            )
        if name == "extern.script":
            self._extern_script(call, params)
            return
        answers = self._arguments(call, name, params).get("answers")
        if answers is None:
            return
        if name == "human.script":
            if not isinstance(answers, A.ListExpr) or not all(
                _human_answer(elt) for elt in answers.elts
            ):
                self._report(
                    "E208",
                    "human.script() takes a list of booleans or literal index or value answers",
                    answers.span,
                )
        elif not (
            isinstance(answers, A.ListExpr)
            and all(_literal(elt, self.decls.records) for elt in answers.elts)
        ):
            self._report(
                "E208",
                "the answers to llm.script() must be a list of literal values",
                answers.span,
                help=['write each answer out, for example llm.script(["text", Record(field="x")])'],
            )

    def _extern_script(self, call: A.Call, params: Sequence[tuple[str, bool]]) -> None:
        """``extern.script(function, answers)`` (ADR-0080): the function is named, so the
        checker knows which calls take scripted answers, and the answers are literals, so
        an answer has the label of the declaration and nothing else (``E208``)."""
        mapping, error = match_call("extern.script", params, call)
        if error is not None:
            self._report("E208", error, call.span)
        function, answers = mapping.get("function"), mapping.get("answers")
        for arg in (*call.args, *(k.value for k in call.keywords)):
            if arg is not function:
                self._use(arg)
        if function is None:
            return
        info = None
        if isinstance(function, A.Name) and function.id not in self._rebound:
            info = self.decls.externs.get(function.id)
        if info is None:
            self._report(
                "E208",
                "the first argument of extern.script() is the name of a declared extern function",
                function.span,
            )
            return
        self.decls.scripted.setdefault(info.name, TOP)
        if info.returns is None or info.returns.name == "None":
            if answers is not None:
                self._report(
                    "E208",
                    f"{info.name}() returns nothing: write extern.script({info.name})",
                    answers.span,
                )
        elif answers is None:
            self._report(
                "E208",
                f"{info.name}() returns a value: give one answer for each call, "
                f"extern.script({info.name}, [...])",
                call.span,
            )
        elif not (
            isinstance(answers, A.ListExpr)
            and all(_literal(elt, self.decls.records) for elt in answers.elts)
        ):
            self._report(
                "E208",
                "the answers to extern.script() must be a list of literal values",
                answers.span,
                help=[f'write each answer out, for example extern.script({info.name}, ["text"])'],
            )

    def _unknown_namespace_function(self, node: A.Attribute, ns: str, attr: str) -> None:
        options = [
            f"{ns}.{name}"
            for name in NAMESPACE_FUNCTIONS[ns]
            if f"{ns}.{name}" not in TEST_FUNCTIONS
        ]
        if not options:  # `extern` only has what a test may call
            only = " and ".join(f"`{ns}.{name}`" for name in NAMESPACE_FUNCTIONS[ns])
            self._report(
                "E209",
                f"unknown function `{ns}.{attr}`",
                node.span,
                help=[f"the only function is {only}, in a test"],
            )
            return
        hint = suggest(f"{ns}.{attr}", options) or [
            "the functions are " + " and ".join(f"`{option}`" for option in options)
        ]
        self._report("E209", f"unknown function `{ns}.{attr}`", node.span, help=hint)


def _literal(expr: A.Expr, records: dict[str, RecordInfo]) -> bool:
    """A value written out in the program: constants, f-strings without fields, negative
    numbers, and lists, tuples, dicts and record constructors of literals."""
    match expr:
        case A.Constant(value=value):
            return value is not Ellipsis
        case A.FString(parts=parts):
            return all(isinstance(part, str) for part in parts)
        case A.UnaryOp(op="-" | "+", operand=A.Constant(value=value)):
            return type(value) in (int, float)
        case A.ListExpr(elts=elts) | A.TupleExpr(elts=elts):
            return all(_literal(elt, records) for elt in elts)
        case A.DictExpr(keys=keys, values=values):
            return all(_literal(item, records) for item in (*keys, *values))
        case A.Call(func=A.Name(id=name), args=[], keywords=keywords) if name in records:
            return all(_literal(keyword.value, records) for keyword in keywords)
    return False


def _wrong_human_literal(key: str, arg: A.Expr) -> bool:
    """Diagnose literal type errors without evaluating expressions (ADR-0102)."""
    if isinstance(arg, A.Constant):
        return (
            type(arg.value)
            is not {"options": list, "reason": str, "other": bool, "publish": bool}[key]
        )
    if isinstance(arg, A.ListExpr):
        return key != "options" or any(_wrong_human_literal("reason", item) for item in arg.elts)
    if isinstance(arg, A.FString):
        return key != "reason"
    return isinstance(arg, (A.DictExpr, A.TupleExpr, A.DictComp)) or (
        isinstance(arg, A.ListComp) and key != "options"
    )


def _human_answer(expr: A.Expr) -> bool:
    """Only literal answers can stand in for a person in a test (ADR-0103)."""
    match expr:
        case A.Constant(value=value):
            return type(value) is bool
        case A.DictExpr(keys=[A.Constant(value=key)], values=[A.Constant(value=value)]):
            return (key == "index" and type(value) is int) or (
                key == "value" and type(value) is str
            )
    return False


def _all_bindings(body: list[A.Stmt]) -> set[str]:
    """Every name bound anywhere in ``body``, including nested functions and parameters."""
    names: set[str] = set()
    for stmt in body:
        match stmt:
            case A.RecordDef() | A.ExternBlock():
                continue  # declarations, not bindings
            case A.FunctionDef(name=name, params=params, body=inner):
                names.add(name)
                names.update(p.name for p in params)
                names.update(_all_bindings(inner))
            case A.If(body=inner, orelse=orelse):
                names.update(_all_bindings(inner) | _all_bindings(orelse))
            case A.While(body=inner):
                names.update(_all_bindings(inner))
            case A.For(body=inner):
                names.update(bound_names([stmt]))
                names.update(_all_bindings(inner))
            case _:
                names.update(bound_names([stmt]))
    return names


def private_argument(param: ParamInfo, *, mcp: bool) -> tuple[str, list[str]]:
    """The label and the help of ``S021`` (ADR-0086): a private value for a parameter of a
    ``@read_only`` extern that does not accept one. The checker and the runtime both use it,
    so the two report the same text."""
    written = accepted = type_text(param.annotation)
    one: list[str] = []
    if param.annotation is not None and _qualifier(param.annotation, ("trusted",)):
        # A type takes one qualifier (E206): `private[...]` cannot go around `trusted[...]`.
        accepted = type_text(param.annotation.args[0])
        one = [
            "that replaces `trusted[...]`: a parameter takes one qualifier, so it then accepts "
            "untrusted values too"
        ]
    if not mcp:
        return (
            f"parameter `{param.name}: {written}` of a read-only Python extern "
            "cannot receive private data",
            [
                "if the service keeps the value private, declare "
                f"`{param.name}: private[{accepted}]`",
                *one,
            ],
        )
    return (
        f"parameter `{param.name}: {written}` of a read-only MCP tool cannot receive private data",
        [
            f"if the server keeps the value to itself, declare it `{param.name}: "
            f"private[{accepted}]`",
            *one,
            "if the tool sends its arguments on (a search, a web request), it is a sink: "
            "`@sink(external)`",
        ],
    )


def _qualifier(annotation: A.TypeExpr | None, names: tuple[str, ...]) -> str | None:
    if annotation is not None and annotation.name in names and len(annotation.args) == 1:
        return annotation.name
    return None


def children(expr: A.Expr) -> Iterator[A.Expr]:
    """The direct sub-expressions of ``expr``."""
    match expr:
        case A.Call(func=func, args=args, keywords=keywords):
            yield func
            yield from args
            for keyword in keywords:
                yield keyword.value
        case A.Attribute(value=value):
            yield value
        case A.Subscript(value=value, index=index):
            yield value
            yield index
        case A.Slice(lower=lower, upper=upper, step=step):
            yield from (part for part in (lower, upper, step) if part is not None)
        case A.BinOp(left=left, right=right):
            yield left
            yield right
        case A.UnaryOp(operand=operand):
            yield operand
        case A.BoolOp(values=values):
            yield from values
        case A.Compare(left=left, comparators=comparators):
            yield left
            yield from comparators
        case A.IfExp(test=test, body=body, orelse=orelse):
            yield test
            yield body
            yield orelse
        case A.ListExpr(elts=elts) | A.TupleExpr(elts=elts):
            yield from elts
        case A.DictExpr(keys=keys, values=values):
            yield from keys
            yield from values
        case A.FString(parts=parts):
            for part in parts:
                if isinstance(part, A.FormattedValue):
                    yield part.value
        case A.ListComp(elt=elt, generators=generators):
            yield from _clauses(generators)
            yield elt
        case A.DictComp(key=key, value=value, generators=generators):
            yield from _clauses(generators)
            yield key
            yield value


def _clauses(generators: list[A.Comprehension]) -> Iterator[A.Expr]:
    for gen in generators:
        yield gen.target
        yield gen.iter
        yield from gen.ifs


def unknown_value(name: str) -> str:
    """The message of ``E217``, and of the runtime when it meets the name on its own."""
    return f"'{name}' is not in [vars] of portun.toml"


def unknown_list(name: str) -> str:
    """The message of ``E220``, and of the runtime when it meets the name on its own."""
    return f"'{name}' is not in [allowlists] of portun.toml"


def invalid_list(named: NamedList) -> str:
    """The message of ``E221``, and of the runtime when it meets the list on its own."""
    return f"allowlist '{named.name}' is invalid: {named.problem}"


def check_declarations(
    module: A.Module,
    source: Source,
    variables: Mapping[str, object] | None = None,
    mcp_servers: Collection[str] | None = None,
    allowlists: Mapping[str, NamedList] | None = None,
) -> Declarations:
    """Collect the declarations of ``module`` and report ``E204``-``E213`` and ``E218``,
    ``E217`` when ``variables`` (``[vars]`` of ``portun.toml``) is given, ``E219`` when
    ``mcp_servers`` (the servers of ``[mcp]``) is, and ``E220`` and ``E221`` when
    ``allowlists`` (the lists of ``[allowlists]``, read) is."""
    decls = _DeclarationChecker(source, variables, mcp_servers, allowlists).run(module)
    decls.diagnostics.sort(key=lambda d: (d.span.line, d.span.col))
    return decls


def _literal_value(expr: A.Expr | None) -> object:
    """The value of a literal default (the parser allows nothing else), or None."""
    if isinstance(expr, A.UnaryOp) and isinstance(expr.operand, A.Constant):
        value = expr.operand.value
        if type(value) in (int, float):
            return -value
    if isinstance(expr, A.Constant):
        return expr.value
    return None
