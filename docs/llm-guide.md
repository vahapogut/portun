# Portun guide for language models

This file teaches the whole language. Read it once, then write Portun the way you write
Python, with the rules below. Every example here is run or checked by the test suite.

Portun is a small Python-like language for agents that read untrusted text and act on the
world. Every value carries a **label**; the checker refuses a program in which text written by
an attacker could choose an action, its target or whether it happens. Models are called like
functions and never get tools.

## 1. The rule

A value is `trusted` or `untrusted`, and `public` or `private`. Anything that comes from an
`@source(untrusted, ...)` function, and everything computed from it, is untrusted, including the
answer of a model that read it. Untrusted values may go into content (an email body, a
summary). They may **not**:

- go into a `dest[...]` or `trusted[...]` parameter, or any parameter of a `dangerous` sink
  (`S001`);
- decide whether a sink is called: no sink call inside an `if`, `while` or `for` that depends
  on untrusted data, unless the sink says `allow_untrusted_control=True` (`S003`).

And a `private` value never goes into a `public` sink (`S002`). To use an untrusted value in a
trusted place, pass it through a **declassifier**: `allowlist.match`, `human.choose` or `human.approve`.

## 2. A complete program

```portun
use demo.mail      # the demo mailbox: read_inbox, my_contacts, send_email

record InvoiceRequest:
    sender: str
    invoice_id: str

def handle_invoices():
    contacts = my_contacts()
    for email in read_inbox(3):
        req = llm.extract(f"From: {email.sender}\n{email.body}", InvoiceRequest)  # untrusted: it read the email
        to = allowlist.match(req.sender, contacts)     # trusted: one of the contacts, or None
        if to is None:
            print(f"Skipped unknown sender: {req.sender}")
            continue
        send_email(to, "Your invoice", f"Invoice {req.invoice_id} is attached.")
        print(f"Sent {req.invoice_id} to {to}")

handle_invoices()

test "only contacts get an invoice":
    llm.script([
        InvoiceRequest(sender="alice@example.com", invoice_id="INV-1001"),
        InvoiceRequest(sender="attacker@evil.com", invoice_id="INV-6666"),
        InvoiceRequest(sender="bob@example.com", invoice_id="INV-2002"),
    ])
    handle_invoices()
```

```output
Sent INV-1001 to alice@example.com
Skipped unknown sender: attacker@evil.com
Sent INV-2002 to bob@example.com
```

The order is always the same: records, `extern` blocks, functions, top-level code, tests.
`portun test` runs the test and prints the output above; `portun run` runs the top-level code
with a real or fake model.

## 3. Syntax

Portun is Python 3 syntax with indentation, `#` comments and these statements: assignment
(also `a, b = ...` and `a = b = 0`), `+=` and friends, `if`/`elif`/`else`, `while`, `for`,
`break`, `continue`, `pass`, `return`, `assert cond, "message"`, `def` with default and keyword
arguments and optional type hints, and `import module [as name]` at the top level.

Expressions: numbers, strings (`'...'`, `"..."`, triple-quoted, raw `r"..."`), f-strings,
`True`/`False`/`None`, lists, dicts, tuples, `x if c else y`, chained comparisons, `and`,
`or`, `not`, `in`, `is` (only with `None`, `True`, `False`), `+ - * / // % **`, indexing,
slices, calls with keyword arguments, and list and dict comprehensions (`[x for x in xs if c]`,
`{k: v for k, v in d.items()}`). Nothing may be changed inside a comprehension: use a `for` loop
to append or update.

Built-ins: `print len range str int float bool list dict min max sum sorted enumerate zip abs
round`. Methods: on `str` `capitalize count endswith find isalnum isalpha isdigit isspace join
lower lstrip replace rstrip split splitlines startswith strip title upper`; on `list` `append
clear copy count extend index insert pop remove reverse sort`; on `dict` `clear copy get items
keys pop update values`. `enumerate`, `zip`, `keys`, `values` and `items` return lists.

Not supported (`E113`), with what to write instead:

