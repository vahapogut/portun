# Portun language reference

This page describes the language as it is implemented in this version: the syntax, the values,
the built-ins, the label rules, the configuration file, the command line and the diagnostics.
Every code block on this page is run or checked by the test suite (`tests/docs/`).

## 1. Overview

Portun is a small language for the part of an AI agent that reads untrusted text and takes
actions. It reads like Python and calls Python libraries through declarations, but it leaves
much of Python out: classes, exceptions, `async`, `lambda` and the other keywords that
[Names and keywords](#names-and-keywords) lists as reserved are errors. Every value carries a
label (trusted or untrusted, public or private).
Effects are declared as `extern python` functions with `@source` and `@sink` decorators, a static
checker rejects programs in which untrusted data could steer a sensitive action, and the runtime
enforces the same rules again. Code written with what Portun has mostly behaves as it does in
Python; the main difference is that lists and dicts are copied, never shared
([value semantics](value-semantics.md)). [`why.md`](why.md) explains the motivation and
[`threat-model.md`](threat-model.md) the security model.

## 2. Lexical structure

### Source files

A program is a UTF-8 text file with the extension `.portun`. A leading byte-order mark is
ignored, and `\r\n` and `\r` line endings are read as `\n`. Positions in diagnostics are
1-based lines and columns, counted in Unicode code points.

### Comments, lines and indentation

- `#` starts a comment that runs to the end of the line.
- A logical line ends at a newline, except inside `()`, `[]` or `{}`, or after a `\` at the end
  of a line. `;` separates simple statements on one line.
- Blocks are indented with spaces. An increase in indentation produces an `INDENT` token, a
  decrease one `DEDENT` per level closed. A tab in indentation, an unindent that matches no
  outer level, or an unexpected indent is `E105`.
- A compound statement may put a simple-statement line after its colon:
  `if done: print("ok"); count += 1`.

### Names and keywords

A name starts with a letter (any Unicode letter) or `_`, followed by letters, digits or `_`.
Names are case-sensitive. Python's hard keywords cannot be used as names:

| Keywords | Status |
|---|---|
| `False` `None` `True` `and` `as` `assert` `break` `continue` `def` `elif` `else` `for` `if` `import` `in` `is` `not` `or` `pass` `return` `while` | supported |
| `async` `await` `class` `del` `except` `finally` `from` `global` `lambda` `nonlocal` `raise` `try` `with` `yield` | reserved; using one is `E113` |

`record`, `extern` and `test` are **soft keywords**: they start a declaration only at the start
of a statement, `record` and `extern` when a name follows, `test` when a string follows.
Elsewhere `record` and `test` are ordinary names, and so is `python`; `extern` is the name
of a built-in namespace (`extern.script`, section 7) and cannot be assigned. `use` starts a `use` line when a
string or a name follows it at the start of a statement; elsewhere it is an ordinary name.

### Literals

| Literal | Forms | Notes |
|---|---|---|
| integer | `42`, `1_000`, `0x1F`, `0o17`, `0b101` | arbitrary precision; leading zeros (`012`) are `E104` |
| float | `3.14`, `.5`, `1.`, `1e3`, `2.5E-3` | complex literals (`1j`) are `E104` |
| string | `'...'`, `"..."`, `'''...'''`, `"""..."""` | prefixes `r`, `u`, `f`, `rf`, `fr` (any case) |
| f-string | `f"total: {n:.2f}"` | see below |
| constants | `True`, `False`, `None`, `...` | `...` is the Ellipsis value |

Bytes literals (`b"..."`) are `E113`. Adjacent string literals are joined into one, also when
some are f-strings. A string that is not closed is `E102`.

Escapes in strings that are not raw: `\\`, `\'`, `\"`, `\n`, `\t`, `\r`, `\a`, `\b`, `\f`, `\v`,
`\ooo` (octal, up to three digits), `\xhh`, `\uhhhh`, `\Uhhhhhhhh`, `\N{name}`, and a backslash
before a newline (the newline is dropped). Any other escape is `E103`. In a raw string a
backslash is kept as written.

```portun
print("tab:\t|", r"raw:\t|", "\u00e9\x41\N{LATIN SMALL LETTER C}")
print("con" "cat" f"{1 + 1}")
print("""two
lines""")
```

```output
tab:	| raw:\t| éAc
concat2
two
lines
```

**f-strings.** A field is `{expression}`, optionally followed by a conversion `!s` or `!r` and a
format spec after `:`. `{{` and `}}` stand for literal braces. These forms are `E115`: an empty
field, a single `}`, the `=` specifier (`{x=}`), the `!a` conversion, a field inside a format
spec (`{x:>{width}}`), and a string inside a field that uses the f-string's own quote character
(use the other quote). A format spec applies only to `int`, `float` and `str` values (`R303`
otherwise); an invalid spec is `R309`.

```portun
name = "Ada"
price = 3.14159
items = ["tea", "cake"]
print(f"{name!r} owes {price:.2f} for {len(items)} items: {', '.join(items)}")
print(f"{{braces}} {name:>6}|")
```

```output
'Ada' owes 3.14 for 2 items: tea, cake
{braces}    Ada|
```

### Operators and delimiters

| Kind | Tokens |
|---|---|
| arithmetic | `+` `-` `*` `/` `//` `%` `**` |
| comparison | `==` `!=` `<` `<=` `>` `>=` `in` `not in` `is` `is not` |
| boolean | `and` `or` `not` |
| assignment | `=` `+=` `-=` `*=` `/=` |
| delimiters | `(` `)` `[` `]` `{` `}` `,` `:` `.` `;` `->` `@` (decorators, only in `extern` blocks) |

Not supported (`E113`): the bitwise operators `&` `|` `^` `~` `<<` `>>`, the `@` operator, `:=`,
and the augmented assignments `//=` `%=` `**=` `&=` `|=` `^=` `<<=` `>>=`. Unbalanced brackets
are `E106`; a character that starts no token is `E101`.

## 3. Statements

### Simple statements

| Statement | Rules |
|---|---|
| expression | any expression; its value is discarded |
| `target = value` | targets: a name, `obj.field`, `container[index]`, or a tuple or list of targets (unpacking). `a = b = value` assigns to several targets. Slices (`xs[1:2] = ...`) and other targets are `E112`; `*` unpacking is `E113`; annotated assignment (`x: int = 1`) is `E111`. Unpacking needs exactly as many items as targets (`R309`). |
| `target += value` | also `-=`, `*=`, `/=`; the target is a name, an attribute or an index |
| `pass` | does nothing |
| `break`, `continue` | only inside a loop (`E114`) |
| `return [value]` | only inside a function (`E114`); `return a, b` returns a tuple; without a value, or at the end of the body, the function returns `None` |
| `assert test[, message]` | if `test` is false, the program stops with `R307` (`assertion failed: message`). The message is evaluated only then. Sink calls that come later depend on `test` ([Implicit flows and control](#implicit-flows-and-control)). |
| `import module [as alias]` | see [The Python bridge](#9-the-python-bridge) |

Every assignment stores a copy of the value ([value semantics](#value-semantics)).

### Compound statements

- `if test:` with any number of `elif test:` and an optional `else:`.
- `while test:` runs while `test` is true. `else` after a loop is `E113`.
- `for target in iterable:` where `target` is a name or a tuple of names (`for i, x in ...`,
  parentheses allowed). It iterates over a list, tuple, str, range, dict (its keys) or a Python
  iterable. The loop goes over a snapshot taken when it starts, and the loop variable is a copy
  of the item.

```portun
total = 0
for i, n in enumerate([3, -1, 0]):
    if n < 0:
        continue
    total += n
    print(i, n)

count = 0
while count < 10:
    count += 1
    if count == 3:
        break
print(total, count)
```

```output
0 3
2 0
3 3
```

### Function definitions

```text
def name(param, param: type, param = default, param: type = default) -> type:
    body
```

- Parameters may have a type annotation and a default value. A parameter without a default
  after one with a default, or a repeated parameter name, is `E117`. `*args`, `**kwargs` and `/`
  are `E113`.
- A default is evaluated once, when the `def` runs; each call gets a fresh copy of it.
- Arguments are bound like Python: positional first, then keywords. A positional argument after
  a keyword argument, or a repeated keyword, is `E116`. Wrong arguments in a call of a `def`
  function are `R311` at run time.
- Functions are values: they can be stored, passed and returned, and nested functions close over
  the variables around them. A function may read the variables of enclosing scopes but not
  modify them (`E202`).
- Type annotations are not checked at run time, except `trusted[T]` (see [Labels](#8-labels)).
- Calls nest at most 500 deep (`R308`).

```portun
def greet(name, greeting="Hello"):
    return f"{greeting}, {name}!"

def shout(text):
    return text.upper()

def apply(function, value):
    return function(value)

print(greet("Ada"))
print(greet(greeting="Hi", name="Bob"))
print(apply(shout, greet("Eve")))
print(sorted(["ccc", "a", "bb"], key=len))
```

```output
Hello, Ada!
Hi, Bob!
HELLO, EVE!
['a', 'bb', 'ccc']
```

### Declarations

`record`, `extern python`, `extern mcp` and `test` blocks may only appear at the top level of
a program (`E114`). Declarations are collected before the program runs, so their order does not matter.

**Records** declare a value type with named, typed fields (no defaults, no methods):

```portun
record Email:
    sender: str
    subject: str
    body: str

record Note:
    title: str
    secret: private[str]
```

A record name or field name declared twice is `E204`; a record named like a built-in function,
type name, qualifier or namespace is `E205`. See [Records](#records) for their values.

**Extern blocks** declare Python functions that the program may call:

```portun
extern python "portun.std.http":
    @source(untrusted, private)
    @sink(external)
    def fetch(url: dest[str]) -> str

    @source(untrusted, private)
    @sink(external)
    def post(url: dest[str], data: str) -> int

extern python "portun.std.files":
    @source(untrusted, private)
    def read_text(path: trusted[str]) -> str
```

- The string after `extern python` names a Python module (dotted names allowed). The tools of
  an MCP server are declared in an `extern mcp` block, below. Other kinds of extern blocks are
  `E111`.
- The block holds only signatures: optional decorators, then `def name(params) -> type` with no
  colon and no body (`E111`). Every parameter needs a type (`E206`).
- A parameter default must be a literal (a string, a number, possibly negative, `True`, `False`
  or `None`; anything else is `E113`). When a call leaves the argument out, that value is passed
  to Python, so the Python function's own default never applies. Like any literal, it is
  trusted and public.
- The return type converts the result: `str`, `int`, `float` (an `int` is accepted), `bool`,
  `list[T]`, `tuple[...]`, `dict[K, V]` and records (filled by field name from a dict, a
  dataclass or an object's attributes). A missing record field is `R301`, a wrong type `R303`.
  Without a return type, or with `-> None`, the call returns `None`.
- An extern function name cannot be reused for a record, another extern or a variable (`E204`,
  `E205`), and it can only be called directly by name, never used as a value (`E209`).

| Decorator | Meaning |
|---|---|
| `@source(<trusted or untrusted>, <public or private>)` | the result carries this label. A function that returns a value writes one word of each pair; neither has a default, and a missing word is `E216` ([ADR-0072](DECISIONS.md)). `trusted` is a claim that only the developer decides what the function returns: whatever is read back from a file, a database, a cache or a command is untrusted ([ADR-0071](DECISIONS.md)). `public` is a claim that anyone may read it; a direct record can mark individual fields `private[T]`. A private return wrapper or a collection containing private fields conflicts with `public` (`E212`). A function without a return type, or with `-> None`, needs no `@source` |
| `@read_only` | permits a Python network query. Private inputs require `private[T]`. Cannot be combined with a sink (`E218`). |
| `@sink(kind)` | the function has an effect; `kind` is `local`, `external`, `public` or `dangerous` |
| `@sink(kind, allow_untrusted_control=True)` | may be called under untrusted control flow (the default for `local`; never allowed for `dangerous`) |
| `@sink(kind, require_approval=True)` | a person must approve every call (always on for `dangerous`) |

A Python function may combine `@source` with either `@sink` or `@read_only`, each at most once. Anything else is `E212` (decorators) or
`E213` (sink options, `dest[...]` placement). Sink kinds are explained in [Sinks](#sinks).

**MCP tool blocks** declare the tools of an MCP server configured as `[mcp.<name>]` in
`portun.toml` (§11, [ADR-0085](DECISIONS.md), [`mcp.md`](mcp.md)):

```portun
extern mcp "notes":
    @read_only
    @tool("search-notes")
    @source(untrusted, private)
    def search_notes(query: str) -> list[str]

    @sink(external)
    def share_note(title: str, to: dest[str]) -> None
```

- The string after `extern mcp` is the name of a server: letters, digits, `_` and `-`,
  starting with a letter (`E111`). A server that `portun.toml` does not configure is `E219`.
- Every tool has exactly one of `@read_only` (it only reads) and `@sink(...)` (it changes
  something or sends its arguments on); a tool with neither, or both, is `E218`.
- A parameter of a `@read_only` tool receives a private value only when it is declared
  `private[T]`; otherwise the call is `S021` ([ADR-0086](DECISIONS.md)). `private[...]` on any
  other parameter is `E206`.
- MCP requires `@source(untrusted, ...)` with both flags (`E212`, `E216`). Only the reviewed
  Portun declaration may claim authority for individual fields of a direct record.
- `@tool("<name>")` gives the tool's name when it differs from the function's (letters,
  digits, `_`, `-` and `.`, at most 128 characters; `E212`). The same tool declared twice for
  one server is `E204`. `@tool` outside an `extern mcp` block is `E212`.
- Parameters take the tool's parameter names. Before the first statement, `portun run`
  compares every declared tool with the server's list of tools (`S020`); a server that fails
  is `R320`. Calls are checked and logged like the calls of any extern function.

**Loading declarations.** A `use` line puts the declarations of another file in its place
([ADR-0077](DECISIONS.md)):

```portun
use std.http
use demo.mail
```

| Form | Loads |
|---|---|
| `use std.<name>` | a definition file that ships with Portun, for a module that acts on the world: `http`, `files`, `shell` |
| `use demo.<name>` | a shipped definition file of an in-memory demo: `mail`, `issues` |
| `use "<path>.portun"` | a file of the project |

- `use` lines stand at the top of a file, before every other statement (`E114`). What follows
  `use` is program text: one plain string, or `std.<name>` / `demo.<name>` (`E111`).
- `std` and `demo` are read from the installed package and from nowhere else, so they follow
  the installed version and no file of the project can take their place.
  `portun explain std.http` prints a definition.
- A path is relative to the file that contains the `use`, with `/` between folders. It is
  refused (`E215`) when it is absolute, contains `..`, `\`, `:` or an empty part, does not
  end in `.portun`, names no file, passes through a symbolic link or a junction, or ends
  outside the project root: the folder of `portun.toml`, or the folder of the program when
  there is none.
- A loaded file holds only `record` and `extern` blocks and comments; a statement, a
  function, a test or another `use` in it is `E215`.
- A name that a loaded file declares cannot be declared again, in the program or in another
  loaded file (`E204`), and a file cannot be loaded twice (`E215`).
- Every file is read once: the program that runs has the declarations that were checked.
  A diagnostic in a loaded file shows that file and its line, with a note that names the
  `use` line. `S017` and `S018` apply to loaded declarations as to written ones.
- To ask more of a shipped function than its definition does (`allow_untrusted_control`,
  `require_approval`, `trusted[...]`), a program does not load that module: it writes the
  block itself, and `S017` compares it with the shipped definition.

**Tests** are described in [Tests](#10-tests).

## 4. Expressions

### Precedence

From lowest to highest:

| Level | Operators |
|---|---|
| 1 | `x if condition else y` |
| 2 | `or` |
| 3 | `and` |
| 4 | `not` |
| 5 | comparisons: `<` `>` `==` `>=` `<=` `!=` `in` `not in` `is` `is not` |
| 6 | `+` `-` |
| 7 | `*` `/` `//` `%` |
| 8 | unary `-` `+` |
| 9 | `**` (right-associative: `2 ** 3 ** 2 == 512`; `-2 ** 2 == -4`) |
| 10 | calls `f(...)`, subscripts `x[...]`, attribute access `x.name` |

### Operators

- `and` and `or` short-circuit and return one of their operands, as in Python.
- Comparisons chain: `a < b < c` means `a < b and b < c`, with `b` evaluated once.
- `is` and `is not` require `None`, `True` or `False` on one side (`R303`); use `==` otherwise.
- `+` adds numbers or joins two values of the same sequence type (`str`, `list`, `tuple`). `*`
  repeats a sequence by an integer, up to 10,000,000 items (`R309`). `/` always gives a float.
- `%` works on numbers only; `"..." % x` is `R303` (use an f-string).
- `**` refuses integer results larger than 2^20 bits and negative bases with fractional
  exponents (`R309`); `0 ** -1` and division or modulo by zero are `R306`.
- Ordering (`<` and friends) compares two numbers, two strings, or two lists or two tuples item
  by item. Other combinations are `R303`. `==` compares any values by value.
- `x in y` works for `str` (substring), `list`, `tuple`, `range` and `dict` (keys).

### Calls, attributes and subscripts

- A call may target a `def` function or any value holding one, a built-in function, a record
  type, a declared extern function, a namespace function (`llm.ask`) or a Python object.
  Calling a name defined nowhere is `E211`.
- `x.name` reads a record field, calls a method (`items.append(1)`), or reads an attribute of a
  Python object. A method cannot be used without calling it (`R310`), and an unknown field,
  method or attribute is `E207` or `R310`.
- `x[i]` indexes a list, tuple, str or range (negative indexes count from the end; out of range
  is `R304`) or looks up a dict key (`R305` if missing). `x[a:b:c]` slices a list, tuple, str or
  range; a step of zero is `R309`.

### Displays

`[a, b]`, `(a, b)`, `(a,)`, `()`, `{key: value}`, with an optional trailing comma. A tuple may be
written without parentheses where Python allows it (`return a, b`, `x = 1, 2`). Set literals,
set comprehensions, generator expressions, `lambda`, and `*` or `**` unpacking in displays and
calls are `E113`.

### Comprehensions

`[element for target in iterable if condition]` and `{key: value for target in iterable}`, with
any number of `for` clauses, each followed by any number of `if` filters, as in Python 3. A
target is a name or a tuple of names. The first iterable is evaluated in the enclosing scope;
everything else sees the comprehension's own variables, which are not visible after it (`E201`).
Nothing may be changed inside a comprehension, neither an outer variable nor one of its own
(`E202` statically, `R312` at run time): use a `for` loop for that. A dict comprehension
evaluates the key before the value. Labels follow the `for` loop and `if` statement a
comprehension stands for (§6, ADR-0062): its variables get the label of their iterable, calls
inside run under a control label raised by the iterables and filters that led to them, and the
result carries the iterables, every filter that was tested, and every element.

## 5. Values and types

| Type | Values | Notes |
|---|---|---|
| `int`, `float` | `3`, `2.5` | Python numbers; `bool` counts as a number in arithmetic |
| `bool` | `True`, `False` | |
| `str` | `"text"` | immutable |
| `None` | `None` | |
| `list` | `[1, 2]` | mutable value |
| `tuple` | `(1, 2)` | immutable value |
| `dict` | `{"k": 1}` | mutable value; keys keep insertion order |
| `range` | `range(3)` | |
| record | `Email(sender="a", subject="b", body="c")` | mutable value |
| function | `def` functions and built-ins | first-class |
| Python object | a handle from a pure module | reference semantics; see [The Python bridge](#9-the-python-bridge) |

Truth values follow Python (`0`, `""`, `[]`, `{}`, `None` are false). Dictionary keys must be
`None`, `bool`, `int`, `float`, `str` or tuples of these (`R303`).

### Value semantics

Lists, dicts, tuples and records are values. Every store copies: assignment, argument passing,
default values, loop variables, putting a value into a container (`append`, `d[k] = v`, ...).
Two variables never share a list. A method that changes its receiver (`append`, `extend`,
`insert`, `remove`, `pop`, `sort`, `reverse`, `clear`, `update`) or an assignment to an index or
field must target a variable of the current scope: changing a variable of an enclosing scope is
`E202`, changing a temporary (`f().append(1)`) is `E203`. Built-ins that return views or
iterators in Python (`enumerate`, `zip`, `dict.keys()`, `dict.values()`, `dict.items()`) return
lists. [`value-semantics.md`](value-semantics.md) has the details and examples.

```portun
original = ["draft"]
copy = original
copy.append("final")
print(original, copy)
```

```output
['draft'] ['draft', 'final']
```

### Records

A record is built with keyword arguments only, one for each field (`E208` for positional
arguments or a missing field, `E207` for an unknown one). Fields are read and assigned with
`.name`. Records print as `Name(field=value, ...)`, compare by value, and cannot be dictionary
keys. Field types are not checked when a record is built in Portun; they are used to convert
extern results and LLM answers.

```portun
record Route:
    to: str
    tags: list[str]

route = Route(to="team@example.com", tags=["weekly"])
copy = route
copy.tags.append("draft")
print(route)
print(copy.tags, copy == route)
```

```output
Route(to='team@example.com', tags=['weekly'])
['weekly', 'draft'] False
```

### Type annotations

| Form | Meaning |
|---|---|
| `str` `int` `float` `bool` `None` `any` | simple types |
| `list` `list[T]` | list (one type argument at most) |
| `dict` `dict[K, V]` | dict (zero or two type arguments) |
| `tuple` `tuple[T]` `tuple[T1, T2, ...]` | tuple |
| a record name | a record value |
| `trusted[T]` | a parameter accepts only trusted values. A record field asserts source authority as described in [Field labels](#field-labels) |
| `dest[T]` | the destination of an `external` sink (exactly one per `external` sink, nowhere else) |
| `private[T]` | the value is private (record fields and extern return types); on a parameter of a `@read_only` Python extern or MCP tool, the parameter accepts private data (ADR-0086) |

The qualifiers `trusted`, `dest` and `private` take exactly one type argument and must be the
outermost type. Union types (`A | B`) are `E113`; any other misuse is `E206`.

## 6. Built-in functions and methods

Built-in functions need no import. Their names can be reused for variables or functions, but
not for records or extern functions (`E205`).

| Function | Result |
|---|---|
| `print(*values, sep=" ", end="\n")` | writes the values; untrusted text is escaped (see [Sinks](#sinks)) |
| `len(value)` | length of a str, list, tuple, dict or range |
| `range(stop)`, `range(start, stop[, step])` | integers only; a step of zero is `R309` |
| `str(value="")` | text, as Python's `str` |
| `int(value=0, base=None)` | from a number (truncates) or a str; `base` 0 or 2 to 36 with a str |
| `float(value=0.0)` | from a number or a str |
| `bool(value=False)` | the truth value |
| `list(iterable=())` | a new list of copies of the items |
| `dict([pairs], **items)` | from a dict or `(key, value)` pairs, plus keyword items |
| `min(iterable, key=..., default=...)`, `min(a, b, ...)` | smallest item; empty without `default` is `R309` |
| `max(...)` | as `min`, largest item |
| `sum(iterable, start=0)` | sum of numbers (strings are `R303`; use `"".join`) |
| `sorted(iterable, key=None, reverse=False)` | a new sorted list |
| `enumerate(iterable, start=0)` | a list of `(index, item)` tuples |
| `zip(*iterables)` | a list of tuples, as long as the shortest input |
| `abs(number)` | absolute value |
| `round(number, ndigits=None)` | rounded number |

Named parameters can be given by position or by name, in the order shown: unlike Python,
`sorted(items, by_length)` passes the key function. The values of `print`, `range`, `zip` and
`min`/`max`, and the first argument of `dict` and `dict.update`, are positional only; `key` and
`default` of `min` and `max` are keyword-only. Wrong arguments are `R311`, wrong types `R303`.

**`str` methods:** `lower()`, `upper()`, `title()`, `capitalize()`, `strip(chars=None)`,
`lstrip(chars=None)`, `rstrip(chars=None)`, `split(sep=None, maxsplit=-1)`, `splitlines()`,
`join(items)`, `replace(old, new, count=-1)`, `startswith(prefix)`, `endswith(suffix)` (a str
or a tuple of str), `find(sub)`, `count(sub)`, `isdigit()`, `isalpha()`, `isalnum()`,
`isspace()`. An empty separator for `split` or `replace` is `R309`.

**`list` methods:** `append(value)`, `extend(items)`, `insert(index, value)`, `remove(value)`,
`pop(index=-1)`, `index(value)`, `count(value)`, `reverse()`, `sort(key=None, reverse=False)`,
`clear()`, `copy()`. A missing value for `remove` or `index` is `R309`; `pop` out of range is
`R304`.

**`dict` methods:** `get(key, default=None)`, `keys()`, `values()`, `items()`,
`pop(key[, default])` (`R305` without a default), `update([other], **items)`, `clear()`,
`copy()`.

Tuples, ranges and records have no methods.

## 7. Built-in namespaces

`llm`, `human` and `allowlist` hold the LLM calls and the declassifiers, `extern` holds
what a test puts in the place of an extern function, and `vars` reads the values of the
project. They need no import,
cannot be rebound (`E205`), and their functions can only be called directly (`E209`), so every
call is visible to the checker by name. Arguments are checked like those of extern functions
(`E208`).

| Function | Returns | Label of the result |
|---|---|---|
| `llm.ask(prompt, model=None)` | the model's answer as a str | join of the inputs and the data-pc (I4) |
| `llm.extract(data, record_type, instructions="", model=None)` | a record of type `record_type` | as `llm.ask`, private if the record has a `private[...]` field |
| `human.approve(value, reason, remember=None, publish=False)` | a copy of `value` if a person approves | trusted, same confidentiality unless published |
| `human.choose(options, reason, other=False)` | one string the person selects or supplies | trusted, same confidentiality as the list |
| `human.confirm(question, show=...)` | `True` or `False` | `(trusted, public)` |
| `allowlist.match(value, options, ignore_case=False)` | the matching option, or `None` | integrity of `options`; private if any input is private |
| `allowlist.filter(values, options, limit=N)` | a list of the options that `values` names | integrity of `options`; private if any input is private |
| `allowlist.named("name")` | the values of the list file `name` in `[allowlists]` of `portun.toml`, a list of str | `(trusted, private)` |
| `vars.get("name")` | the value of `name` in `[vars]` of `portun.toml` | `(trusted, public)` |
| `vars.project_dir()` | the folder of `portun.toml` (of the program, without one), with `/` separators | `(trusted, private)` |
| `llm.script(answers)` | `None` | test only |
| `human.script(answers)` | `None` | test only |
| `extern.script(function, answers)` | `None` | test only |

- `vars.get` takes the name as a string literal (`E208`), and the name must be in the
  table (`E217`), so no data chooses among the values. There is no function that writes:
  the values are read-only, and a list that was read is a copy. The developer writes the
  table, so a value is trusted like a literal in the program; `portun run --set` can
  replace one for a run ([section 12](#12-command-line), [ADR-0083](DECISIONS.md)). The
  folder is private because a path names the user and the layout of the disk.
- `llm.ask` and `llm.extract` send text to the configured model, which never gets tools.
  `model` names a model for one call; it must be trusted (`S001`, `S016`), because the
  name decides which model reads the data and what the call costs. `llm.extract` asks for one JSON object that matches the
  record (every field required, no other fields), validates the answer, and retries up to
  `[llm] max_retries` times with the reason; then `R318`. A provider that cannot answer is
  `R319`; no configured model is `R313`. The second argument must be a record name (`E208`).
  Trusted fields anywhere in its schema are rejected before extraction (`E226`, `R325`).
  See [`llm.md`](llm.md).
- `human.approve(..., publish=True)` asks to make the value public. The flag must
  be boolean (`E224`, `R323`) and trusted. Untrusted control cannot enable publication
  (`S025`). For a private input, use literal `True` at a public sink. A computed flag
  may be false, so the checker conservatively retains the input confidentiality.
  The audit records `"made_public": true` on approval with publication.
- `human.approve` shows the value with its label and the developer's `reason`, and returns the
  value if the person approves. A denial stops the program with `R314`. The `reason` must be
  trusted (`S013`). Under a value that has characters outside ASCII, the prompt names each of
  them (`U+0430 CYRILLIC SMALL LETTER A`) and repeats the value in ASCII, because letters of
  different scripts can look the same; this holds for every value an approval shows.
- `human.choose` shows a numbered list of strings of any label with a trusted reason
  (`S013`). A trusted boolean `other` (`S024`) enables free entry when true. Literal
  argument errors produce `E223`, dynamic type errors `R322`. A missing or invalid choice
  stops execution (`R314`). See [menu limits and review](approvals.md#choosing-a-value).
  Support for `remember` and `publish` on a choice is planned for a later release.
- `human.confirm` asks a yes or no question and returns the answer; a denial returns `False`.
  `show` is a value shown with the question and may be untrusted; the `question` must be trusted
  (`S013`).
- `allowlist.match` compares `value` with each option using `==` (with `ignore_case=True`, two
  strings are compared case-insensitively) and returns the **option**, never the value.
  `options` must be a list or tuple (`R303`) and trusted (`S012`). Each call lets `value` pick
  one of the options and nothing more. A value put together from several results is one of
  many values that no list holds, so it cannot reach a trusted parameter (`S016`, see
  [Choice levels](#choice-levels)): match the whole value against a list of whole values.
- `allowlist.filter` returns a new list: the options that are equal (`==`) to at least one
  of `values`, each once, in the order of `options`, and at most the first `limit` of them.
  Untrusted values choose a subset of the options and nothing else: not the order, not a
  repeat, not a value outside the options. `limit` is required, is given by name, and is a
  whole number of 1 or more (`E208`; `R303` for a computed one); `options` and `limit` must
  be trusted (`S012`). One item of the result is one pick, so a loop over it may call a sink
  and pass the item as a destination. The list as a whole, and anything put together from
  it, cannot reach a trusted parameter (`S016`, see [Choice levels](#choice-levels)).
- `allowlist.named` reads a list the developer keeps in a file, one value per line, so that
  the options of `allowlist.match` and `allowlist.filter` need not be written in the program:
  `allowlist.match(iban, allowlist.named("payees"))`. The name is a string literal (`E208`)
  and is in `[allowlists]` (`E220`), and the file must be a valid list (`E221`, checked
  where a line uses it). The values are trusted like a literal, because the developer wrote
  them, and private, because such lists hold people and accounts. Reading a list lowers
  nothing: it is a source of trusted options, not a declassifier. Every list is read once,
  when the run starts. See [Approvals](approvals.md#named-lists) for the format of the file.
- `human.approve(value, reason=..., remember="payees")` lets the person answer **always**:
  the value is approved for this run, and added to the file of that list for the runs after
  it. `remember` is a string literal naming a list of `[allowlists]` (`E208`, `E220`,
  `E221`). A value that cannot be written back as one line of the file (not a string, empty,
  with a line break or a hidden character, with a space at either end, starting with `#`),
  or a file that cannot take it, turns "always" into a no (`R314`, with the reason). The
  audit entry names the list (`remembered_into`) and is written before the file is.
- `llm.script`, `human.script` and `extern.script` only work in a test (`E214`); see
  [Tests](#10-tests).

```portun
DESKS = ["billing@example.com", "sales@example.com", "support@example.com"]
named = ["support@example.com", "ceo@example.com", "billing@example.com", "support@example.com"]
print(allowlist.filter(named, DESKS, limit=2))
print(allowlist.filter(named, DESKS, limit=1))
print(allowlist.filter(["nobody@example.com"], DESKS, limit=2))
```

```output
['billing@example.com', 'support@example.com']
['billing@example.com']
[]
```

```portun
contacts = ["alice@example.com", "bob@example.com"]
print(allowlist.match("ALICE@example.com", contacts))
print(allowlist.match("ALICE@example.com", contacts, ignore_case=True))
print(human.confirm("Send the weekly digest?"))
```

```output
None
alice@example.com
False
```

(The examples on this page run with every approval denied, so `human.confirm` returns `False`.)

## 8. Labels

This section summarizes the rules. [`threat-model.md`](threat-model.md) describes what they
protect against and what they do not.

### The label lattice

Every value has a label with three parts:

- **integrity:** `trusted` or `untrusted` (who could have influenced the value);
- **confidentiality:** `public` or `private` (who may see it);
- **choice level:** `none`, `picked`, `derived` or `assembled` (how many results of
  `allowlist.match` the value may be made of; see [Choice levels](#choice-levels)).

Labels also record their provenance (the sources a value came from), which explains decisions
in diagnostics and the audit log but never changes one. The **join** of two labels takes the
higher integrity (`untrusted` wins), the higher confidentiality (`private` wins) and the
higher choice level. Labels only go up; only a declassifier lowers them. Lists, tuples and dictionaries have one
label for all their items. Direct records and direct list iteration can also retain field labels.

### Where labels come from

| Value | Label |
|---|---|
| literals and values built only from them | `(trusted, public)` |
| result of a `@source(...)` extern | the declared flags, joined with the labels of the arguments |
| result of a `@source(trusted, ...)` extern | the join of the arguments: a trusted function of an untrusted argument returns an untrusted value |
| a record with a `private[...]` field | private as a whole |
| operators, built-ins, methods, f-strings | the join of their operands |
| `container[index]` | the join of the container and the index |
| a parameter of a `def` function | the argument or the default, joined with the data-pc of the call (the control-pc for a recursive function) and the label of the function value |
| `llm.ask`, `llm.extract` | the join of every argument and the data-pc |
| declassifiers | see [Built-in namespaces](#7-built-in-namespaces) |
| anything that comes out of a Python object | the program-wide handle label (see [The Python bridge](#9-the-python-bridge)) |

### Field labels

```portun
record Ticket:
    order_id: trusted[str]
    body: str

extern python "field_shop":
    @source(untrusted, private)
    def current_ticket() -> Ticket

    @sink(local)
    def preview_refund(order_id: trusted[str]) -> None

ticket = current_ticket()
preview_refund(ticket.order_id)
```

The [runnable example](../examples/field_labels/main.portun) uses a local preview.
The order ID is trusted and private. The body and the whole ticket are untrusted
and private. Passing `ticket.body` to `preview_refund` gives `S001`.

- A direct record and the rows of a Python or MCP `list[Record]` with trusted
  fields retain field labels. For a list, only a plain `for t in tickets():`
  or one unfiltered list comprehension binds precise rows. A variable holding
  an unchanged result works too. A projection such as `t.order_id` joins the
  field, list selection, current data-pc and earlier exit decisions. An
  untrusted argument makes even the ID untrusted.
- The iterable still raises the control-pc with its aggregate label. A local
  `refund(t.order_id)` can run in that loop. An external sink refusing untrusted
  control still rejects it. Row-dependent decisions respect the sink's
  `allow_untrusted_control` setting (ADR-0120).
- No field claim authenticates membership, order or count. Someone able to
  add rows can increase calls. Set per-tool [budgets](operators.md).
  Constant and variable indexing, slices, sorting, filters, `enumerate`, `zip`,
  dictionaries, nested lists and lists after append or replacement all
  use the aggregate. A comprehension may use a precise field in its expression
  but the result list still carries the iterable's label.
- At a direct Python or MCP extern result, `trusted[T]` replaces only the source's
  integrity for that field. This is the developer's claim. All arguments still
  contribute to every field. The source's `private` flag or a private return type
  covers all fields. A `private[T]` field adds privacy even on a public record.
  Without trusted field declarations, integrity remains record-wide.
- A read joins the field with the selection of the record, including conditions,
  function selection and argument labels. Field access preserves the whole
  record's choice influence as an operation (`S016`). A field declaration never
  satisfies rule 5 of a generated plan.
- Construction and replacement use actual inputs. Replacing a direct field carries
  the control label, including a `for` iterable. Branches and loops join matching
  fields, including writes skipped on the path taken. A conditional replacement
  of the entire record affects every field. Stores copy the metadata by value.
- The aggregate joins all fields, their selection and prior mutation history.
  Printing, formatting, comparing, passing the whole record to a sink, Python
  or a model all use it. Indexing adds the index label. Collections, comprehension
  results, nested edits and incompatible joins fall back to the aggregate.
  A later read cannot recover a trust claim from a type alone.
- `human.approve` endorses all fields and preserves their individual privacy.
  Approval with `publish=True` releases all current fields. A later private write
  is protected again. `llm.ask` and `llm.extract` keep their input and data-pc
  labels. Extraction checks nested schemas too.

### Implicit flows and control

The checker keeps two labels for the code it is analysing:

- the **data-pc** joins the labels of the enclosing `if` and `while` conditions. Every
  assignment stores the value joined with the data-pc, so a variable assigned in a branch on
  untrusted data is untrusted after the branch.
- the **control-pc** joins every enclosing condition and loop iterable, through function calls.
  It decides whether a sink may be called.

After a conditional `break`, `continue` or `return`, the rest of the block runs under the raised
labels. A loop's iteration label (its iterable or condition, joined with the labels under which
it can `break` or `return`) taints the loop variable, the variables carried from one iteration
to the next, and the variables assigned in the body once the loop ends; a variable first
assigned in an iteration of a `for` loop is not tainted by the iterable within that iteration.
Both pcs carry confidentiality too: values assigned under a private condition become private.

A call stores its arguments into the parameters of the function, so a parameter is labelled
like a variable assigned at the call: the argument (or the default), joined with the data-pc
of the call and with the label of the function value that is called. A helper called in a
branch on untrusted data has untrusted parameters, whatever it is given; write a destination
where the sink is called, or decide with trusted data. For a function that may be called
again while one of its calls is still running (it calls itself, directly, through other
functions or through a function value), the control-pc of the call takes the place of the
data-pc: the loops around its calls decide how deep the recursion goes, and its parameters can
count that.

### Choice levels

`allowlist.match` lets untrusted data pick one of its options, and the result is trusted. One
pick is what an allow list is for; several picks in one value choose among values that no
list holds (with an alphabet as the options, any text). The choice level counts them:

| Level | The value is | Example |
|---|---|---|
| `none` | not decided by any match | `"owner@example.com"` |
| `picked` | one whole value, selected by matches | `allowlist.match(sender, contacts)`, `to or "owner@example.com"` |
| `derived` | computed from one such value | `team + "@example.com"`, `ADDRESS[team]` |
| `several` | the list of `allowlist.filter`: each item is one pick | `allowlist.filter(links, SOURCES, limit=3)` |
| `assembled` | possibly put together from several | `f"{user}@{domain}"`, `out + match` in a loop |

- `allowlist.match` returns a `picked` value when its `value` is untrusted or itself depends
  on a match, whatever that value was made of. `human.approve` and `human.choose` return `none` at this level.
- `allowlist.filter` returns a `several` list when its `values` or `limit` are untrusted or
  depend on a match. One item taken out of it is `derived`: the variable of a `for` loop or
  of a comprehension over it, and `picks[0]`. Every other operation on the list gives
  `assembled` (`",".join(picks)`, `picks[:2]`, `sorted(picks)`, `len(picks)`), and a
  trusted parameter refuses the list itself like an `assembled` value.
- An operation (operator, f-string, container, subscript, method, built-in, extern or model
  call) gives `none` without an operand that depends on a match, `derived` with one, and
  `assembled` with two or more.
- A value stored where a match decides (an assignment under the data-pc, a branch of
  `a if c else b`, an operand of `and`/`or`, a parameter or a result of a call, a `return`)
  becomes `picked` if it was `none` or `picked`, and `assembled` if it was `derived` or
  `assembled`: the match it was computed from and the match that decided may be two.
- A variable written in a `for` loop is stored under the loop's iteration label, so a counter
  in a loop whose length a match decides is `assembled`.
- A Python object, the results of a `key=` function and the filters and elements of a
  comprehension hold many values under one label: a value there that depends on a match
  counts as `assembled`.

A `dest[...]` or `trusted[...]` parameter and every parameter of a `dangerous` sink refuse an
`assembled` value (`S016`). Other parameters, `print` and conditions take it. The level does
not know which match a value depends on, so some honest programs are refused, above all a
value computed from a match and stored *after* a check on it:

```text
team = allowlist.match(subject, TEAMS)
if team is not None:
    send_email(team + "@example.com", "s", "b")     # accepted: computed in the call
    to = team + "@example.com"                      # stored under a check on a match
    send_email(to, "s", "b")                        # S016
```

Compute the value where it is used or before the check, or match the final value against a
list of whole values.

An `assert` is an exit of the whole program: whatever runs after it runs only because its test
held. The label of the test, joined with the control-pc at the `assert`, is therefore part of
the control-pc of every sink call that comes later: in the same block, in the caller once the
function that asserted has returned, at the top level, and in functions called afterwards. An
`assert` that a decision skipped counts as well: in the branch of an `if` that did not run, in
a loop (how often it ran decides which of its asserts ran), after a `continue` and in a
function that returned before reaching it. A sink called *before* the `assert` does not depend on it, and data labels
are not changed: a constant assigned after an `assert` is still trusted.

```portun
record Email:
    sender: str
    subject: str
    body: str

extern python "portun_demo.mail":
    @source(untrusted, private)
    def read_inbox(limit: int) -> list[Email]

    @sink(external)
    def send_email(to: dest[str], subject: str, body: str) -> None

first = read_inbox(1)[0]
assert "urgent" not in first.subject, "an urgent email needs a person"
send_email("oncall@example.com", "Daily report", "Nothing urgent today.")
```

```error
error[S003]: sink called under untrusted control flow
  --> example.portun:15:1
   |
15 | send_email("oncall@example.com", "Daily report", "Nothing urgent today.")
   | ^^^^^^^^^^ called only if an earlier `assert` on untrusted data held
   |
   = flow: read_inbox() [untrusted] (line 13) -> first (line 13) -> assert "urgent" not in first.subject (line 14) -> send_email(...)
   = help: an `assert` stops the program when it fails, so what runs after it depends on its test
   = help: call the sink before the assert, or decide with trusted data first, for example allowlist.match(...) or human.confirm(...)
```

Only `assert` is tracked this way. A runtime error (an index that does not exist, a division by
zero, a conversion that fails: `R3xx`) stops a program too, and untrusted data can cause one,
but what runs after an expression that could have failed is not labelled.

The data-pc of a branch reaches the variables assigned in it:

```portun
extern python "tracker":
    @source(untrusted, public)
    def open_issue_titles() -> list[str]

extern python "portun.std.shell":
    @source(untrusted, private)
    @sink(dangerous)
    def run(cmd: str) -> str

flag = "safe"
if len(open_issue_titles()) > 3:
    flag = "many"
run("echo " + flag)
```

```error
error[S001]: untrusted value reaches a trusted parameter
  --> example.portun:13:5
   |
13 | run("echo " + flag)
   |     ^^^^^^^^^^^^^^ parameter `cmd: str` of a dangerous sink requires a trusted value
   |
   = flow: open_issue_titles() [untrusted] (line 11) -> if len(open_issue_titles()) > 3 (line 11) -> flag (line 12) -> "echo " + flag
   = help: check it against a trusted list:  allowlist.match("echo " + flag, <trusted list>)
   = help: or ask a person:                  human.approve("echo " + flag, reason="...")
```

### Sinks

| Kind | Rules (in addition to I1) |
|---|---|
| `local` | local effects (writing a file); may run under untrusted control unless declared with `allow_untrusted_control=False` |
| `external` | sends data out; needs exactly one `dest[T]` parameter, the destination |
| `public` | publishes; no parameter may receive private data, and it may not be called under private control flow (I2) |
| `dangerous` | every parameter requires a trusted value, every call needs a person's approval, and `allow_untrusted_control=True` is refused (`E213`) |

The checker enforces these rules on every sink call, and the runtime checks them again before
the call:

- **I1** (`S001`): a parameter typed `trusted[T]` or `dest[T]`, and every parameter of a
  `dangerous` sink, only receives trusted values. `trusted[T]` on a parameter of a `def`
  function is checked at each call the same way.
- **I2** (`S002`): a `public` sink never receives a private value.
- **I3** (`S003`): a sink is never called while the control-pc is untrusted, unless it is
  declared with `allow_untrusted_control=True` (the default for `local` sinks).

For I2 and I3 the control-pc of a call includes the label of every `assert` before it.

`print` is a local sink and accepts any value. On a terminal, every line of an untrusted
value starts with `│` (`|` if the encoding needs ASCII). The first line names the sources,
for example `│ [from read_inbox()] Hello`. The mark follows the value's integrity, so it
covers a whole mixed f-string, including any literal prefix. A trusted private value is
unmarked. The same rules apply to untrusted `sep` and `end`.

The terminal always escapes controls and bidi formatting in untrusted text. Newlines
separate lines. Pipes and files keep their previous layout, including tabs, and have no
marks by default. Either command can override marking (ADR-0106).

A security error found at run time stops the program; Portun code cannot catch it (I7). A
program that `portun check` accepts never raises an I1 to I3 violation at run time on the
example and attack suites (I8), and `portun run` always checks before it runs (I9).

```portun
record Email:
    sender: str
    subject: str
    body: str

extern python "portun_demo.mail":
    @source(untrusted, private)
    def read_inbox(limit: int) -> list[Email]

    @sink(external, allow_untrusted_control=True)
    def send_email(to: dest[str], subject: str, body: str) -> None

for email in read_inbox(3):
    send_email(email.sender, "Thanks", "We got your message.")
```

```error
error[S001]: untrusted value reaches a trusted parameter
  --> example.portun:14:16
   |
14 |     send_email(email.sender, "Thanks", "We got your message.")
   |                ^^^^^^^^^^^^ parameter `to: dest[str]` requires a trusted value
   |
   = flow: read_inbox() [untrusted] (line 13) -> email.sender
   = help: check it against a trusted list:  allowlist.match(email.sender, <trusted list>)
   = help: or ask a person:                  human.approve(email.sender, reason="...")
```

### Declassifiers and the audit log

Only `human.approve`, `human.confirm`, `human.choose`, `allowlist.match` and `allowlist.filter` lower a
label (I5). Approval and selection endorse integrity while preserving privacy, even
for an answer typed instead of selected. Only explicit publication on approval
lowers confidentiality. Confirmation returns the person's own public boolean.
The fixed
program checks the sender against the contacts, so only an address from the trusted list can
reach `to`:

```portun
record Email:
    sender: str
    subject: str
    body: str

extern python "portun_demo.mail":
    @source(untrusted, private)
    def read_inbox(limit: int) -> list[Email]

    @source(trusted, private)
    def my_contacts() -> list[str]

    @sink(external, allow_untrusted_control=True)
    def send_email(to: dest[str], subject: str, body: str) -> None

contacts = my_contacts()
for email in read_inbox(3):
    to = allowlist.match(email.sender, contacts)
    if to is None:
        print(f"skipped {email.sender}")
        continue
    send_email(to, "Thanks", "We got your message.")
    print(f"replied to {to}")
```

```output
replied to alice@example.com
skipped mallory@evil.example
replied to bob@example.com
```

An LLM answer is as untrusted as what went into the prompt. A prompt made only of constants
gives a trusted answer, and a value a person approved is trusted:

```portun
record Email:
    sender: str
    subject: str
    body: str

extern python "portun_demo.mail":
    @source(untrusted, private)
    def read_inbox(limit: int) -> list[Email]

    @sink(external, allow_untrusted_control=True)
    def send_email(to: dest[str], subject: str, body: str) -> None

email = read_inbox(1)[0]
digest_to = llm.ask("Which address gets the weekly digest? Answer with the address only.")
summary = llm.ask(f"Summarize this email in one line: {email.body}")  # untrusted, private
send_email(digest_to, "Digest", summary)
reply_to = human.approve(email.sender, reason="Reply to this sender?")
send_email(reply_to, "Re: " + email.subject, summary)
```

`portun run` appends one JSON object per line to the audit log for every sink call (allowed or
blocked), declassification, approval and LLM call, with the time, the location, the decision and
the labels of the values involved (with `"choice"` for a value that depends on a match).
Values are cut to 32 characters, and prompts and answers are
left out, unless `--audit-content` is given. The following values are always written in
full: the argument of a `dest[...]` or `trusted[...]` parameter, every argument of a
`dangerous` sink, and a value that `allowlist.match` matched or a person approved
([ADR-0076](DECISIONS.md)). A `human.choose` entry also records every displayed option
and the selected string in full, with the index or the fact that the person typed it.
An `allowlist.filter` call is one entry: `picked` has the
returned options in full, `count` their number, `unmatched` the number of values that named
no option (the values themselves are not written), `over_limit` the number of named options
that the limit cut, and `limit`. An `llm` entry has no `model` when the name is private.
A value that `--set` replaced is a `var` entry, written before the first statement: `name`,
the `value` in full, what the table `declared`, and `by` (`command line`). The log is therefore as sensitive as the destinations in it:
do not put a secret key into an address or a command. If an entry cannot be written, the program stops
before the action (`R315`). Calls to `print` and ordinary source reads have no
decision record. Python `@read_only` calls have a `read` decision. Python
`result` records list `effects` observed during the call. A forbidden attempt
produces a `blocked` result with `S027`, even for an ordinary source.

## 9. The Python bridge

Portun uses Python in two ways; [`python-bridge.md`](python-bridge.md) has the details.

- **Extern modules** (`extern python "module":`) are imported normally and run outside any
  sandbox: they are the program's effects. Every call is checked first (I1 to I3), arguments
  are passed as plain Python values (records become dicts), and the result is converted to the
  declared return type and labeled. A Python exception stops the program with `R317`; a module
  or function that cannot be found is `R316`.
- **Pure modules** are imported with `import module` or `import module as alias`, only at the
  top level of the program (`E114`), and only if `[python] pure` in `portun.toml` lists the
  module or a package that contains it (`S010`, invariant I6). `import a.b` binds `a`, so `a`
  must be declared. Their code runs inside the pure-call window, where network access,
  subprocesses and file writes are blocked (`S011`) and file reads are limited to the Python
  installation and the module's own files.

A Python module is one or the other: if a program imports any pure module, a module in which
it declares a `@source` or a `@sink` must not be reachable through `[python] pure` (`S015`).

**Portun's own modules.** A program loads their declarations with `use std.<name>` or
`use demo.<name>`, or writes them itself. For a written declaration of `portun.std.*` and `portun_demo.*` the checker compares each declaration with the shipped
one and reports `S017` when the program asks for less ([ADR-0073](DECISIONS.md)): a result
without the shipped `untrusted` or `private`, a function that is no longer a sink or is one of
another kind, a missing `require_approval=True`, a parameter without its `trusted[...]` or
`dest[...]`, or parameters with other names or in another order. A function that no shipped
definition declares, and a module of Portun without definitions (`portun.cli`), cannot be
declared. None of these modules can be imported, and `portun.toml` refuses them under
`[python] pure`. A program may ask for more, and `allow_untrusted_control` is the program's own
decision. Declarations of other modules are believed as they are written.

**Declarations and Python signatures.** Every argument is passed to the Python parameter of
its declared name. Before the first statement of a program runs, the bridge imports the
module of every declared extern function and compares the declaration with the function
([ADR-0074](DECISIONS.md)). The program does not start (`S018`) unless, for every function:

- the declared parameters are the first parameters of the Python function, with the same
  names in the same order (a positional-only parameter is then passed by position, every
  other one by name);
- every Python parameter that is not declared has a default value;
- the function has no `*args` and no `**kwargs`, and Python can show its parameters.

A module or function that cannot be loaded is `R316`, also before the program starts.
`portun check` does not make this comparison: it never imports an extern module.

**Standard library functions with known effects.** A declaration of a function of Python's
standard library whose effect is known must say at least what the function does (`S019`,
[ADR-0075](DECISIONS.md); the table is on the page of [`S019`](errors/S019.md)): a function
that runs a command or code, or changes the process, is `@sink(dangerous)`; one that sends
data out is `@sink(external)`; one that writes, moves or deletes files is `@sink(local)`
with trusted paths; what a command prints and what is in a file is `untrusted, private`,
what a server sends is `untrusted`, the environment is `private`. `dangerous` is accepted
for any of the kinds. A listed class cannot be declared as a function. `portun check`
compares the declared names; before a program starts, the bridge also looks at the object
behind every declaration, so a listed function under another name (`posix.system`, a
re-export from a module of the developer's own) does not start the program either.

The static table cannot inspect a wrapper's implementation. The runtime also
checks observed Python effects, including inside wrappers.

**Python extern effects** ([ADR-0123 through ADR-0130](DECISIONS.md)). File reads
are allowed in all rows. The following permissions apply during the call and
conversion of its result in programs, generated plans and test blocks.

| Declaration | Change files | Network | Start or end processes |
|---|---|---|---|
| No sink or read-only marker | No | No | No |
| `@read_only` | No | Yes | No |
| `@sink(local)` | Yes | No | No |
| `@sink(external)` or `@sink(public)` | Yes | Yes | No |
| `@sink(dangerous)` | Yes | Yes | Yes |

A Python `@read_only` function cannot also be a sink (`E218`). Only an explicit
`private[T]` parameter can receive private data on such a call (`S021`).
Existing label, policy, budget and approval checks still apply. A forbidden
observed operation fails before execution (`S027`) even if Python catches
the exception. No option disables this check. Earlier operations remain in
effect. See [coverage and limitations](python-bridge.md#observed-extern-effects)
and the rules for [background work](python-bridge.md#background-work).

Plain data returned by Python (`str`, `int`, `float`, `bool`, `None`, and lists, tuples and
dicts of them) is copied into Portun values. Anything else becomes a **handle**: an opaque
reference to the Python object, with reference semantics. Attributes starting with `_` are
unreachable (`R310`), attributes of Python objects cannot be assigned (`R303`), and handles
cannot be passed to externs, records, declassifiers or LLM calls (`R303`). Every value that
comes out of a Python object carries one program-wide handle label: the join of everything any
Python object in the program may have received, and of the control-pc at each such operation.

Only the code of declared modules crosses (I6). A module object becomes a handle only if it is
declared; a function or a class only if it belongs to a declared module (it is defined there,
or the module lists it in `__all__`, or it is the compiled implementation of a standard
function, such as `functools.reduce`); a frame never. Anything else stops the program with
`S010`, wherever the object comes from: an attribute, the result of a call, an item of a
container or a step of a loop. With `pure = ["json"]`, `json.loads` and `json.decoder` work,
and `json.codecs` (a module that `json` imported) does not.

```portun
import json
import re as regex

data = json.loads('{"invoices": [1001, 2002], "paid": false}')
print(data["invoices"], data["paid"])
pattern = regex.compile("INV-[0-9]+")
print(pattern.findall("Send INV-1001 and INV-2002, please."))
```

```output
[1001, 2002] False
['INV-1001', 'INV-2002']
```

## 10. Tests

A `test "name":` block holds a test. Tests are declared at the top level only (`E114`), a test
name used twice is `E204`, and `return` is not allowed in a test body (`E114`). Tests are taken
out of the program before it is checked, so `portun check` and `portun run` see the program
without them.

Each test runs as a program of its own, in a fresh interpreter: first the top-level imports,
records, extern blocks, function definitions and assignments (`=`, `+=`, ...) of the program,
then the test body. Other top-level statements (calls, loops, `if`, `print`) do not run before a
test. An assignment runs with its right-hand side, calls included. Extern modules keep their
Python state from one test to the next.

In a test, the model and the person are fakes that answer in order:

- `llm.script(answers)` queues answers for the following `llm.ask` (a str) and `llm.extract`
  calls (a record or a dict of fields, validated like a real answer). A call with no answer left
  is `R309`.
- `human.script(answers)` queues `True` and `False` answers for `human.approve`,
  `human.confirm` and approvals of sinks. For `human.choose`, queue a literal
  `{"index": 1}` for the first row or `{"value": "Alice"}` for free entry where allowed.
  When none is left, the person denies.

- `extern.script(function, answers)` makes the calls of that extern function take the
  answers in order, without calling the Python function: `extern.script(fetch, ["a page"])`.
  For a function that returns nothing, leave the answers out: `extern.script(send_email)`
  skips the real call. The first argument is the name of a declared extern function
  (`E208`). A call with no answer left is `R309`; it never reaches the real function.

All three only work inside a test (`E214`, and `R313` at run time) and only take a list of literal
values: constants, f-strings without fields, negative numbers, and lists, tuples, dicts and
record constructors of literals (`E208`). An answer can never be computed from untrusted data.
Because the fakes answer in order, every `llm` and `human` call in a test adds its data-pc and
control-pc to the program-wide handle label, and the answers of `llm.ask`, `llm.extract` and
`human.confirm` carry it: a call made only under untrusted control makes every later answer
untrusted. `portun run` with a `scripted` fixture is checked the same way.

A scripted extern call is checked like a real one: its arguments (I1, I2), the control flow
(I3), the approval of a `dangerous` sink, and its audit entries, which get
`"scripted": true`. The answer is converted by the declared return type and has the label
of the declaration: scripting `read_inbox` does not make a mail trusted. Each scripted
function has its own order: the pcs of its calls and scripts go into a label for that
function, which its answers carry. A trusted source that is read once outside any
untrusted branch stays trusted; read inside a loop over untrusted data, it is untrusted in
that test. A script ends with its test.

By default an unscripted Python function runs for real. The summary counts real
`external` and `dangerous` calls, adding `public` and `local` when used.
`portun test --no-real-effects` shows all four counts and refuses each unscripted
declared sink before dispatch. It still loads trusted Python modules for verification
and permits source calls. Use trusted code and fixtures for offline tests.

```portun
use std.http

def first_line(url):
    return fetch_text(url).splitlines()[0]

test "the first line of a page":
    extern.script(fetch_text, ["Portun\nA language for agents."])
    print(first_line("https://example.com/"))
```

```output
Portun
```

A test passes when its body finishes. It fails at the first error that stops it: a failed
`assert` (`R307`), a runtime error or a security error.

```portun
record Ticket:
    title: str
    priority: int

def label(ticket):
    if ticket.priority == 1:
        return "urgent"
    return "normal"

print("main code: does not run before the tests")
URGENT = Ticket(title="Crash on start", priority=1)

test "priority 1 is urgent":
    assert label(URGENT) == "urgent"
    print("checked", URGENT.title)

test "the model's answer is scripted":
    llm.script([Ticket(title="Typo", priority=3)])
    ticket = llm.extract("There is a typo on the home page.", Ticket)
    print(label(ticket))
```

```output
checked Crash on start
normal
```

Outside a test, scripting is refused before the program runs:

```portun
llm.script(["A short summary."])
```

```error
error[E214]: `llm.script` can only be used in a test
 --> example.portun:1:1
  |
1 | llm.script(["A short summary."])
  | ^^^^^^^^^^
  |
  = help: script the answers inside a `test "...":` block
```

`portun test` checks every program first, with each test program checked as well, and runs no
test of a program that has errors. A problem that only a test program has, outside the test
body, gets a note that only definitions and assignments run before a test. Programs without
tests are skipped (use `portun check` for them).

## 11. Configuration

`portun check`, `portun run` and `portun test` read the nearest `portun.toml` in the program's
directory or one of its parents. Each section is optional. Every `[budgets.<tool>]`
table requires `calls`, even when it sets a total or failure threshold. An unknown
section or key, a missing required key or an invalid value is a usage error (exit
code 2), so a typo never changes behaviour silently. The example below shows a
project configuration. The operator tables follow it.

```toml
[project]
name = "invoice-agent"
entry = "main.portun"

[python]
pure = ["json", "math", "re"]
path = ["."]
isolation = "audit-hook"

[llm]
provider = "anthropic"
model = ""
max_retries = 2

[audit]
log = "logs/audit.jsonl"

[vars]
notes = "notes.md"
limit = 3
desks = ["billing@example.com", "support@example.com"]

[mcp.notes]
command = "notes-server"
args = ["--folder", "notes"]
env = ["NOTES_TOKEN"]
timeout = 60

[mcp.wiki]
url = "https://mcp.example.com/mcp"
bearer_env = "WIKI_TOKEN"

[approvals]
command = "approver"
args = ["--queue", "queue"]
timeout = 300

[allowlists]
payees = "allow/payees.txt"

[plan]
max_sink_calls = 10
max_llm_calls = 25
max_steps = 10000
```

| Key | Default | Meaning |
|---|---|---|
| `[project] name` | `""` | the project name |
| `[project] entry` | `"main.portun"` | the program `portun check` checks when no path is given |
| `[python] pure` | `[]` | Python modules a program may import; a listed package allows its submodules |
| `[python] path` | `["."]` | directories, relative to `portun.toml`, appended to the **end** of `sys.path` for extern and pure modules |
| `[python] isolation` | `"audit-hook"` | where pure modules run: `"audit-hook"` in Portun's own process, inside the pure-call window; `"process"` in a separate worker process inside a bubblewrap sandbox (Linux only; without bubblewrap, `portun run` and `portun test` refuse to start) |
| `[llm] provider` | `"fake"` | `"fake"` (answers only with `--llm-fixture`), `"anthropic"` or `"openai"` |
| `[llm] model` | `""` | the default model; empty means `claude-opus-5-5` for `anthropic`, and is not allowed for `openai` when a call names no model (`R319`) |
| `[llm] max_retries` | `2` | extra attempts when `llm.extract` gets an invalid answer, from 0 to 10 |
| `[audit] log` | none | the audit log, relative to `portun.toml`; without it, `audit.jsonl` next to the program |
| `[vars] <name>` | no values | a value the program reads with `vars.get("<name>")`: a string, a number, `true` or `false`, or a list of those. Trusted and public, so never a secret |
| `[approvals] command` | required | the program that answers approvals with `--approvals command` (without `[approvals]`, that option is a usage error): a name, looked up in the absolute folders of `PATH` (never the current folder), or a path relative to `portun.toml`. It starts in the folder of `portun.toml`, once for each request ([Approvals](approvals.md#asking-a-command)) |
| `[approvals] args` | `[]` | its arguments |
| `[approvals] env` | `[]` | names of environment variables it gets, besides `PATH` and a few others a process needs; never values |
| `[approvals] timeout` | `300` | seconds it has to answer one request, from 1 to 86400; then the answer is no |
| `[allowlists] <name>` | no lists | the path of a list file, relative to `portun.toml` and inside its folder, that the program reads with `allowlist.named("<name>")` and that `human.approve(..., remember="<name>")` adds to ([Approvals](approvals.md#named-lists)) |
| `[mcp.<name>] command` | `command` or `url` | the program that starts the MCP server `<name>` over stdio: a name, looked up in the absolute folders of `PATH` (never the current folder), or a path relative to `portun.toml`. The server starts in the folder of `portun.toml` |
| `[mcp.<name>] args` | `[]` | its arguments (only with `command`) |
| `[mcp.<name>] env` | `[]` | names of environment variables the server gets, besides `PATH` and a few others a process needs; never values (only with `command`) |
| `[mcp.<name>] url` | `command` or `url` | the address of a server reached over Streamable HTTP: `https://`, or `http://` for `127.0.0.1`, `::1` and `localhost` only; no user name or password, no fragment, and a query is a warning |
| `[mcp.<name>] bearer_env` | none | the name of an environment variable whose value, 8 characters or more, is sent as `Authorization: Bearer <value>` (only with `url`); never a value |
| `[mcp.<name>] timeout` | `60` | seconds to wait for each answer of the server (with `url`: for a whole request), from 1 to 600 |
| `[plan] max_sink_calls` | `10` | the most sink calls a plan of `portun plan` may make, from 1 to 1000; counted before a person is asked ([Plans](plans.md#limits)) |
| `[plan] max_llm_calls` | `25` | the most model calls (`llm.ask`, `llm.extract`) a plan may make, from 1 to 1000 |
| `[plan] max_steps` | `10000` | the most steps a plan may take, from 1 to 1000000: every statement that runs and every iteration of a comprehension |

Portun never reads an API key: the provider's SDK finds its own credentials. See
[`llm.md`](llm.md) for providers and fixtures.

### Operator constraints

These sections are optional. Omission leaves the corresponding resource unrestricted
by the operator. Generated plans must also obey `[plan]`. Text-mode `portun check`
prints active constraints before diagnostics. JSON output retains its existing schema.

| `[limits]` | Nonnegative integer maximum per execution |
|---|---|
| `max_sink_calls` | All declared sink calls, including MCP |
| `max_llm_calls` | Provider attempts, including planning and extraction retries |
| `max_steps` | Executed statements except record and extern declarations, plus comprehension iterations |

| `[budgets.<tool>]` | Meaning |
|---|---|
| `calls` | Required nonnegative integer call cap, including reads |
| `sum` | Optional name of a parameter requiring trusted input of type `int` or `float` |
| `max` | Finite nonnegative total, required exactly when `sum` is present |
| `failures` | Optional positive integer threshold for consecutive failures of this tool |

Use the Python function name or the remote MCP name (quote names containing dots).
Every budget must resolve to a declaration. Missing tools or unsuitable parameters
give `E225`. Runtime sums include defaults. Negative values, booleans and nonfinite
amounts stop the run. Amounts are added as exact fractions of their decimal spelling.
Each tool reserves its allowance before sink approval. `R324` logs the reason and
counters and stops the run. The failure threshold trips immediately after the last
failed call. See [failure responses](operators.md#failure-responses).

| `[policy]` | Allowed values |
|---|---|
| `allowed_sinks` | List of `local`, `external`, `public`, `dangerous`. An empty list forbids all sinks. |
| `allowed_tools` | List of tool names, including read-only externs. An empty list forbids all externs. |

Both lists apply when present. Forbidden declarations, even unused ones in a tools
file, fail the check with `S026` before execution or planning. Dispatch repeats the
policy check. The planner receives the active constraints. No flag disables them.

## 12. Command line

| Command | What it does |
|---|---|
| `portun init [dir]` | creates `portun.toml`, `main.portun` and a `.gitignore` for logs in `dir` (default current directory). Existing files are preserved. The program loads definitions with `use` |
| `portun check [paths ...] [--format text\|json]` | checks files, or every `.portun` file under a directory (hidden directories skipped), without running them; with no path, the `[project] entry` of the nearest `portun.toml` |
| `portun run file [options]` | checks the program and runs it only if the check found no errors (there is no option to skip the check) |
| `portun test [--no-real-effects] [paths ...]` | checks programs, then runs their `test` blocks. The flag requires scripts for sink calls |
| `portun plan --tools TOOLS "request" [options]` | experimental: a model writes a program from the request, once, with only what the tools file declares; it is checked with the rules of a plan, shown with a summary, and run only if a person approves it ([Plans](plans.md)) |
| `portun fmt [paths ...] [--check]` | formats programs in place (with `--check`, writes nothing and reports the files it would change); with no path, the current directory is searched (§12.1) |
| `portun explain CODE` | prints the page for a diagnostic code (any case), such as `S001` |
| `portun explain std.http` | prints a definition that ships with Portun (`std.<name>`, `demo.<name>`), with its labels, as `use` loads it |
| `portun mcp inspect SERVER` | starts or reaches the MCP server `[mcp.SERVER]` of the nearest `portun.toml` and prints an `extern mcp` block for its tools: a draft that fails the check (`E218`) until each tool says what it does ([`mcp.md`](mcp.md)) |
| `portun lsp [--stdio]` | starts the language server on stdin and stdout, its only transport (`--stdio`, which many editors pass, changes nothing; needs the `lsp` extra: `pip install "portun[lsp]"`) |
| `portun version` | prints the version (also `portun --version`) |

Options of `portun run`:

| Option | Meaning |
|---|---|
| `--audit-log PATH` | where to append the audit log (default: `[audit] log`, else `audit.jsonl` next to the program) |
| `--audit-content` | write full values, prompts and answers to the audit log |
| `--approvals interactive\|deny\|command` | ask a person on the terminal (default; denied when stdin is not a terminal; `y` or `yes` approves, and `a` or `always` too where `remember` offers it), deny every approval, or ask the command of `[approvals]` ([Approvals](approvals.md#asking-a-command); a usage error without that section) |
| `--mark-untrusted`, `--no-mark-untrusted` | force source marks on or off for untrusted print output. Escaping on the terminal stays on |
| `--llm-fixture PATH` | answer every LLM call with the fake provider described by a JSON file; no real model is called, whatever `[llm] provider` says |
| `--set NAME=VALUE` | replace a value of `[vars]` for this run. Only a name that the table has, and a value of the type written there (a string, a whole number, a number, `true` or `false`; not a list); anything else is a usage error and nothing runs. The value is trusted, like the table: the person who starts the program decides it. Each replacement is written to the audit log |
| `--verbose` | print a line on stderr for every sink call and model call as it happens (function, place, decision; for a model call its model, duration and reported tokens), and the totals at the end; never a value, a prompt or an answer. Control characters are escaped, and a private model name is shown as `private model` |

Options of `portun plan` (experimental, [Plans](plans.md)): `--tools PATH` (required) names
the file of `use` lines and `extern` declarations that is everything the plan may call. The
request is the argument, or the UTF-8 file of `--request-file PATH`, never both; text you pass
as the request gets your trust, so never pass text that someone else wrote.

| Option | Meaning |
|---|---|
| `--request-file PATH` | read the request from a file instead of the command line |
| `--mark-untrusted`, `--no-mark-untrusted` | as for `portun run`, applied to the running program |
| `--print-only` | show the plan and its summary on stdout, and run nothing |
| `--approvals interactive\|deny\|command` | who approves the plan and every approval it asks for: the terminal (default; `Run this plan? [y/N]`, and the plan does not run without a terminal), nobody, or the command of `[approvals]`, which gets a request of kind `plan` |
| `--audit-log PATH` | where to append the audit log (default: `[audit] log`, else `audit.jsonl` next to the tools file); the request and every attempt of the planner are always written in full |
| `--audit-content`, `--verbose`, `--llm-fixture PATH`, `--set NAME=VALUE` | as for `portun run`; the fixture also answers the planner |

There is no option that skips the check or the approval. The planner is the provider and the
model of `[llm]`; without one (and without `--llm-fixture`) the command is a usage error.
The summary lists every value that reaches a parameter of rule 5 and where it comes from; a
value of the request is shown with each sentence of the request it is in, because the rule
checks that the value is there, not what the request says about it
([Plans](plans.md#what-rule-5-does-not-check)).

`portun check` prints diagnostics on stdout, followed by a summary line in the text format.
Without a path it checks the entry of the project only, and says so first: which file it
chose, and how many other `.portun` files of the project it left out (`portun check .`
checks them all). With `--format json` that note goes to stderr.
`portun run` prints the program's output on stdout and diagnostics on stderr. `portun test`
prints one line per test (`ok` or `FAILED`), then the output and error of each failed test, then
a summary.

A file audit log (schema 2) has `schema_version`, `portun_version` and `run_id` on every
line. The entry of a sink call or an MCP read that was allowed has a `call_id`, and a
`result` entry with the same `run_id` and `call_id` follows the call: `succeeded` if the
function returned a value of the declared type, `failed` if the Python function of a `local`
sink raised an error before it returned, and `unknown` otherwise (an error of any other sink
or of an MCP tool, an interruption, or a value of the wrong type). A blocked call has no
result, and a missing result means the outcome is unknown. Lines already in a file keep their
format ([ADR-0099](DECISIONS.md)).

```bash
portun init my-agent
portun check
portun check examples/ --format json
portun run main.portun --approvals deny --audit-log logs/audit.jsonl
portun run main.portun --llm-fixture tests/fixtures/compromised.json --audit-content
portun plan --tools tools.portun --print-only "Email the summary to bob@example.com."
portun test
portun fmt --check
portun explain S001
```

| Exit code | Meaning |
|---|---|
| `0` | success (for `portun test`, also when no tests are found) |
| `1` | problems found: diagnostics from `check`, a program that was not run or stopped with an error, a failed test, a file `fmt` could not format or, with `--check`, would reformat, an MCP server that `mcp inspect` could not read, or a command that could not finish (`init` into existing files, `lsp` without pygls, an error page that is not installed) |
| `2` | usage error: invalid arguments, a file that cannot be read, an invalid `portun.toml` or fixture, an unknown error code for `explain` |

### 12.1 Formatting

`portun fmt` changes layout only: four spaces per block, one space around binary operators,
`->` and `=` in assignments, none inside brackets, before `(` or `[` of a call or index, around
`.`, after a unary sign or around `=` of a keyword argument or an unannotated default; one space
after `,`, `;` and `:` (none after `:` in a slice); two spaces before an inline comment; at most
two blank lines at the top level and one in a block, none at the start of a file or of a block;
no trailing spaces, and one newline at the end. It keeps every comment (a full-line comment is
indented like the block it belongs to), every line break inside a statement (continuation
lines keep their indentation relative to the statement) and the exact text of every literal. It
does not wrap long lines. The formatted text is parsed again and must give the same syntax tree,
and formatting it again must not change it; otherwise the file is left unchanged and reported as
an error (ADR-0063). A file with a syntax error is reported with its diagnostic and left
unchanged. The language server offers the same formatting as Format Document.

## 13. Diagnostics

Every problem has a code:

| Range | Kind | Found by |
|---|---|---|
| `E1xx` | syntax errors | the parser; it stops at the first one |
| `E2xx` | name, declaration, type and arity errors | the resolver and the declaration checks |
| `S0xx` | security errors | the label checker, and again the runtime |
| `R3xx` | runtime errors that are not security violations | the interpreter |

The label checker only runs when there are no `E` errors, so fixing those can reveal security
errors. The text format shows the code, the message, the position (`file:line:col`), the source
line with carets and a label, and then lines starting with `=`: the `flow:` of a security error
(how the value got its label, up to six steps), `note:` lines (for a runtime error, the call
stack) and `help:` lines with a fix. See the examples above.

`portun check --format json` prints a JSON array with one object per diagnostic. Columns are
1-based and `end_col` is exclusive. For the `S001` example in [Sinks](#sinks)
(shortened):

```json
{"code": "S001", "severity": "error", "message": "untrusted value reaches a trusted parameter",
 "file": "example.portun", "line": 14, "col": 16, "end_line": 14, "end_col": 28,
 "label": "parameter `to: dest[str]` requires a trusted value",
 "flow": [{"expr": "read_inbox()", "file": "example.portun", "line": 13,
           "label": "untrusted, private"}, ...],
 "notes": [],
 "help": ["check it against a trusted list:  allowlist.match(email.sender, <trusted list>)", ...]}
```

`portun explain CODE` prints the page of a code, with an example and its fix. Every code:

| Code | Title | Code | Title |
|---|---|---|---|
| [`E101`](errors/E101.md) | invalid character | [`E102`](errors/E102.md) | unterminated string |
| [`E103`](errors/E103.md) | invalid escape sequence | [`E104`](errors/E104.md) | invalid number literal |
| [`E105`](errors/E105.md) | indentation error | [`E106`](errors/E106.md) | unbalanced brackets |
| [`E110`](errors/E110.md) | missing token | [`E111`](errors/E111.md) | invalid syntax |
| [`E112`](errors/E112.md) | invalid assignment target | [`E113`](errors/E113.md) | unsupported feature |
| [`E114`](errors/E114.md) | statement outside its block | [`E115`](errors/E115.md) | invalid f-string |
| [`E116`](errors/E116.md) | invalid call arguments | [`E117`](errors/E117.md) | invalid parameter list |
| [`E201`](errors/E201.md) | name is not defined | [`E202`](errors/E202.md) | cannot modify a variable of an enclosing scope |
| [`E203`](errors/E203.md) | cannot modify a temporary value | [`E204`](errors/E204.md) | duplicate declaration |
| [`E205`](errors/E205.md) | declared name cannot be redefined | [`E206`](errors/E206.md) | invalid type annotation |
| [`E207`](errors/E207.md) | unknown record field | [`E208`](errors/E208.md) | wrong arguments |
| [`E209`](errors/E209.md) | name cannot be used as a value | [`E211`](errors/E211.md) | undeclared function |
| [`E212`](errors/E212.md) | invalid decorator | [`E213`](errors/E213.md) | invalid sink declaration |
| [`E214`](errors/E214.md) | only allowed in a test | [`E215`](errors/E215.md) | cannot load declarations |
| [`E216`](errors/E216.md) | extern result without its labels | [`E217`](errors/E217.md) | unknown project value |
| [`E218`](errors/E218.md) | MCP tool without a declared effect | [`E219`](errors/E219.md) | unknown MCP server |
| [`E220`](errors/E220.md) | unknown allowlist | [`E221`](errors/E221.md) | invalid allowlist |
| [`E222`](errors/E222.md) | declaration in a generated plan | [`E223`](errors/E223.md) | human.choose() needs a list of strings, a string reason and a boolean other |
| [`E224`](errors/E224.md) | human.approve() needs a boolean publish flag | [`E225`](errors/E225.md) | invalid tool budget |
| [`E226`](errors/E226.md) | llm.extract() cannot fill a record with trusted fields | | |
| [`S001`](errors/S001.md) | untrusted value reaches a trusted parameter | [`S002`](errors/S002.md) | private value reaches a public sink |
| [`S003`](errors/S003.md) | sink called under untrusted control flow | [`S010`](errors/S010.md) | undeclared Python module |
| [`S011`](errors/S011.md) | blocked operation in a pure Python module | [`S012`](errors/S012.md) | allowlist options are not trusted |
| [`S013`](errors/S013.md) | approval reason is not trusted | [`S014`](errors/S014.md) | program too complex to check |
| [`S015`](errors/S015.md) | module with sources or sinks declared as pure | [`S016`](errors/S016.md) | value assembled from several allow list choices |
| [`S017`](errors/S017.md) | declaration does not match the definition that ships with Portun | [`S018`](errors/S018.md) | extern declaration does not match the Python function |
| [`S019`](errors/S019.md) | declaration says less than the standard library function does | [`S020`](errors/S020.md) | MCP tool does not match its declaration |
| [`S021`](errors/S021.md) | private value reaches a read-only extern | [`S022`](errors/S022.md) | value of a plan not named by the person |
| [`S023`](errors/S023.md) | model of a plan is not the configured one | [`S024`](errors/S024.md) | the other flag of human.choose() is not trusted |
| [`S025`](errors/S025.md) | publication requires a trusted flag and trusted control | [`S026`](errors/S026.md) | operator policy forbids this tool |
| [`S027`](errors/S027.md) | extern function did more than its declaration allows | [`S028`](errors/S028.md) | this Python refuses the audit hook of Portun |
| [`R301`](errors/R301.md) | missing record field | [`R302`](errors/R302.md) | name not defined |
| [`R303`](errors/R303.md) | type error | [`R304`](errors/R304.md) | index out of range |
| [`R305`](errors/R305.md) | key not found | [`R306`](errors/R306.md) | division by zero |
| [`R307`](errors/R307.md) | assertion failed | [`R308`](errors/R308.md) | recursion too deep |
| [`R309`](errors/R309.md) | invalid value | [`R310`](errors/R310.md) | unknown attribute or method |
| [`R311`](errors/R311.md) | wrong arguments | [`R312`](errors/R312.md) | cannot modify this value |
| [`R313`](errors/R313.md) | not available | [`R314`](errors/R314.md) | approval denied |
| [`R315`](errors/R315.md) | cannot write the audit log | [`R316`](errors/R316.md) | cannot load a Python module or function |
| [`R317`](errors/R317.md) | error in Python code | [`R318`](errors/R318.md) | invalid answer from the model |
| [`R319`](errors/R319.md) | LLM call failed | [`R320`](errors/R320.md) | MCP server failed |
| [`R321`](errors/R321.md) | limit of a plan reached | [`R322`](errors/R322.md) | invalid arguments to human.choose() at run time |
| [`R323`](errors/R323.md) | invalid publish flag for human.approve() at run time | [`R324`](errors/R324.md) | operator limit reached |
| [`R325`](errors/R325.md) | llm.extract() cannot fill a record with trusted fields | | |
