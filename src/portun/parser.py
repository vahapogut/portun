"""Hand-written recursive-descent parser: tokens -> :mod:`portun.ast`.

The parser is hand-written (SPEC §10.5) so that every error can say exactly what is wrong and
how to fix it ("expected ':' after if condition"). It stops at the first syntax error.
Tokens are pulled lazily from the lexer, so errors are reported in source order.

Grammar: SPEC Appendix A plus the Python-compatible additions recorded in ADR-0014.
Expression precedence, lowest first: conditional expression, ``or``, ``and``, ``not``,
comparisons (``< > == >= <= != in not in is is not``), ``+ -``, ``* / // %``, unary ``- +``,
``**``, then calls, subscripts and attribute access.
"""

from __future__ import annotations

import dataclasses
import re
import sys
from collections.abc import Iterator
from typing import Final

from portun import ast as A
from portun.config import SERVER_NAME
from portun.diagnostics import Diagnostic
from portun.errors import PortunSyntaxError
from portun.lexer import KEYWORDS, FStringField, FStringText, Lexer, Token, TokenKind
from portun.source import Source, Span

T = TokenKind

_COMPARE_OPS = frozenset({"<", ">", "==", ">=", "<=", "!="})
_AUG_OPS = {"+=": "+", "-=": "-", "*=": "*", "/=": "/"}
_UNSUPPORTED_AUG = frozenset({"//=", "%=", "**=", "&=", "|=", "^=", ">>=", "<<="})
_UNSUPPORTED_BINARY = frozenset({"&", "|", "^", "<<", ">>", "@"})
_LAYOUT = frozenset({T.NEWLINE, T.INDENT, T.DEDENT, T.EOF})

MAX_NESTING: Final = 100
"""Deepest nesting of expressions (brackets, calls, unary operators, ``not``, ``**``,
conditional expressions) and, separately, of blocks. Deeper input is E111, never a Python
``RecursionError``."""

MAX_TREE_DEPTH: Final = 200
"""Deepest syntax tree a program may have. Long operator chains (``1 + 1 + ...``) nest without
brackets; every later stage walks the tree recursively, so its depth is bounded here once."""

_RECURSION_LIMIT: Final = 20_000
_CONSTANT_KEYWORDS: dict[str, A.ConstantValue] = {"True": True, "False": False, "None": None}
_EXPRESSION_KEYWORDS = frozenset({"True", "False", "None", "not", "lambda", "await", "yield"})

_TRY_HELP = "errors stop the program; check values before using them"
_SCOPE_HELP = "pass values as arguments and return the results"
_UNSUPPORTED_KEYWORDS: dict[str, tuple[str, str | None]] = {
    "class": ("classes are not supported in Portun", "use plain functions and dictionaries"),
    "try": ("`try` is not supported in Portun", _TRY_HELP),
    "except": ("`try` is not supported in Portun", _TRY_HELP),
    "finally": ("`try` is not supported in Portun", _TRY_HELP),
    "raise": (
        "`raise` is not supported in Portun",
        'use `assert condition, "message"` to stop with an error',
    ),
    "with": ("`with` is not supported in Portun", None),
    "async": ("`async` and `await` are not supported in Portun", None),
    "await": ("`async` and `await` are not supported in Portun", None),
    "lambda": ("`lambda` is not supported in Portun", "define a function with `def` instead"),
    "yield": ("generators (`yield`) are not supported in Portun", "build and return a list"),
    "global": ("`global` is not supported in Portun", _SCOPE_HELP),
    "nonlocal": ("`nonlocal` is not supported in Portun", _SCOPE_HELP),
    "del": ("`del` is not supported in Portun", "use `.pop()` to remove an item"),
    "from": ("`from ... import` is not supported in Portun", "use `import module as alias`"),
}
_GENERATOR = "generator expressions are not supported in Portun"
_GENERATOR_HELP = "use a list comprehension: [... for ...]"
_MODULE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*")
_DECLARATION_NAME_KINDS = frozenset({T.NAME, T.NUMBER, T.STRING, T.FSTRING})
_WORD_OPERATORS = frozenset({"in", "is", "and", "or", "not", "if", "else", "for"})


def is_literal_default(expr: A.Expr) -> bool:
    """A default an extern declaration may have: a constant, or a negative number. It is passed
    to Python as written, so it is trusted and public like any literal."""
    if isinstance(expr, A.UnaryOp) and expr.op == "-":
        expr = expr.operand
        return isinstance(expr, A.Constant) and type(expr.value) in (int, float)
    return isinstance(expr, A.Constant)


def describe(tok: Token) -> str:
    """Describe a token for an error message ("name 'x'", "end of line", "'+'")."""
    if tok.kind is T.NAME:
        return f"keyword '{tok.text}'" if tok.text in KEYWORDS else f"name '{tok.text}'"
    if tok.kind is T.OP:
        return f"'{tok.text}'"
    if tok.kind in (T.STRING, T.FSTRING):
        return "string"
    return {
        T.NUMBER: "number",
        T.NEWLINE: "end of line",
        T.INDENT: "indentation",
        T.DEDENT: "end of block",
        T.EOF: "end of file",
    }[tok.kind]