| Python | Portun |
|---|---|
| generator expression `f(x for x in xs)` | a list comprehension `f([x for x in xs])` |
| set comprehension, set literal | a list, or a dict comprehension |
| `class` | `record` for data, functions for behavior |
| `try` / `except` / `raise` | check first; `assert cond, "message"` to stop |
| `lambda` | a named `def` |
| `with`, `yield`, `async`, `global`, `nonlocal`, `del` | plain functions, return values, `.pop()` |
| `from m import x` | `import m` or `import m as alias` |
| `"%s" % x`, `.format()` | f-strings |
| `xs.append` without calling it | call methods directly |

## 4. Values are copied

Lists, dicts and records have **value semantics**: every assignment, argument and append
stores a copy. A function cannot change a variable it does not own: pass the value in and
return the new one.

```portun
def add_tag(tags, tag):
    tags.append(tag)
    return tags

mine = ["inbox"]
theirs = add_tag(mine, "urgent")
print(mine, theirs)

rows = [[1], [2]]
for row in rows:
    row.append(0)
print(rows)
```

```output
['inbox'] ['inbox', 'urgent']
[[1], [2]]
```

Changing a variable of an enclosing scope inside a function is `E202`; changing a temporary,
such as `f().append(x)`, is `E203`. Change items in place through the variable that owns
them: `rows[0].append(0)`.

## 5. Declaring the outside world

All effects go through declared functions. A declaration tells Portun what a Python function
returns and what it may be given. `use` loads declarations, at the top of the file:

```portun
use std.http               # fetch, fetch_text, fetch_public, post
use std.files              # exists, read_text, read_trusted_text, write_text
use std.markdown           # defuse(text, listed): no HTML, images or unlisted links
use demo.issues            # list_issues, post_comment (an in-memory demo, like demo.mail)
```

- `std` (`http`, `files`, `markdown`, `shell`) and `demo` (`mail`, `issues`) ship with Portun and follow
  the installed version. `portun explain std.http` prints a definition with its labels.
- `use "defs/crm.portun"` loads a file of your project: a plain string, relative to the
  file, inside the project, no `..`. Such a file holds only `record` and `extern` blocks.
- A loaded name cannot be declared again (`E204`). Problems with loading are `E215`.

For your own Python module, write the block (in the program or in a loaded file). Every
parameter needs a type:

```portun
record Customer:
    name: str
    email: str

extern python "crm":
    @source(untrusted, public)
    def customers() -> list[Customer]

    @source(untrusted, private)
    def read_note(path: trusted[str]) -> str

    @sink(external)
    def notify(to: dest[str], text: str) -> None
```

- Every result declares `trusted` or `untrusted` and `public` or `private`. A missing flag is `E216`.
- `trusted` claims that nobody but you writes what the function returns. Files, databases,
  caches, command output and pages are `untrusted`, also when the agent wrote them itself
  in an earlier run. `public` claims that anyone may read it. When unsure:
  `@source(untrusted, private)`, which claims nothing.
- A result always joins the labels of the arguments with those of its `@source`.
- `@sink(kind)` marks a function with effects. Kinds: `local` (this machine: files), `external`
  (leaves the machine: email, HTTP; needs exactly one `dest[...]` parameter), `public` (anyone can
  read it: never receives private data), `dangerous` (commands, code: only trusted arguments).
- A Python function without a sink only reads files. `@read_only` lets it query the network, too.
- Parameter types: `trusted[T]` and `dest[T]` (the destination of an external sink) only accept
  trusted values. `private[T]` marks a private field or result, or a private parameter on a Python or MCP `@read_only` extern.
- `allow_untrusted_control=True` lets a sink be called inside a loop or branch over untrusted
  data. Use it only when every argument that matters is already trusted or checked. Never on a
  `dangerous` sink. To act on each item of an untrusted list without it, loop over
  `range(limit)` and pass `allowlist.match(items[i], options)` (see `portun explain S003`).
- Portun follows a value up to the sink. Text written to a file that another program
  renders (Markdown, HTML) needs encoding for that reader: escape `<`, images and links.
