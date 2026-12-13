"""Parser: structure, precedence and spans of the §4.1 core."""

from __future__ import annotations

from portun import ast as A
from portun.parser import parse
from portun.source import Source, Span


def parse_text(text: str) -> A.Module:
    return parse(Source(text, path="t.portun"))


def expr(text: str) -> A.Expr:
    (stmt,) = parse_text(f"__x = {text}\n").body
    assert isinstance(stmt, A.Assign)
    return stmt.value


def show(node: A.Expr) -> str:
    """Compact prefix notation for comparing expression trees."""
    match node:
        case A.Constant(value=v):
            return repr(v)
        case A.Name(id=i):
            return i
        case A.BinOp(left=l, op=o, right=r):
            return f"({o} {show(l)} {show(r)})"
        case A.UnaryOp(op=o, operand=x):
            return f"({o} {show(x)})"
        case A.BoolOp(op=o, values=vs):
            return f"({o} {' '.join(show(v) for v in vs)})"
        case A.Compare(left=l, ops=ops, comparators=cs):
            rest = " ".join(f"{o} {show(c)}" for o, c in zip(ops, cs, strict=True))
            return f"(cmp {show(l)} {rest})"
        case A.IfExp(test=t, body=b, orelse=e):
            return f"(if {show(t)} {show(b)} {show(e)})"
        case A.Call(func=f, args=args, keywords=kws):
            parts = [show(a) for a in args] + [f"{k.name}={show(k.value)}" for k in kws]
            return f"(call {show(f)} {' '.join(parts)})".replace(" )", ")")
        case A.Attribute(value=v, attr=a):
            return f"{show(v)}.{a}"
        case A.Subscript(value=v, index=i):
            return f"{show(v)}[{show(i)}]"
        case A.Slice(lower=lo, upper=up, step=st):
            return ":".join("" if p is None else show(p) for p in (lo, up, st))
        case A.TupleExpr(elts=es):
            return f"(tuple {' '.join(show(e) for e in es)})".replace(" )", ")")
        case A.ListExpr(elts=es):
            return f"[{', '.join(show(e) for e in es)}]"
        case A.DictExpr(keys=ks, values=vs):
            pairs = ", ".join(f"{show(k)}: {show(v)}" for k, v in zip(ks, vs, strict=True))
            return f"{{{pairs}}}"
    raise AssertionError(f"unexpected node {node!r}")


def test_arithmetic_precedence():
    assert show(expr("1 + 2 * 3 ** 2 - 4 / 5")) == "(- (+ 1 (* 2 (** 3 2))) (/ 4 5))"


def test_power_is_right_associative_and_binds_tighter_than_unary_minus():
    assert show(expr("-2 ** 3 ** 2")) == "(- (** 2 (** 3 2)))"


def test_floor_division_and_modulo_share_term_precedence():
    assert show(expr("a // b % c * d")) == "(* (% (// a b) c) d)"


def test_boolean_precedence():
    assert show(expr("a or b and not c == d")) == "(or a (and b (not (cmp c == d))))"


def test_chained_comparisons_and_two_word_operators():
    assert show(expr("a < b <= c")) == "(cmp a < b <= c)"
    assert show(expr("x not in ys")) == "(cmp x not in ys)"
    assert show(expr("x is not None")) == "(cmp x is not None)"


def test_conditional_expression():
    assert show(expr("a if c else b")) == "(if c a b)"


def test_postfix_calls_attributes_subscripts_and_slices():
    assert show(expr("obj.items[0].get('k', default=1)")) == "(call obj.items[0].get 'k' default=1)"
    assert show(expr("s[1:-1]")) == "s[1:(- 1):]"
    assert show(expr("s[::2]")) == "s[::2]"


def test_collection_displays_with_trailing_commas():
    assert show(expr("[1, 2,]")) == "[1, 2]"
    assert show(expr("{'a': 1, 'b': [2],}")) == "{'a': 1, 'b': [2]}"
    assert show(expr("(1, 'x')")) == "(tuple 1 'x')"
    assert show(expr("()")) == "(tuple)"
    assert show(expr("(1)")) == "1"