class Parser:
    """Parses one module (or one f-string field) from a token stream."""

    def __init__(self, source: Source, tokens: Iterator[Token], nesting: int = 0) -> None:
        self.source = source
        self._tokens = tokens
        self._buffer: list[Token] = []
        self._prev: Token | None = None
        self._last_real: Token | None = None
        self._loop_depth = 0
        self._function_depth = 0
        self._block_depth = 0
        self._uses_closed = False
        self._nesting = nesting
        self._blocks = 0

    def _nest(self, tok: Token) -> None:
        """Enter one level of expression nesting (undone by ``self._nesting -= 1``)."""
        self._nesting += 1
        if self._nesting > MAX_NESTING:
            raise self._error(
                "E111",
                f"expression is nested too deeply (more than {MAX_NESTING} levels)",
                tok.span,
                help=["store parts of it in variables first"],
            )

    # ------------------------------------------------------------------ token helpers

    def _peek(self, k: int = 0) -> Token:
        while len(self._buffer) <= k:
            if self._buffer and self._buffer[-1].kind is T.EOF:
                return self._buffer[-1]
            self._buffer.append(next(self._tokens))
        return self._buffer[k]

    def _advance(self) -> Token:
        tok = self._peek()
        if tok.kind is not T.EOF:
            self._buffer.pop(0)
        self._prev = tok
        if tok.kind not in _LAYOUT:
            self._last_real = tok
        return tok

    def _at_op(self, text: str, k: int = 0) -> bool:
        tok = self._peek(k)
        return tok.kind is T.OP and tok.text == text

    def _at_kw(self, word: str, k: int = 0) -> bool:
        tok = self._peek(k)
        return tok.kind is T.NAME and tok.text == word

    def _at_name(self, k: int = 0) -> bool:
        tok = self._peek(k)
        return tok.kind is T.NAME and tok.text not in KEYWORDS

    def _end(self) -> Span:
        """Span of the last real (non-layout) token consumed."""
        if self._last_real is None:
            return Span(1, 1, 1, 1)
        return self._last_real.span

    def _error(
        self,
        code: str,
        message: str,
        span: Span,
        *,
        label: str = "",
        help: list[str] | None = None,
    ) -> PortunSyntaxError:
        diag = Diagnostic(
            code=code,
            message=message,
            file=self.source.path,
            span=span,
            label=label,
            help=help or [],
        )
        return PortunSyntaxError(diag)

    def _unsupported(self, tok: Token) -> PortunSyntaxError:
        message, hint = _UNSUPPORTED_KEYWORDS[tok.text]
        return self._error("E113", message, tok.span, help=[hint] if hint else None)

    def _expect_name(self, message: str) -> Token:
        if not self._at_name():
            raise self._error("E110", message, self._peek().span)
        return self._advance()

    def _expect_op(self, text: str, message: str) -> Token:
        if not self._at_op(text):
            raise self._error("E110", message, self._peek().span)
        return self._advance()

    def _expect_colon(self, context: str) -> None:
        tok = self._peek()
        if tok.kind is T.OP and tok.text == ":":
            self._advance()
            return
        if tok.kind is T.OP and tok.text == "=":
            raise self._error(
                "E111",
                "'=' assigns a value; use '==' to compare",
                tok.span,
                help=["write '==' to compare two values"],
            )
        raise self._error(
            "E110",
            f"expected ':' {context}",
            self._end().end_point(),
            label="expected ':'",
            help=["add ':' at the end of the line"],
        )

    def _close(self, opener: Token, closer: str, message: str) -> Token:
        """Consume the bracket that closes ``opener``, with a helpful error otherwise."""
        tok = self._peek()
        if tok.kind is T.OP and tok.text == closer:
            return self._advance()
        if tok.kind is T.EOF or tok.span.line > self._end().end_line:
            raise self._error("E106", f"'{opener.text}' was never closed", opener.span)
        raise self._error("E110", message, tok.span)

    def _starts_expression(self) -> bool:
        tok = self._peek()
        if tok.kind in (T.NUMBER, T.STRING, T.FSTRING):
            return True
        if tok.kind is T.NAME:
            return tok.text not in KEYWORDS or tok.text in _EXPRESSION_KEYWORDS
        return tok.kind is T.OP and tok.text in ("(", "[", "{", "-", "+", "~", "...", "*")

    # ------------------------------------------------------------------ module and statements

    def parse_module(self) -> A.Module:
        body: list[A.Stmt] = []
        while self._peek().kind is not T.EOF:
            statements = self._statement()
            if not all(isinstance(stmt, A.Use) for stmt in statements):
                self._uses_closed = True
            body.extend(statements)
        end = self._peek().span
        return A.Module(span=Span(1, 1, end.end_line, end.end_col), body=body)

    def _statement(self) -> list[A.Stmt]:
        tok = self._peek()
        if tok.kind is T.INDENT:
            raise self._error("E105", "unexpected indent", tok.span)
        if tok.kind is T.NAME:
            word = tok.text
            if word == "if":
                return [self._if_statement("if")]
            if word == "while":
                return [self._while_statement()]
            if word == "for":
                return [self._for_statement()]
            if word == "def":
                return [self._function_def()]
            if word in ("record", "extern") and self._starts_declaration():
                if word == "record":
                    return [self._record_def()]
                return [self._extern_block()]
            if word == "test" and self._peek(1).kind is T.STRING:
                return [self._test_def()]
            if word == "use" and self._starts_use():
                return [self._use()]
        if tok.kind is T.OP and tok.text == "@":
            raise self._error(
                "E113", "decorators are only allowed inside `extern` blocks", tok.span
            )
        return self._simple_line()

    def _simple_line(self) -> list[A.Stmt]:
        statements = [self._small_statement()]
        while self._at_op(";"):
            self._advance()
            if self._peek().kind in (T.NEWLINE, T.EOF):
                break
            statements.append(self._small_statement())
        tok = self._peek()
        if tok.kind is T.NEWLINE:
            self._advance()
        elif tok.kind is not T.EOF:
            self._reject_unsupported_operator()
            raise self._error("E111", f"expected end of line, found {describe(tok)}", tok.span)
        return statements

    def _small_statement(self) -> A.Stmt:
        tok = self._peek()
        if tok.kind is T.NAME:
            word = tok.text
            if word == "pass":
                self._advance()
                return A.Pass(span=tok.span)
            if word in ("break", "continue"):
                self._advance()
                if self._loop_depth == 0:
                    raise self._error("E114", f"'{word}' outside loop", tok.span)
                return A.Break(span=tok.span) if word == "break" else A.Continue(span=tok.span)
            if word == "return":
                return self._return_statement()
            if word == "assert":
                self._advance()
                test = self._test()
                msg = None
                if self._at_op(","):
                    self._advance()
                    msg = self._test()
                return A.Assert(span=tok.span.to(self._end()), test=test, msg=msg)
            if word == "import":
                return self._import_statement()
            if word in _UNSUPPORTED_KEYWORDS:
                raise self._unsupported(tok)
            if word in ("else", "elif"):
                raise self._error("E111", f"'{word}' without a matching 'if'", tok.span)
            if word in ("if", "while", "for", "def"):
                raise self._error("E111", f"'{word}' must start a new line", tok.span)
        return self._expression_statement()

    def _return_statement(self) -> A.Return:
        tok = self._advance()
        if self._function_depth == 0:
            raise self._error("E114", "'return' outside function", tok.span)
        value = None
        if self._starts_expression():
            value = self._testlist()
        return A.Return(span=tok.span.to(self._end()), value=value)

    def _import_statement(self) -> A.Import:
        tok = self._advance()
        parts = [self._expect_name("expected module name after 'import'").text]
        while self._at_op("."):
            self._advance()
            parts.append(self._expect_name("expected a name after '.'").text)
        alias = None
        if self._at_kw("as"):
            self._advance()
            alias = self._expect_name("expected a name after 'as'").text
        if self._at_op(","):
            raise self._error("E113", "import one module per statement", self._peek().span)
        return A.Import(span=tok.span.to(self._end()), module=".".join(parts), alias=alias)

    def _expression_statement(self) -> A.Stmt:
        first = self._testlist()
        if self._at_op("="):
            items = [first]
            while self._at_op("="):
                self._advance()
                items.append(self._testlist())
            value = items.pop()
            for target in items:
                self._check_target(target)
            return A.Assign(span=first.span.to(self._end()), targets=items, value=value)
        tok = self._peek()
        if tok.kind is T.OP and tok.text in _AUG_OPS:
            self._check_aug_target(first)
            self._advance()
            value = self._testlist()
            return A.AugAssign(
                span=first.span.to(self._end()), target=first, op=_AUG_OPS[tok.text], value=value
            )
        if tok.kind is T.OP and tok.text in _UNSUPPORTED_AUG:
            op = tok.text[:-1]
            raise self._error(
                "E113",
                f"augmented assignment '{tok.text}' is not supported",
                tok.span,
                help=[f"write `x = x {op} value` instead"],
            )
        return A.ExprStmt(span=first.span, value=first)

    def _check_target(self, target: A.Expr) -> None:
        match target:
            case A.Name() | A.Attribute():
                return
            case A.Subscript(index=A.Slice()):
                raise self._error("E112", "cannot assign to a slice", target.span)
            case A.Subscript():
                return
            case A.TupleExpr(elts=elts) | A.ListExpr(elts=elts):
                for elt in elts:
                    self._check_target(elt)
                return
        raise self._error("E112", self._target_message(target), target.span)

    @staticmethod
    def _target_message(target: A.Expr) -> str:
        match target:
            case A.Call():
                return "cannot assign to a function call"
            case A.Constant(value=value) if value is None or isinstance(value, bool):
                return f"cannot assign to {value}"
            case A.Constant() | A.FString():
                return "cannot assign to a literal"
            case A.Compare():
                return "cannot assign to a comparison"
            case A.IfExp():
                return "cannot assign to a conditional expression"
            case A.DictExpr():
                return "cannot assign to a dict literal"
            case A.ListComp() | A.DictComp():
                return "cannot assign to a comprehension"
        return "cannot assign to an expression"

    def _check_aug_target(self, target: A.Expr) -> None:
        match target:
            case A.Subscript(index=A.Slice()):
                pass
            case A.Name() | A.Attribute() | A.Subscript():
                return
        raise self._error(
            "E112", "augmented assignment needs a name, an attribute or an index", target.span
        )

    # ------------------------------------------------------------------ compound statements

    def _suite(self, what: str, opener: Token) -> list[A.Stmt]:
        self._blocks += 1
        if self._blocks > MAX_NESTING:
            raise self._error(
                "E111",
                f"blocks are nested too deeply (more than {MAX_NESTING} levels)",
                opener.span,
                help=["move the inner code into a function"],
            )
        self._block_depth += 1
        try:
            return self._suite_body(what, opener)
        finally:
            self._block_depth -= 1
            self._blocks -= 1

    def _suite_body(self, what: str, opener: Token) -> list[A.Stmt]:
        if self._peek().kind is not T.NEWLINE:
            return self._simple_line()
        self._advance()
        tok = self._peek()
        if tok.kind is not T.INDENT:
            raise self._error(
                "E105",
                f"expected an indented block after {what} on line {opener.span.line}",
                tok.span,
            )
        self._advance()
        body: list[A.Stmt] = []
        while self._peek().kind not in (T.DEDENT, T.EOF):
            body.extend(self._statement())
        if self._peek().kind is T.DEDENT:
            self._advance()
        return body

    def _if_statement(self, keyword: str) -> A.If:
        kw = self._advance()
        test = self._test()
        self._expect_colon(f"after {keyword} condition")
        body = self._suite(f"'{keyword}' statement", kw)
        orelse: list[A.Stmt] = []
        if self._at_kw("elif"):
            orelse = [self._if_statement("elif")]
        elif self._at_kw("else"):
            else_tok = self._advance()
            self._expect_colon("after 'else'")
            orelse = self._suite("'else' statement", else_tok)
        return A.If(span=kw.span.to(self._end()), test=test, body=body, orelse=orelse)

    def _loop_body(self, what: str, opener: Token) -> list[A.Stmt]:
        self._loop_depth += 1
        try:
            body = self._suite(what, opener)
        finally:
            self._loop_depth -= 1
        if self._at_kw("else"):
            raise self._error(
                "E113", "'else' after a loop is not supported in Portun", self._peek().span
            )
        return body

    def _while_statement(self) -> A.While:
        kw = self._advance()
        test = self._test()
        self._expect_colon("after while condition")
        body = self._loop_body("'while' statement", kw)
        return A.While(span=kw.span.to(self._end()), test=test, body=body)

    def _for_statement(self) -> A.For:
        kw = self._advance()
        target = self._for_target()
        if not self._at_kw("in"):
            raise self._error("E110", "expected 'in' after for loop variable", self._peek().span)
        self._advance()
        iterable = self._testlist()
        self._expect_colon("after for loop header")
        body = self._loop_body("'for' statement", kw)
        return A.For(span=kw.span.to(self._end()), target=target, iter=iterable, body=body)

    def _for_target(self) -> A.Expr:
        first = self._arith()
        elts = [first]
        tuple_target = False
        while self._at_op(","):
            tuple_target = True
            self._advance()
            if self._at_kw("in"):
                break
            elts.append(self._arith())
        target = A.TupleExpr(span=first.span.to(self._end()), elts=elts) if tuple_target else first
        self._check_for_target(target)
        return target

    def _check_for_target(self, target: A.Expr) -> None:
        if isinstance(target, A.Name):
            return
        if isinstance(target, A.TupleExpr) and target.elts:
            for elt in target.elts:
                self._check_for_target(elt)
            return
        raise self._error(
            "E112", "a for loop variable must be a name or a tuple of names", target.span
        )

    def _function_def(self) -> A.FunctionDef:
        kw = self._advance()
        if not self._at_name():
            raise self._error("E110", "expected function name after 'def'", self._peek().span)
        name_tok = self._advance()
        opener = self._expect_op("(", "expected '(' after function name")
        params = self._parameters(opener)
        returns = None
        if self._at_op("->"):
            self._advance()
            returns = self._type()
        self._expect_colon("after function signature")
        saved_loop_depth = self._loop_depth
        self._loop_depth = 0
        self._function_depth += 1
        try:
            body = self._suite("function definition", kw)
        finally:
            self._function_depth -= 1
            self._loop_depth = saved_loop_depth
        return A.FunctionDef(
            span=kw.span.to(self._end()),
            name=name_tok.text,
            name_span=name_tok.span,
            params=params,
            returns=returns,
            body=body,
        )

    def _parameters(self, opener: Token) -> list[A.Param]:
        params: list[A.Param] = []
        seen_default = False
        while not self._at_op(")"):
            tok = self._peek()
            if tok.kind is T.OP and tok.text in ("*", "**", "/"):
                raise self._error(
                    "E113",
                    "`*args`, `**kwargs` and `/` parameters are not supported in Portun",
                    tok.span,
                )
            if not self._at_name():
                if tok.kind is T.EOF or tok.span.line > self._end().end_line:
                    raise self._error("E106", f"'{opener.text}' was never closed", opener.span)
                raise self._error("E110", "expected a parameter name", tok.span)
            name_tok = self._advance()
            if any(p.name == name_tok.text for p in params):
                raise self._error("E117", f"duplicate parameter '{name_tok.text}'", name_tok.span)
            annotation = None
            if self._at_op(":"):
                self._advance()
                annotation = self._type()
            default = None
            if self._at_op("="):
                self._advance()
                default = self._test()
            if default is None and seen_default:
                raise self._error(
                    "E117",
                    "parameter without a default follows a parameter with a default",
                    name_tok.span,
                )
            seen_default = seen_default or default is not None
            params.append(
                A.Param(
                    span=name_tok.span.to(self._end()),
                    name=name_tok.text,
                    annotation=annotation,
                    default=default,
                )
            )
            if not self._at_op(","):
                break
            self._advance()
        self._close(opener, ")", "expected ',' or ')' in parameter list")
        return params

    # ------------------------------------------------------------------ declarations (§4.2)

    def _starts_declaration(self) -> bool:
        """``record``/``extern`` are soft keywords: a declaration starts when a name follows."""
        nxt = self._peek(1)
        if nxt.kind not in _DECLARATION_NAME_KINDS:
            return False
        return nxt.kind is not T.NAME or nxt.text not in KEYWORDS

    def _open_declaration_block(self, what: str, opener: Token) -> None:
        tok = self._peek()
        if tok.kind is T.NEWLINE:
            self._advance()
            tok = self._peek()
        if tok.kind is not T.INDENT or self._prev is None or self._prev.kind is not T.NEWLINE:
            raise self._error(
                "E105",
                f"expected an indented block after {what} on line {opener.span.line}",
                tok.span,
            )
        self._advance()

    def _close_declaration_block(self) -> None:
        if self._peek().kind is T.DEDENT:
            self._advance()

    def _end_of_line(self, message: str | None = None) -> None:
        tok = self._peek()
        if tok.kind is T.NEWLINE:
            self._advance()
        elif tok.kind is not T.EOF:
            text = message or f"expected end of line, found {describe(tok)}"
            raise self._error("E111", text, tok.span)

    def _record_def(self) -> A.RecordDef:
        kw = self._advance()
        if self._block_depth:
            raise self._error("E114", "records can only be declared at the top level", kw.span)
        if not self._at_name():
            raise self._error("E110", "expected a record name after 'record'", self._peek().span)
        name_tok = self._advance()
        self._expect_colon("after record name")
        self._open_declaration_block("record", kw)
        fields: list[A.RecordField] = []
        while self._peek().kind not in (T.DEDENT, T.EOF):
            if not self._at_name():
                raise self._error(
                    "E111",
                    f"expected a field (`name: type`) in record '{name_tok.text}'",
                    self._peek().span,
                )
            field_tok = self._advance()
            self._expect_op(":", f"expected ':' and a type after field name '{field_tok.text}'")
            annotation = self._type()
            fields.append(
                A.RecordField(
                    span=field_tok.span.to(annotation.span),
                    name=field_tok.text,
                    annotation=annotation,
                )
            )
            self._end_of_line()
        self._close_declaration_block()
        return A.RecordDef(
            span=kw.span.to(self._end()),
            name=name_tok.text,
            name_span=name_tok.span,
            fields=fields,
        )

    def _test_def(self) -> A.TestDef:
        """``test "name":`` (a soft keyword: ``test`` followed by a string, which is never
        valid Python). Tests live at the top level only, like records and extern blocks."""
        kw = self._advance()
        if self._block_depth:
            raise self._error("E114", "tests can only be declared at the top level", kw.span)
        name_tok = self._advance()
        name = str(name_tok.value)
        if not name.strip():
            raise self._error("E111", "a test needs a name", name_tok.span)
        self._expect_colon("after test name")
        saved_loop_depth = self._loop_depth
        self._loop_depth = 0
        try:
            body = self._suite("test", kw)
        finally:
            self._loop_depth = saved_loop_depth
        return A.TestDef(
            span=kw.span.to(self._end()), name=name, name_span=name_tok.span, body=body
        )

    def _starts_use(self) -> bool:
        """``use`` is a name everywhere else. ``use "x"`` and ``use x`` are no expressions,
        so reading them as a statement changes no program that parsed before (ADR-0077)."""
        following = self._peek(1)
        if following.kind in (T.STRING, T.FSTRING):
            return True
        return following.kind is T.NAME and following.text not in _WORD_OPERATORS

    def _use(self) -> A.Use:
        kw = self._advance()
        if self._block_depth or self._uses_closed:
            raise self._error(
                "E114",
                "`use` lines stand at the top of a file, before every other statement",
                kw.span,
            )
        tok = self._advance()
        namespace: str | None = None
        if tok.kind is T.FSTRING:
            # The path is program text: nothing computed, so nothing a stranger can steer.
            raise self._error("E111", "the file to load must be one plain string", tok.span)
        if tok.kind is T.STRING:
            target, span = str(tok.value), tok.span
        elif tok.text not in ("std", "demo"):
            raise self._error(
                "E111",
                f"'{tok.text}' is not something `use` can load",
                tok.span,
                help=[
                    "definitions that ship with Portun: use std.<name> or use demo.<name>",
                    'a file of this project:              use "<file>.portun"',
                ],
            )
        else:
            namespace = tok.text
            if not self._at_op(".") or self._peek(1).kind is not T.NAME:
                raise self._error(
                    "E111", f"expected '.' and a name after '{tok.text}'", self._peek().span
                )
            self._advance()
            name = self._advance()
            target, span = name.text, tok.span.to(name.span)
        end = self._peek()
        if end.kind is T.NEWLINE:
            self._advance()
        elif end.kind is not T.EOF:
            raise self._error(
                "E111", "expected the end of the line after what `use` loads", end.span
            )
        return A.Use(span=kw.span.to(span), namespace=namespace, target=target, target_span=span)

    def _extern_block(self) -> A.ExternBlock:
        kw = self._advance()
        if self._block_depth:
            raise self._error(
                "E114", "extern blocks can only be declared at the top level", kw.span
            )
        if not self._at_kw("python") and not self._at_kw("mcp"):
            raise self._error(
                "E111",
                "only `extern python` and `extern mcp` blocks are supported",
                self._peek().span,
            )
        kind = self._advance().text
        tok = self._peek()
        if tok.kind is not T.STRING:
            what = "Python module name" if kind == "python" else "MCP server name"
            raise self._error(
                "E111", f"expected the {what} as a string after `extern {kind}`", tok.span
            )
        self._advance()
        module = str(tok.value)
        if kind == "python" and not _MODULE_NAME.fullmatch(module):
            raise self._error("E111", f"invalid Python module name '{module}'", tok.span)
        if kind == "mcp" and not SERVER_NAME.fullmatch(module):
            raise self._error(
                "E111",
                f"invalid MCP server name '{module}'",
                tok.span,
                help=[
                    "a server name is letters, digits, `_` and `-`, starting with a letter, "
                    "as in [mcp.<name>] of portun.toml"
                ],
            )
        self._expect_colon("after extern module name")
        self._open_declaration_block("extern", kw)
        functions: list[A.ExternFunc] = []
        while self._peek().kind not in (T.DEDENT, T.EOF):
            functions.append(self._extern_function())
        self._close_declaration_block()
        return A.ExternBlock(
            span=kw.span.to(self._end()),
            module=module,
            module_span=tok.span,
            functions=functions,
            kind=kind,
        )

    def _extern_function(self) -> A.ExternFunc:
        decorators: list[A.Decorator] = []
        while self._at_op("@"):
            decorators.append(self._decorator())
        if not self._at_kw("def"):
            message = (
                "expected 'def' after a decorator"
                if decorators
                else "only function signatures are allowed in an extern block"
            )
            raise self._error("E111", message, self._peek().span)
        def_tok = self._advance()
        if not self._at_name():
            raise self._error("E110", "expected function name after 'def'", self._peek().span)
        name_tok = self._advance()
        opener = self._expect_op("(", "expected '(' after function name")
        params = self._parameters(opener)
        for param in params:
            if param.default is not None and not is_literal_default(param.default):
                raise self._error(
                    "E113",
                    "a default in an extern declaration must be a literal value",
                    param.default.span,
                    help=["the value written here is passed when a call leaves the argument out"],
                )
        returns = None
        if self._at_op("->"):
            self._advance()
            returns = self._type()
        if self._at_op(":"):
            raise self._error(
                "E111", "an extern function has no body; remove the ':'", self._peek().span
            )
        start = decorators[0].span if decorators else def_tok.span
        span = start.to(self._end())
        self._end_of_line()
        return A.ExternFunc(
            span=span,
            name=name_tok.text,
            name_span=name_tok.span,
            decorators=decorators,
            params=params,
            returns=returns,
        )

    def _decorator(self) -> A.Decorator:
        at = self._advance()
        if not self._at_name():
            raise self._error("E110", "expected a decorator name after '@'", self._peek().span)
        name_tok = self._advance()
        args: list[A.Expr] = []
        keywords: list[A.Keyword] = []
        if self._at_op("("):
            call = self._call(A.Name(span=name_tok.span, id=name_tok.text))
            args, keywords = call.args, call.keywords
        span = at.span.to(self._end())
        self._end_of_line("expected end of line after a decorator")
        return A.Decorator(
            span=span, name=name_tok.text, name_span=name_tok.span, args=args, keywords=keywords
        )

    def _type(self) -> A.TypeExpr:
        tok = self._peek()
        if tok.kind is not T.NAME or (tok.text in KEYWORDS and tok.text != "None"):
            raise self._error("E110", "expected a type name", tok.span)
        self._advance()
        args: list[A.TypeExpr] = []
        if self._at_op("["):
            opener = self._advance()
            args.append(self._type())
            while self._at_op(","):
                self._advance()
                args.append(self._type())
            self._close(opener, "]", "expected ',' or ']' in type arguments")
        if self._at_op("|"):
            raise self._error(
                "E113", "union types (`A | B`) are not supported in Portun", self._peek().span
            )
        return A.TypeExpr(span=tok.span.to(self._end()), name=tok.text, args=args)

    # ------------------------------------------------------------------ expressions

    def _testlist(self) -> A.Expr:
        first = self._test()
        if not self._at_op(","):
            return first
        elts = [first]
        while self._at_op(","):
            self._advance()
            if not self._starts_expression():
                break
            elts.append(self._test())
        return A.TupleExpr(span=first.span.to(self._end()), elts=elts)

    def _test(self) -> A.Expr:
        self._nest(self._peek())
        try:
            return self._conditional()
        finally:
            self._nesting -= 1

    def _conditional(self) -> A.Expr:
        body = self._or_test()
        if self._at_kw("if"):
            self._advance()
            test = self._or_test()
            if not self._at_kw("else"):
                raise self._error(
                    "E110", "expected 'else' in conditional expression", self._peek().span
                )
            self._advance()
            orelse = self._test()
            return A.IfExp(span=body.span.to(orelse.span), test=test, body=body, orelse=orelse)
        if self._at_op(":="):
            raise self._error(
                "E113", "the ':=' operator is not supported in Portun", self._peek().span
            )
        return body

    def _or_test(self) -> A.Expr:
        values = [self._and_test()]
        while self._at_kw("or"):
            self._advance()
            values.append(self._and_test())
        if len(values) == 1:
            return values[0]
        return A.BoolOp(span=values[0].span.to(values[-1].span), op="or", values=values)

    def _and_test(self) -> A.Expr:
        values = [self._not_test()]
        while self._at_kw("and"):
            self._advance()
            values.append(self._not_test())
        if len(values) == 1:
            return values[0]
        return A.BoolOp(span=values[0].span.to(values[-1].span), op="and", values=values)

    def _not_test(self) -> A.Expr:
        if self._at_kw("not"):
            tok = self._advance()
            self._nest(self._peek())
            try:
                operand = self._not_test()
            finally:
                self._nesting -= 1
            return A.UnaryOp(span=tok.span.to(operand.span), op="not", operand=operand)
        return self._comparison()

    def _comparison(self) -> A.Expr:
        left = self._arith()
        ops: list[str] = []
        comparators: list[A.Expr] = []
        while True:
            tok = self._peek()
            if tok.kind is T.OP and tok.text in _COMPARE_OPS:
                self._advance()
                op = tok.text
            elif self._at_kw("in"):
                self._advance()
                op = "in"
            elif self._at_kw("not") and self._at_kw("in", 1):
                self._advance()
                self._advance()
                op = "not in"
            elif self._at_kw("is"):
                self._advance()
                op = "is"
                if self._at_kw("not"):
                    self._advance()
                    op = "is not"
            else:
                break
            ops.append(op)
            comparators.append(self._arith())
        self._reject_unsupported_operator()
        if not ops:
            return left
        return A.Compare(
            span=left.span.to(comparators[-1].span), left=left, ops=ops, comparators=comparators
        )

    def _reject_unsupported_operator(self) -> None:
        tok = self._peek()
        if tok.kind is T.OP and tok.text in _UNSUPPORTED_BINARY:
            raise self._error(
                "E113", f"the '{tok.text}' operator is not supported in Portun", tok.span
            )

    def _arith(self) -> A.Expr:
        left = self._term()
        while self._peek().kind is T.OP and self._peek().text in ("+", "-"):
            op = self._advance().text
            right = self._term()
            left = A.BinOp(span=left.span.to(right.span), left=left, op=op, right=right)
        return left

    def _term(self) -> A.Expr:
        left = self._factor()
        while self._peek().kind is T.OP and self._peek().text in ("*", "/", "//", "%"):
            op = self._advance().text
            right = self._factor()
            left = A.BinOp(span=left.span.to(right.span), left=left, op=op, right=right)
        return left

    def _factor(self) -> A.Expr:
        tok = self._peek()
        if tok.kind is T.OP and tok.text in ("-", "+"):
            self._advance()
            self._nest(self._peek())
            try:
                operand = self._factor()
            finally:
                self._nesting -= 1
            return A.UnaryOp(span=tok.span.to(operand.span), op=tok.text, operand=operand)
        if tok.kind is T.OP and tok.text == "~":
            raise self._error("E113", "the '~' operator is not supported in Portun", tok.span)
        return self._power()

    def _power(self) -> A.Expr:
        base = self._postfix()
        if self._at_op("**"):
            self._advance()
            self._nest(self._peek())
            try:
                exponent = self._factor()
            finally:
                self._nesting -= 1
            return A.BinOp(span=base.span.to(exponent.span), left=base, op="**", right=exponent)
        return base

    def _postfix(self) -> A.Expr:
        expr = self._atom()
        while True:
            if self._at_op("("):
                expr = self._call(expr)
            elif self._at_op("["):
                expr = self._subscript(expr)
            elif self._at_op("."):
                self._advance()
                name = self._expect_name("expected an attribute name after '.'")
                expr = A.Attribute(
                    span=expr.span.to(name.span), value=expr, attr=name.text, attr_span=name.span
                )
            else:
                return expr

    def _call(self, func: A.Expr) -> A.Call:
        opener = self._advance()
        args: list[A.Expr] = []
        keywords: list[A.Keyword] = []
        while not self._at_op(")"):
            tok = self._peek()
            if tok.kind is T.OP and tok.text in ("*", "**"):
                raise self._error(
                    "E113", "argument unpacking with `*` and `**` is not supported", tok.span
                )
            if self._at_name() and self._at_op("=", 1):
                name_tok = self._advance()
                self._advance()
                if any(k.name == name_tok.text for k in keywords):
                    raise self._error(
                        "E116", f"keyword argument repeated: '{name_tok.text}'", name_tok.span
                    )
                value = self._test()
                keywords.append(
                    A.Keyword(span=name_tok.span.to(value.span), name=name_tok.text, value=value)
                )
            else:
                arg = self._test()
                if self._at_kw("for"):
                    raise self._generator_error()
                if keywords:
                    raise self._error(
                        "E116", "positional argument follows keyword argument", arg.span
                    )
                args.append(arg)
            if not self._at_op(","):
                break
            self._advance()
        closer = self._close(opener, ")", "expected ',' or ')' in argument list")
        return A.Call(span=func.span.to(closer.span), func=func, args=args, keywords=keywords)

    def _subscript(self, value: A.Expr) -> A.Subscript:
        opener = self._advance()
        index = self._subscript_index()
        closer = self._close(opener, "]", "expected ']' after index")
        return A.Subscript(span=value.span.to(closer.span), value=value, index=index)

    def _subscript_index(self) -> A.Expr:
        start = self._peek().span
        lower = None
        if not self._at_op(":"):
            lower = self._test()
            if self._at_op(","):
                elts = [lower]
                while self._at_op(","):
                    self._advance()
                    if self._at_op("]"):
                        break
                    elts.append(self._test())
                return A.TupleExpr(span=lower.span.to(self._end()), elts=elts)
            if not self._at_op(":"):
                return lower
        self._advance()
        upper = None if self._at_op("]") or self._at_op(":") else self._test()
        step = None
        if self._at_op(":"):
            self._advance()
            step = None if self._at_op("]") else self._test()
        return A.Slice(span=start.to(self._end()), lower=lower, upper=upper, step=step)

    def _atom(self) -> A.Expr:
        tok = self._peek()
        if tok.kind is T.NUMBER:
            self._advance()
            return A.Constant(span=tok.span, value=tok.value)  # type: ignore[arg-type]
        if tok.kind in (T.STRING, T.FSTRING):
            return self._strings()
        if tok.kind is T.NAME:
            if tok.text in _CONSTANT_KEYWORDS:
                self._advance()
                return A.Constant(span=tok.span, value=_CONSTANT_KEYWORDS[tok.text])
            if tok.text in _UNSUPPORTED_KEYWORDS:
                raise self._unsupported(tok)
            if tok.text not in KEYWORDS:
                self._advance()
                return A.Name(span=tok.span, id=tok.text)
        if tok.kind is T.OP:
            if tok.text == "(":
                return self._parenthesized()
            if tok.text == "[":
                return self._list_display()
            if tok.text == "{":
                return self._dict_display()
            if tok.text == "...":
                self._advance()
                return A.Constant(span=tok.span, value=...)
            if tok.text in ("*", "**"):
                raise self._error("E113", "unpacking with `*` is not supported", tok.span)
        raise self._expected_expression(tok)

    def _expected_expression(self, tok: Token) -> PortunSyntaxError:
        prev = self._prev
        after_operator = prev is not None and prev.kind is T.OP and prev.text not in ")]}"
        after_keyword = prev is not None and prev.kind is T.NAME and prev.text in KEYWORDS
        if prev is not None and (after_operator or after_keyword):
            message = f"expected an expression after '{prev.text}'"
        else:
            message = f"expected an expression, found {describe(tok)}"
        return self._error("E111", message, tok.span)

    def _strings(self) -> A.Expr:
        first = self._peek()
        parts: list[str | A.FormattedValue] = []
        is_fstring = False
        while self._peek().kind in (T.STRING, T.FSTRING):
            tok = self._advance()
            if tok.kind is T.STRING:
                parts.append(str(tok.value))
                continue
            is_fstring = True
            for part in tok.value:  # type: ignore[attr-defined]
                if isinstance(part, FStringText):
                    parts.append(part.text)
                else:
                    parts.append(self._fstring_field(part))
        span = first.span.to(self._end())
        if not is_fstring:
            return A.Constant(span=span, value="".join(str(p) for p in parts))
        merged: list[str | A.FormattedValue] = []
        for part in parts:
            if isinstance(part, str) and merged and isinstance(merged[-1], str):
                merged[-1] += part
            else:
                merged.append(part)
        return A.FString(span=span, parts=merged)

    def _fstring_field(self, field: FStringField) -> A.FormattedValue:
        lexer = Lexer(
            self.source,
            text=field.source,
            base_line=field.line,
            base_col=field.col,
            expression_mode=True,
        )
        sub = Parser(self.source, lexer.tokens(), nesting=self._nesting)
        value = sub._testlist()
        tok = sub._peek()
        if tok.kind is not T.EOF:
            raise self._error(
                "E115", f"f-string: unexpected {describe(tok)} in expression", tok.span
            )
        return A.FormattedValue(
            span=field.span, value=value, conversion=field.conversion, spec=field.spec
        )

    def _parenthesized(self) -> A.Expr:
        opener = self._advance()
        if self._at_op(")"):
            closer = self._advance()
            return A.TupleExpr(span=opener.span.to(closer.span), elts=[])
        first = self._test()
        if self._at_kw("for"):
            raise self._generator_error()
        if not self._at_op(","):
            closer = self._close(opener, ")", "expected ')'")
            first.span = opener.span.to(closer.span)  # carets include the parentheses
            return first
        elts = [first]
        while self._at_op(","):
            self._advance()
            if self._at_op(")"):
                break
            elts.append(self._test())
        closer = self._close(opener, ")", "expected ',' or ')' in tuple")
        return A.TupleExpr(span=opener.span.to(closer.span), elts=elts)

    def _generator_error(self) -> PortunSyntaxError:
        return self._error("E113", _GENERATOR, self._peek().span, help=[_GENERATOR_HELP])

    def _comprehension_clauses(self) -> list[A.Comprehension]:
        """``for target in iter if cond ...`` clauses, as many as follow (ADR-0062).

        As in Python, an iterable or a filter is an ``or_test``: a conditional expression
        there needs parentheses, so ``if`` always starts the next filter."""
        generators: list[A.Comprehension] = []
        while self._at_kw("for"):
            kw = self._advance()
            target = self._for_target()
            if not self._at_kw("in"):
                raise self._error(
                    "E110", "expected 'in' after for loop variable", self._peek().span
                )
            self._advance()
            iterable = self._or_test()
            ifs: list[A.Expr] = []
            while self._at_kw("if"):
                self._advance()
                ifs.append(self._or_test())
            end = ifs[-1].span if ifs else iterable.span
            generators.append(
                A.Comprehension(span=kw.span.to(end), target=target, iter=iterable, ifs=ifs)
            )
        return generators

    def _list_display(self) -> A.ListExpr | A.ListComp:
        opener = self._advance()
        elts: list[A.Expr] = []
        while not self._at_op("]"):
            elt = self._test()
            if self._at_kw("for"):
                if elts:
                    raise self._error(
                        "E111", "a tuple before 'for' needs parentheses", elts[0].span.to(elt.span)
                    )
                generators = self._comprehension_clauses()
                closer = self._close(opener, "]", "expected ']' after comprehension")
                return A.ListComp(span=opener.span.to(closer.span), elt=elt, generators=generators)
            elts.append(elt)
            if not self._at_op(","):
                break
            self._advance()
        closer = self._close(opener, "]", "expected ',' or ']' in list")
        return A.ListExpr(span=opener.span.to(closer.span), elts=elts)

    def _dict_display(self) -> A.DictExpr | A.DictComp:
        opener = self._advance()
        keys: list[A.Expr] = []
        values: list[A.Expr] = []
        while not self._at_op("}"):
            if self._at_op("**"):
                raise self._error(
                    "E113", "dict unpacking with `**` is not supported", self._peek().span
                )
            key = self._test()
            if not self._at_op(":"):
                if self._at_kw("for"):
                    raise self._error(
                        "E113",
                        "set comprehensions are not supported in Portun",
                        self._peek().span,
                        help=["use a list comprehension, or a dict comprehension"],
                    )
                raise self._error(
                    "E113",
                    "set literals are not supported in Portun",
                    opener.span,
                    help=["use a list, or a dict with values"],
                )
            self._advance()
            value = self._test()
            if self._at_kw("for"):
                if keys:
                    raise self._error(
                        "E111",
                        "only one key: value pair can come before 'for'",
                        keys[0].span.to(value.span),
                    )
                generators = self._comprehension_clauses()
                closer = self._close(opener, "}", "expected '}' after comprehension")
                return A.DictComp(
                    span=opener.span.to(closer.span), key=key, value=value, generators=generators
                )
            keys.append(key)
            values.append(value)
            if not self._at_op(","):
                break
            self._advance()
        closer = self._close(opener, "}", "expected ',' or '}' in dictionary")
        return A.DictExpr(span=opener.span.to(closer.span), keys=keys, values=values)