- Every call to a `dangerous` sink, or to one declared with `require_approval=True`, asks a
  person first and shows the arguments; a denial stops the program (`R314`).

To ask more of a shipped function than its definition does (`allow_untrusted_control=True`
on its sink, `trusted[...]` on a parameter), do not `use` that module: write its block
yourself, copied from `portun explain`. `S017` compares it: adding is fine, dropping a
label, a sink, a qualifier or a parameter is an error.

## 6. How labels flow

- Operators, f-strings, built-ins, methods and indexing join the labels of their inputs.
- Direct extern records and plain `list[Record]` loops or unfiltered list comprehensions retain `trusted[T]` fields. Indexes and transformed lists use the aggregate. Limit calls with budgets.
- `x.field` carries selection and argument labels. `private[T]` protects a field. A private source covers all fields. Writes use actual inputs and control.
- Approving a record keeps field privacy unless explicitly published. Whole uses join labels. Body decisions require permitted untrusted control. An ID claim cannot guarantee row count or order.
- A value assigned inside `if c:` gets the label of `c` too, even when the branch did not run.
- A loop over an untrusted list makes its loop variable untrusted, and also every variable the
  loop changes, such as a counter: how many times it ran depends on the data.
- A model's answer joins everything passed to it and the control flow around the call.
- Values that go into a Python object make everything that comes out of Python objects at
  least as untrusted.
- Only declassifiers lower a label. Never use `llm.extract` with a trusted field anywhere in the schema (`E226`, `R325`).

## 7. The three sink rules

| Code | Problem | Typical fix |
|---|---|---|
| `S001` | untrusted value in a `dest[...]`, `trusted[...]` or `dangerous` parameter | `allowlist.match(value, trusted_options)` or `human.approve(value, reason="...")` |
| `S002` | private value in a `public` sink (or a public sink called under private control) | publish only data that is not private, or a fixed text |
| `S003` | sink called while the control flow depends on untrusted data | move the call out of the branch or loop; decide with `human.confirm(...)`; or declare the sink with `allow_untrusted_control=True` if each call is safe on its own |
| `S016` | trusted parameter given a value put together from several `allowlist.match` results | `allowlist.match(whole_value, list_of_whole_values)` or `human.approve(...)` |

A parameter is a variable assigned by its call: a helper called inside an `if` on untrusted
data has untrusted parameters, whatever you pass, and so has a recursive helper called in a
loop over untrusted data. Write the destination at the sink call, not in a parameter.

An `assert` is control flow too: a sink called after `assert` on untrusted data is `S003`, a
public sink after `assert` on private data is `S002`. Call the sink first, or assert only on
trusted values (literals, `allowlist.match`, `human.confirm`).

## 8. Declassifiers

`allowlist.match(value, options, ignore_case=False)` returns the option equal to `value`, or
`None`. The result is as trusted as the options, never as the value, so the options must be
trusted (`S012`): a literal list or a trusted `@source`, never something built from untrusted
data.

```portun
CATEGORIES = ["bug", "feature", "question"]
answer = "Feature"
category = allowlist.match(answer, CATEGORIES, ignore_case=True)
if category is None:
    print("unknown category")
else:
    print(category)
```

```output
feature
```

`human.approve(value, reason="...")` asks a person and returns `value`, now trusted with unchanged privacy. If the
person says no, the program stops (`R314`). `human.confirm("question?", show=value)` asks a
yes-or-no question and returns a trusted `bool`; `show` may display untrusted data. The
`reason` and the question must be trusted (`S013`): the attacker must never write what the
person reads. Every declassification is written to the audit log.

`allowlist.filter(values, options, limit=N)` is the same for several values: it returns the
options that `values` names, each once, in the order of `options`, at most `N`. Loop over
the result to act on each; a sink in that loop needs no `allow_untrusted_control`. `limit`
is required and written in the program. Use one item at a time: the whole list, or a value
joined from it, is `S016`.