def test_adjacent_strings_are_concatenated():
    assert show(expr("'ab' \"cd\"")) == "'abcd'"


def test_fstring_fields_are_parsed_with_source_positions():
    value = expr('f"Hi {user.name}!"')
    assert isinstance(value, A.FString)
    hi, field, bang = value.parts
    assert (hi, bang) == ("Hi ", "!")
    assert isinstance(field, A.FormattedValue)
    assert show(field.value) == "user.name"
    assert field.value.span == Span(1, 13, 1, 22)


def test_if_elif_else_nests_elif_in_orelse():
    (stmt,) = parse_text("if a:\n    x = 1\nelif b:\n    x = 2\nelse:\n    x = 3\n").body
    assert isinstance(stmt, A.If)
    (inner,) = stmt.orelse
    assert isinstance(inner, A.If)
    assert show(inner.test) == "b"
    assert isinstance(inner.orelse[0], A.Assign)


def test_for_loop_with_tuple_target_and_loop_control():
    (stmt,) = parse_text(
        "for i, word in enumerate(words):\n    if i > 2:\n        break\n    continue\n"
    ).body
    assert isinstance(stmt, A.For)
    assert show(stmt.target) == "(tuple i word)"
    assert show(stmt.iter) == "(call enumerate words)"
    assert isinstance(stmt.body[1], A.Continue)


def test_function_definition_with_types_and_defaults():
    (fn,) = parse_text("def greet(name: str, times: int = 1) -> str:\n    return name\n").body
    assert isinstance(fn, A.FunctionDef)
    assert fn.name == "greet"
    assert [(p.name, p.annotation and p.annotation.name) for p in fn.params] == [
        ("name", "str"),
        ("times", "int"),
    ]
    assert fn.params[1].default is not None
    assert fn.returns is not None
    assert fn.returns.name == "str"
    assert isinstance(fn.body[0], A.Return)


def test_generic_type_annotations():
    (fn,) = parse_text("def f(xs: list[dest[str]]) -> None:\n    pass\n").body
    assert isinstance(fn, A.FunctionDef)
    ann = fn.params[0].annotation
    assert ann is not None
    assert (ann.name, ann.args[0].name, ann.args[0].args[0].name) == ("list", "dest", "str")


def test_single_line_suites_and_semicolons():
    body = parse_text("if x: y = 1; z = 2\nwhile c: c = c - 1\n").body
    assert isinstance(body[0], A.If)
    assert len(body[0].body) == 2
    assert isinstance(body[1], A.While)


def test_assignment_forms():
    chained, aug, unpack = parse_text("a = b = 0\ntotal += x * 2\nx, y = y, x\n").body
    assert isinstance(chained, A.Assign)
    assert [show(t) for t in chained.targets] == ["a", "b"]
    assert isinstance(aug, A.AugAssign)
    assert (aug.op, show(aug.value)) == ("+", "(* x 2)")
    assert isinstance(unpack, A.Assign)
    assert show(unpack.targets[0]) == "(tuple x y)"


def test_import_assert_pass_and_return_tuple():
    imp, check, fn = parse_text(
        "import math as m\nassert x > 0, 'positive'\ndef f():\n    pass\n    return 1, 2\n"
    ).body
    assert isinstance(imp, A.Import)
    assert (imp.module, imp.alias) == ("math", "m")
    assert isinstance(check, A.Assert)
    assert check.msg is not None
    assert isinstance(fn, A.FunctionDef)
    ret = fn.body[1]
    assert isinstance(ret, A.Return)
    assert ret.value is not None
    assert show(ret.value) == "(tuple 1 2)"


def test_statement_and_expression_spans():
    (stmt,) = parse_text("    \nsend(to, 'hi')\n").body
    assert stmt.span == Span(2, 1, 2, 15)
    assert isinstance(stmt, A.ExprStmt)
    call = stmt.value
    assert isinstance(call, A.Call)
    assert call.args[0].span == Span(2, 6, 2, 8)


def test_ellipsis_and_constants():
    assert show(expr("[True, False, None, ...]")) == "[True, False, None, Ellipsis]"