def parse(source: Source) -> A.Module:
    """Parse a whole source file into a module (raises :class:`PortunSyntaxError`)."""
    limit = sys.getrecursionlimit()
    # Nesting is bounded (MAX_NESTING), but each level takes about a dozen Python frames.
    sys.setrecursionlimit(max(limit, _RECURSION_LIMIT))
    try:
        module = Parser(source, Lexer(source).tokens()).parse_module()
    finally:
        sys.setrecursionlimit(limit)
    _check_tree_depth(module, source)
    return module


def _check_tree_depth(module: A.Module, source: Source) -> None:
    """E111 for a tree deeper than MAX_TREE_DEPTH, found without recursion."""
    stack: list[tuple[A.Node, int]] = [(module, 1)]
    while stack:
        node, depth = stack.pop()
        if depth > MAX_TREE_DEPTH:
            diag = Diagnostic(
                code="E111",
                message=f"the program is nested too deeply (more than {MAX_TREE_DEPTH} levels)",
                file=source.path,
                span=node.span,
                help=["split long expressions into several assignments"],
            )
            raise PortunSyntaxError(diag)
        for child in _children(node):
            stack.append((child, depth + 1))


_FIELDS: dict[type, tuple[str, ...]] = {}


def _children(node: A.Node) -> Iterator[A.Node]:
    kind = type(node)
    names = _FIELDS.get(kind)
    if names is None:
        names = _FIELDS[kind] = tuple(f.name for f in dataclasses.fields(node))
    for name in names:
        value = getattr(node, name)
        if isinstance(value, A.Node):
            yield value
        elif isinstance(value, list):
            yield from (item for item in value if isinstance(item, A.Node))