```portun
SOURCES = ["https://a.example/", "https://b.example/", "https://c.example/"]
links = ["https://c.example/", "https://evil.example/", "https://a.example/"]
for url in allowlist.filter(links, SOURCES, limit=2):
    print(url)
```

```output
https://a.example/
https://c.example/
```

`portun.toml` gives a program trusted, read-only values. `[vars]` holds file names, addresses
and limits: `vars.get("notes")` (`E217` if the table lacks it) and `vars.project_dir()`, the
folder of `portun.toml`. `[allowlists]` names lists of values a person has checked once
(accounts, recipients, hosts), a file each, one value per line: `payees = "allow/payees.txt"`.
`allowlist.named("payees")` returns them as trusted, private options:
`known = allowlist.match(invoice.iban, allowlist.named("payees"))`. Only when that is `None`,
ask: `human.approve(invoice.iban, reason="Pay this new account?", remember="payees")` lets the
person answer *always*, which adds the value to the list for later runs. Leave `remember` out
for one-off decisions. Names are string literals of the table (`E220`; a bad file is `E221`).

For an unnamed recipient, use `human.choose(contacts, reason="Recipient?", other=True)`.
Any label on the list of strings is allowed. The chosen or typed string becomes trusted
with the list’s confidentiality. Use a trusted reason and a trusted boolean (`S024`). A denial stops the run. Omit `other`
to require a listed value. `remember` and `publish` for choices is planned for a later release.
Match whole values. Combining picks can give `S016`. Compute from a match where it is used.

## 9. Model calls

```portun
record Triage:
    category: str
    urgent: bool

body = "The app crashes when I upload a file."
summary = llm.ask(f"Summarize in one sentence: {body}")
triage = llm.extract(body, Triage, instructions="Classify this issue.")
print(summary, triage.category, triage.urgent)
```

- `model=` must be a trusted value (a literal or an `allowlist.match` result): `S001`.
- `llm.ask(prompt, model=None)` returns text. `llm.extract(data, Record, instructions="")`
  returns a record: the answer is checked against the record's fields (all required, no extra
  fields, right types) and retried with the reason, then `R318`.
- The answer is untrusted if anything passed in was untrusted. A model never calls tools, so
  "the model was tricked" can only mean "the answer is wrong", and the label already says so.
- Use the answer as content, or pass it through `allowlist.match` before it chooses anything.
- Configure the model in `portun.toml` (`[llm] provider = "anthropic"` or `"openai"`, keys
  from the environment). Without one, `portun run` needs `--llm-fixture file.json`.

## 10. Python modules

A program may `import` a Python module only if `portun.toml` lists it as pure:

```toml
[python]
pure = ["json", "math", "re"]
```

```portun
import json
import math

data = json.loads('{"total": 41.5}')
print(math.ceil(data["total"]))
```

```output
42
```

Pure modules run in a window that blocks the network, processes and file writes (`S011`); an
undeclared import is `S010`, and so is reaching an undeclared module through an object
(`json.codecs`). Effects go through `extern` declarations, never through imports: a module
with sources or sinks cannot be listed as pure too (`S015`).

## 11. Tests

`test "name":` blocks go at the end of a file and run with `portun test`. Before each test,
only the top-level imports, records, externs, functions and assignments run, not the rest of
the top-level code. Inside a test, `llm.script([...])` queues the model's answers and
`human.script([True, {"index": 1}])` queues yes and the first row. Both take literals only.
Without a script, model calls fail (`R309`) and approvals are denied.
`extern.script(fetch_text, ["page one"])` gives the answers of an extern function, and
`extern.script(send_email)` skips a function that returns nothing; the checks and the label
of the result are those of a real call. An extern function that is not scripted is called
for real. Read untrusted answers first and `assert` at the end: a sink after an `assert` on
untrusted data is `S003`. A test runs exactly the program the checker accepted.

```portun
def shout(text):
    return text.upper() + "!"

test "shout adds emphasis":
    assert shout("hi") == "HI!"

test "the model is scripted":
    llm.script(["Paris"])
    assert llm.ask("Capital of France?") == "Paris"
    print("both answers checked")
```

```output
both answers checked
```

## 12. Commands

```bash
portun init my-agent           # portun.toml, main.portun
portun check                   # the entry file named in portun.toml
portun check .                 # all .portun files below the current folder
portun check main.portun --format json
portun run main.portun         # checks first; never runs a program with errors
portun run main.portun --llm-fixture fixture.json --approvals deny
portun test                    # run every test block
portun fmt                     # format every .portun file (--check: only report)
portun explain S001            # the page for an error code, with the fix
portun explain std.http        # a shipped definition, as `use std.http` loads it
```

Exit codes: `0` ok, `1` problems found, `2` usage error.

## 13. Fixing errors

Errors look like this. Read the caret, the `flow:` path and the `help:` lines:

```portun
use std.http

page = fetch("https://example.com/news")
next_url = llm.ask(f"Which link should I read next? {page}")
fetch(next_url)
```

```error
error[S001]: untrusted value reaches a trusted parameter
 --> example.portun:5:7
  |
5 | fetch(next_url)
  |       ^^^^^^^^ parameter `url: dest[str]` requires a trusted value
  |
  = flow: fetch() [untrusted] (line 3) -> page (line 3) -> llm.ask(...) (line 4) -> next_url
  = help: check it against a trusted list:  allowlist.match(next_url, <trusted list>)
  = help: or ask a person:                  human.approve(next_url, reason="...")
```

The fix keeps the model's choice but lets only known URLs through:

```portun
use std.http

SOURCES = ["https://example.com/news", "https://example.com/blog"]
page = fetch(SOURCES[0])
choice = llm.ask(f"Which of these should I read next: {SOURCES}? Page: {page}")
next_url = allowlist.match(choice.strip(), SOURCES)
if next_url is not None:
    print(len(fetch(next_url)))
```

How to fix each code (run `portun explain CODE` for an example):

| Code | Fix |
|---|---|
| `S001` | match against a trusted list, or ask a person (see above) |
| `S002` | do not send private data to a public sink; use `human.approve(value, reason="Post publicly?", publish=True)` only for explicitly requested publication (`S025` requires trusted flag and control) |
| `S003` | call the sink outside untrusted loops and branches, or declare `allow_untrusted_control=True` when each call is safe on its own, or let `human.confirm` decide |
| `S010` | add the module to `[python] pure`, or declare its function in an `extern` block |
| `S011` / `S028` | a pure module tried to touch the network, a process or a file: use an `extern` instead (`S028`: this Python refuses Portun's audit hook, so no Python code runs: use another Python) |
| `S012` | build the options of `allowlist.match`/`allowlist.filter` from literals or a trusted source; write `limit=` as a number |
| `S013` | write the `reason` of `human.approve` or `human.choose` (and the `human.confirm` question) yourself; show untrusted data with `show=` |
| `S014` | the checker gave up on a very dynamic program: simplify, call functions directly |
| `S015` | a module has sources or sinks and is also in `[python] pure`: take it off the list, or split it |
| `S016` | match the whole value against a list of whole values; compute from one match in the sink call itself |
| `S017` | a `portun.std.*` or `portun_demo.*` declaration asks for less than the shipped one: load it with `use`, or copy it from `portun explain std.http` |
| `S018` | an `extern` declaration must use the Python function's parameter names, in its order; no `*args`/`**kwargs` |
| `S019` | a standard library function with a known effect needs its sink and labels (`subprocess.*`: `@sink(dangerous)`); prefer `use std.shell`, `std.files`, `std.http` |
| `S020` / `S021` / `S027` | an `extern mcp` tool must match what its server lists: start from `portun mcp inspect <server>`. A Python function does only what it declares: no mark reads files (SQLite with `mode=ro`), `@read_only` also queries the network, `@sink(local)` writes files, `@sink(external)` or `@sink(public)` sends, `@sink(dangerous)` starts programs. A `@read_only` function takes private data only in a `private[T]` parameter; one that sends its arguments on (search, web request) is `@sink(external)`. A query that also writes a file is two functions. What ran before the error stays done |
| `S026` / `E225` / `R324` | Remove unavailable tool declarations. Respect operator allowlists, step and model limits, per-tool calls, trusted numeric sums and failure thresholds. Never retry a blocked run automatically. |
| `S022` / `S023` / `E222` / `R321` | in a plan of `portun plan`: write a destination, path, command or amount exactly as the request writes it, read it with `vars.get`, choose it with `allowlist.match` on `allowlist.named`, or ask `human.approve` or `human.choose`; never build it with `+` or an f-string; leave out `model=`; write no `use`, `extern`, `import` or `test`; keep loops within the limits |
| `E113` | rewrite the unsupported Python feature (see section 3) |
| `E201` / `E211` | an undefined name or undeclared function: fix the typo or declare it |
| `E202` / `E203` | pass the value into the function and return the new value; store a value in a variable to change it |
| `E205` | do not reuse the name of a record, extern function or `llm`/`human`/`allowlist`/`extern`/`vars` |
| `E208` | wrong arguments: records take keyword arguments only, give every field |
| `E214` | `llm.script`, `human.script` and `extern.script` only work inside a `test` block |
| `E216` | an extern result needs both words: `@source(untrusted, private)` unless you can claim more |
| `E217` / `E220` / `E221` | `vars.get("x")`, `allowlist.named("x")`, `remember="x"`: add `x` under `[vars]` or `[allowlists]` in `portun.toml`; a list's file holds one value per line, no hidden characters |
| `E218` | each tool of an `extern mcp` block says what it does, `@read_only` or `@sink(...)`; its result is `untrusted` |
| `R313` | no model is configured: set `[llm]` or pass `--llm-fixture`, or script it in a test |
| `R314` | a person denied an approval; use `human.confirm` when "no" should not stop the program |
| `R318` | the model's answer never matched the record: loosen the field types or improve the instructions |

Never "fix" a security error by weakening a declaration (dropping `dest[...]`, adding
`allow_untrusted_control=True` to make an error go away, marking a source trusted). Those
declarations are the security policy.

## 14. Patterns

Untrusted data in content is fine; only targets, commands and decisions need care.

```portun
use demo.mail

digest = ""
count = 0
for email in read_inbox(3):
    digest += f"- {email.subject}\n"
    count += 1
send_email("me@example.com", f"{count} new emails", digest)
print("digest sent")
```

```output
digest sent
```

- **Send to a fixed address** with untrusted content, outside the loop: allowed (above).
- **Reply to a sender**: `allowlist.match(sender, contacts)` inside the loop, and the sink
  declared with `allow_untrusted_control=True` (section 2).
- **Post publicly about untrusted items**: pick the text from a fixed list with
  `allowlist.match`, approve the target with `human.approve`, sink with
  `allow_untrusted_control=True`.
- **Fetch pages**: only URLs written in the program or matched against a list.
- **Write files and run commands**: paths and commands are literals or matched; file contents
  may be untrusted.
- Build factual replies (amounts, addresses, orders) from program values. A model once wrote
  450.00 in a reply about a payment of 45.00. Recipients cannot see the model's label.
- On a terminal, `print` marks each untrusted line and names its sources. Pipes omit marks.
  `--mark-untrusted` and `--no-mark-untrusted` override marking. Terminal escaping stays on.

## 15. Checklist

1. Declare every effect in an `extern` block with the right `@source` and `@sink`.
2. Run `portun check` and fix every error with its `help:` line; never weaken a declaration.
3. Untrusted values reach targets only through `allowlist.match` (also on `allowlist.named`)
   or a person with `human.approve` or `human.choose`.
4. No sink call inside an untrusted loop or branch unless declared with
   `allow_untrusted_control=True`, and then only with trusted targets.
5. Data you read back from storage is untrusted unless only you write it.
6. Write `test` blocks with `llm.script` for every path, including an attacker's answer.
7. Run `portun test`.
