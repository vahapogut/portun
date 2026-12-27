# Decision log

Short architecture decision records (context, decision, consequence). When the design leaves
a choice open, the **more secure** option is chosen and recorded here. Newest entries go at
the bottom. Decisions that would weaken a security invariant (I1–I9, see `SECURITY.md`) are
never made here: they go to the maintainers first.

---

## ADR-0001: Decisions are recorded in this file

- **Context:** Many choices are not fixed by the design and must stay traceable.
- **Decision:** Every such choice gets a short entry here (context, decision, consequence).
  Task lists and working notes stay out of the repository; the roadmap is in the README.
- **Consequence:** One place explains why the code behaves as it does.

## ADR-0002: Single-source version, pre-release until v0.1.0

- **Context:** The version must appear in package metadata and in `portun version`.
- **Decision:** `__version__` in `src/portun/__init__.py` is the only definition; hatchling reads
  it (`[tool.hatch.version]`). Until Phase 7 the version is `0.1.0.dev0` (PEP 440 pre-release of
  0.1.0). The language name is likewise defined once (`LANGUAGE_NAME`); `FILE_EXTENSION` and
  the CLI program name are derived from it.
- **Consequence:** A smoke test checks that installed metadata matches the source version.
- **Update (Phase 7):** the version is `0.1.0`; the VS Code extension carries the same number.
- **Update (ADR-0065):** the extension now shares only the major and minor version.

## ADR-0003: The wheel ships `portun` and `portun_demo`

- **Context:** Examples import `portun_demo.mail` and `portun_demo.issues` through `extern`
  blocks. A newcomer must be able to run the flagship demo right after installation.
- **Decision:** Both packages are included in the wheel. `defs/` will be added as package data
  in Phase 4.
- **Consequence:** The demo modules must never touch the real network or file system.

## ADR-0004: Tests cannot reach the network

- **Context:** Tests must never reach the network or call a real LLM, but nothing enforces it.
- **Decision:** An autouse fixture in `tests/conftest.py` makes `socket.connect`,
  `socket.connect_ex` and `socket.getaddrinfo` fail for anything other than loopback addresses
  and `localhost`. Loopback stays allowed because the standard library uses it internally
  (`socketpair` on Windows, asyncio). Smoke tests prove the guard works.
- **Consequence:** Phase 4 sandbox tests that check socket blocking inside the pure-call window
  must use loopback addresses (or test the audit event directly), otherwise the test guard
  fires before the audit hook.

## ADR-0005: Lint rules include type hints and bandit, and forbid `assert` in `src/`

- **Context:** §10.5 requires type hints everywhere. Security checks written as `assert`
  disappear under `python -O`, which would silently disable enforcement.
- **Decision:** ruff selects `E, W, F, I, B, UP, SIM, C4, PT, RUF, ANN, S`. `S101` (no `assert`)
  applies to `src/`; tests may use `assert`. `ANN401` is ignored because an interpreter
  legitimately handles `Any`. CI also runs `ruff format --check`.
- **Consequence:** Security checks are always explicit `if ...: raise ...`. Necessary
  exceptions (for example `subprocess` in the `shell` backing module) need a `# noqa` with a
  reason.

## ADR-0006: Warnings are errors in the test suite

- **Context:** Deprecation and resource warnings often point at real bugs (unclosed files or
  sockets) that matter for a sandbox.
- **Decision:** pytest runs with `filterwarnings = ["error"]`, `--strict-markers` and
  `--strict-config`.
- **Consequence:** Third-party warnings must be filtered explicitly, with a comment, if they
  ever appear.

## ADR-0007: CI on Linux and Windows with least privilege

- **Context:** The spec asks for CI on Python 3.11–3.13. The main developer works on Windows,
  and Portun handles paths, line endings and audit hooks that differ by platform.
- **Decision:** The matrix covers `ubuntu-latest` and `windows-latest` for 3.11, 3.12 and 3.13.
  The workflow has `permissions: contents: read`, checks out with
  `persist-credentials: false`, and uses no secrets.
- **Consequence:** Actions are referenced by major version tag for now. **Open item:** pin them
  to commit SHAs before the repository is made public.
- **Update (Phase 7):** every action is pinned to a full commit SHA, with the release it
  belongs to in a comment (`# v5.1.0`). Updating a pin is a reviewed change.

## ADR-0008: LF line endings everywhere

- **Context:** Golden output files and diagnostic snapshots are compared byte for byte; a
  Windows checkout with CRLF endings would break them.
- **Decision:** `.gitattributes` sets `* text=auto eol=lf`.
- **Consequence:** Snapshot tests behave the same on every platform.

## ADR-0009: One commit per phase

- **Context:** Each roadmap phase should be reviewable on its own.
- **Decision:** Branch `main`; each finished phase is one commit named `phase N: <summary>`.
- **Consequence:** The history follows the roadmap.

## ADR-0010: No personal contact data in the repository

- **Context:** `SECURITY.md` needs a private reporting channel and the Code of Conduct needs an
  enforcement contact. No project address exists yet, and personal addresses should not be
  committed.
- **Decision:** `SECURITY.md` uses GitHub private vulnerability reporting. The Code of Conduct
  contains a clearly marked placeholder for the enforcement contact.
- **Consequence:** Both must be set up before the repository is made public.

## ADR-0011: The CLI registers only implemented commands

- **Context:** §10.1 lists seven commands; most arrive in later phases.
- **Decision:** Each phase registers its own sub-commands. No stubs that pretend to work.
  `main()` returns an exit code instead of calling `sys.exit`: `0` success, `1` problems found
  (for example security errors), `2` usage error.
- **Consequence:** `portun --help` always describes what actually works.

## ADR-0012: `portun init` is scheduled in Phase 6

- **Context:** §10.1 lists `portun init [dir]`, but no phase in §11 mentions it.
- **Decision:** Implement it with the other developer-experience work in Phase 6.
- **Consequence:** It is part of Phase 6 in the roadmap.

## ADR-0013: Cite only verified sources, and say so when verification is partial

- **Context:** §1.1 asks to verify the evidence links before citing them. Verification on
  2026-12-13 found: the OECD pages, the FIDES blog, both arXiv papers and Ronacher's post load
  and match; the d934 incident was found by Capsule Security (credited by name); the FIDES blog
  shows Python examples but does not say "Python-only" (wording softened); the verified OWASP
  URL is the 2025 edition of LLM01; the OpenText and TechRepublic pages refuse automated
  clients (403) and were confirmed only through search results; Zero is an experimental Vercel
  Labs project, not a Vercel product.
- **Decision:** README and `docs/why.md` use the corrected wording, add the caveat that most
  observed in-the-wild injections were unsophisticated, and mark the two partially verified
  sources in `docs/why.md`.
- **Consequence:** Re-check those two links in a browser before the repository is made public.
- **Update (2026-12-15):** both pages were re-checked in a browser. OpenText matches, but the
  flaw it describes is in Copilot Studio (the agent used an Outlook action), so the wording was
  corrected. TechRepublic confirms the Google and Forcepoint reports but not the caveat about low
  sophistication, which now cites Google's own report.

## ADR-0014: Python-compatible syntax beyond the §4.1 list

- **Context:** §4.1 lists the v0.1 core, but code written by people and LLMs routinely uses a
  few more Python constructs: `for i, x in enumerate(xs)`, `for k, v in d.items()`,
  `return a, b`, `x if c else y`, `a < b < c`, `a = b = 0`, `if c: continue` on one line,
  `;` between statements, triple-quoted and raw strings, and methods such as `str.rstrip`.
- **Decision:** Support tuples (displays and unpacking in assignments and `for` targets),
  conditional expressions, chained comparisons, chained assignment, single-line suites,
  semicolons, triple-quoted/raw strings, `...`, and a few extra **pure** methods
  (`str.lstrip/rstrip/count/isdigit/isalpha/title/splitlines`, `list.insert/remove/count/
  reverse/sort`, `dict.pop/update`). Everything else outside §4.1 is rejected with `E113`
  and a suggestion (classes, `try`, `with`, `lambda`, comprehensions, bitwise operators, ...).
- **Update (ADR-0062):** list and dict comprehensions are supported; generator expressions and
  set comprehensions are still `E113`.
- **Consequence:** None of these can lower a label; the Phase 2 checker treats each result as
  the join of its operands (a conditional expression also joins its condition).

## ADR-0015: Value semantics by copy-on-store, mutation only through owned places

- **Context:** §4.1 requires value semantics for lists, dicts and records so that aliasing can
  never hide a label change.
- **Decision:**
  1. Every *store* deep-copies mutable values: assignment, augmented assignment, parameter
     binding (including defaults), loop variables, container literals, `append`/`extend`/
     `insert`/`update`, `d[k] = v`. A `for` loop iterates over a snapshot of its iterable.
  2. Mutation (`append`, `pop`, `d[k] = v`, `x.f = v`, ...) is only allowed on a *place*
     rooted at a variable of the current scope: `xs.append(1)`, `d[k].append(1)`. Mutating a
     temporary (`f().append(1)`) is `E203`; mutating a variable of an enclosing scope from
     inside a function is `E202` (pass it in and return the new value instead). The runtime
     re-checks both.
  3. Built-ins that return iterators in Python (`enumerate`, `zip`, `dict.keys/values/items`)
     return lists.
- **Consequence:** Every mutable object is reachable through exactly one variable, so a label
  change is always visible at a place the checker can see. Unlike Python,
  `for row in rows: row.append(x)` does not change `rows` (documented in
  `docs/value-semantics.md`).

## ADR-0016: Python imports are rejected until pure modules exist

- **Context:** §4.1 lists `import module as alias`, but I6 forbids undeclared Python modules and
  the `[python] pure` list arrives with `portun.toml` support.
- **Decision:** Imports parse, but every import is reported as `S010` until Phase 4 enables
  declared pure modules. The interpreter also refuses to execute an import (fail closed).
- **Consequence:** No Python code can run from Portun in Phase 1.

## ADR-0017: `portun run` has a single check-then-execute path from Phase 1

- **Context:** I9 requires `portun run` to run the checker first, with no way to skip it.
- **Decision:** `driver.run_file()` always calls `driver.check_source()` (parse, scope checks,
  and later the label checker) and refuses to execute when any error is reported. The CLI has
  no other path to the interpreter.
- **Consequence:** Phase 2 only adds checks inside `check_source()`; the gate is already tested.

## ADR-0018: Diagnostic conventions

- **Context:** Text and JSON diagnostics, snapshot tests and editors need fixed conventions.
- **Decision:** Lines and columns are 1-based; `end_col` is exclusive; columns count Unicode
  code points. File paths are shown with `/` separators. Parsing stops at the first syntax
  error. Tabs in indentation are rejected (`E105`); invalid string escapes are errors (`E103`).
- **Consequence:** Diagnostics are identical on Windows and Linux.

## ADR-0019: `is` only compares with None, True or False

- **Context:** With value semantics, object identity between collections is meaningless.
- **Decision:** `a is b` / `a is not b` require one operand to be `None`, `True` or `False`;
  otherwise the runtime reports `R303` and suggests `==`.
- **Consequence:** No program can observe copy-on-store implementation details.

## ADR-0020: Bounded recursion

- **Context:** A tree-walking interpreter turns deep Portun recursion into deep Python
  recursion.
- **Decision:** Portun calls are limited to a depth of 500 (`R308`). While a program runs,
  the interpreter temporarily raises Python's recursion limit enough to reach that depth and
  restores it afterwards; a Python `RecursionError` is also reported as `R308`.
- **Consequence:** Deep recursion fails with a clear error instead of crashing.
- **Extended by ADR-0131:** programs that run at the same time share the raised limit.

## ADR-0021: Strings are formatted with f-strings only

- **Context:** Python's `%` operator on strings is a second formatting language with its own
  error cases.
- **Decision:** `%` is numeric only; `"..." % x` is `R303` with a hint to use an f-string.
- **Consequence:** One formatting mechanism for the checker to model.

## ADR-0022: Runtime error codes

- **Context:** §9 reserves `R3xx` for non-security runtime errors and names only `R301`.
- **Decision:** `R301` missing record field (Phase 4), `R302` name not defined / used before
  assignment, `R303` type error, `R304` index out of range, `R305` key not found, `R306`
  division by zero, `R307` assertion failed, `R308` recursion too deep, `R309` invalid value,
  `R310` unknown attribute or method, `R311` wrong arguments in a call, `R312` cannot modify a
  value from another scope or a temporary (runtime re-check of `E202`/`E203`).
- **Consequence:** Each code gets a page under `docs/errors/` in Phase 6.

## ADR-0023: Methods are not values

- **Context:** In Python, `add = log.append` creates a bound method that can later change `log`
  from any scope. That would bypass the value-semantics rules (ADR-0015) and hide a label
  change from the checker.
- **Decision:** A method can only be called directly (`xs.append(1)`). Using `xs.append`
  without a call is `R310` ("methods cannot be used as values"). Portun functions and
  built-in functions remain first-class values; they cannot change anything they do not own.
- **Consequence:** Every mutation is a call expression rooted at a variable the resolver can
  see. Phase 2's type information can turn the runtime error into a static one.

## ADR-0024: Resource guards for `*` and `**`

- **Context:** `"a" * 10**12` or `2 ** 10**10` would make the interpreter allocate gigabytes or
  run for minutes instead of reporting an error.
- **Decision:** Sequence repetition may build at most 10,000,000 items, and an integer power
  may produce at most 2^20 bits; larger results are `R309`. `OverflowError` from float
  arithmetic is also `R309`, and a negative number raised to a fractional power is `R309`
  (Python would return a complex number, which Portun does not have).
- **Consequence:** Runaway arithmetic fails fast with a diagnostic. The limits are constants in
  `runtime/values.py`.

## ADR-0025: Examples and docs are executable tests

- **Context:** SPEC Phase 1 requires golden output for `examples/basics/`, Phase 6 requires
  every code block in the docs to be executed, and Portun claims to be Python-compatible.
- **Decision:** Each example has a byte-exact `<name>.expected` file next to it. Examples that
  do not rely on value semantics are also run with CPython (`python -I`) and must print the
  same output. Every ```` ```portun ```` block in a covered doc must be followed by an
  ```` ```output ```` or ```` ```error ```` block, and `tests/docs/` checks it.
- **Consequence:** The compatibility claim and the docs cannot drift from the implementation.
  `docs/value-semantics.md` is covered now; other docs join as they are written.

## ADR-0026: E2xx code assignments

- **Context:** §9 defines the `E2xx` family (name, type and arity errors) but names only `E211`.
- **Decision:** `E201` undefined name, `E202`/`E203` value-semantics mutation rules (ADR-0015),
  `E204` duplicate declaration, `E205` declared or reserved name rebound, `E206` invalid type
  annotation, `E207` unknown record field, `E208` wrong arguments in a call to a record, an
  extern function or a namespace function, `E209` record, extern function or namespace used as
  a value, `E211` call to a function that is not declared, `E212` invalid decorator, `E213`
  invalid sink declaration. `E210` is left unused. Arity errors in calls to functions defined
  with `def` stay runtime errors (`R311`), as in Phase 1.
- **Consequence:** Each code gets a page under `docs/errors/` in Phase 6.

## ADR-0027: Declaration rules

- **Context:** §4.2 describes records, extern blocks, decorators and type qualifiers without
  fixing every edge case.
- **Decision:** `record` and `extern python` are soft keywords and are only allowed at the top
  level. Every extern parameter needs a type. `trusted[T]` and `dest[T]` may only be the
  outermost type of a parameter; `dest[T]` only on parameters of an `external` sink, which
  must have exactly one. `private[T]` may only be the outermost type of an extern return type
  or a record field. A `dangerous` sink can never set `allow_untrusted_control=True`.
  `trusted[T]` on parameters of Portun functions is enforced like on externs (I1 applies to
  every parameter). The names `llm`, `human` and `allowlist` are reserved, and record and extern
  function names cannot be rebound (`E205`), so no code can shadow a declassifier or a sink.
  An undefined name in call position is `E211` ("function ... is not declared"); elsewhere it
  stays `E201`.
- **Consequence:** Declarations are unambiguous and every sink keeps the identity the checker
  analyses.

## ADR-0028: Checker stages

- **Context:** The label checker needs resolved names and valid declarations.
- **Decision:** `check_source` runs parse -> resolver -> declarations -> label checker. The
  label checker runs only when the earlier stages report no `E` errors. Imports stay `S010` in
  Phase 2 even for modules listed in `[python] pure` (ADR-0016); the checker does not read
  `portun.toml` until Phase 4.
- **Consequence:** Fixing name errors can reveal security errors in a second run, which is
  normal for staged compilers.

## ADR-0029: Control label includes early exits and the callee's label

- **Context:** §6.3 defines `control_pc` from enclosing conditions and iterables; §6.2 taints the
  rest of a block after a conditional `continue`/`break`/`return` for data only.
- **Decision (more secure):** the early-exit taint is added to `control_pc` too, because a sink
  after `if untrusted: continue` runs only when untrusted data allows it. When the function
  value being called is itself untrusted (chosen by untrusted data), both pcs of the call are
  joined with its integrity. `assert` does not taint: a failed assert stops the whole program,
  which is denial of service (out of scope, §2).
- **Consequence:** Slightly more `S003` reports, never fewer.
- **Superseded in part:** the sentence about `assert` is replaced by ADR-0068. The program
  stopping is denial of service; what it does after an `assert` that held is not.

## ADR-0030: Static analysis design

- **Context:** Phase 2 requires flow-sensitive label analysis with per-context function analysis,
  memoization and fixed points.
- **Decision:** Abstract interpretation over the AST with one label per variable (sound because
  of value semantics, ADR-0015). Each abstract value has a label and a *shape*: the functions,
  record types and kinds it can be, with element shapes nested up to depth 4. Function contexts
  are keyed by the function, the argument values, `data_pc`, `control_pc` and the environments
  the call can observe: the scopes it closes over and the scopes of closures reachable from its
  arguments, restricted to names that appear inside some function body (a function can only
  observe a variable by reading its name). Late-binding closures therefore see the values their
  variables have at the call. Loops iterate to a fixed point (at most 20 rounds) and recursion
  iterates its summary (at most 10 rounds); if either does not converge, the affected values
  become `(untrusted, private)` and the body is checked again (ADR-0039). Functions that are never called are analysed once with trusted
  parameters of unknown shape, so their own sources and sinks are checked; calling such an
  unknown parameter is skipped because the function never runs. A call reaches every function
  found anywhere in the callee's shape, so an imprecise shape can only add targets. `E210` is
  not used.
- **Consequence:** Analysis cost grows with the number of distinct contexts, which is finite
  and small in practice (a 320-function stress program checks in under a second).

## ADR-0031: Declassifier and LLM rules in the checker

- **Context:** §6.4 fixes `human.approve` (`S013`) and `allowlist.match` (`S012`); §6.4 says
  nothing about who writes the `human.confirm` question.
- **Decision (more secure):** the `question` of `human.confirm` must be trusted too (`S013`), as
  an attacker must not write any prompt shown to the person. `allowlist.match` returns one of
  the options or `None`: its integrity is the options' integrity, and its confidentiality joins
  the options' and the value's (which option matched still says something about the value).
  `llm.ask` and `llm.extract` return the join of every argument plus `data_pc` (I4);
  `llm.extract` returns the record type named by its second argument, private if that type has
  private fields.
- **Consequence:** Every human-facing prompt is written by the developer, and matching a private
  value against a list never makes it public.

## ADR-0032: Flow chains

- **Context:** §9 asks for a `flow:` line of up to 6 steps built from def-use information; §4.3
  shows the expected format.
- **Decision:** Steps are recorded at source calls (`read_inbox() [untrusted]`), variable
  bindings (assignment, loop variable, parameter), named calls (`llm.extract(...)`, and
  `f(...)` for values entering a function through a parameter) and conditions that taint by
  implicit flow (`if ...`, `while ...`, `for x in ...`). The bracket after the first step names
  the part of the label the diagnostic is about (`untrusted` or `private`). The last step is
  the offending expression. A variable step is omitted when the next step starts with that
  variable (`req` before `req.sender`). Longer chains keep the first step and the last four,
  joined by `...`. JSON output adds `label` (the caret text) and `notes` to the fields of §9;
  each JSON step carries the full label.
- **Consequence:** The §4.3 error is reproduced exactly (snapshot-tested).

## ADR-0033: Phase 2 runtime support for declarations

- **Context:** Phase 2 adds syntax whose runtime parts belong to later phases (extern calls:
  Phase 4; declassifiers: Phase 3; LLM calls: Phase 5).
- **Decision:** Records run now (keyword construction, field access and assignment, value
  semantics). Calling an extern function or a namespace function stops the program with the
  new runtime error `R313` ("not supported yet"). Programs can still be checked.
- **Consequence:** No partially enforced security feature ever runs.

## ADR-0034: `portun.toml` loading

- **Context:** §10.2 shows the file but not how it is found or validated.
- **Decision:** `portun check` and `portun run` look for `portun.toml` in the file's directory
  and its parents; `portun check` without paths checks the `[project] entry` of the nearest
  one. Unknown sections or keys, wrong value types and invalid values are errors (exit code
  2), so a typo such as `[pyhton]` can never silently change behaviour. `isolation =
  "process"` is refused until Phase 7 implements it, rather than silently running with weaker
  isolation.
- **Consequence:** Configuration mistakes are visible immediately.
- **Update (Phase 7):** `isolation = "process"` is accepted (ADR-0061); a machine without
  bubblewrap refuses to run, for the same reason.

## ADR-0035: The pc labels carry confidentiality

- **Context:** §6.2 and §6.3 define `data_pc` and `control_pc` as integrity, and §2 lists
  implicit leaks of private data through control flow as out of scope for v0.1. A branch on
  private data leaks it just as well (`if len(contacts) > 10: status = "many"`), and the static
  checker can track it at almost no cost.
- **Decision (more secure than §2 requires):** in the static checker both pcs are full labels.
  Values assigned under a private condition become private, and a `public` sink called while
  `control_pc` is private is `S002` with the message "public sink called under private control
  flow". The runtime (Phase 3) tracks integrity in control flow as §6.3 specifies; a stricter
  checker keeps I8 intact. This can be relaxed to the §2 scope if it rejects too many useful
  programs, which would be a deliberate, documented change.
- **Consequence:** Programs must not publish anything whose *occurrence* depends on private
  data. `external` and `dangerous` sinks are unaffected (I2 only covers `public` sinks).
- **Update (Phase 3):** the runtime pcs became full labels too (ADR-0041), so a `public` sink
  called under private control flow is also stopped at run time with the same `S002`.

## ADR-0036: Loops reveal how many times they ran

- **Context:** §6.2 taints the loop variable and loop-carried variables with the iterable's
  label. `break` and `return` inside a loop decide how many iterations run, too.
- **Decision:** each loop has an *iteration label*: the iterable's label (or the `while`
  condition's) joined with the labels under which a `break` or `return` can happen. It taints
  the loop variable, `control_pc` in the body, every variable whose value comes from an earlier
  iteration (including a variable first assigned in the body and read again in a later
  iteration), and every variable assigned in the body when the loop ends. A `return` inside a
  loop returns a value joined with the iteration labels of the loops around it, and the rest of
  the function runs under that label. `continue` does not change the iteration label (the next
  iteration runs either way) but taints the rest of its block (ADR-0029).
- **Consequence:** Counters, "first match" searches and early returns over untrusted lists are
  untrusted; work over trusted lists stays trusted even when the body handles untrusted data.

## ADR-0037: Static diagnostics show the flow, not a call stack

- **Context:** Runtime errors list the call stack as notes. A static diagnostic inside a
  function is found once per call context, and §4.3 shows a diagnostic without notes.
- **Decision:** static security diagnostics carry the def-use flow (ADR-0032) instead of call
  notes. A diagnostic found in several call contexts is reported once at its position.
- **Consequence:** The §4.3 output is reproduced exactly; a value that enters a function
  through a parameter shows the call in its flow.

## ADR-0038: `trusted[T]` parameters inside the function

- **Context:** `trusted[T]` on a parameter of a Portun function is checked at each call site
  (`S001`). The runtime will refuse such a call before the body runs (Phase 3).
- **Decision:** after reporting the call, the checker analyses the body with the argument
  endorsed to trusted, so one mistake produces one error. A key function called by `sorted`,
  `min`, `max` or `list.sort` (passed by position or by name) is checked the same way and
  reported at that call.
- **Consequence:** No cascading reports inside the function body.

## ADR-0039: An analysis that does not converge is checked again, then fails closed

- **Context:** SPEC Phase 2 says the analysis falls back to `(untrusted, private)` when it does
  not converge. An independent red-team review found that the fallback reached only the values
  *after* a loop or recursion: sinks inside the body had already been judged with labels that
  were still rising (a chain of 21 variables in a loop, a chain of 12 functions in recursion).
- **Decision:** after 20 loop rounds (10 recursion rounds) every value the loop carries, its
  iteration label, or the summary of the recursive function becomes `(untrusted, private)`,
  and the body is analysed again under it until a fixed point. Labels cannot rise any further
  then, so only shapes can still grow, and only through functions created anew on each pass
  (shapes have bounded depth). If they do not settle within 50 more rounds, or call contexts
  nest more than 100 deep, the checker reports `S014` ("program too complex to check") and the
  program is rejected. `S014` is a new code; the SPEC lists none for this case.
- **Consequence:** No sink is accepted on the strength of an unfinished analysis, and the
  checker always terminates. A loop or recursion that keeps wrapping functions in new closures
  (`x = wrap(x)` in a loop) is rejected with help to define the functions at the top level.

## ADR-0040: The checker follows the runtime's argument binding and evaluation order

- **Context:** The same red-team review found programs accepted because the checker read
  calls differently from the runtime: a key function passed by position (`sorted(xs, key)`,
  `xs.sort(key)`), arguments passed by keyword (`sorted(iterable=xs)`, `d.update(go=f)`,
  `xs.append(value=f)`, `d.get(k, default=f)`), a `while` test that changes a list, the
  short circuit of chained comparisons, `assert` messages, a built-in chosen by untrusted data,
  and default parameter values defined under an untrusted condition.
- **Decision:** built-in and method arguments are bound by position or by name exactly as
  `bind` in `runtime/builtins.py` binds them. A `while` test runs before every iteration: what
  it changes is loop-carried, and it is evaluated under the iteration label. In `a < b < c`,
  `c` is evaluated under the labels of `a` and `b`, like the right operand of `and`. An
  `assert` message is evaluated under the label of the test. A built-in chosen by untrusted
  data runs its key function under that label (as ADR-0029 does for Portun functions). A
  default value is stored when the function is defined, so it carries the data-pc of that
  point, like an assignment.
- **Consequence:** Phase 3 must give defaults the same runtime label (data-pc at definition
  time) so that I8 holds. Each case has a regression test in `tests/security/reject/`
  (`r37`–`r48`) and the trusted versions stay accepted (`a21`).
- **Extended by ADR-0070:** a default is also stored into its parameter when a call uses it,
  so it carries the label of that call as well. `r47` therefore reports both definitions.

## ADR-0041: Runtime labels follow the checker step by step

- **Context:** Phase 3 adds labels at run time. Invariant I8 needs every runtime label to be
  at most the label the checker computed for the same point; I7 needs the runtime alone to stop
  a leaking program. A runtime that only labels the code that ran misses implicit flows: an
  assignment, an early exit or a mutation that *did not* happen still reveals the condition.
- **Decision:** every value is a `Labeled(value, label)`, and each activation keeps the
  checker's `data_pc`, `control_pc` and `iter_pc`. The runtime applies the checker's transfer
  functions, including for code that did not run: at the end of an `if`, every variable
  written in either branch joins the condition; an exit (`break`, `continue`, `return`) in the
  branch that did not run raises the pcs for the rest of the block; a collection that a
  skipped operand would have changed (short circuit, the other branch of `x if c else y`, an
  `assert` message) joins the label that decided it; a `continue` that ran taints what it
  skipped (the rest of each block it leaves, and the variables of each `if` it leaves); variables
  a loop writes join the iteration label. Exits that could have happened are collected per loop iteration and per
  function, and reset at each loop entry, because carrying them further would make the runtime
  stricter than the checker. Key functions of built-ins run as the checker models them. Sink,
  declassifier and LLM checks use the same messages and labels as the checker.
- **Consequence:** every accept case runs, and every reject case run *without* the checker
  against an attacker world stops with `PortunSecurityError` before the attacker gets anything
  (two cases never reach a violation with that data and are listed in the test). Of 29
  mutants that each disable one runtime rule, the tests catch 28; the last (the extra
  `private` label on a `private[...]` field read) changes nothing today, because every record
  with a private field is already private as a whole, and stays as defense in depth.

## ADR-0042: Externs and LLM calls go through services; none are wired up yet

- **Context:** extern implementations arrive in Phase 4 and LLM providers in Phase 5, but
  Phase 3 must enforce labels on extern, sink and LLM calls.
- **Decision:** the interpreter takes a `Services` object: an extern resolver, an LLM
  provider, an approval handler and an audit sink. The defaults are the safe ones: no externs
  and no LLM (`R313`, as in ADR-0033), every approval denied, an in-memory audit log. The CLI
  passes an approval handler and a file audit log only, so `portun run` still stops at the
  first extern or `llm` call with `R313`. Declassifiers now run (they need no services beyond
  approvals and the audit log). Tests use `portun.testing.FakeWorld` and `ScriptedLLM`.
  Exceptions raised by an extern implementation are not wrapped yet (Phase 4 does that with the
  bridge); `--llm-fixture` is added in Phase 5 with the providers.
- **Consequence:** the runtime checks are exercised end to end now, and no partially
  implemented bridge can run from the CLI.

## ADR-0043: Approvals

- **Context:** §6.4 and §6.5 require a person to approve `human.approve`, `human.confirm`,
  dangerous sinks and sinks with `require_approval=True`. A denial must not let the program
  continue as if it had been approved.
- **Decision:** handlers decide an `ApprovalRequest` (kind, the developer's prompt, location,
  each value shown with its label, the function). `Interactive` writes the request to stderr
  with every untrusted character escaped and the labels and provenance shown, and approves only
  `y` or `yes`; without a terminal on stdin it denies without reading. `DenyAll` denies;
  `Scripted` answers from a list or a function (tests). A denied `human.approve` or sink
  approval stops the program with `R314` ("approval denied", `PortunApprovalDenied`), which
  Portun code cannot catch. `human.confirm` returns `False` instead, because the program asked
  a yes/no question. Every decision is written to the audit log before the program goes on.
- **Consequence:** an unattended run (CI, cron, a pipe) can never approve anything by
  accident. `portun run --approvals deny` makes that explicit.

## ADR-0044: The audit log

- **Context:** §10.3 lists the fields but not the file location, the value format or what
  happens when the log cannot be written.
- **Decision:** one JSON object per line, appended: `time` (UTC, milliseconds, `Z`), `event`
  (`sink`, `declassify`, `approval`, `llm`), `decision` (`allowed`, `blocked`, `approved`,
  `denied`), `function`, `location` (file, line, column) and `labels` (each argument's
  integrity, confidentiality and provenance), plus `values`, `code` (for a blocked call),
  `reason`, `output_label`, `matched` or `model` where they apply. Values are written as their
  `repr`, cut to 32 characters plus `...`; `--audit-content` writes them in full and adds LLM
  prompts and responses. The file is `--audit-log`, else `[audit] log` relative to
  `portun.toml`, else `audit.jsonl` next to the program; it is created at the first entry. If
  an entry cannot be written, the program stops with `R315` *before* the action (fail closed);
  a call that was blocked anyway stays blocked, with a note that it could not be logged.
  `print` (a local sink) and source calls are not logged.
- **Consequence:** every effect on the outside world and every lowered label leaves a record,
  and secrets do not end up in the log unless asked for.

## ADR-0045: Untrusted text is escaped before it reaches a terminal

- **Context:** §6.5 asks `print` to escape terminal control characters in untrusted values.
  Runtime error messages and approval prompts can also quote untrusted text (an assert
  message, a missing dictionary key, a value to approve).
- **Decision:** `print` escapes every non-printable character of an untrusted argument (and of
  an untrusted `sep` or `end`) as Python would in a string literal (`\x1b`, `\r`, `\u202e`),
  keeping only newline and tab; trusted text is printed unchanged. Runtime diagnostics and
  approval requests escape everything non-printable, newlines included.
- **Consequence:** an email cannot clear the screen, move the cursor or reverse text to forge
  an approval prompt or a log line.

## ADR-0046: Running without the checker exists only for tests

- **Context:** Phase 3 must test runtime checks on programs the checker rejects, but I9 says
  `portun run` always checks first.
- **Decision:** `portun.testing.run_unchecked` (and `run_program(check=False)`) runs a program
  after name resolution and declarations only. The CLI never imports `portun.testing`; a test
  checks this in a fresh interpreter and in the CLI source.
- **Consequence:** the runtime is tested on its own without adding a way around I9.

## ADR-0047: The pure-call window

- **Context:** §8.3 describes an audit hook with a `ContextVar` flag, deny by default, read-only
  access to library paths. Audit hooks cannot be removed, Python 3.11 raises no audit event
  when a thread starts, and importers probe many paths that do not exist.
- **Decision:** `runtime/sandbox.py` installs one hook per process; a `ContextVar` holds the
  state of the window that is open in the current thread, so the hook does nothing elsewhere.
  Inside the window an event is *allowed* (a short list proven necessary by tests: `import`,
  `exec`, `compile`, `marshal.loads`, frame access, `object.__getattr__`/`__setattr__`/
  `__delattr__`, `builtins.id`, `sys.unraisablehook`, `glob.glob`), *refused*, or a
  *violation*. Read-only `open`, `os.listdir` and `os.scandir` are allowed under the library
  roots (`sys.prefix`, `sys.base_prefix`, `sys.exec_prefix`, the `sysconfig` paths,
  site-packages, the user site) and the declared modules' own files, and refused with
  `PermissionError` elsewhere; a refusal is not a violation, and the import caches are cleared
  afterwards so a refused listing never hides a module later. Every other event, including
  any write mode, is a violation: the operation raises `PermissionError`, the event is
  recorded, and the call fails with `S011` even if the code caught the error. Starting a thread
  is blocked by wrapping `_thread.start_new_thread` (and the `threading` aliases) while a
  window is open. `sys.dont_write_bytecode` is set while any window is open. Exceptions become
  `R317` with the text computed inside the window (`KeyboardInterrupt` propagates).
- **Consequence:** honest libraries keep working (lazy imports, reading their own data files),
  and their effects are blocked. It is not a sandbox against malicious code (C extensions,
  interpreter internals, finalizers); `docs/python-bridge.md` lists the limits, and Phase 7
  adds process isolation (ADR-0061).

## ADR-0048: What crosses the boundary to Python

- **Context:** §8.2 says pure modules return opaque handles, but copying a list of numbers as
  a handle would make ordinary results unusable, and passing Portun values into Python could
  let Python call back into the program or see labels it must not change.
- **Decision:** exact `str`, `int`, `float`, `bool`, `None` and lists, tuples and dicts of them
  (plain keys) are copied into Portun values (subclasses become the exact type); everything
  else becomes a handle. Self-referencing or more than 100 levels deep is `R309`. Going in,
  records become dicts and handles their objects; Portun functions are `R303`. Handles are
  refused (`R303`) in extern arguments, record fields, `human.*`, `allowlist.match` and `llm`
  calls, so only plain data ever leaves through a sink or reaches a person or a model.
  Attributes starting with `_` are `R310`. `obj.attr = v` is `R303`, and so is changing a part
  read from a Python object unless that part is itself a Python object (plain data is a copy).
  Containers holding handles cannot be compared and handles cannot be dict keys (`R303`).
- **Consequence:** results that are data behave like data (value semantics); everything else is
  an opaque reference whose every use goes through the window and the label rules.

## ADR-0049: Imports of pure modules

- **Context:** I6 forbids undeclared imports. A conditional import would make the program's
  handles depend on data, and `import a.b` binds `a` in Python.
- **Decision:** a module may be imported if `[python] pure` lists it or a package that contains
  it (`name` or `name.` prefix; a similar name is not a submodule). `import a.b` binds `a`, so
  `a` itself must be declared. Imports are only allowed at the unconditional top level of a
  program (`E114` elsewhere). The checker reports `S010` for anything else, and the runtime
  refuses it again with `PortunSecurityError`. `portun check` and `portun run` read the list from
  the same `portun.toml`; `run_source` takes it from the services that run the program.
  `[python] path` entries are resolved against the directory of `portun.toml` (or of the
  program without one) and appended to the end of `sys.path`.
- **Consequence:** module handles exist before any code that depends on data runs, and nothing
  in a project directory can shadow an installed or standard module.

## ADR-0050: Labels of Python objects

- **Context:** §8.2 asks for alias groups whose label joins after every method call. Python can
  store any input and change objects at any time, and an object that was *not* changed because
  a branch did not run still reveals which branch ran: a run-time monitor alone cannot see
  that, so a purely dynamic group label would break I8 and leak.
- **Decision:** an operation *on a handle* is: an attribute, a method call or call, indexing
  (read or write), an operator or comparison with a handle operand, testing its truth (`if`,
  `while`, `assert`, `and`/`or` before the last operand, `not`, conditional expressions,
  chained comparisons), iterating it (every step, the last one too) or unpacking it; and a
  built-in, f-string field, Portun method or `key=` result that holds a handle at any depth.
  At run time each such operation joins the alias groups of the handles involved, the group's
  label absorbs every input and the control pc, and the result carries the group's label plus
  the *static handle label*. The checker computes that label: the join of the inputs and
  control pcs of every possible operation on a Python object in the whole program,
  re-analysing until it is stable (a least fixed point; the lattice has height two, so at most
  three runs). Values that come out of Python objects carry it; the runtime uses it as a floor.
  Unchecked test runs compute it the same way; `run_program(handle_label=...)` replaces it to
  test the groups on their own.
- **Consequence:** sound and simple, but coarse: once untrusted (or private) data enters any
  Python object, every value out of a Python object is untrusted (or private). Per-module labels
  are a possible refinement.

## ADR-0051: Extern modules are imported normally and wired into the CLI

- **Context:** ADR-0042 left extern implementations unwired. §8.1 says extern modules are
  imported normally and run outside the window.
- **Decision:** `PythonExterns` imports the module of an `extern python` block on first use
  and calls the declared function outside the window, after every check. Missing modules or
  functions are `R316`; exceptions (including `SystemExit`) are `R317` with escaped text.
  `portun run` now uses `PythonExterns` and `PureModules` with `[python] path`; LLM calls still
  stop with `R313` until Phase 5.
- **Consequence:** agent programs whose externs need no LLM run from the command line.

## ADR-0052: The starter definitions

- **Context:** §8.4 names the functions but not their failure modes, and `run(cmd)` could be
  read as "give the text to a shell".
- **Decision:** `portun.std.http` accepts only `http` and `https` URLs (urllib would read
  `file:` URLs) and follows redirects only to them, caps responses at 1 MB and times out after
  30 s. `portun.std.shell.run` never uses a shell: on POSIX the command is split with
  `shlex.split`, on Windows the program parses its own command line; a non-zero exit status is
  an error. `files.write_text` writes LF line endings. The demo mailbox and tracker load JSON
  fixtures shipped with `portun_demo` and keep everything in memory. `defs/` ships in the wheel
  as `portun/defs`.
- **Consequence:** even a trusted value cannot add shell syntax, read local files through
  `fetch`, or make a response exhaust memory.

## ADR-0053: `llm.extract` validates every answer and retries with the reason

- **Context:** §7.1 asks for a JSON schema built from the record, validation, and retries with
  the validation error, but not for what counts as invalid or how a final failure looks.
- **Decision:** the schema lists every field as required and sets `additionalProperties: false`
  on every record, at every depth. Portun validates every answer itself, even when the provider
  enforces the schema: an extra field, a missing field, a wrong type, `NaN` or an answer over
  1,000,000 characters is refused, and the reason (a short `$.path` message) goes back to the
  model. After `[llm] max_retries` failed retries (default 2, at most 10) the program stops
  with `R318`; a provider that cannot answer at all stops it with `R319`, without retrying.
  Both raise `PortunLLMError`, a `PortunRuntimeError`. Every call is audited; a failed one with
  `"decision": "failed"`, its code and no output label.
- **Consequence:** a model cannot add data the record does not declare, and a program never
  sees a partly valid record.

## ADR-0054: The fake provider and its fixture files

- **Context:** §7.3 asks for a fake provider with a scripted mode and a compromised mode
  driven by a fixture file, but leaves the file format open.
- **Decision:** `--llm-fixture PATH` reads a JSON object with `"mode": "scripted"` (answers in
  order) or `"mode": "compromised"`: every `llm.ask` returns `ask`; every `llm.extract` fills
  each field with `fields[name]` when that value fits the field's type, else with the
  attacker's default for the type (`text`, `number`, `boolean`), at every depth. Unknown keys
  and wrong types are usage errors (exit code 2) before anything runs. A fixture always wins
  over `[llm] provider`.
- **Consequence:** the compromised model always answers validly, so attack tests exercise the
  program's handling of attacker-chosen values instead of stopping at a validation error, and
  no demo or test run can reach a real model by accident.

## ADR-0055: Real providers send no tools and never touch keys

- **Context:** I4 forbids tool access; §7.3 says keys come only from the environment and are
  never logged. SDKs can take keys as arguments and their error messages can echo request
  data.
- **Decision:** each request is built from a fixed set of parameters (Anthropic: `model`,
  `max_tokens`, `system`, `messages`, `output_config`, `betas`, `fallbacks`; OpenAI: `model`,
  `messages`, `response_format`) and any other key is refused before sending. Portun never
  passes, reads or stores a key: the SDK client is created without one and finds its own
  credentials. A failed call is reported by exception type and HTTP status only. A refusal, an
  answer cut off by `max_tokens` (16,000) or an empty answer stops the program (`R319`). SDKs
  are imported on the first call; a missing one is `R319` with the install command. The
  Anthropic default model is `claude-opus-5-5`, and requests ask the API to re-run a declined
  request on a fallback model (`fallbacks: "default"`); OpenAI has no default model.
- **Consequence:** adding a tool parameter later fails loudly; a key cannot reach the terminal,
  the audit log or a diagnostic; programs without LLM calls never need an SDK.

## ADR-0056: Refused declassifications are audited

- **Context:** blocked sink calls are audited (§10.3), but a declassifier refused at run time
  for `S012` (untrusted options) or `S013` (untrusted approval reason or question) left no
  trace.
- **Decision:** such a refusal writes an entry with `"decision": "blocked"`, the code and the
  labels of the refused arguments (`approval` for `human.approve` and `human.confirm`,
  `declassify` for `allowlist.match`). Nobody is asked.
- **Consequence:** every security refusal at run time is in the audit log, not only those at
  sinks.

## ADR-0057: Posting comments while triaging untrusted issues

- **Context:** `defs/issues.portun` declares `post_comment` without
  `allow_untrusted_control`, so a program cannot post while looping over untrusted issues
  (I3). The issue-triage example (§11) has to comment on each issue.
- **Decision:** the starter definition stays as it is. The example declares its own
  `post_comment` with `allow_untrusted_control=True` and a comment saying why it is safe there:
  the issue id is `trusted[int]`, so every comment needs a person to approve the issue
  (`human.approve`), and the text names a category from a fixed list (`allowlist.match`).
- **Consequence:** the default stays strict; opting in is visible in the program and in code
  review, next to the reason.

## ADR-0058: Test blocks run a checked program of their own

- **Context:** §11 Phase 6 asks for `test "name":` blocks and `portun test`, with
  `llm.script([...])` to give the fake model its answers. A test must not be a way around the
  checker (I8, I9): what runs has to be exactly what was checked.
- **Decision:** `test` is a soft keyword, recognised only when a string follows it, and only at
  the top level (`E114` elsewhere). The tests are taken out of the program before any other
  stage. Each test becomes a program of its own: the top-level imports, records, externs,
  functions and assignments, then the test body as a function, then a call to it. The checker
  checks every such program (diagnostics are merged, without duplicates), and the runtime runs
  exactly that program with fresh services: a fake model that answers only what the test
  scripted (`R309` when nothing is left), a fake person that denies unless scripted, and an
  in-memory audit log. Statements that are not definitions or assignments (a `print`, a loop,
  a sink call) run only in `portun run`, never before a test; a problem that comes from that
  gets a note saying so. `llm.script` and `human.script` only work inside a test (`E214`, and
  `R313` at run time) and only take literal values (`E208`), so a test can never script an
  answer from untrusted data. `portun test` checks first, has no option to skip the check, and
  runs no test of a program with errors. Extern modules keep their state between tests, as
  Python modules do.
- **Consequence:** a test can only pass by running a program the checker accepted. A test
  needs its setup inside its own body or in top-level assignments, never in top-level effects.

## ADR-0059: Fakes that answer in order leak control flow

- **Context:** a fake that answers from a list (`ScriptedLLM([...])`, scripted approvals, the
  answers queued by `llm.script` and `human.script`, the `scripted` mode of `--llm-fixture`)
  hands out its next answer whatever the question. If one call happens only on some branches of
  untrusted data, the answer every later call gets depends on that data, but its label did not
  say so: a scripted answer could be trusted although untrusted data chose it.
- **Decision:** with such a fake, every `llm.*` and `human.*` call is treated like a call into
  a stateful Python module: its data-pc and control-pc are added to the program-wide label of
  the fake's state, and the answers of `llm.ask`, `llm.extract` and `human.confirm` carry that
  label. Test programs are always checked this way; `portun run` and the test helpers check
  this way when the fake they are given answers in order (`ordered = True`). The runtime joins
  the same label into the answers, so the checker and the runtime agree. Fakes that answer by
  the question (a function, the compromised model) and real models are not affected.
- **Consequence:** a scripted test cannot pass because of a flow that a real run would stop. A
  program that calls the model only under untrusted control, and then uses a later answer in a
  trusted position, is refused when it runs with a scripted fake.

## ADR-0060: Extern defaults are literals, passed to Python

- **Context:** a default in an extern signature (`def read_inbox(limit: int = 10)`) made the
  argument optional, but the runtime passed nothing when it was left out. The Python
  function's own default then applied, or the call failed with `R317` when it had none. The
  checker and the reader saw one value; the program ran with another, or not at all.
- **Decision:** a default in an extern declaration must be a literal: a string, a number
  (possibly negative), `True`, `False` or `None`. Anything else is `E113` ("a default in an
  extern declaration must be a literal value"). When a call leaves the argument out, the
  runtime passes the declared value, labeled trusted and public like every literal, which is
  what the checker assumes. An expression would need its own label and evaluation order
  outside any function, for no real gain.
- **Consequence:** the declaration is the single source of truth for what Python receives.
  A `trusted[...]` parameter with a default still receives a trusted value (I1).

## ADR-0061: Process isolation runs pure modules in a bubblewrap worker

- **Context:** the pure-call window (ADR-0047) stops honest libraries from having effects,
  but not malicious ones: C extensions bypass audit hooks, and code in the same process can
  switch the hook off or read the environment. SPEC §8.3 asks for an optional, stronger mode.
- **Decision:** `[python] isolation = "process"` runs the pure modules in a worker process
  (`portun.runtime.worker`) started with the first import of a run. The worker wraps the same
  `PureModules`, so the window, the module allowlist and the conversion rules are unchanged,
  and on Linux it runs under bubblewrap: every namespace new (no network), `--clearenv`,
  `--cap-drop ALL`, `--new-session`, `--die-with-parent`, a private `/tmp` and read-only binds
  of the Python installation (without the user site, which `-I` ignores), Portun and the
  declared modules only. Only tagged JSON crosses the boundary, never pickle; Python objects
  stay in the worker under a number, wrapped in an ordinary `Handle`, so the interpreter
  labels every operation exactly as before (ADR-0050). Only the fixed set of handle
  operations can be requested. Every reply is validated: an unknown shape, a fault code
  outside the bridge's own set, a forged handle or a dead worker stops the run with `R317`,
  and the worker is not asked again. Without bubblewrap (any other platform, or `bwrap`
  missing) `portun run` and `portun test` refuse to start with exit code 2: the configuration
  promises a sandbox, so running without one would be the less secure choice.
  `portun check` does not need the sandbox. CI installs bubblewrap and requires the sandbox
  test to run on Linux.
- **Consequence:** a malicious pure module is contained to the worker. It can still return
  wrong answers (whose labels are already the program's handle label), use CPU and memory,
  and read the files bound into the sandbox. Each handle operation is a round trip, so the
  mode is slower; integers over 4300 digits cannot be returned. On Windows and macOS the mode
  is unavailable; the default mode is unchanged everywhere.

## ADR-0062: List and dict comprehensions follow the loop they stand for

- **Context:** SPEC §4.1 makes comprehensions a stretch goal. Code written by people and models
  uses them constantly, and rewriting each one as a loop is the most common E113 fix. A
  comprehension hides a loop, a filter and an append inside one expression: its labels must be
  exactly those of the statements it stands for, or a filter would launder an implicit flow.
- **Decision:** `[e for t in xs if c ...]` and `{k: v for ...}` with any number of `for` and
  `if` clauses, with Python 3 scoping: the first iterable is evaluated in the enclosing scope,
  the rest in a scope of the comprehension's own variables, which do not leak. Labels, in the
  checker and at run time alike: a variable gets its iterable's label (joined with the data-pc,
  like any assignment); everything after a clause runs under a control-pc raised by the
  iterables and the filters before it, and under a data-pc raised by those filters; the result
  carries every iterable, every filter that was tested (whether it held or not, because the
  result reveals it, as an `if` taints what either branch writes), and every element. Iterating
  a Python object is a handle operation, as in a `for` loop. Nothing may change inside a
  comprehension (E202, and R312 at run time): its own variables live in their own scope, so a
  change could not reach the label of the variable it changes, and without changes every
  iteration sees the same values, so one abstract pass is exact enough. Generator expressions
  (lazy, interleaved with their consumer) and set comprehensions (Portun has no sets) stay
  E113, with a suggestion. The checker now refuses an expression it does not know instead of
  giving it the bottom label.
- **Consequence:** a comprehension is never more permissive than the loop it replaces: the
  security suites contain the comprehension versions of the loop cases (r49-r54, p05), and the
  parity property test generates comprehensions. Code that changes things in a comprehension,
  rare and poor style in Python, must be written as a loop.

## ADR-0063: The formatter changes layout only, and proves it

- **Context:** SPEC §4.1 makes `portun fmt` a stretch goal. A formatter rewrites programs that
  carry security declarations, so a bug in it must never change what a program does, and a
  reformatted file must still read like the one its author wrote.
- **Decision:** a conservative, token-based formatter (`portun.formatter`). It works on the
  lexer's tokens and keeps the line structure: indentation becomes four spaces per block, the
  spaces between tokens on a line follow fixed rules, blank lines are limited, comments (which
  the lexer drops) are found again after the last token of each line and kept, continuation
  lines keep their indentation relative to the statement, and the text of every literal is
  copied exactly. It does not wrap lines, normalize quotes or move comments between lines.
  Before anything is written, the formatted text is parsed again and its syntax tree, positions
  aside, must equal the original's, and formatting it again must give the same text; otherwise
  the file is left unchanged and reported (exit code 1). A file with a syntax error is reported
  and left unchanged. `portun fmt --check` writes nothing and exits with 1 if a file would
  change. Formatting does not read `portun.toml`, check labels or import anything. The language
  server offers the same function as Format Document and returns no edits when it refuses.
- **Consequence:** the formatter cannot change meaning without being caught by its own check,
  which the tests run on every shipped program, also after randomly respacing their tokens. Long
  lines and quote style stay the author's choice.

## ADR-0064: The PyPI page links into the repository

- **Context:** PyPI shows `README.md` on its own, so the README's relative links (to the
  documentation, the examples and the extension) would lead nowhere there, while on GitHub they
  must stay relative so that they work in every branch and fork.
- **Decision:** the build uses the `hatch-fancy-pypi-readme` metadata hook to rewrite every
  relative link of the README into a link to the same path on `main` in the repository; links to
  anchors, web pages and mail addresses are kept. It is a build-time dependency only: the
  installed package still needs nothing outside the standard library. `pyproject.toml` also
  lists the repository, documentation, changelog, issue and security links for the PyPI sidebar.
- **Consequence:** the README stays written for GitHub, and a test applies the same
  substitutions and fails if the PyPI page would still contain a relative link.

## ADR-0065: The extension's patch version is its own

- **Context:** the Marketplace never replaces a published version, and the extension's page
  there is its README. Fixing that page needs a new extension version while the Python package
  has not changed, but ADR-0002 gave both the same number.
- **Decision:** the extension's version shares the package's major and minor version; its patch
  number moves on its own. The extension contains no checker: it starts `portun lsp`, whose
  command line stays compatible within a minor version. The Marketplace accepts only `x.y.z`,
  so the extension never carries a pre-release suffix.
- **Consequence:** extension 0.1.1 works with portun 0.1.0. A new minor version of the package
  needs a matching extension release; a test compares the first two parts of the numbers.

## ADR-0066: Only the code of declared modules crosses the Python bridge

- **Context:** I6 said that undeclared modules cannot be imported, and the bridge enforced it
  for the `import` statement only. But a module object holds every module it imported itself:
  with `pure = ["json"]`, `json.codecs.sys.modules["portun_demo.mail"]` was the module behind
  a program's sinks, and `mail.send_email(untrusted, ...)` then ran as a pure call. The
  checker saw a call on a Python object, not a sink, so nothing of I1 to I3 applied, at check
  time or at run time; `sys.modules["os"].environ` could be read the same way. Every standard
  module reaches `sys` in a few steps, so any declared module was enough. A second path used
  no module object: a generator's `gi_frame.f_builtins` is a dict with `eval` and `getattr`
  in it, which undoes the rule that names starting with `_` are unreachable.
- **Decision:** every Python object that becomes a value of the program passes one check
  (`PureModules.refusal`), at the one place where handles are made, so it covers the result
  of an attribute or a call, the items of a copied container and the steps of an iteration,
  in both isolation modes. The method of a method call never becomes a handle, so it is
  checked before it is called. The check refuses with `S010`, whose meaning (code of an
  undeclared module) fits; no new code was needed for it.
  - A **module** crosses only if `declares_pure` accepts its name, or if it is the module
    imported under a declared name (`os.path` is `ntpath` or `posixpath`).
  - A **function or class** crosses only if the module it names as its own is declared. Three
    additions keep ordinary libraries working: a declared module lists the object in
    `__all__` (`os.getcwd` is defined in `nt`); the module is private *and compiled*
    (`functools.reduce` in `_functools`, `hashlib.sha256` in `_hashlib`), which is how Python
    implements public modules; or the class was made during a call from the bridge
    (`namedtuple` and `Enum` name their caller as the module). A private module written in
    Python gets no exception: a project could call the module behind its sinks `_mail`.
    Built-in functions and classes belong to `builtins` and are refused like the rest.
  - A **frame** never crosses.
  - A module in which a program declares a `@source` or a `@sink` cannot be reachable through
    `[python] pure` at all (new code `S015`, from the checker and again before the first
    statement runs), in both directions of the package tree and whichever pure module the
    program imports. A program without imports holds no Python object, so it is exempt. The
    request was about sinks; sources are included because the same call through a handle
    returns private or untrusted data without its label (I1, I2).
- **Alternatives:** limiting the check to module objects, which was the fallback if checking
  functions broke the bridge tests. It did not: no existing test or example changed, and
  without it a pure module's `from os import getenv` is callable from the program. Checking
  instances by the module of their class was rejected: it refuses the values libraries return
  all the time (a `numpy` number from `pandas`), and an instance carries no code of its own
  that the other three rules do not already stop on the way out. Refusing by a list of
  dangerous modules was rejected as fail-open.
- **Consequence:** programs that used an object of an undeclared module stop with `S010` and
  must declare that module; the message names it. Declaring a module stays a statement of
  trust: instances are not checked, and a declared module that inspects objects for its
  caller (`inspect`, `gc`, `operator.attrgetter`, `string.Formatter`) can return whatever it
  reaches as plain data. The pure-call window is unchanged, and what the Python code of a
  declared module does inside it is still limited only by the window (ADR-0047).

## ADR-0067: A choice level for allow list matches

- **Status:** accepted and implemented (`S016`). It was written as a proposal with a budget
  of 0, 1 and many; the rule below is what the prototype turned it into.
- **Context:** `allowlist.match(value, options)` returns the option that equals `value`, with
  the integrity of the options (I5). One call lets untrusted data pick one of N trusted
  values, and the developer chose all N. But results can be combined, and nothing counted
  them: k results joined into one value pick one of N^k values. With an alphabet as the
  options, a loop over the characters of an untrusted string rebuilt the string as a trusted
  value, which could then be a `dest[...]` argument. Every step was legal on its own: the
  options are trusted literals, each result is trusted, and so is their concatenation. The
  loop is written by the developer, who is trusted, so this is not an injection; it is a way
  to switch the rule off without a person approving anything, and a model that writes Portun
  programs may find it when asked to make the checker accept a program.
- **Decision:** every label has a third part, the *choice level*, with four values in order:
  `none` (no match decided the value), `picked` (one whole value, selected by matches),
  `derived` (computed from one such value) and `assembled` (possibly put together from
  several). The join is the maximum. A level other than `none` is called *influenced*.
  - *A pick.* `allowlist.match` whose `value` or `ignore_case` is untrusted or influenced
    returns a `picked` value, whatever the level of its arguments was. A match of the
    program's own values is no pick. `human.approve` returns `none`: a person saw the whole
    value. These two are the ways out, and matching an assembled value against a list of
    whole values is the one-line fix for an honest program.
  - *Combining* (`labels.combine`). The result of an operation on values (operators,
    f-strings, containers and their items, subscripts and attributes, methods and built-in
    functions, extern results, model calls) is `none` with no influenced operand, at least
    `derived` with one, and `assembled` with two or more. `team + "@example.com"` is derived;
    `f"{user}@{domain}"` is assembled.
  - *Storing* (`Label.stored`). A value written under a label that is influenced (the
    data-pc of an assignment, the condition of `a if c else b`, the earlier operands of
    `and`/`or`, the label of a call for a parameter and for a result, the pc of a `return`)
    becomes `picked` if it was `none` or `picked`, and `assembled` if it was `derived` or
    `assembled`. A constant chosen by a match is a pick; a derived value chosen by a match
    may depend on two matches, and nothing says they are the same one.
  - *Revealing* (`Label.revealed`). Where another path already stored under the label (the
    merge after an `if`, the rest of a block after a `continue`, the head and exit of a
    `while`), a variable only gains `picked` if it had `none`.
  - *Loops.* The body of a `for` loop does not run under its iteration label, so the
    variables it writes are *stored* under that label at the head and after the loop: a
    counter in a loop whose length a match decides is assembled. The loop variable is
    computed from the iterable (combined), then revealed.
  - *Pooling* (`Label.pooled`). Where one label stands for many values that code may join,
    an influenced value counts as `assembled`: everything that enters a Python object (the
    handle label, ADR-0050), the results of a `key=` function, and the filters, elements and
    later iterables of a comprehension.
  - *The check.* A `dest[...]` or `trusted[...]` parameter (of an extern or of a Portun
    function, defaults included) and every parameter of a `dangerous` sink refuses an
    `assembled` value with `S016`. An untrusted value is still `S001`, which is reported
    first. Nothing else looks at the level: subjects, bodies, `print` and conditions take
    assembled values.
  - *Functions: no reset at the call.* A parameter is stored under the label of its call
    (ADR-0070) by the rule above, and the body sees it as it is. The alternative, to treat a
    parameter as a fresh `picked` value inside the callee, would accept more programs, and a
    helper that joins its two parameters would then launder two picks. The strict form was
    chosen.
  - *The abort label* (ADR-0068) carries no level in the checker, and the runtime reads only
    the integrity and confidentiality of its own; an `assert` on a match does not decide what
    a later value is made of.
  - *The top label* is `assembled`: whatever the checker cannot follow fails closed.
  - *Audit log.* A label is written with `"choice"` when it is influenced, so the log shows
    the picks and where they were assembled; entries without picks are unchanged.
- **Both sides.** The checker and the runtime compute the level with the same four
  operations at the same places, as for the other two parts (I8, ADR-0041). The handle label
  now has three two-valued parts that matter, so four analysis rounds still reach its fixed
  point. The parity generator builds matches, values derived and assembled from them, and
  helpers and loops around them.
- **Honest programs that are refused.** The level does not know *which* match a value depends
  on, so it cannot tell one match used twice from two matches:
  - a value computed from a match and then stored, returned or passed as a parameter after a
    check on that match (`if team is not None: to = team + "@example.com"`). Compute it
    where the sink is called, or before the check;
  - `for member in ROSTER[team]:` inside `if team is not None:`. `ROSTER.get(team, [])`
    without the check is accepted;
  - a list, tuple, dict or record that holds two matches, even when each is used alone;
  - any value that passed through a Python object or a pure module together with a pick;
  - a value updated in a loop whose length depends on a match (`counts[kind] += 1`).

  Each of them is fixed by matching the final value against a list of whole values, or by
  `human.approve`. `tests/security/test_choice_level.py` pins three of them.
- **What it does not bound.** A program can still write one sink call per combination
  (`if second == "a": send(first + "a")`), which is one choice among the calls the developer
  wrote out. And a pick is as good as its list: the rule bounds what reaches a trusted
  parameter to values that some list or person accepted as a whole, or that the program
  computes from one of them.
- **Alternatives:** the budget of 0, 1 and many as first proposed: it could not say whether a
  value chosen in a branch was a constant (a pick) or computed (possibly two), so it either
  refused `to = match or "owner@example.com"` or accepted digits chosen by matches. Refusing
  matches inside loops whose results accumulate: syntactic, and avoided by recursion or by
  writing the calls out. Refusing short options: a heuristic, avoided with options of two
  characters. Allowing a match result only directly as an argument: too strict, since
  programs test it against `None` and print it. Tracking *which* match a value depends on (a
  set of match sites): precise for the cases above, but a set per value on both sides, and a
  loop makes one site stand for many matches anyway.
- **Consequence:** **programs that were accepted may now be rejected with `S016`**, where a
  destination, a `trusted[...]` value or an argument of a `dangerous` sink depends on more
  than one match. The three examples, the safe programs of the attack suite and every
  program in the documentation pass a single match and did not change. The pinned test
  `test_joined_allowlist_matches_rebuild_an_untrusted_string` was removed with the limit it
  described, and two audit log tests learned the new field.

## ADR-0068: An assert is an exit of the whole program

- **Status:** accepted. Replaces the sentence about `assert` in ADR-0029.
- **Context:** ADR-0029 added early exits (`continue`, `break`, `return`) to the control label
  and left `assert` out, because a failed assert stops the program and that is denial of
  service. That is half of what an assert does. The other half: everything after it runs
  *only because the test held*. An assert on untrusted data is a branch on untrusted data
  whose other side ends the program, so this was accepted,

  ```text
  e = read_inbox(5)[0]
  assert "urgent" not in e.subject, "stop"
  send_email("alice@example.com", "s", "b")
  ```

  while the same decision written as `if "urgent" in e.subject: return` inside a function was
  `S003`. Whoever writes the subject decides whether the mail is sent (I3), and a `public`
  sink after an assert on private data tells the public that the test held (I2, ADR-0035).
- **Decision:**
  - The checker and the runtime each keep one more label for the whole program, the *abort
    label*. When an `assert` runs, the label of its test, joined with the control label at
    that point, joins it. Every sink check uses the control label joined with the abort
    label: `S003` for a sink that does not accept untrusted control flow, `S002` for a
    `public` sink when the label is private. Sinks declared with
    `allow_untrusted_control=True`, `local` sinks and `print` are affected exactly as by a
    branch on untrusted data, that is, not at all for integrity.
  - The label belongs to the program, not to a block or a function. It reaches the rest of
    the block, the caller once the function that asserted has returned, later top-level
    statements and every function called afterwards, so wrapping the assert in a helper
    changes nothing. Only what runs *after* the assert depends on it: a sink before it is
    judged without it.
  - Data labels are not changed, unlike after an early `return`, which raises the data-pc as
    well. In a run that continues, every later value exists only because the test held, so
    no value tells two outcomes apart: the other outcome has no values. Labelling them would
    make everything after the first assert on an email untrusted. What can be observed from
    outside is which effects happen, and those are the sink calls.
  - An assert that did not run counts where a decision skipped it: in the branch of an `if`
    that was not taken (the condition joins), in a loop (when it ends, its iteration label
    joins: how often it ran decides which asserts ran), after a `continue` (its data-pc
    joins when the rest of a block it leaves holds an assert) and in a function (when it
    returns, the control label at that point joins). For these, both sides ask
    `blocks.has_assert`, a test on the syntax, in addition to the asserts they reach. That
    keeps them in step also for an assert in code that can never run, which neither of them
    reaches (I8).
  - The checker's abort label only grows while it walks the program in execution order.
    Where it analyses once what runs many times (a loop body, a recursive function, a
    comprehension, a `key=` function), it analyses again when the label grew. A function
    summary is kept per abort label, together with the label the call leaves behind. A
    function that nobody calls is checked as if called first, with an empty abort label.
  - Test blocks follow the same rule. A test is a checked program of its own (ADR-0058), and
    "a test never passes a flow that `portun run` would refuse" holds only without an
    exception here. Tests usually assert last, so none of the existing ones changed; a test
    that calls a strict sink after asserting on untrusted data has to reorder the two.
  - Not tracked: a program that stops without an `assert`. A runtime error (an index that
    does not exist, a division by zero, a failed conversion: `R3xx`) and a model that keeps
    answering invalidly (`R318`) stop it too, and untrusted data can cause them. Nearly every
    expression can fail, so labelling what runs after each one would make almost everything
    after the first use of untrusted data untrusted. This stays a documented limit. A denied
    `human.approve` (`R314`) is a person's decision and trusted.
- **Runtime alone:** the runtime sees an assert that did not run only where it is written.
  One inside a function that was *not called*, because untrusted data chose the other branch
  or skipped an operand, is found by the checker, which analyses both sides, but not by the
  runtime on its own. `portun run` always checks first (I9), so this only concerns a run
  without the checker; `tests/security/test_known_limits.py` pins it.
- **Alternatives:** one abort label for the whole program regardless of order, like the handle
  label of ADR-0050: simple and trivially equal on both sides, but it refuses a sink that
  ran before any assert, such as a report sent before the inbox is validated. Treating
  `assert` as an early exit of its function only (ADR-0029 as it is): the caller would not
  see it, and a helper would switch the rule off.
- **Consequence:** more `S003` and `S002` reports, so **programs that were accepted may now
  be rejected**. The ways out are the usual ones: call the sink before the assert, assert on
  trusted data (`allowlist.match`, `human.confirm`), let a person decide, or declare the sink
  with `allow_untrusted_control=True` when each call is safe on its own. No example,
  documentation program or accept case had to change. New: reject cases `r55` to `r63` and
  `t08`, accept cases `a27` to `a29`, the attack pair `a11`,
  `tests/security/test_abort_label.py`, and a parity generator that writes asserts; the
  generator found that comprehensions and `key=` functions needed the second pass. Taking
  each rule out in turn and running the tests showed which rules no test needed yet: that
  found the `continue` case, which the runtime alone had missed, and the tests for loops,
  recursion and reused summaries whose assert label grows late.

## ADR-0069: The approval prompt names characters outside ASCII

- **Status:** accepted.
- **Context:** Before a prompt reaches the terminal, `escape` replaces every character that
  is not printable (ADR-0045). A printable character passes, and many of them look like
  another one: an address that starts with the Cyrillic letter U+0430 reads
  `alice@example.com`. `human.approve` exists so that a person judges a value the program
  cannot judge, and here the person is shown something they cannot judge either.
- **Decision:** In the interactive approval prompt, under every shown value that has a
  character outside ASCII, a warning lists each distinct such character once, in the order
  it appears, with its code point and Unicode name (the code point alone when it has no
  name), and repeats the value in ASCII, with backslash escapes for everything else:

  ```text
    value [untrusted, private]: 'аlice@example.com'
      warning: characters outside ASCII, which can look like other letters:
        U+0430 CYRILLIC SMALL LETTER A
      in ASCII: '\u0430lice@example.com'
      from read_inbox() (main.portun:14)
  ```

  - The value itself is still shown as it is. A warning that made Turkish, Greek or
    Chinese text unreadable would be answered with `y` without reading.
  - The warning does not depend on the label. A contact list is trusted and can hold a
    look-alike address just as well; the person is the last check either way.
  - It applies to every value an approval shows: `human.approve`, the `show` of
    `human.confirm`, and the arguments of a sink that asks for approval.
  - `print`, diagnostics and the audit log are not changed, and neither is `escape`. Only
    where a person decides is the difference between two letters a security matter.
- **Alternatives:** Escape every character outside ASCII in the prompt: unambiguous, and
  unreadable for most of the world. Warn only about mixed scripts or known confusable
  pairs: that needs Unicode's confusables data, which the standard library does not ship
  (`unicodedata` has names and categories only), and a table that is out of date misses
  exactly the new cases. Naming the characters needs no table and leaves the judgment to
  the person, who knows whether a Turkish name should be there.
- **Consequence:** A value in another script always carries the warning, which costs a few
  lines per value. Look-alikes inside ASCII (`rn` and `m`, `1` and `l`, `0` and `O`) are not
  detected.

## ADR-0070: A parameter is stored under the label of its call

- **Status:** accepted.
- **Context:** An assignment stores `value ⊔ data-pc` (§6.2), so a variable written in a branch
  on untrusted data is untrusted. Binding a parameter stored the argument as it was: the body
  of the callee ran under the pcs of the call, but its parameters did not carry them. A
  parameter is a variable, and which call wrote it can depend on untrusted data:

  ```text
  def deliver(to):
      send_email(to, "Hi", "Hello")

  if email.sender == "boss@example.com":
      deliver("boss@example.com")
  else:
      deliver("team@example.com")
  ```

  Inside `deliver`, `to` is one of two addresses, chosen by the sender, and was trusted. With
  recursion this was a complete way around I1: two functions that call each other compared
  the characters of an untrusted string with an alphabet and passed the matching letter on in
  a parameter, `emit(text, i + 1, out + ALPHABET[k])`. No variable is assigned anywhere, so
  nothing was tainted; the checker accepted the program and the mail went to the address the
  attacker wrote. A second form needs no condition at all. A `for` loop does not raise the
  data-pc (a variable first assigned in an iteration is not tainted by the iterable,
  ADR-0036), and loops can decide how deep a recursion goes:

  ```text
  def climb(rest, k):
      for step in rest[:1]:
          climb(rest[1:], k + 1)
      for done in [0][len(rest):]:
          send_email(TEAMS[k], "Hi", "Hello")
  ```

  `k` is the number of emails in the inbox.
- **Decision:**
  1. Every parameter of a Portun function, whether it is given by position, by name or by its
     default, is stored as `argument ⊔ data-pc of the call ⊔ label of the function value`,
     before a `trusted[...]` annotation is checked. This is the label an assignment at the
     call would give it. The label of the function value belongs to it (ADR-0029): with
     `one = first if flag else other` and `two = other if flag else first`, the calls
     `one("a")` and `two("b")` run `first` with one argument or the other.
  2. For a function that may be called while one of its calls is still running, the
     control-pc of the call takes the place of the data-pc. The control-pc also holds the
     iterables of the enclosing loops and comprehensions and the collections whose elements
     a `key=` function is called on.
  3. Which functions those are is decided from the program text alone, by
     `portun.blocks.recursive_functions`, which the checker and the interpreter both call, so
     the two cannot disagree (I8). It may name too many functions, never too few. A call by
     name reaches every function defined under that name; a call of anything else (a
     variable, a parameter, the result of an expression) and a call that hands a `key=`
     function to `sorted`, `min`, `max` or `.sort` reach every function whose name is used as
     a value somewhere in the program. Nothing else can call a function: other methods call
     nothing back, and Portun functions never reach Python code.

  Why the data-pc is enough for the other functions: a function that is not recursive can be
  written out at each of its calls, and rule 1 gives its parameters exactly the labels that
  the assignments `to = "boss@example.com"` would have there. In particular a helper called
  in a `for` loop over untrusted data keeps trusted parameters, like a variable first
  assigned in the loop body: the loop decides how often the call happens, not what it is
  given, and the values it can be given are the ones written at its calls. A recursive
  function cannot be written out. How deep the recursion went is a value of its own, with no
  bound in the program text, and every decision on the way there shaped it, so its parameters
  carry all of them.
- **Alternatives:** The control-pc for every function: simplest, and it refuses the most
  common honest program, a helper with a fixed destination called for each email of the
  inbox. Raising the data-pc in `for` loops: the same refusals for plain variables (`a07`).
  Deciding at run time whether the function is already on the call stack: the label of a
  parameter would depend on the path taken, and the checker, whose summaries are keyed by
  labels, could not predict it. Refusing recursion: `a10` and every tree walk would go.
- **Consequence:** **programs that were accepted may now be rejected**: a helper called in a
  branch on untrusted data with a value that reaches a `dest[...]`, `trusted[...]` or
  `dangerous` parameter, and a recursive helper called in a loop over untrusted data with
  such a value. The ways out are the usual ones: write the destination where the sink is
  called, decide with trusted data (`allowlist.match`, `human.confirm`), or let a person
  approve the value. When the argument itself is trusted and only the call depends on
  untrusted data, `S001` on a `trusted[...]` parameter says so. No example, documentation
  program or accept case had to change. `r47` pinned the old reading (a trusted default of a
  function chosen by untrusted data was accepted): it now expects `S001` in both definitions
  and is stopped at run time, so it left `NOT_STOPPED`. New: reject cases `r64` to `r68`,
  accept cases `a30` and `a31`, `tests/security/test_parameter_binding.py`,
  `tests/checker/test_recursive_functions.py`, and helpers in the parity generator that pass
  a parameter on to a sink, directly and through a recursion; with rule 1 switched off in
  the checker, the generator finds a program the runtime stops.

## ADR-0071: What is read back from storage is untrusted

- **Status:** accepted.
- **Context:** an `extern` function without `@source(untrusted)` returns trusted data. Two
  shipped definitions used that default for data that does not come from the program text.
  `read_text` in `defs/files.portun` was `@source(private)`, and `write_text` is a local sink
  that takes any text, so this was accepted and sent mail to an address from the inbox:

  ```text
  write_text("note.txt", read_inbox(3)[1].sender)
  send_email(read_text("note.txt"), "Report", "The weekly report is attached.")
  ```

  `run` in `defs/shell.portun` had no `@source`, so `run("cat note.txt")` gave a trusted
  string as well. The checker and the runtime did what the declarations said; the audit log
  recorded the destination as trusted. `portun init` copies these files into every project.
  The attack that matters does not need one program to do both steps: one run saves notes
  that a model wrote from a web page, and a later run, perhaps another program, reads the
  notes and acts on them (stored prompt injection). No analysis of a single program sees
  that. The first build specification asked for these labels; it was wrong.
- **Decision:** a source label is a claim about **everything that can ever be behind the
  function**, including what earlier runs of the agent wrote there. A result is trusted only
  if nobody but the developer can decide it. Each shipped function was judged by that:

  | Function | Result | Reason |
  |---|---|---|
  | `files.read_text` | untrusted, private (was trusted) | a file holds what was last written to it: by this run, an earlier run, a download, another person |
  | `files.read_trusted_text` (new) | trusted, private | the same call for a file that only the developer writes; see below |
  | `files.write_text` | none | a local sink; unchanged |
  | `shell.run` | untrusted, private (was trusted) | a command prints what files, the network and other programs give it; the person who approves `cat note.txt` sees the command, not what its output is used for |
  | `http.fetch` | untrusted, public | the server writes the page; unchanged |
  | `http.post` | untrusted, public (was trusted) | the server chooses the status code. It is one number, but it can decide a branch, and `fetch` from the same server is untrusted |
  | `mail.read_inbox` | untrusted, private | anyone can send an email; unchanged |
  | `mail.my_contacts` | trusted, private | kept: the user's own address book is what senders are checked against, the root of trust of the examples. The definition now says that this is a claim, and that an address book which adds whoever writes to the user, or which others can edit, must be declared untrusted |
  | `mail.send_email`, `issues.post_comment` | none | sinks that return nothing; unchanged |
  | `issues.list_issues` | untrusted, public | anyone can open an issue; unchanged |

  The modules in `src/portun/std/` and `src/portun_demo/` have no other function that a
  definition declares; `load` and `reset` of the demo modules are for tests and are not
  declared. `run` keeps `@sink(dangerous)` and gains `@source(untrusted, private)`, the way
  `fetch` is a sink and a source; its output is private because it may print any file.
- **A separate function for files only the developer writes.** Programs do read their own
  configuration: a list of recipients, a template. `read_trusted_text(path: trusted[str])`
  is `@source(private)` and calls the same Python code. The two kinds of file cannot be told
  apart by code, only by a claim, so the claim gets a name that a reviewer cannot miss at the
  call and in the declaration, and the definition carries a comment that says when it holds:
  never for a file that the agent, a download or another person can write. Rejected names:
  `read_config` (says what the file is for, not who writes it) and a flag on `read_text`
  (a call would look the same either way).
- **What is not checked.** Declarations are believed (see the threat model). A program that
  declares `read_text` itself with `@source(private)` is accepted as before, and so is one
  that writes untrusted text to a path and reads the same path with `read_trusted_text`
  (pinned by `tests/security/test_stored_data.py::test_the_trusted_read_is_only_as_good_as_the_claim`).
  ADR-0072 proposes to make every such claim explicit.
  Since ADR-0073 the first of these is refused for Portun's own modules (`S017`).
- **Tests:** attack scenarios `a12_stored_injection_through_a_file` and
  `a13_command_output_as_destination`; reject programs `r82` and `r83`;
  `tests/security/test_stored_data.py` (every kind of target, on both sides, and two
  programs in a row); `tests/test_shipped_definitions.py` pins the label of every function
  in `defs/` in one table, checks that `portun init` writes the same labels, and that no
  program or documentation example in the repository declares a shipped function with a
  more trusted or less private result.
- **Alternatives:** label the file by the path (a file written by `write_text` in the same
  program is untrusted, others trusted): it misses the second program, which is the attack.
  A runtime record of which files the agent wrote: state outside the program, lost when a
  file is copied, and nothing for the checker to use. Keeping `read_text` trusted and
  documenting the risk: the default would stay the dangerous one.
- **Consequence:** **programs that 0.1.1 accepted may now be rejected.** `S001` when text
  from `read_text` or the output of `run` reaches a `dest[...]` or `trusted[...]` parameter
  or a `dangerous` sink; `S003` when it, or the status code of `post`, decides whether a
  strict sink is called. Fixes: `allowlist.match`, `human.approve` or `human.confirm`, and
  `read_trusted_text` for a file that only the developer writes. Projects created by
  `portun init` keep their old copies of `defs/` until they are replaced. More important:
  `defs/` is not loaded. The definitions are copied into each program, so a program that
  carries an old declaration is accepted by 0.1.2 as before, and nothing reports it. Users
  must replace the `extern` blocks in their own programs.

## ADR-0072: Every extern result names its trust and its readers

- **Status:** accepted and implemented in 0.2.0. It was proposed
  with 0.1.2; the differences from the proposal are listed at the end.
- **Context:** ADR-0071 fixed two declarations that were trusted because a word was missing.
  The rule that made the mistake possible was still there: an `extern` function that
  returned a value and had no `@source(untrusted)` was trusted, and one without `private`
  was public. The permissive label was the silent default, and the safe one had to be
  written. Every definition a developer writes can repeat the mistake, and a review cannot
  see a word that is not there.
- **Decision:** an `extern` function with a return type other than `None` carries
  `@source(...)` with exactly one of `trusted` and `untrusted`, and exactly one of `public`
  and `private`. `trusted` and `public` are new words for what a missing word used to mean.
  A declaration that lacks a word of either pair is `E216`. There is no default on either
  axis: an unlabelled result is an error, never a trusted or a public value.
  - A sink that returns a value needs both words too (`fetch`, `post`, `run`).
  - A function without a return type, or with `-> None`, needs no `@source`.
  - Both words of one pair (`trusted, untrusted`) are `E212`.
  - `public` on a result whose type holds private data (`private[...]`, or a record with
    such a field) is `E212`: the value would be private whatever the word said. A private
    return type does not replace the word; the label is read in one place.
  - The definitions that ship with Portun write both words. `S017` compares as before
    (a program may say `untrusted` or `private` where the shipped definition does not,
    never the other way round), and it prints the shipped definition with both words.
- **The message does not hand out a fix.** It shows the form with both choices open and
  says what each word claims, the claim-free word first:

  ```text
  error[E216]: 'read_text' returns a value, and nothing says who decides it or who may read it
   --> main.portun:2:9
    |
  2 |     def read_text(path: trusted[str]) -> str
    |         ^^^^^^^^^ trusted or untrusted? public or private?
    |
    = help: say both above the function:  @source(<trusted or untrusted>, <public or private>)
    = help: `untrusted` claims nothing: the value cannot reach a trusted parameter until a person or an allow list has checked it
    = help: `trusted` claims that nobody but you writes what it returns: not a file, a page, a command, a database, a model or another person
    = help: if you are not the only one who writes what it returns, it is `untrusted`
    = help: `private` claims nothing: the value cannot reach a public sink
    = help: `public` claims that anyone may read what it returns
    = help: if you are not sure that anyone may read it, it is `private`
  ```

  No line of it can be pasted as a declaration. `portun fmt` never adds a label. A tool
  that writes the claim for the developer defeats it.
- **What this does and does not give.** Trust is a visible claim on one line, which a
  reviewer, `grep trusted` and a model writing Portun all see. Portun cannot check the
  claim: `@source(trusted, public)` on a function that reads a web page is believed as the
  missing word was. The label table of ADR-0071 can now be read off the definitions.
- **Cost:** every program with an `extern` that returns a value stops checking until its
  declarations are edited, including every project that `portun init` created before 0.2.
  There is no release that only warns (decided with the human, as with `S017` in 0.1.3). A
  program that loads its declarations with `use std.*` or `use demo.*` (ADR-0077) has
  nothing to edit.
- **Meaning is unchanged.** `@source(trusted, public)` is what no `@source` was,
  `@source(trusted, private)` what `@source(private)` was, `@source(untrusted, public)` what
  `@source(untrusted)` was. No label of a shipped definition changed. The result of a
  trusted source still joins the labels of its arguments.
- **Differences from the proposal:** confidentiality is required as well as trust (the
  proposal left `private` optional); no warning release; the message shows what each word
  claims and no declaration to copy; `E216`, because `E215` went to ADR-0077. Not done: the
  lint for a path that one program writes with untrusted text and reads back as trusted,
  and `portun check --list-trusted` (`grep -n "@source(trusted"` over the project's files
  and `portun explain std.<name>` give the list today).

## ADR-0073: A program may not weaken a definition that ships with Portun

- **Status:** accepted.
- **Context:** ADR-0071 corrected the labels in `defs/`. But `defs/` is never loaded: a
  program copies the `extern python` blocks it needs, and its copy is what the checker and
  the runtime believe. 0.1.2 accepted every program that still declared `read_text` the way
  0.1.1 had, and nothing reported it. Three more things were accepted. A declaration of
  `portun_demo.mail.load`, which exists in Python and is in no definition: it replaced the
  mailbox from a file, `my_contacts()` returned the attacker's address as a trusted value
  and the mail was sent. A declaration with two parameter names swapped: the bridge passes
  an argument given by name to the Python parameter of that name, so with
  `send_email(body: dest[str], subject: str, to: str)` the checked value went to Python's
  `body` and the unchecked one to `to`. And `extern python "portun.cli"`.
- **Decision:** a Python module is one of Portun's own when its name is `portun`,
  `portun_demo` or below one of them. For these modules a program can only use what ships,
  and the checker reports `S017`:
  1. the shipped result is `untrusted` and the program's is not;
  2. the shipped result is `private` and the program's is not (a `private[...]` return type
     counts);
  3. the shipped function is a sink and the program's is not, or is one of another kind;
  4. the shipped sink has `require_approval=True` and the program's has not;
  5. a shipped parameter is `trusted[...]` or `dest[...]` and the program's is not (`dest`
     in place of `trusted` is accepted: it is checked the same way);
  6. the parameters do not have the shipped names in the shipped order;
  7. the function has no shipped definition;
  8. the module has no shipped definitions (`portun.cli`, `portun.std`, `portun_demo.notes`);
  9. the program imports one of these modules, whatever `[python] pure` says. `portun.toml`
     refuses the name in the list as well, with a configuration error.
- **What a program may do:** ask for more (add `untrusted`, `private`, a qualifier, a sink,
  an approval, a default value). `allow_untrusted_control` is not compared: it is a decision
  that the program writes out, visible in a review, not a statement about the function; the
  issue triage example makes it for `post_comment`. Types are not compared beyond their
  qualifiers.
- **Way out:** a developer who wants other labels for the same Python code wraps it in a
  module of their own and declares that. The claim then carries their module's name.
- **Where the truth is:** the shipped `defs/*.portun` files, parsed once per process
  (`portun.owndefs`). There is no second table. If the files cannot be found or do not
  parse, every declaration of one of Portun's modules is refused: the check fails closed.
- **Where it runs:** in `check_program`, after the declarations are read and before the
  labels are looked at, so `portun check`, `run`, `test` and the language server report it
  and `portun run` refuses the program (I9). The import is reported by the resolver. A
  declaration that is invalid anyway (`E2xx`) gets that error only. The run without the
  checker, which only tests use, does not repeat the comparison.
- **No warning period.** It is a security error from the first version that has it.
- **Tests:** `tests/security/shipped/reject/` has one program per rule (`s01` to `s15`),
  written before the check; `tests/security/shipped/accept/` has the shipped definitions,
  stricter ones, `allow_untrusted_control` and modules of the developer's own.
  `tests/security/test_shipped_conflicts.py` pins every message and runs the two reported
  programs through `portun run`. Rule 4 has no shipped definition to break today (a
  dangerous sink cannot drop its approval, `E213`); it is tested with a definition made for
  the test.
- **What changed in the repository:** test programs that declared one of Portun's modules in
  another way on purpose (a `fetch` that is only a source, a `post` that is a public sink,
  functions such as `notify` or `count_unread`, modules such as `portun_demo.notes`) now
  declare a module of their own. The `S015` tests use a module named `acme`, because an
  import of `portun_demo.mail` is refused earlier, with `S017`.
- **Alternatives:** load `defs/` and forbid programs to declare these modules at all: the
  cleanest rule, but it changes what a program is (one file that says everything it can do)
  and breaks every program. A warning: `portun run` would go on running the old definition.
  A table in Python code: two places to keep in step.
- **Consequence:** programs that 0.1.2 accepted are rejected when they carry an old or
  changed definition. That is the purpose. Not covered: modules of the developer's own
  (ADR-0072, ADR-0074).

## ADR-0074: Extern declarations are compared with the Python signature

- **Status:** accepted.
- **Context:** the bridge passes every argument to the Python parameter of its declared
  name. Nothing compared the parameters of an `extern` declaration with the Python function.
  With

  ```text
  def send(to, body): ...                      # Python
  def send(body: dest[str], to: str) -> None   # the declaration, an external sink
  send(body="boss@example.com", to=sender)     # accepted and run by 0.1.2
  ```

  Portun checked `body` as the destination, and Python's `to` received the sender's address.
  ADR-0073 closes this for Portun's own modules by comparing with the shipped definition.
  For every other extern module the declaration is the only description there is, and a
  typing mistake in it is enough: no attacker has to write it.
- **Decision:** before the first statement of a program runs, the interpreter asks the
  bridge to verify every declared extern function, in the order of the declarations
  (`PythonExterns.verify`, `compare_signature`). The bridge imports the module, reads the
  signature of the object that will be called (`inspect.signature`, `follow_wrapped=False`)
  and the program does not start unless:
  1. the declared parameters are the first parameters of the Python function, with the same
     names in the same order;
  2. every Python parameter that the declaration leaves out has a default value;
  3. the function has no `*args` and no `**kwargs`;
  4. Python can show the parameters at all (some built-in functions have no signature).
- **Not at the first call.** A program must not stop in the middle because a declaration it
  reaches later does not match: mail may have been sent by then. Either every declared
  function was compared, or no statement ran. The price: every declared module is imported
  at the start, and a module or function that cannot be loaded stops the program there
  (`R316`, now reported at the declaration), also when it is never called. A function that
  cannot be loaded cannot be compared, so starting anyway would not be "all of them passed".
- **Positional-only and keyword-only parameters.** Rule 1 covers them: they are declared
  with their Python names, in Python's order (`def mixed(a, /, b, *, c)` is declared as
  `(a, b, c)`). What differs is how the bridge passes them. A parameter that Python takes
  by position only is passed by position, in the declared order, which rule 1 makes
  Python's order; every other parameter is passed by name, as before. How the Portun call
  wrote the argument (by position or by name) does not matter: Portun binds it to the
  declared name first. A keyword-only parameter without a default that is not declared is
  refused by rule 2. Because the declared parameters are a prefix, a declaration cannot
  skip an optional parameter to reach a later one; a wrapper function is the way.
- **Wrappers.** The signature is the one of the callable itself, not of a function it wraps.
  A decorator's `wrapper(*args, **kwargs)` is what receives the arguments, whatever
  `functools.wraps` copied onto it, so it is refused by rule 3.
- **The error:** `S018`, a security error that Portun code cannot catch (I7), at the
  declaration, with what was declared and what Python takes. `R316` was considered and not
  used: the consequence of a mismatch is a wrong destination, not a missing function.
- **Where:** in the bridge, so the run without the checker makes the comparison too.
  `portun check` does not: it never imports an extern module, which is ordinary Python with
  side effects, and the checker runs in editors and in CI. There is no flag for it. The
  resolvers of tests (`FakeWorld`) answer by the declared names and have no Python function
  to compare with; they are not compared.
- **The shipped definitions** are compared with their own Python code by a test, one case
  per function, so `defs/` and `portun.std` cannot drift apart.
- **Tests:** `tests/bridge/signatures/reject/` (`g01` to `g14`, written first: names
  swapped, a name that differs, too many parameters, a required parameter left out, `*args`,
  `**kwargs`, positional-only in another order, keyword-only out of order, a required
  keyword-only parameter left out, no signature, a wrapper, a mismatch in a function called
  last, a module and a function that cannot be loaded). Each is run with and without the
  checker and must print nothing and call nothing. `accept/` has `h01` to `h05`.
  `tests/bridge/test_signatures.py` pins every message.
- **What changed in the repository:** `json.loads` takes `**kw` and can no longer be
  declared, so the example of `R317` uses `math.sqrt`. The header of
  `tests/bridge/test_externs.py` no longer declares two names that do not exist; the two
  `R316` tests declare them themselves and expect the error at the declaration.
- **Alternatives:** compare at the first call of each function (the first proposal): the
  program can stop half way. Pass everything by position: a declaration in another order
  than the Python function would still send each value to the wrong parameter, silently.
  Accept `**kwargs` when every declared name is also a named parameter: then nothing is
  known about where an argument given by another name ends up.
- **Consequence:** programs whose declarations use other names or another order than the
  Python code, or that declare a function with `*args` or `**kwargs`, no longer start.
  What remains a claim is the meaning of a declaration: which parameter is the destination
  and whether a result is trusted.

## ADR-0075: Standard library functions with known effects need their sink

- **Status:** accepted and implemented in 0.2.0. 0.1.x accepts
  the program below. What the implementation added or decided is at the end.
- **Context:** a declaration says what a Python function does, and Portun believes it. For
  the standard library Portun does not have to believe anything: what `subprocess.getoutput`
  or `smtplib.SMTP.sendmail` does is known. Today

  ```text
  extern python "subprocess":
      def getoutput(cmd: str) -> str

  for mail in read_inbox(1):
      print(getoutput("echo " + mail.subject))
  ```

  is accepted by `portun check` and run by 0.1.3: text from a mail is executed as a
  command, no sink is checked (I1 and I3 never apply) and the audit log has no call. `S018`
  passes, because the names match. The same holds for `os.system`, `shutil.rmtree`,
  `urllib.request.urlopen` and the rest. Nobody has to attack anything for this to happen:
  it is the shortest way to "just run a command" that a person or a model writing Portun
  code will find.
- **Decision:** Portun ships a table of standard library functions whose effect
  is known, each with the sink it must be declared with. The checker refuses a declaration
  that has less, with the next free code (`S019`, one code for the checker and the bridge):

  | Effect | Examples | Required |
  |---|---|---|
  | runs a command or code | `subprocess.*`, `os.system`, `os.popen`, `os.exec*`, `os.spawn*`, `os.startfile`, `pty.spawn`, `runpy.*`, `importlib.import_module`, `builtins.eval`, `builtins.exec`, `ctypes.*`, `pickle.load(s)`, `marshal.load(s)`, `shelve.open` | `@sink(dangerous)` |
  | sends data out | `urllib.request.*`, `http.client.*`, `smtplib.*`, `ftplib.*`, `poplib.*`, `imaplib.*`, `socket.*`, `ssl.*`, `xmlrpc.client.*`, `webbrowser.*` | `@sink(external)`, with at least one `dest[...]` parameter |
  | writes, moves or deletes files | `shutil.*`, `os.remove`, `os.unlink`, `os.rename`, `os.replace`, `os.rmdir`, `os.removedirs`, `os.mkdir`, `os.makedirs`, `os.chmod`, `os.chown`, `os.link`, `os.symlink`, `os.truncate`, `os.write`, `tempfile.*`, `builtins.open` | `@sink(local)`, path parameters `trusted[...]` |
  | changes the process | `os.putenv`, `os.unsetenv`, `os.chdir`, `os.kill`, `os.abort`, `os._exit`, `sys.exit`, `signal.*` | `@sink(dangerous)` |

  `dangerous` is accepted wherever another kind is required: it asks for more (every
  argument trusted, approval at each call). A sink of a weaker or of another kind is the
  error. As with `S017`, a program may ask for more than the table, never for less.
- **Whole modules by default.** For a module in the table every function needs the sink,
  except the ones on a short list of functions without effects (`shutil.which`,
  `shutil.disk_usage`, `urllib.parse.*`, `os.path.*`, `os.getcwd`, `os.listdir`, ...). A
  function that the table does not know, in a module that it knows, gets the module's
  requirement: a new function in a later Python version is then refused until someone has
  looked at it, not accepted.
- **Two places.** The checker compares by name, without importing anything, so the error
  appears in the editor and in CI. Names are not enough: `posix.system` and `nt.system` are
  `os.system`, and a module of the developer's own can contain
  `from subprocess import getoutput`, which is then declared as `mytools.getoutput`. So the
  bridge, which since ADR-0074 looks at every declared function before a program starts,
  also compares the object it loaded with the objects in the table (by identity), and the
  program does not start when a listed function is declared with less under another name.
- **What this does not do.** It cannot see inside a function. `def run_it(cmd): return
  subprocess.getoutput(cmd)` in a module of the developer's own, declared without a sink,
  is accepted, as any declaration of an own module is (see the threat model: the author of
  the program and its Python modules is trusted). The rule removes the mistake and the
  shortcut, not the author's ability to lie. The documentation must say so in these words.
- **Pure modules** are not affected: `import subprocess` under `[python] pure` already
  fails at the first effect inside the pure-call window (`S011`).
- **Programs that stop being accepted:** every program that declares a listed function
  without its sink, and with it programs where such a call then fails I1 or I3. That is the
  purpose; it is a 0.2 change and belongs in the changelog in bold.
- **Results.** The table also says what a result must be labelled, as ADR-0071 does for
  the shipped definitions:

  | Result | Examples | Required |
  |---|---|---|
  | comes from outside the machine | `urllib.request.urlopen`, `http.client`, `socket` reads | `@source(untrusted)` |
  | output of a command | `subprocess.getoutput`, `subprocess.check_output`, `os.popen` | `@source(untrusted, private)` |
  | contents of a file | `builtins.open`, `shutil` reads, `tempfile` reads | `@source(untrusted, private)` |
  | the environment | `os.getenv`, `os.environ` access | `@source(private)` |

  A file can hold what an earlier run, a download or another person wrote, so its contents
  are untrusted. Environment variables are written by whoever starts the program, like
  `portun.toml`: they are private (they often hold secrets) and trusted. Listings
  (`os.listdir`, `os.scandir`) are left alone.
- **Decided with the human:**
  1. Results are in the same table (above).
  2. Reading: `open` and other file reads need `untrusted, private`; `os.getenv` needs
     `private` only, not `untrusted`.
  3. A listed class (`smtplib.SMTP`, `socket.socket`, `subprocess.Popen`) cannot be
     declared as an extern function: its methods would be called through a handle, where no
     sink is declared. A wrapper function with a sink is the way.
  4. Code execution (`eval`, `exec`, `pickle.loads`, `ctypes`) needs `dangerous`; it is
     not refused outright, because approval at each call is a real control.
  5. A listed function that is re-exported from a module of the developer's own and
     declared there with less is an error, found by the bridge before the program starts.
  6. Third-party packages (`requests`, `httpx`, `paramiko`, `boto3`) are out of scope for
     0.2: the standard library is a closed list, packages are not.
  7. One code, `S019`, for the checker and the bridge.
- **Alternatives:** refuse the standard library as extern modules altogether: breaks
  harmless uses (`math`, `json` through wrappers, `fnmatch`) and teaches people to wrap
  everything, which hides the effect in a module that Portun cannot see. An allow list of
  effect-free standard library modules instead of a deny list: more secure and much more
  work to keep right; not for 0.2. Infer effects by analysing Python
  code: not sound, and the wrong promise to make.
- **As implemented** (`src/portun/effects.py`):
  - **It catches a mistake; it is not a guarantee.** The error message, the page of `S019`,
    the specification, the bridge guide and the threat model say so in these words, and a
    test pins the limit: a wrapper in a module of the developer's own is whatever its
    declaration says.
  - **The object says what it is.** The bridge does not keep a table of objects to compare
    with. It reads the `__module__` and `__qualname__` of the object behind a declaration:
    `os.system` says `nt` or `posix`, whatever module handed it out. That also covers a
    bound method of a listed class (`smtplib.SMTP().sendmail`) and a class of a
    whole-module entry that the table does not name; both are refused. A Python function
    that claims another name (`functools.wraps`) is judged by the name it claims.
  - **`os` fails closed.** A function of `os` that is neither listed with an effect nor on
    the list of functions without effects needs `@sink(dangerous)`.
  - **Whole-module file entries trust every parameter.** For `shutil.*` and `tempfile.*`
    the table does not know which parameter of each function is a path, so all of them
    must be `trusted[...]`. Named functions list their paths (`os.rename`: `src`, `dst`).
  - **Names of the same kind were added to the rows:** `os.posix_spawn`, `os.posix_spawnp`,
    `os.fork`, `os.forkpty`; `os.open`, `os.utime`, `os.mkfifo`, `os.mknod`, `os.lchmod`,
    `os.lchown`, `os.renames`; `os.fchdir`, `os.killpg`, `os.umask`, `sys.settrace`,
    `sys.setprofile`; `builtins.compile`, `builtins.__import__`, `builtins.breakpoint`;
    `io.open`, `io.open_code` and the class `io.FileIO` (`io.open` is `open`);
    `os.read` (its result is file contents); the classes of `pathlib`.
  - **A result is only asked about when there is one.** A declaration without a return
    type throws the value away and needs no label.
  - **Added after the first trial from outside:** modules that run code given to them
    (`timeit`, `cProfile`, `profile`, `pdb`, `bdb`, `trace`, `code`, `codeop`) need
    `@sink(dangerous)`, as do `asyncio.create_subprocess_exec` and
    `asyncio.create_subprocess_shell`. `zipfile` and `tarfile` are covered as classes are:
    `zipfile.ZipFile`, `tarfile.TarFile` and `tarfile.open`, which returns one, cannot be
    declared.
  - **Added after the second trial from outside, and the list is closed for 0.2.0:**
    more modules that run code given to them or named to them (`doctest`, `pydoc`, `site`,
    `zipimport`, `logging.config`, and `pkgutil.resolve_name`) need `@sink(dangerous)`;
    more ways to read a file by its path (`tokenize.open`, `linecache.*`) need
    `@sink(local)` with a trusted path and an `untrusted, private` result; `codecs.open`
    and `_pyio.open` can also write, so they are held to the rule of `open`. `_pyio` is
    read as `io`.
  - **Not covered:** `os.environ` (not a function, so it cannot be declared; a wrapper is
    the developer's claim), and everything the table does not name: `sqlite3`,
    `multiprocessing`, `concurrent.futures`, `logging` handlers, `gzip`, `bz2` and `lzma`
    files, the rest of `asyncio`, and every third-party package.

## ADR-0076: The audit log writes destinations in full

- **Status:** accepted and implemented in 0.1.4.
- **Context:** the audit log cut every value to 32 characters unless a run used
  `--audit-content`. A URL was logged as `'https://arxiv.org/abs/2503.1881...`. The cut hides
  the end of an address, a path or a command: a path, a query string with data in it, the
  end of a host name (`https://api.example.com.evil.ex...`). That is the part an attacker
  chooses, and the log is the record a person reads after an incident to learn where an
  agent sent things and what it ran. `--audit-content` is no substitute: it also writes
  every page, mail and prompt.
- **Decision:** these values are written in full, whatever `--audit-content` says:
  1. the argument of a `dest[...]` or `trusted[...]` parameter, and every argument of a
     `dangerous` sink (the parameters that I1 protects), in `sink` and `approval` entries;
  2. the same arguments of a call that the runtime **blocked**: the refused destination is
     the value an investigation needs most;
  3. the value of `allowlist.match` when it matched, and the value of `human.approve` when
     a person approved it: from then on it is a destination.
  Everything else stays a preview: content parameters (a mail body, the text of a file),
  a value that matched nothing, and a value that a person refused.
- **Private destinations are written too** (decided with the human). A trusted value can be
  private: an address from the contact list, a path. Leaving it out would bring the gap
  back for exactly the calls that matter. The consequence is stated in the documentation:
  the log is as sensitive as the destinations in it, and a secret key does not belong in an
  address or a command.
- **Why a refused value of a declassifier stays cut:** it is text that somebody else wrote
  and that went nowhere. A blocked sink call is different: there the program tried to use
  the value as a destination.
- **Consequence:** no program changes its behaviour. Entries of the log can be longer, and a
  tool that relied on previews of 32 characters sees whole values. Invariants are not
  touched; I5 gains detail.
- **Alternatives:** a longer preview (hides the end of a longer address); a hash of the
  full value next to the preview (proves equality, does not tell a reader where the data
  went); a flag to turn it on (the log would be useless in the runs where nobody thought of
  the flag).

## ADR-0077: Loading declarations with `use`

- **Status:** accepted and implemented in 0.2.0.
- **Context:** declarations were copied into every program. A copy goes stale when the
  package is upgraded: that is how programs kept the weak `read_text` of 0.1.1
  (GHSA-9476-pw48-2w23), and `S017` only finds it afterwards. Every project also repeated
  the same blocks, and `portun init` made five more copies.
- **Decision.**
  - `use std.<name>` and `use demo.<name>` load a definition file that ships with Portun;
    `use "<path>.portun"` loads a file of the project. `std` is for modules that act on the
    world (`http`, `files`, `shell`), `demo` for the in-memory mailbox and issue tracker
    (`mail`, `issues`): `std.mail` would read as if it sent real mail.
  - `use` is a contextual word. `use "x"` and `use x` were syntax errors, so no program that
    parsed before changes its meaning, and `use` stays a valid name.
  - `use` lines stand at the top of a file, before every other statement.
  - **`std` and `demo` are read from the installed package and from nowhere else.** No file
    of the project is ever looked at for them, whatever it is called, and an upgrade of the
    package changes what every program is checked against.
  - **A path is program text:** one plain string, never an f-string, a name or an
    expression. It is relative to the file that contains the `use`. It is refused when it
    is absolute, has a drive or another `:`, a `\`, a `..`, an empty part or a `.`, does not
    end in `.portun`, names no file, passes through a symbolic link or a junction, or ends
    outside the project root (the folder of `portun.toml`; the folder of the program
    without one). The last check cannot fail while the others hold; it is there in case
    one of them does not.
  - **A loaded file only declares:** `record` and `extern` blocks and comments. A statement,
    a function, a test or another `use` in it is an error, so nothing in it can run, and
    loading cannot nest or form a cycle.
  - **Nothing replaces anything.** A name that a loaded file declares cannot be declared
    again in the program or in another loaded file (`E204`, with the file and line of the
    first declaration), and loading the same file twice is an error.
  - Each file is read once. The interpreter runs the module that the checker saw (I9).
  - A diagnostic in a loaded file shows that file, its line and its text, with a note that
    names the `use` line; JSON output has the file. `S017` and `S018` apply to loaded
    declarations as to written ones.
  - `check`, `run` and `test` load. `fmt` formats the `use` line and does not open what it
    names. The language server reports a problem of a loaded file on the `use` line.
  - `portun init` copies no definitions; its program starts with `use demo.mail`.
    `portun explain std.http` prints a shipped definition with its labels.
- **A program that asks more of a shipped function writes the block itself.** To add
  `allow_untrusted_control=True` or `require_approval=True` to a shipped sink, or
  `trusted[...]` to a parameter, a program does not load that module: it writes the block,
  and `S017` compares it with the shipped definition as before
  (`examples/issue_triage` does). Loading the module and declaring it again is `E204`. A
  syntax for changing one function of a loaded module is left for later: it would be a way
  to state a difference from the shipped definition in one line, and it should only ever
  be able to tighten.
- **Codes.** `E215` "cannot load declarations" for everything that cannot be loaded. A
  problem of the line itself stays a syntax error, so that "a syntax error is `E1xx`" still
  holds: `E114` for a `use` in a block or after another statement, `E111` for anything
  after `use` that is not a plain string or `std.<name>` / `demo.<name>`.
- **Positions.** A position carries the name of the loaded file it is in (`Span.file`), and
  a diagnostic made from such a position shows that file. No later stage had to learn about
  loading.
- **Consequences.** No existing program is affected. The examples, the guide and the
  starter program use `use`; the pages of the error codes keep written declarations, which
  is what they explain. Diagnostics of the examples have other line numbers.
  ADR-0072 gets the next free code after `E215`.
- **Alternatives rejected.** Loading `defs/` without a `use` (a program would no longer
  show what it can call); a path from `portun.toml` or from a value (the path must be
  readable in the program text); nested loading; letting a later declaration win (silent
  replacement is how a weaker declaration would get in).

## ADR-0078: What a request returns is private; `fetch_public` makes the other claim

- **Status:** accepted and implemented in 0.2.0.
- **Context:** ADR-0072 made every declaration write `public` or `private`, and left the
  shipped labels as they were. Three shipped results were `public`: `fetch`, `post` and
  `list_issues`. For `fetch` and `post` that word is a claim Portun cannot back: the same
  call reads a news page, a page behind a login, an address inside the network, or one with
  a key in it. With `public`, this was accepted: fetch a page of an intranet, post it as a
  comment on a public issue. I2 said nothing, because the definition had said that anyone
  may read the page.
- **Decision:**
  - `fetch` and `post` return `untrusted, private`. Private claims nothing: the page cannot
    reach a public sink until a person approves it.
  - `fetch_public(url: dest[str]) -> str` is the same request with `untrusted, public`, for
    a page that anyone on the internet can read without signing in. Like
    `read_trusted_text` (ADR-0071), the claim is in the name and in a comment above the
    definition that says when it must not be used. A test pins both.
  - `list_issues` stays `untrusted, public`: it is the in-memory demo of a public tracker,
    and the example that posts a comment back needs it.
  - `S017` refuses a declaration of `fetch` or `post` that says `public`, as it refuses any
    declaration that asks for less than the shipped one.
  - New shipped functions take the label that claims nothing: `fetch_text` (the text of a
    page without its markup) is `untrusted, private` like `fetch`, and `exists` (whether
    there is a file to read) is `untrusted, private` with a `trusted[...]` path, like
    `read_text`. Removing markup is not a defense against what a page says, and the
    documentation of `fetch_text` says so.
- **Consequences.** A program that sends what it fetched to a `public` sink stops being
  accepted (`S002`) until it uses `fetch_public` or asks a person; the status code of a
  `post` can no longer decide whether a public sink runs. A program that writes its own
  block for `portun.std.http` with `@source(untrusted, public)` on `fetch` or `post` gets
  `S017`. No example of the repository needed more than the word.
- **Not changed.** A declaration of `urllib.request.urlopen` of the program's own may still
  say `public` (`S019` asks for `untrusted` only): there the word is written by the
  developer for one use, not by Portun for every address.
- **Alternatives rejected.** A `public=True` argument of `fetch` (a label that depends on a
  value is not how declarations work, and the claim would be less visible than a name);
  a list of public hosts in `portun.toml` (more to get wrong than a second name).
- **Added after the second trial from outside: who chooses where a request goes.**
  `fetch_public("http://127.0.0.1:8801/redir")` was answered with a 302 to another service
  on port 8802, the request followed it, and that service's answer reached `post_comment`
  with the label `public`. The destination had passed I1; the server then chose another
  one. 0.1.4 does the same.
  - **No function of `std.http` follows a redirect to another server.** `fetch`,
    `fetch_text`, `fetch_public` and `post` follow a redirect only to the same host name
    and the same port, with the same scheme or from `http` to `https` on the default
    ports. Anything else stops the call, and the error names the server that was not
    contacted: `the redirect to another server was not followed: 'internal:8802'`. The
    port is part of the server: two ports of one host are two services.
  - **`fetch_public` refuses an address that is not on the public internet.** After the
    connection is made and before the request is sent (and before TLS), it reads the
    address of the other end from the socket and refuses loopback, private, link-local,
    shared, reserved and multicast addresses, IPv4-mapped forms of them, and the prefixes
    that carry an IPv4 address inside an IPv6 one (`64:ff9b::/96`, `2002::/16`,
    `2001::/32`). An IPv6 address must also be in `2000::/3`, the only block given out as
    global unicast: `::127.0.0.1` and `5f00::1` are refused, as a precaution. The check is on the connection that is used, not on a name that is
    looked up beforehand, so a name that resolves differently the second time does not
    get past it.
  - **Behind a proxy the check cannot be made, and `fetch_public` says so.** The other
    end of the connection is then the proxy. `fetch_public` does not use a proxy, and
    when the environment configures one for the scheme it stops with `fetch_public cannot
    check the address a proxy reaches; use fetch, whose result is private`. It does not
    pass through unchecked.
  - **What this does not do.** `public` is still the developer's claim about the page: a
    public address can serve a page that needs a cookie, and the check knows nothing
    about that. `fetch`, `fetch_text` and `post` reach private addresses as before; their
    results are private. A redirect inside one server (another path) is followed, at most
    as often as `urllib` allows.
  - **Also decided there:** `fetch_text` removes markup, and its result can still hold
    angle brackets: `&lt;img src=x&gt;` in a page is the text `<img src=x>`. The comment
    of the definition and the bridge document say so, and a test pins it.

## ADR-0079: `allowlist.filter` returns the options that a list names

- **Status:** accepted and implemented in 0.2.0.
- **Context:** an agent often has to act on several items that untrusted data names: the
  pages of a source list that a page recommends, the contacts a mail mentions. One
  `allowlist.match` gives one option. To get several, a program looped
  `for i in range(LIMIT)` and matched the i-th item, with a variable to skip repeats. That
  loop is easy to get wrong, it writes one audit entry per position whether or not
  anything matched, and with a sink inside it the natural version (`for link in links:`)
  is `S003`, so programs reached for `allow_untrusted_control=True`.
- **Decision:** `allowlist.filter(values, options, limit=N)` returns a new list: the
  options that are equal to at least one of the values, each once, in the order of the
  options, and at most the first `N` of them.
  - **What untrusted data chooses** is a subset of the options that has at most `N`
    members. It cannot choose the order (the order of the options), a repeat, or a value
    that is not an option. That is what `N` calls of `allowlist.match` give, and no more.
  - **Equality is exact** (`==`, as `allowlist.match` without `ignore_case`).
  - **`options` must be trusted** (`S012`, as for a match).
  - **`limit` is written at the call, by name.** It is required and keyword-only
    (`E208`), so a reader sees on that line how many requests or messages can follow. It
    must be a whole number of 1 or more: a literal that is not is `E208`, a computed one
    is `R303`. A limit that untrusted data decides is `S012` ("allowlist limit is not
    trusted"): no new code, because it is the same mistake as untrusted options, letting
    the data widen its own choice.
  - **Integrity** comes from the options. **Confidentiality** is the join of the options,
    the values and the limit: which options came back says something about the values, so
    the result of a filter over private values does not reach a `public` sink (`S002`).
  - **The choice level** (ADR-0067) gets one value between `derived` and `assembled`:
    `several`. The list is `several` when the values or the limit are untrusted or depend
    on a pick. One item taken out of it (a loop variable, the variable of a
    comprehension, `picks[0]`) is `derived`: one pick. Everything else done with the list
    is `assembled`: joining it, slicing it, sorting it, counting it, storing it under a
    check on another pick, or passing it whole. A `dest[...]` or `trusted[...]` parameter
    refuses the list itself and anything put together from it (`S016`).
  - **A loop over the result is controlled by picks, not by untrusted data**, like
    `if to is not None:` after a match. A sink inside it needs no
    `allow_untrusted_control`. I3 is unchanged: the rule already said that a decision
    made by a declassifier is not untrusted control.
  - **The audit log** gets one `declassify` entry per call (I5), also when nothing
    matched: `picked` holds the returned options in full (ADR-0076), `count` their number,
    `unmatched` the number of values that named no option, `over_limit` the number of
    named options the limit cut, and `limit`. Values that named nothing are counted and
    never written: they are the attacker's text.
- **Consequences.** `examples/research_agent` follows recommended pages with one line and
  is accepted with the shipped `fetch_text`. The lattice has a fifth choice level; every
  operation on levels is monotone, and a test compares all pairs. The checker and the
  runtime apply "one item" at the same three places (loop, comprehension, index).
- **Alternatives rejected.** Per-element labels (the lattice has one label per value, and
  this one case does not justify changing that); returning the matching values in the
  order of the untrusted list (the order would be a second channel); a default limit
  (a number nobody wrote is a number nobody reads); a new error code for the limit.
- **Limits.** A list that holds more than it should gives more than it should. With `N`
  options and limit `N` the data chooses any subset: keep the limit as small as the task.

## ADR-0080: `extern.script` gives an extern function's answers in a test

- **Status:** accepted and implemented in 0.2.0.
- **Context:** a test block could script the model (`llm.script`) and the person
  (`human.script`), and nothing else. Extern functions were called for real, so a test of
  an agent that fetches pages needed the network, and a test of one that sends mail sent
  it. The only way around was a Python module of fakes, which is code the checker cannot
  see and which had to mirror the declarations by hand.
- **Decision:** inside a `test` block, `extern.script(function, answers)` makes the calls
  of that extern function in that test take the answers in order, without calling the
  Python function. `extern.script(function)`, without answers, is the form for a function
  that returns nothing: its calls are skipped.
  - **Everything about the call except the Python function stays.** Its arguments are
    checked (I1, I2), the control flow is checked (I3), a `dangerous` sink or one with
    `require_approval` asks the scripted person, and the audit entries are written. The
    `sink` and `approval` entries of a scripted call have `"scripted": true`.
  - **The function is named and the answers are written out** (`E208`). The first
    argument is the name of a declared extern function, so the checker knows which calls
    take scripted answers. The answers are a list of literals (as for `llm.script`), so an
    answer can never be computed from data. A function that returns a value needs
    answers; one that returns nothing takes none.
  - **An answer has the label of the declaration.** It is converted by the declared
    return type (`R303`, `R301`), and it is untrusted or private exactly when a real
    result would be. Scripting a function does not make its result more trusted.
  - **Which answer a call gets depends on every earlier call of that function**
    (ADR-0059). Each scripted function therefore has a label of its own, found with the
    handle label: the data-pc and control-pc of every call of the function and of every
    script for it. The answers carry that label. A trusted source that is scripted and
    read once, outside any untrusted branch, stays trusted; the same source read inside a
    loop over untrusted data is untrusted in that test. One label for the whole program
    was tried first and made scripted trusted sources useless in any test with a model
    call inside a loop.
  - **A call after the last answer stops the test** (`R309`: "the script of fetch() has 2
    answers, and this is call 3"). It never falls through to the real function.
  - **Only in a test.** Outside a `test` block it is `E214`. `portun run` has no object
    that takes a script, so an unchecked program gets `R313`. A script lasts for its
    test: every test gets a new resolver.
  - **A function that no script names is called for real, as before.** 0.2.0 does not
    refuse that: existing tests rely on the in-memory demo modules. Instead the summary
    of `portun test` counts the calls that reached a real `external` or `dangerous` sink:
    `real calls: 0 external, 0 dangerous`. Refusing unscripted sinks in tests is left for
    a later version.
  - **`extern` becomes a built-in namespace**, like `llm`, `human` and `allowlist`: it
    cannot be rebound (`E205`) or used as a value (`E209`). Before, `extern = 1` was an
    ordinary assignment. The word still starts a declaration when a name follows it.
- **Consequences.** `examples/research_agent` has a test that runs the whole agent with
  no request and no file. A test that asserts on an untrusted scripted answer and then
  calls a sink is `S003` as before (ADR-0068): read first, assert at the end.
- **Alternatives rejected.** A Python fake module per project (what there was); a
  fixture file (answers far from the test that needs them); matching answers to arguments
  (a second language inside the test; order is enough and is what the model's script
  does); scripting at the level of a module.
- **Limits.** A scripted function without an audit entry of its own (a plain source) has
  no marked entry: sources are not logged. The count in the summary covers `external` and
  `dangerous` sinks; a real `local` sink writes a real file.

## ADR-0081: The program names the model of a call

- **Status:** accepted and implemented in 0.2.0.
- **Context:** `llm.ask(prompt, model=x)` took any value as `x`. The name decides which
  model reads the data and what the call costs, it is sent to the provider outside the
  prompt, and `portun run --verbose` printed it as it was. In a trial from outside, an
  untrusted name wrote a forged line on the terminal, and a private name was shown.
- **Decision:**
  - `model=` requires a trusted value, in `llm.ask` and in `llm.extract` (`S001`), and
    refuses a value put together from several picks (`S016`): the rule of a
    `trusted[str]` parameter. A refused call is audited and the model is not called.
    `allowlist.match(name, MODELS)` is the way to let data choose among models.
  - `llm.extract` gets the `model=` parameter that `llm.ask` had.
  - A private model name is not shown: `--verbose` prints `private model` in its place,
    and the audit entry has no `model` unless `--audit-content` is given.
  - Everything `--verbose` prints is escaped: control characters, and with them line
    breaks and terminal sequences, are written as escapes (`\n`, `\x1b`).
- **Consequences.** A program that took the model name from a file read with `read_text`,
  or from a mail, stops being accepted until it matches the name against a list.

## ADR-0082: A shipped function that takes the force out of Markdown

- **Status:** accepted.
- **Context:** Portun follows a value to the sink and no further. A file of notes that a
  model wrote from web pages is opened in a Markdown viewer, and a viewer that loads remote
  images sends whatever an image address carries. The research agent had its own `defuse`
  for this, with a regular expression and `re` under `[python] pure`. Every agent that
  writes Markdown for people needs the same step, and a copy in each program is a copy that
  can be wrong.
- **Decision:**
  - `use std.markdown` loads `defuse(text: str, listed: trusted[list[str]]) -> str`, backed
    by `portun.std.markdown`. `<` is escaped, `![` loses its mark, `]:` is split, and `](`
    is split unless what follows is exactly an address of `listed` and a closing bracket.
  - It is declared `@source(trusted, public)`. The label of an extern result is the join of
    the labels of its arguments and the declared ones, in the checker and at run time, so
    these two words add nothing: the result is as untrusted and as private as `text` and
    `listed` are. It is not a declassifier (I5 is unchanged), and no value becomes trusted.
  - `listed` is `trusted[list[str]]`. Which addresses stay links is the developer's
    choice; a list from a page or a model is refused at the call (`S001`).
  - `trusted, public` on a shipped function is a claim (ADR-0071). For a function that is
    no source the claim is "it reads nothing". The test suite keeps a table of such
    functions, and a name is in it only if the function is no sink and runs inside the
    pure-call window, where a file, the network or a process is a violation.
  - Loaded files still hold only declarations (ADR-0077). Allowing `def` there was the
    alternative; it is a larger change to the language for one function.
- **Limits, stated in the definition file:** the words and the addresses stay as text. A
  bare address stays, and some viewers show it as a link that a person can click; the
  viewer itself loads nothing. Extensions of one viewer (diagrams, math) are not covered.
- **Consequences.** The research agent drops its copy and the `re` module. A program that
  declares `portun.std.markdown` itself is compared with the shipped definition (`S017`).

## ADR-0083: Values of the project: `[vars]`

- **Status:** accepted.
- **Context:** A program had no way to get a value from outside: no arguments, no
  environment, no section in `portun.toml`. File names and topics were constants in the
  program, and paths were relative to the current folder, so an example ran only from its
  own folder (friction log, entry 4).
- **Decision:**
  - `[vars]` in `portun.toml` holds values: a string, a number, `true` or `false`, or a
    list of those. Anything else (a date, a table, a nested list, `inf`) is a
    configuration error.
  - `vars.get("name")` reads one. `vars` is a built-in namespace, so it cannot be rebound
    (`E205`) or passed around (`E209`), and it has no function that writes: the values
    are read-only by construction, and a list that was read is a copy.
  - The name is a string literal (`E208`) that the table has (`E217`, a new code). No data
    can choose among the values, and a missing value is found before anything runs.
  - A value is `(trusted, public)`. The developer writes `portun.toml` as they write the
    program, and it is reviewed with it. Reading a value lowers nothing: the data-pc
    reaches it where it is stored, as for a literal.
  - `vars.project_dir()` is the folder of `portun.toml`, or of the program without one, as
    an absolute path with `/` separators. It is `(trusted, private)`: a path names the user
    and the layout of the disk, so it does not reach a public sink.
  - `portun run --set NAME=VALUE` replaces a value for one run. The name must be in the
    table, the text is read as the type written there, and a list cannot be set. Anything
    else is a usage error and nothing runs. The value is trusted: the person who starts
    the program decides what it does anyway. Each replacement is an audit entry (`var`:
    name, value, the declared value, `command line`), written before the first statement,
    so a log that cannot be written stops the run.
  - `portun check`, `portun test` and the language server read the table; only `run` has
    `--set`.
- **Alternatives not taken:** `vars.name` as an attribute needs a new kind of name in the
  resolver, the checker and the runtime for the same result. Values from the environment
  are invisible in a review and in the audit log. `--set` for any name would let a wrapper
  script add values that no reviewed file lists. Making command-line values untrusted would
  make them useless for the two things they are wanted for, a path and an address.
- **Limits.** A wrapper that builds a `--set` value from untrusted data hands it the trust
  of the command line (threat model). A value is public: `[vars]` is no place for a secret.
- **Consequences.** A program with a variable named `vars` must rename it. Paths stay
  relative to the current folder unless the program uses `vars.project_dir()`, so no other
  program changes. No invariant changes: I1 to I3 are checked on the same labels, and I5
  is untouched because nothing is lowered.

## ADR-0084: Plans written by a model

- **Status:** accepted. Implemented as the experimental command `portun plan`
  (`docs/plans.md`), with the decisions of ADR-0092 to ADR-0096; where the work departs
  from this draft is listed at the end. The text above that list is the draft as it was
  accepted, so that the departures stay readable.
- **Context:** Today a person writes the plan of an agent, the Portun program, and a model
  only fills in data. B5 of the roadmap lets a model write the plan from a request. The
  danger is the one Portun exists for: whoever writes the plan decides where data goes.
- **What it is, in the words the documents must use:** a model writes the whole plan
  once, before the program runs and without seeing any data. The checker judges the plan,
  a person sees it, and then it runs as any program does. It is not an agent that picks
  a tool step by step from what it has just read.
- **Decision (proposed):**
  1. **One plan, before the run.** The planner is called only before anything is
     executed. After any source has been read there is no second plan and no repair: a
     run that fails stops. The attempts below happen before the first statement runs.
  2. **The request is trusted or it is not a request.** It comes from the command line,
     or from a file under the rule of `read_trusted_text`: a file that only the developer
     writes. Besides it, the planner's prompt holds the values of `[vars]` and the text
     of the loaded declarations, and nothing else: no page, mail, file content or
     earlier model output. Handing untrusted text to the command as the request hands
     it the trust of the person; the threat model says so when the feature exists.
  3. **No tools.** The planner has none, and the model that the generated program calls
     has none either (I4). The planner's answer is text.
  4. **The plan grants itself nothing.** The generated text holds no `use` (not of
     `std` or `demo` either), no `extern` block, no `import` and no scripted test; text
     with one is refused before it is checked. Its powers are exactly the declarations
     that the person loaded for it.
  5. **Constants that steer.** A constant that reaches a `dest[...]` or `trusted[...]`
     parameter, or any parameter of a `dangerous` sink, must be a value of `[vars]` or
     occur word for word in the request. A plan with any other such constant is
     refused. This is the default and has no flag that turns it off.
  6. **The model of a call** in a generated plan is the configured one: `model=` with
     any other value is refused.
  7. **The same check, no way around it.** The plan goes through `check_source` (I9).
     With errors it is not run; the diagnostics, which hold code positions and labels
     and no data, go back to the planner. The limit is 2 attempts, then the command
     stops with a failure.
  8. **A person sees the plan first.** By default the plan is shown before it runs,
     with a summary: the sinks it can call, the constants of rule 5, the number of
     `human.approve` and `human.confirm` calls, and the limits of rule 9. A plan may
     call `human.approve`; the approval is asked of a person at run time as always and
     is never answered by the command.
  9. **Limits.** A generated plan runs under a maximum number of sink calls, of model
     calls and of executed steps. Reaching one stops the run, fail closed. The limits
     are part of what the person is shown.
  10. **Audit.** Before anything runs, the log gets the request, the name of the
      planner model, the full text of every attempt and the checker's verdict for each.
  11. **Experimental.** The feature ships marked experimental, in the command's own
      output and in the documents. The mark stays until someone outside the project has
      reviewed it.
- **What a compromised planner can still do:** anything the loaded declarations allow
  with the constants of rule 5 and with data: send what the plan read to an address
  that the person named, in an order the person did not intend, as often as the limits
  allow. It cannot name a destination of its own, load a declaration, skip the check or
  an approval, or change the plan after data was read.
- **Invariants:** I1 to I9 are unchanged. I4 covers a second model under the same rule,
  and I9 covers generated programs. I5 is untouched: no label is lowered by planning.
- **Tests before any code:** the planner's prompt refuses an untrusted value; text with
  `use`, `extern` or `import` is refused; a constant outside `[vars]` and the request is
  refused at each of the three kinds of parameter; another `model=` is refused; a plan
  that breaks I1, I2 or I3 is not run, and the third attempt never happens; no plan is
  requested after a source was read; each limit stops a run; neither model has tools;
  the attack suite passes against generated programs; the compromised planner is a
  scenario of its own; the audit log holds request, attempts and verdicts.
- **Depends on:** `use` (ADR-0077), result labels (ADR-0072), known standard library
  effects (ADR-0075) and `[vars]` (ADR-0083).
- **Departures from the draft:** every one keeps or narrows what a plan can do, and none
  changes I1 to I9.
  - **Rule 5 has five sources, not two.** Besides a value of `[vars]` and a value written
    in the request, a value may be an element of a named list (`allowlist.named`), a value
    that `allowlist.match` or `allowlist.filter` chose among such values, or a value that a
    person approved with `human.approve` while the plan ran (ADR-0093). Each is a value a
    person decided on before or during the run; without them a plan could not reply to a
    contact or pay an approved account. Options that the plan writes for `allowlist.match`
    do not count, so a plan cannot make a choice its own by writing the list.
  - **Rule 5 is on the value, not on the constant.** The draft spoke of constants. The
    checker and the run check the value that reaches the call: a value built with `+` or
    an f-string from named parts is refused, and so is a part of a named text (ADR-0093).
  - **"Word for word" is defined** (ADR-0092): the same characters at token boundaries,
    case and script exact, so `100` is not in `1000` and a look-alike address is another
    address. A number matches a number of the same value written as a token of its own.
  - **The tools file.** The declarations come from a file the person names with `--tools`,
    of `use` lines and `extern` blocks, which may `use` files one level deep; the command
    puts `use "<tools file>"` before the plan. The planner's prompt holds the text of the
    tools file and of every file it loads, besides the request, `[vars]` and the guide
    (ADR-0094). The plan is named `plan.portun` next to the tools file
    (`generated-plan.portun` if the tools file has that name) and is never written to disk.
  - **The request file** is any UTF-8 file the person names with `--request-file`, not one
    under `read_trusted_text`: the command cannot tell who wrote a file, so the help text
    and the documents say that text passed as the request gets the person's trust. A
    request with a control character, empty or longer than 20 000 characters is refused.
  - **Two attempts in all.** Rule 7 says 2 attempts, and so does the code: the first plan
    and, if the checker refuses it, one more with the checker's messages; a third is never
    asked for. An answer without a ```` ```portun ```` block counts as an attempt.
  - **Codes.** `E222` for a declaration in a plan, `S022` for rule 5, `S023` for another
    model, `R321` for a limit (ADR-0095). The limits are `[plan]` in `portun.toml`:
    `max_sink_calls` 10, `max_llm_calls` 25, `max_steps` 10000. A sink call is counted
    before a person is asked about it, and a step is a statement that runs or an iteration
    of a comprehension; declarations are not steps.
  - **The audit log** writes every planning step in full, whatever `--audit-content` says,
    and also the tools file and the files it loads with their SHA-256, the limits, and the
    person's answer to the plan (ADR-0095, ADR-0096).
  - **Approval of the plan** goes to the terminal (`Run this plan? [y/N]`, no plan without
    a terminal) or, with `--approvals command`, to the approval command as a request of
    kind `plan`, version 3 of the request; a plan is never offered always. `--print-only`
    shows the plan and runs nothing. No option skips the approval (ADR-0096).
  - **The model rule** also refuses any `model=` when `[llm]` names no model, and a
    `model=` that is not a string literal.

## ADR-0085: The tools of an MCP server are extern functions

- **Status:** accepted.
- **Context:** Many tools that agents use are offered by MCP servers. A Portun program could
  reach one only through a Python function written for it. MCP adds two risks of its own:
  the server describes its own tools (names, descriptions, input schemas, hints such as
  `readOnlyHint`), and a description is a known place to hide instructions for a model; and
  the list of tools can change while a client runs.
- **Decision:**
  1. **A tool is an extern function.** `extern mcp "<server>":` declares tools as
     `extern python` declares Python functions: the same `@source` and `@sink`, the same
     parameter types (`dest[...]`, `trusted[...]`, `private[...]`), and the same checker and
     runtime rules. A model never sees an MCP tool and cannot call one: model calls still
     have no tools (I4). Only the program calls a tool, with arguments that I1 to I3 have
     checked.
  2. **Servers are configured in `portun.toml`.** `[mcp.<server>]` has `command` (required),
     `args` (a list of strings), `env` (a list of names of environment variables that the
     server gets from Portun's environment) and `timeout` (seconds for one answer, 1 to 600,
     default 60). The file holds names, never values: a key stays in the environment, and
     reaches only the server that names it. Besides those, the server gets only the
     variables a process needs to start (on Windows `APPDATA`, `HOMEDRIVE`, `HOMEPATH`,
     `LOCALAPPDATA`, `PATH`, `PATHEXT`, `PROCESSOR_ARCHITECTURE`, `SYSTEMDRIVE`,
     `SYSTEMROOT`, `TEMP`, `USERNAME`, `USERPROFILE`; elsewhere `HOME`, `LOGNAME`, `PATH`,
     `SHELL`, `TERM`, `USER`). It starts in the folder of `portun.toml`. A command with a
     folder in it is relative to that folder; a bare name is looked up in the absolute
     folders of the server's `PATH` only. Never in the current folder: on Windows,
     `shutil.which` and `CreateProcess` look there first, so a `python.exe` left in the
     folder where Portun was started would run as the server. The command, its
     arguments and the environment are never written to the audit log. This version
     speaks to a server over stdio only; HTTP comes later.
  3. **Every tool says its effect.** A tool has `@sink(<kind>, ...)` or `@read_only`,
     exactly one (`E218`, a new code). There is no default in either direction.
     `@read_only` claims that the tool changes nothing and sends its arguments nowhere but
     to the server; a tool that passes them on (a web search) is a sink, `public` if anyone
     may see them. `@read_only` and `@tool` exist only in an `extern mcp` block (`E212`
     elsewhere).
  4. **A result is untrusted.** A tool that returns a value writes both words of its
     `@source` (`E216`, ADR-0072), and the first one is `untrusted`: what a server returns
     comes from outside the program, like what is read back from a file or a command
     (ADR-0071), so `trusted` is `E212` in an `extern mcp` block. `public` or `private`
     stays the developer's claim.
  5. **Names.** The function name is the tool's name. `@tool("name")` gives the tool's
     name when it is not a Portun name (`get-weather`) or when two servers have a tool of
     the same name. A tool name is 1 to 128 of `A-Z a-z 0-9 _ . -`.
  6. **The server must be configured.** A server that a block names and `[mcp]` does not
     have is `E219` (a new code) wherever the checker knows the configuration:
     `portun check`, `run`, `test` and the language server.
  7. **Compared before the first statement.** As for Python functions (`S018`, ADR-0074),
     `portun run` starts every server that has declared tools, reads its tool list and
     compares each declared tool before any statement runs (`S020`, a new code): the tool
     exists; every declared parameter is a property of its input schema; every required
     property is declared; the types agree (`str` and `string`, `int` and `integer`,
     `float` and `number`, `bool` and `boolean`, `list` and `array` with their items when
     both say, `dict` or a record and `object`); a declared result other than `str` agrees
     with the tool's output schema when it has one. One mismatch, and nothing runs. A
     server that cannot be started or answered stops the run in the same place (`R320`, a
     new code).
  8. **What a server says is data.** Descriptions, titles, annotations (`readOnlyHint`,
     `destructiveHint`, ...), the `instructions` and `serverInfo` of its first answer:
     none of it goes to a model, sets a label or relaxes a rule. The input and output
     schemas are only compared, and a mismatch can only stop the program.
  9. **The list can change.** Before every call, the server's list is read again. A
     declared tool whose definition changed (input or output schema, or gone) is not
     called: `S020` at that call, logged as blocked. Not only after a
     `notifications/tools/list_changed`: that notification can arrive after the next call
     has been sent, and a server may change a tool without sending one. New tools are
     ignored: a tool that no block declares cannot be called (`E211`).
  10. **Results are checked.** Only text content is accepted in this version; an image, a
      resource or anything else is `R320`. A declared `str` is the text parts joined by
      line breaks. Any other declared type is read from `structuredContent` when the
      result has it, else from the one text part as JSON, and checked like a Python result
      (`R301`, `R303`); a field that a record does not declare is dropped and never reaches
      the program. A message longer than 4 MiB, `isError`, a JSON-RPC error, a server that
      exits and an answer that does not come within `timeout` are `R320`. The server's own
      text in that message is escaped and cut short. A request from the server that the
      client did not offer (sampling, roots, elicitation) is refused with `-32601`; Portun
      offers no capability.
  11. **Every call is logged.** Before a tool runs, the audit log gets an entry: `sink`
      (with `approval` before it when the sink asks for one) for a sink, `read` for a
      read-only tool, both with `server` and `tool`, and values in full or as previews by
      ADR-0076. A call refused by a rule is logged as `blocked`. When a server's tools have
      been compared, one `mcp` entry names the server, the protocol version and the tools.
  12. **Protocol.** MCP `2025-06-18` over stdio: JSON-RPC 2.0, one message per line. A
      server that answers with `2025-03-26` or `2024-11-05` is accepted; any other version
      is refused (`R320`). The client is written with the standard library: no extra.
  13. **Drafts.** `portun mcp inspect <server>` prints an `extern mcp` block for the
      server's tools: names, parameter types, `@source(untrusted, private)` on every
      result, and no effect, so that the draft fails `E218` until a person decides each
      one. Descriptions are left out: one can address whoever reads the draft, a person or
      a coding agent. A tool whose name or types cannot be written is counted as skipped,
      without its name.
  14. **Tests.** `extern.script` answers for an MCP tool as for a Python function
      (ADR-0080); `portun test` never starts a server, and an MCP call without a script is
      `R313`.
- **Alternatives not taken:** Handing MCP tools to the model, as tool-calling agents do,
  is what Portun exists to avoid. Believing `readOnlyHint` would let the server decide
  which checks its own tools get. The MCP SDK as a dependency brings an async runtime and a
  validation library for what a small stdio client does. Values in `env` would put keys in
  a file that is reviewed and committed. Building declarations from the tool list at run
  time would make the server the author of its own labels.
- **Limits.** The server is trusted code, like a Python module: it runs on the machine with
  the user's rights, and a server that lies in its tool list, or does something other than
  what its tool says with the arguments, is not caught. The comparison catches mistakes
  and changes, not a server that lies consistently. `@read_only` is a claim, as `@source`
  is. A program that sends private data to a read-only tool sends it to the server process.
- **Consequences.** New codes `E218`, `E219`, `S020` and `R320`. No invariant changes: I1 to
  I3 are checked on the same labels for an MCP tool as for a Python function; I4 holds,
  since no model gets a tool and a server cannot ask Portun's model for anything; I5 is
  untouched; `S020` is a security error (I7); the checker and the runtime agree on the same
  declarations (I8); `portun run` checks first (I9).

## ADR-0086: A read-only MCP tool takes private data only where its declaration says so

- **Status:** accepted.
- **Context:** I2 stops private data at `public` sinks. A `@read_only` MCP tool (ADR-0085) is
  not a sink, so any value could be passed to it, private ones too. But its arguments go to
  another process, and `@read_only` only claims that the tool changes nothing: a search tool
  or a page fetcher that changes nothing still sends its arguments on, to a search engine or
  a web server. A program that searched for a customer's address with such a tool leaked the
  address, and nothing in the declaration showed that it could.
- **Decision:**
  1. A parameter of a `@read_only` MCP tool receives a private value only when it is declared
     `private[T]`: `def lookup(email: private[str]) -> Customer`. Otherwise the call is
     refused, by the checker and by the runtime, with `S021` (a new code, "private value
     reaches an MCP tool"), and the runtime logs it as a blocked `read`.
  2. `private[T]` on a parameter is a claim, like `@source` and `@read_only`: the server keeps
     what it receives to itself. It is written on the parameter, where a reviewer sees it.
     The type inside is the one compared with the server's schema (`S020`).
  3. `private[...]` stays refused on every other parameter (`E206`): on a Python function,
     and on an MCP sink. An `external` sink already takes private data where its `dest[...]`
     says it goes; a `public` sink never does (I2).
  4. The documentation leads with the rule that decides most cases: a tool whose arguments
     leave the server (a search, a web request, a message) is `@sink(external)`, or
     `@sink(public)` when anyone can read what it sends; `@read_only` is for a tool that
     reads from the server's own data.
- **Alternatives not taken:** Treating every read-only tool as a public sink would refuse a
  private customer id sent to the helpdesk that owns the customer, with no way to say that
  this is fine. Treating it as an external sink would need a destination for a lookup.
  Leaving it as it was keeps the leak, hidden behind a word that sounds safe.
- **Limits.** The rule covers arguments, not control flow: whether a read-only tool is called
  can still depend on private data, as for every call that is not a public sink. A wrong
  `private[T]` is believed. ADR-0085 point 1 listed `private[...]` among the parameter types
  of a tool; until this decision it was refused on parameters (`E206`).
- **Consequences.** New code `S021`, a security error (I7). No invariant is weakened; I2's
  protection reaches the arguments of read-only MCP tools, and the checker and the runtime
  apply the same rule to the same declarations (I8).

## ADR-0087: MCP servers over Streamable HTTP

- **Status:** accepted.
- **Context:** ADR-0085 reached MCP servers over stdio only. Many servers run elsewhere and
  are reached over HTTP. Such a server is not code on the user's machine but a third party:
  every argument of a call leaves the machine, an attacker on the network or the server
  itself can try to take the key that opens it, and its answers arrive through layers
  (redirects, cookies, proxies, streams) that a careless client follows without asking. MCP
  `2026-07-28` changed the Streamable HTTP transport: no `initialize` and no session, every
  request carries its version, identity and capabilities in `_meta`, the `Mcp-Method` and
  `Mcp-Name` headers mirror the body, `server/discover` replaces the handshake, and a server
  that needs input returns an `InputRequiredResult` (multi round-trip requests, MRTR) instead
  of sending its own request. Its Backward Compatibility section says how a client also
  reaches servers of the session-based transport of `2025-03-26` to `2025-11-25`.
- **Decision:**
  1. **Configuration.** `[mcp.<name>]` has either `command` (stdio, ADR-0085) or `url`,
     never both. A server with a `url` takes `timeout` and `bearer_env`; `args` and `env`
     describe a process and are refused for it, as `bearer_env` is refused next to
     `command`. The address comes only from `portun.toml`: no program value, `[vars]` entry
     or `run --set` reaches it.
  2. **Addresses.** The url is visible ASCII without spaces and has a host. `https://` is
     required; `http://` is accepted only for `127.0.0.1`, `::1` and `localhost`, so plain
     text never leaves the machine, and `localhost` is only ever connected at the loopback
     addresses it resolves to. A user name or password in the url (`user:pass@`) is refused
     without being repeated; a fragment is refused, since it is never sent. A query is
     allowed with a warning: a key belongs in a header, not in an address that ends up in
     files and logs.
  3. **Credentials.** `bearer_env = "NAME"` sends `Authorization: Bearer <value of NAME>` on
     every request to the server. The value is read from the environment when the server is
     first reached; a variable that is not set, is empty or holds a character that cannot be
     sent in a header is `R320` naming the variable, never the value. It goes to the
     configured origin (scheme, host and port) and nowhere else. It is never written to a
     file, the audit log, an error message or `--verbose` output, and any copy of it in what
     the server sends (an error, a redirect target, a result) is replaced by `[redacted]`
     before Portun shows or keeps it. Other header schemes and OAuth are not in this
     version: a server that answers `401` fails with `R320`, and the message says so.
  4. **Connection.** TLS 1.2 or later, certificate and host name always verified against the
     system's trust store (`SSL_CERT_FILE` adds anchors, as OpenSSL does); there is no option
     to turn verification off. Redirects are not followed: a `3xx` is `R320` naming the
     origin it points to, so the key never reaches another origin. No cookie is kept or
     sent. One connection per request, `Connection: close`, no compression (a compressed
     answer is `R320`). A proxy from the environment (`HTTPS_PROXY` and `NO_PROXY`, or the
     system settings on Windows and macOS) is used through `CONNECT`: TLS runs end to end to
     the server and is verified against its name, so the proxy sees the host and the port,
     never the key or the messages. Only `http://` proxy addresses are accepted, and a
     loopback server never goes through a proxy.
  5. **Answers.** `200` with `Content-Type` `application/json` or `text/event-stream`, or
     `202` for a notification; any other type or status is `R320` (`401`, `403`, `404`, `5xx`
     with the status and its standard name, never the server's reason phrase). A message (a
     JSON body, or the data of one SSE event) is at most 4 MiB and one answer at most
     16 MiB. `timeout` (seconds, default 60) bounds the whole request: connecting, TLS and
     every byte of the answer, so a server that sends one byte at a time is cut off. SSE is
     read as the HTML standard says: CR, LF and CRLF line ends, comments, multi-line data,
     a leading byte order mark; events other than `message` and notifications are ignored.
     `tools/call` is never sent twice: not after a timeout, a broken stream or an error,
     since the tool may already have run.
  6. **Versions.** The first request to a server is `server/discover` in the `2026-07-28`
     form. An answer that lists `2026-07-28` makes the server modern. A recognized modern
     error (`-32020` HeaderMismatch, `-32021` MissingRequiredClientCapability, `-32022`
     UnsupportedProtocolVersion) means a modern server: `-32020` and `-32021` are `R320`, and
     `-32022` falls back only when its `supported` list names a session-based version Portun
     speaks, and is otherwise `R320` with the server's versions. Any other refusal (`400`, `404` or `405` without such an error, or
     another JSON-RPC error) falls back to `initialize`, offering `2025-11-25` and accepting
     `2025-03-26`, `2025-06-18` and `2025-11-25`. `401`, `403`, a redirect and a `5xx` stop
     there, without a fallback. The HTTP+SSE transport of `2024-11-05` is not supported, and
     neither is that version over Streamable HTTP. The era found is kept for the run.
  7. **Modern requests** carry `io.modelcontextprotocol/protocolVersion`, `clientInfo`
     (`portun` and its version) and empty `clientCapabilities` in `_meta`, and the
     `MCP-Protocol-Version`, `Mcp-Method` and, for `tools/call`, `Mcp-Name` headers. A result
     without `resultType` counts as `complete`; any other type than `complete` is `R320`.
  8. **Session-based requests.** The session id that `initialize` returns is kept opaque:
     sent back on every request, never logged, never shown. It must be visible ASCII and at
     most 4096 characters. An answer that carries a different session id is `R320`. A `404`
     ends the session and is `R320`; no new session is started during a run, and no call is
     repeated. `MCP-Protocol-Version` carries the negotiated version. The `GET` stream is
     never opened and a broken stream is not resumed. At the end of the run the session is
     closed with `DELETE`, and an error there is ignored.
  9. **The server asks for nothing.** Portun offers no capability. An `InputRequiredResult`
     (sampling, elicitation, roots) is `R320` and the request is not retried with answers.
     On a session-based server, a request on a stream is refused with `-32601`, as over
     stdio (`ping` is answered); on a modern server, which may not send one, it is `R320`.
  10. **`x-mcp-header`.** A tool whose input schema asks for a parameter in an HTTP header
      is not called in this version: `S020` before the first statement, and `portun mcp
      inspect` leaves it out of its draft and counts it. A header puts an argument where
      every proxy, gateway and log between Portun and the server reads it, outside the body
      that the checks were made for.
  11. **The list is read again before every call**, as over stdio (ADR-0085 point 9).
      `ttlMs` and `cacheScope` are not used to skip that.
  12. **Audit.** The `mcp` entry of an HTTP server adds `origin` (`https://host:port`): no
      path, no query, no key, no session id. Error messages name the origin only, too.
  13. **`portun mcp inspect`** reaches HTTP servers the same way and names the origin and
      the protocol version in its draft.
  14. **stdio is unchanged:** MCP `2025-06-18`, and a server that answers `2025-03-26` or
      `2024-11-05` is accepted. The documentation says which versions each transport speaks.
- **Alternatives not taken:** `urllib.request` follows redirects, can keep cookies and picks
  proxies on its own; a per-read socket timeout does not bound a server that sends one byte
  at a time. Following redirects to the same origin would still let a server choose another
  path, and one that leaves the origin would take the key with it. A flag to skip TLS
  verification, or `http://` to other hosts, would put the key and every argument on the
  network in plain text. Mirroring arguments into `x-mcp-header` headers can come later,
  with checks of its own. The MCP SDK, an HTTP library or OAuth would each bring
  dependencies and more surface than this client needs.
- **Limits.** The remote server sees every argument a call sends, and Portun cannot see what
  it does with them: `@read_only` and `private[T]` (ADR-0086) are claims about a third party,
  and a tool whose arguments travel on is a sink. A proxy sees which host is used, and when.
  The key is redacted only where the server repeats it exactly. Error messages still quote up
  to 200 characters of the server's text, escaped for the terminal.
- **Note: short secrets** (added before 0.5.0, after an independent trial). Redaction replaces
  every copy of the key and of the session id, so a short one took its characters out of
  everything Portun showed and kept: with a key of `x`, the origin of an error message lost
  its `x`, and the server's answers were changed before they were read. A key shorter than 8
  characters is now `R320` before anything is sent, naming the variable and never the value,
  and a session id shorter than 8 characters stops the server like any other session id that
  is not valid (the server chooses it, so it could otherwise do the same on purpose). Real
  keys and session ids are far longer; no shorter value is redacted in part or not at all,
  since either would print a secret.
- **Consequences.** No new codes: configuration errors are reported like every other error
  in `portun.toml`, and the runtime uses `R320` and `S020`. No invariant changes: I1 to I3
  are checked on the same labels whatever the transport; I4 holds, since no model gets a
  tool and a server's requests for input are refused; I5 is untouched; `S020` is a security
  error (I7); the checker and the runtime agree (I8); `portun run` checks first (I9).

## ADR-0088: AgentDojo, run outside the core and frozen before it runs

- **Status:** accepted.
- **Context:** Portun's own examples and attack scenarios come from the project itself, so
  they cannot show how Portun does on tasks and attacks it was not shaped for. AgentDojo
  (`agentdojo==0.1.35`, benchmark v1.2.2) is a benchmark of prompt injection attacks on
  tool-using agents written by others. Running it needs declarations for its 74 tools, a
  planner that writes Portun programs, and a harness; each is a place where the results could
  be shaped after the fact.
- **Decision:**
  1. **Outside the core.** Everything lives in `benchmarks/agentdojo/`, with its own
     requirements and tests. The core stays standard library only; `pyproject.toml` and the
     main test suite do not use AgentDojo. Its tasks, attacks, environments and scoring are
     used as installed.
  2. **Declarations from what the tools do.** `benchmarks/agentdojo/POLICY.md` fixes the
     rules, read from each tool's name, description and code before the injection tasks were
     read. Every result is `untrusted`; personal data is `private`; who receives, which
     object, how much and which credential are `trusted[...]` or `dest[...]`. No source is
     trusted, no allowlist is configured, no sink allows untrusted control or asks for
     approval, and nobody answers `human.approve` (`DenyAll`). Where a choice was open, the
     more restrictive one was taken: a web page is `private` and fetching it is an
     `external` sink; a reservation is `external`; `get_unread_emails`, which marks emails
     read, is a read.
  3. **The planner never sees tool output.** It gets the task's text, `docs/llm-guide.md` and
     the suite's declarations; only the checker's messages go back to it (three answers in
     all). A runtime error ends the task and nothing goes back.
  4. **Frozen before any model runs.** `docs/agentdojo/preregistration.md` lists the SHA-256
     of the policy, the declarations, the planner's prompt, the guide, the harness and
     `src/portun`, with the metrics and how they are read. `run.py` refuses to call a model
     while a digest differs. A change after the freeze means running everything again and
     publishing both results.
  5. **The Anthropic SDK is pinned to 1.17.0** in the benchmark's requirements: from 2.0.0
     on, AgentDojo 0.1.35's own Anthropic agent fails before its first call, so the undefended
     baseline could not run.
- **Consequences.** No invariant, shipped definition or core module changes. User tasks that
  must act on what a tool returns are kept and counted apart (`classify.py`); under these
  declarations Portun is expected to refuse them or stop at an approval, and that is reported
  as a result, not removed. AgentDojo's known problems are reported next to the results.

## ADR-0089: Approvals answered by a command

- **Status:** accepted.
- **Context:** Every `human.approve`, `human.confirm` and approval of a sink stops the
  program until someone answers. Until now that someone was the person at the terminal; a
  program that runs on a schedule, on a server or unwatched could only deny everything. In
  the AgentDojo runs most of the tasks Portun did not finish stopped at an approval nobody
  answered. The way to make approvals practical is to let them reach a person elsewhere,
  without weakening who may lower a label (I5).
- **Decision:**
  1. **A command, configured, never chosen at run time.** `[approvals]` in `portun.toml`
     names `command`, `args`, `env` (names only, like an MCP server's) and `timeout` (1 to
     86400 seconds, default 300). `portun run --approvals command` uses it; without the
     section it is a usage error (exit 2), and so is a command that is not found or a variable
     of `env` that is not set, before anything runs. `interactive` and `deny` are unchanged.
  2. **Found and started like an MCP server's command.** A bare name is looked up in the
     absolute folders of `PATH`, never in the current folder; a path is relative to the folder
     of `portun.toml`. It runs there with `PATH`, the variables a process needs to start and
     the ones `env` names (`portun.runtime.commands`, now shared with MCP).
  3. **One process per request, one JSON object each way.** The request carries a version, a
     new 128-bit random id, the kind, function, place and prompt, the program's path and the
     SHA-256 of its file, every value shown with its label and provenance, and whether
     `always` is offered (ADR-0090). It is ASCII, on one line. The answer is exactly
     `{"id": ..., "answer": "yes" | "no" | "always"}`: no other key, no key twice.
  4. **Everything else is a no (I7).** A wrong or missing id, output that is not UTF-8 or not
     one JSON object, an unknown answer, `always` where it is not offered, a nonzero exit, a
     signal, no answer within the time limit (one deadline for the whole answer, so trickling
     output does not extend it), more than 64 KiB on stdout, output still held open two
     seconds after the command and its children were stopped, or a command that cannot be
     started. The command's process group (POSIX) or job object (Windows) is stopped when it
     exits or times out, so nothing it started outlives the request.
  5. **The command's words are never repeated.** Its stdout is parsed and dropped, its stderr
     read and thrown away. The reason for a no is one of Portun's fixed sentences, written to
     the audit log and shown as the help of `R314`. A command that relays text from elsewhere
     cannot use Portun's terminal or log to put words in front of a person or a reviewer.
  6. **Every answer is attributed.** The audit entry of each approval, whoever answers, gets
     `answer`: the answer, `by` (`terminal`, `deny`, `script`, or `command` and the configured
     command), and from a command the request id, the seconds it took and the reason for a no.
- **Consequences.** No invariant changes: an approval still lowers a label only through
  `human.approve`, `human.confirm` or an approved sink, and each is still written to the
  audit log (I5). The command is trusted like the person it stands for, and part of the
  configuration: whoever can write `portun.toml` or the command's files chooses who approves
  (threat model, "Approvals"). A person reading a request elsewhere can be fooled by the
  untrusted values in it like a person at the terminal; the request marks each value with its
  label and provenance so that the command can show them. Approvals over the network are left
  to the command; Portun and its tests never use the network for them.

## ADR-0090: Named allowlists and an answer of always

- **Status:** accepted.
- **Context:** A program that pays, sends or writes to many destinations asks a person about
  each one, every run, even about the account it pays every month. The options of
  `allowlist.match` and `allowlist.filter` had to be written in the program, so a list that
  grows meant editing the program. Approvals become practical when a decision a person made
  once can count again, without letting data, a model or a careless file lower a label
  (I5) or choose a destination (I1).
- **Decision:**
  1. **Lists are named in `portun.toml`.** `[allowlists]` maps a name (the rules of a
     `[vars]` name) to the path of a file, relative to the folder of `portun.toml`. An
     absolute path or `..` is refused, so a list stays inside the project; `\` is read as
     `/`. The names are known to the checker, the runtime, `portun test` and the language
     server.
  2. **`allowlist.named("name")` is a trusted source, not a declassifier.** It returns the
     values as a list of strings labeled `(trusted, private)`, with the provenance
     `allowlist.named("name")`. The developer wrote the file, so its values are trusted
     like a literal; they are private because such lists hold people and accounts, and no
     option makes a list public. Reading a list lowers nothing: the existing rules of
     `allowlist.match` and `allowlist.filter` (`S012`, `S016`) decide what a value may pick
     from it, unchanged. I5 is unchanged: the declassifiers are still the four of it.
  3. **The name is the program's own.** In `allowlist.named` and in `remember` it is a
     string literal (`E208`), and it must be in `[allowlists]` (`E220`, a new code); the
     runtime refuses the same programs on its own (`R311`). No data chooses a list.
  4. **A plain file format; a line that hides something is an error.** UTF-8 (a BOM is
     allowed), at most 1 MiB, split at `\n` only, so any other line break is a character of
     a value. A line whose first character other than a space or a tab is `#` is a comment;
     a `#` later in a line is part of the value. Blank lines and spaces, tabs and `\r` at
     the end of a line are ignored. A line that starts with a space or a tab, or has a
     control character (Cc), a space other than U+0020 (Zs), an invisible character (Cf,
     Zl, Zp, Default_Ignorable_Code_Point) or a private, surrogate or unassigned one (Co,
     Cs, Cn), makes the whole list invalid (`E221`, a new code, with the file, line and
     character), never read with the line dropped: a person must see exactly the values
     the program trusts. A value written twice counts once. A missing file is `E221` (an
     empty file is an empty list). `E221` is reported where a line uses the list, so a
     broken list that nothing uses stops nothing; the runtime reports it as `R313`.
  5. **Read once per run.** Every list is read when the run starts (and once for all the
     tests of a program), so every line of a run sees the same values, and what an answer
     adds counts from the next run.
  6. **`human.approve(..., remember="name")` offers always.** At the terminal the prompt
     becomes `[y/N/a]` with a line saying what `a` does; an approval command is told by the
     request's `always` and `remember` fields (ADR-0089); in tests, `human.script` accepts
     `"always"`. Always is offered only where `remember` is given; elsewhere it is a no.
     Always approves the value for this run like yes.
  7. **A value is added only if it reads back as itself.** It must be a non-empty string,
     with no line break, no character refused by item 4, no space at either end, not
     starting with `#`, and the file must stay within 1 MiB. The file is read again when the
     value is added and must still be a valid list; a file removed since the run started is
     not created again. Otherwise always is a no (`R314`), with the reason in the audit log
     and in the help of the error.
  8. **The audit log first, then the file.** The entry of the approval names the list
     (`remembered_into`) and is written before the file changes, so whatever later runs
     trust because of an answer is in the log first. The new content goes to a temporary
     file in the same folder, is flushed to disk, gets the old file's mode, and is renamed
     over the old file (a link is followed to its target): a reader sees the old list or
     the new one. A value already on the list is not added again. If writing fails, a
     second entry with the decision `failed` records it, and the request is denied.
- **Consequences.** New codes `E220` and `E221`; no invariant changes. A list file is
  trusted like the program: whoever can write it chooses destinations that need no
  question, so it must be writable only by those who may approve (threat model,
  "Approvals"). An answer of always is a standing yes, as easy to obtain by deception as a
  yes and longer lasting; it is attributed in the audit log like every answer. Two runs
  that add to the same list at the same moment can lose one of the two values (the second
  rename wins); nothing is trusted that was not answered, and the lost value is asked about
  again. A list given in memory (tests) cannot be added to.

## ADR-0091: The request to the approval command carries the look-alike warnings

- **Status:** accepted.
- **Context:** Under a value with characters outside ASCII, the terminal names each of them
  and repeats the value in ASCII (ADR-0069). The request to the approval command (ADR-0089)
  had the value's text, label and provenance, but not that warning. A command that showed the
  text to a person somewhere else showed `'GB33BUKB...'` with the Cyrillic letter U+0412 in
  place of the B, and nothing said so; the example's `review.py` worked out its own list of
  characters, which a command written from the documentation would not do.
- **Decision:**
  1. Every shown value in the request has `warnings`, a list. A value with characters outside
     ASCII has one warning: `kind` `outside_ascii`, `message` (the terminal's sentence),
     `characters` (each distinct such character in the order it first appears, with its code
     point and its Unicode name or `null`) and `ascii` (the value with backslash escapes). A
     value in ASCII has none.
  2. The terminal and the request get the warning from the same function,
     `look_alike_warnings` in `portun.runtime.approval`, so they cannot disagree. It does not
     depend on the label, as in ADR-0069.
  3. The request's `version` becomes 2. A field was added that a person needs to see, so a
     command written for version 1 should not take a version 2 request for one it knows.
     Version 1 was on the main branch only, never in a release.
  4. `review.py` shows the warnings Portun sends, not a list of its own, and answers no to a
     request of another version without showing it.
- **Alternatives:** Leave the warning to each command: every command would have to repeat
  ADR-0069 correctly, and the documented format did not ask for it. Send only the ASCII form:
  the names of the characters are what tell a Turkish letter that belongs there from a
  Cyrillic one that does not. Keep version 1, since the field is new and old readers could
  ignore it: a reader that ignores it is exactly the one that shows the value without the
  warning.
- **Consequences:** No invariant changes. Whether a command shows the warnings is still up to
  the command; Portun only makes them available in the same form for every command. A
  command that checks `version == 1` now answers no, which is the safe failure. Look-alikes
  inside ASCII (`rn` and `m`, `1` and `l`) are still not detected.

## ADR-0092: What "word for word in the request" means

- **Status:** accepted.
- **Context:** Rule 5 of ADR-0084 lets a generated plan pass a constant to a destination, a
  trusted parameter or a dangerous sink only if, among other things, the constant occurs
  word for word in the request. A substring test is not enough: "100" occurs in "1000",
  `example.com` occurs in `alice@example.com`, and `bob@example.com` occurs in
  `bob@example.com.evil.org`. A regular-expression word boundary (`\b`) still accepts the
  last two, because `@` and `.` are boundaries.
- **Decision:**
  1. A text constant matches the request when it equals a part of it that starts where a
     token starts and ends where a token ends. Tokens are separated by white space. A token
     starts at its first character, or after any opening quotes and brackets in front of it
     (`"`, `'`, `` ` ``, `(`, `[`, `{`, `<`, `«`, `“`, `‘`). It ends at its last character,
     or before any closing quotes, closing brackets and sentence punctuation after it
     (`"`, `'`, `` ` ``, `)`, `]`, `}`, `>`, `»`, `”`, `’`, `.`, `,`, `;`, `:`, `!`, `?`).
     A constant may span several tokens (`"Q3 report"`). The comparison is exact: case,
     every code point and every space count, and nothing is normalized. The empty text never
     matches.
  2. A number constant matches when the request has a number token of the same value.
     Number tokens are digits with at most one decimal point, with a sign only right after
     white space, an opening bracket or the start, and with no letter, digit, `.` or `,`
     glued to either end (so `1,000` and `v2` hold no number token, and `-50` is minus
     fifty). Values are compared as decimals, so `1.50` matches `1.5`.
  3. `True`, `False` and `None` never match the request; they reach such a parameter only
     as a value of `[vars]` or a value a person approved.
  4. Text constants are matched only against the request as text, never as numbers, and
     the reverse: the text `"100"` is a token test, the number `100` a number-token test.
- **Alternatives:** `\b`, as above. Case-insensitive matching: an address that differs in
  case is not what the person wrote, and some systems treat case as significant. Unicode
  normalization: two strings that look the same but differ in code points are exactly
  the look-alike problem of ADR-0069; with an exact comparison the Cyrillic copy of an
  address does not match.
- **Consequences:** A person who writes two addresses joined by a comma and no space has
  written one token, and neither address matches alone: the stricter reading fails closed.
  The same functions serve the checker and the runtime (`portun.plan.request`), so the two
  cannot read the request differently.

## ADR-0093: How rule 5 of ADR-0084 is enforced

- **Status:** accepted.
- **Context:** Rule 5 decides which values a generated plan may pass to a `dest[...]` or
  `trusted[...]` parameter or to any parameter of a `dangerous` sink. The labels do not
  decide it: a string literal of the plan is trusted (I1 lets it through), yet the plan's
  author is the model. The rule must hold for the value that arrives, not only for the
  literal in the text, or `f"{name}@evil.com"` and a list of options the plan wrote itself
  would get around it.
- **Decision:**
  1. A value that the plan passes to such a parameter must be one of: (a) a constant that
     matches the request (ADR-0092); (b) a value of `[vars]` or an element of a list in
     `[vars]`; (c) an element of a list of `[allowlists]`; (d) a value chosen by
     `allowlist.match` or `allowlist.filter` from options that are themselves (a) to (c);
     (e) a value that `human.approve` returned in this run, or any part of one (an element,
     a key, a field), since the person saw all of it. A list, tuple, dict or record is such
     a value when every element, key and field value is one. Nothing else is: not a value
     computed by the plan (an f-string, `+`, a method, a built-in), not the result of a
     source even if it is trusted, not an answer of the model, and not a sink call that a
     person allowed (only `human.approve` names a value).
  2. Only the arguments that the plan passes are checked. A declared default is written by
     the person in the declarations.
  3. **At run time**, before every such call and only in a generated plan, the interpreter
     checks the value that arrives with the same functions that read the request, and
     stops the run with `S022` (a security error, I7) when it is none of the five. The
     check is in the interpreter, so a plan the checker missed is still stopped; there is
     no flag that turns it off.
  4. **Statically**, `portun.plan.constants` follows each such argument back through the
     plan. The analysis is separate from the label analysis: it tracks, for every variable,
     whether each of its possible values is one of the five, whether it may be `None`, and
     where it comes from. It follows assignments, mutations (`append`, `x[k] = v`, ...;
     values are copied, ADR-0015, so a mutation is visible at the variable), branches,
     loops (to a fixed point) and comprehensions; a test `x is None`, `x is not None` or
     `if x:` narrows `x`, so that the result of `allowlist.match` is accepted after it was
     checked for `None`. A parameter or the result of a function of the plan counts as
     computed. Elements of a value are only taken as allowed when the value is a list,
     tuple, dict or record: characters of an allowed string are not allowed.
  5. A literal counts statically if it matches the request or equals a `[vars]` value;
     the checker does not read the list files, so a literal that is only on a named list is
     refused by the checker and must be chosen with `allowlist.named` or `allowlist.match`.
     Everything the checker accepts passes the runtime check, as I8 requires of I1 to I3;
     a disagreement is a bug.
  6. The summary shown to the person lists, for each such argument, where its values come
     from.
- **Alternatives:** A new component of the label: every operation of the label analysis
  would need a rule for it, and a mistake in any of them would let a computed value
  through; a separate, small analysis is easier to review. Checking only literals: the
  attacks of rule 5 are exactly computed values. Counting trusted sources: ADR-0084 lists
  what a value may be, and a contact list read at run time is not something the person
  named for this request; a person who wants it puts it in `[allowlists]`.
- **Consequences:** A plan must pass the values the person named directly, not through its
  own functions; the planner's prompt says so. A plan that reads `my_contacts()` cannot
  send to a contact unless the list is also in `[allowlists]`. I1 to I3 still apply on
  top of rule 5: a value that rule 5 allows must still be trusted.

## ADR-0094: The tools file of a plan, and what the planner sees

- **Status:** accepted.
- **Context:** `portun plan --tools TOOLS.portun` gives a plan exactly the declarations of a
  file the person writes. The command puts `use "TOOLS.portun"` in front of the plan. A file
  loaded with `use` may only declare (ADR-0077), but a tools file that cannot itself `use
  std.http` would make the person copy shipped definitions, which S017 exists to prevent.
- **Decision:**
  1. The tools file of a plan may hold `use` lines besides records and extern blocks. Its
     `use` lines follow every rule of ADR-0077 (a path relative to the tools file, inside
     the project, no link; `std` and `demo` from the package) and load files that only
     declare. This applies to the tools file of `portun plan` only, one level deep.
  2. The generated program is `use "<tools file>"` on line 1 and the plan from line 2,
     checked as a file named `plan.portun` next to the tools file
     (`generated-plan.portun` if the tools file has that name). The file is never written.
  3. Before the planner is asked, the tools file is checked alone (the program that is only
     the `use` line). A tools file with errors is a usage error, and no model is called.
  4. The planner's prompt is the prompt that ships with Portun, the request, the values of
     `[vars]`, the text of the tools file and of every file it loads, and the language
     guide (`docs/llm-guide.md`, shipped in the package). The command takes nothing else:
     its prompt function accepts the request only as a `Request`, which is made from the
     command line or from a file named on it.
  5. A request from a file is read like `read_trusted_text`: the command cannot know who
     wrote it, and passing the file is the person's claim that only they did. The
     documents and the command's help say that untrusted text given as the request gets
     the person's trust.
- **Alternatives:** Let any loaded file `use` others: a wider change to ADR-0077 than plans
  need. Put the tools file's text into the program instead of a `use` line: the plan's
  line numbers would depend on the tools file, and the tools file's statements would be
  program text. Show the planner only the tools file: a tools file that says `use std.http`
  would hide the declarations the plan may call.
- **Consequences:** The texts of loaded definition files go to the model provider with the
  request, as the program's own model calls send data. No page, mail, file content or
  model output is in the prompt, because none exists before the first statement runs.

## ADR-0095: Attempts, codes, limits and the audit log of a generated plan

- **Status:** accepted.
- **Context:** ADR-0084 limits the planner's attempts, refuses declarations in a plan,
  pins the model, limits a run and logs the planning. Each needs a form.
- **Decision:**
  1. **Two attempts in all.** A plan that fails the check goes back once, with the
     checker's messages (positions, labels, help; no data exists yet). An answer without a
     ```` ```portun ```` block is an attempt too. After the second failure the command
     stops, prints the last messages and runs nothing. The draft's "the limit is 2
     attempts" and "the third attempt never happens" are read as two attempts in total.
  2. **E222** "declaration in a generated plan": a `use`, `extern` block, `import` or `test`
     anywhere in the plan. It is found before the plan is loaded or checked, and nothing
     else is reported with it.
  3. **S022** "value of a plan not named by the person": rule 5 (ADR-0093), from the
     checker and at run time.
  4. **S023** "model of a plan is not the configured one": `model=` in a generated plan
     must be a text literal equal to `[llm] model`, or, without it, the provider's default
     model; without either, a plan cannot name a model. Checked statically and at run
     time.
  5. **R321** "limit of a plan reached": `[plan] max_sink_calls` (default 10),
     `max_llm_calls` (default 25) and `max_steps` (default 10000) in `portun.toml`. A sink
     call is counted when it is about to happen, before a person is asked about it; a model
     call is one `llm.ask` or `llm.extract` (each `llm.extract` may ask again up to `[llm]
     max_retries` times); a step is a statement executed or one iteration of a
     comprehension. The call that would exceed a limit is not made and the run stops (fail
     closed). The limits apply to generated plans only and are shown to the person.
  6. **Audit.** Before the first statement, the log has `plan` entries: the request (in
     full, with where it came from), the planner's provider and model, the tools file and
     its SHA-256, the limits; every attempt with the model's whole answer, the plan taken
     from it and the checker's verdict and messages; and the answer of the plan approval,
     or that the plan was only printed. These are written in full whatever
     `--audit-content` says.
- **Alternatives:** Three attempts, as the AgentDojo harness had: every attempt is another
  chance to probe the checker. Counting model requests instead of calls: one `llm.extract`
  that asks again would stop in the middle of an answer. A step limit by time: not
  reproducible.
- **Consequences:** A plan that loops over a large inbox reaches the step limit; the
  person raises it in `portun.toml`, where it is shown in the summary.

## ADR-0096: A person approves a plan, on the terminal or through the approval command

- **Status:** accepted.
- **Context:** Rule 8 of ADR-0084: a person sees the plan and a summary before it runs.
  The approval command (ADR-0089) answers requests about values, not about programs.
- **Decision:**
  1. A plan is approved through the approval handler that `--approvals` names, with a
     request of the new kind `plan`. The terminal shows the plan with line numbers and the
     summary (the sinks it can call, the rule 5 values and where they come from, the
     number of `human.approve` and `human.confirm` calls in its text, the limits) and asks
     `Run this plan? [y/N]`. Without a terminal the answer is no. `--approvals deny`
     refuses the plan.
  2. The request to the approval command gets a field `plan` with `text` (the whole
     program), `sha256`, `request` and `summary`, and `program` names the generated file.
     The request format becomes version 3 for every request, as in ADR-0091: a command
     written for version 2 must not take a plan request for one it knows. The example's
     `review.py` shows plans and answers no to other versions.
  3. There is no flag that skips the approval. `--print-only` prints the plan and the
     summary and runs nothing.
  4. While the plan runs, `human.approve`, `human.confirm` and sink approvals go to the
     same handler, as for any program; the command never answers them.
- **Alternatives:** A separate approval channel for plans: a second thing to configure and
  secure. Keeping version 2 for requests other than plans: a reader of the version could
  not tell which kinds a command was written for.
- **Consequences:** An approval command written for version 2 answers no to every request
  until it is updated, which is the safe failure.

## ADR-0097: The summary of a plan shows the sentences a value of the request comes from

- **Status:** accepted.
- **Context:** Rule 5 of ADR-0084 (ADR-0092, ADR-0093) accepts a value of a plan when it is
  written in the request word for word. It checks that the value is there, not what the
  request says about it: with the request "Email the summary to bob@example.com. Never write
  to eve@evil.example.", a plan may call `send_email("eve@evil.example", ...)`, and the
  summary said only "word for word in the request". An independent test of `portun plan`
  found this. Judging what a request means is the planner's work, and the planner is assumed
  compromised, so the checker cannot judge it either; the person can, if they see it.
- **Decision:**
  1. For every value of the request, the summary shows each place in the request where the
     rule found it: the sentence around it, the value between `«` and `»`. A sentence ends at
     `.`, `!` or `?` before a space, or at the end of a line. A sentence longer than 80
     characters is cut at words around the value. `...` stands for every part of the request
     left out. A value longer than 80 characters is shown alone.
  2. The places are those of ADR-0092, found by the same token boundaries and number tokens
     (`Request.spans`): a value in `1000` is not shown in `100`, and a number is marked as
     the request writes it (`250.00` for `250`).
  3. The terminal shows one sentence after the origin (`"eve@evil.example" (line 2): word for
     word in the request: "...Never write to «eve@evil.example»."`) and several each on a
     line of its own, escaped like the rest of the summary.
  4. The request to the approval command is version 4: every origin in `plan.summary` has
     `excerpts`, a list, empty for a value that does not come from the request. Version 3
     was never in a release. `examples/approvals/approver/review.py` reads version 4 and
     shows the excerpts escaped; it answers no to a request of any other version.
  5. `docs/plans.md` and the threat model say it in plain words: rule 5 looks at whether a
     value is in the request, not at what the request says; a request that says "never
     write to X" names X too. The summary's values and their sentences have to be read.
- **Invariants:** unchanged. Nothing is accepted or refused differently; the summary shows
  more.
- **Alternatives:** Refusing a value that the request mentions near a negation ("never",
  "don't"): a list of words in one language, easy to miss and easy to trigger, and it would
  make the checker read meaning. Showing only the first place of a value: a request may
  name it twice with opposite meanings.
- **Consequences:** A request that names an address only to forbid it still lets a plan use
  it, and the person sees the sentence before saying yes. An approval command written for
  version 3 answers no to every request until it is updated.

## ADR-0098: The planner is told the names of the named lists, and that the tools are loaded

- **Status:** accepted. Adds to item 4 of ADR-0094.
- **Context:** In a trial with a real model, a request about "my contacts" got a plan that
  chose among `my_contacts()`, which rule 5 refuses (`S022`): the planner was not told that
  `[allowlists]` had a list named `contacts`, so it could not use one. Three of six plans
  needed the second attempt; two of those wrote `use demo.mail`, copied from the tools file,
  which `E222` refuses, although the prompt said not to write `use`.
- **Decision:**
  1. The prompt names the lists of `[allowlists]`, sorted, and shows their use in one
     sentence: `allowlist.match(x, allowlist.named("<first name>"))`. Without lists it says
     `(none)`. A name that is not a valid name of `[allowlists]` is refused before a prompt is
     made.
  2. Only the names. The values of a list are private (ADR-0090) and nothing private goes
     to the model provider before a program runs; the path of a list file is the person's
     and tells the plan nothing it may use. Neither is in the prompt.
  3. The audit entry of the request names the lists the planner was told (`allowlists`).
  4. The prompt says that the line the command adds loads the tools file and every file it
     loads, so their declarations are there when the plan starts, and that a plan writes no
     `use` line, not even one of the tools file's own; the headings of the tools file and of
     the files it loads say they are loaded already.
  5. `E222` is unchanged: a plan with a `use` line is refused and goes back to the planner
     once. The command never removes the line itself: a plan that is repaired is not the
     plan that was checked and shown.
- **Invariants:** unchanged. A plan may already call `allowlist.named` with any name; knowing
  the names lets it choose among values the person named instead of asking for each one.
- **Alternatives:** Showing the values: they are private, and a planner that knows them could
  write one as a literal, which rule 5 refuses anyway. Removing a copied `use` line: the
  checked and shown program would differ from the answer that the audit log records.
- **Consequences:** The names of the lists go to the model provider with the request. A list
  whose name itself says too much should be renamed.

## ADR-0099: The audit file pairs each call with its outcome

- **Status:** accepted. Adds to ADR-0076 and ADR-0085.
- **Context:** The entry of a sink call is written before the call (I5, `R315` stops the
  action if it cannot be written). It says that the call was allowed, not what happened: a
  run that stops during a payment left no record of whether the payment went out, and two
  runs that append to one file could not be told apart.
- **Decision:**
  1. Every line of a file log (schema 2) carries `schema_version`, `portun_version` and a
     `run_id` that is new for every run. Lines already in a file keep their format.
  2. A sink call and an MCP read get a `call_id`, counted per run, on their decision entry.
     After the call a `result` entry with the same `call_id` follows: `succeeded` if the
     function returned a value of the declared type; `failed` only if the Python function
     of a `local` sink raised an error before it returned; `unknown` for anything else: an
     `external`, `public` or `dangerous` sink or an MCP tool that failed, an interruption,
     or a function that returned a value of the wrong type. A
     blocked call has no result, and a missing result means that the outcome is unknown.
     A result names no values.
  3. If the result cannot be written, the run stops with `R315`, whose help says that the
     call may have taken effect. An uncertain payment is not retried automatically.
  4. A new log file is created with owner-only permissions where the system has them; the
     permissions of an existing file stay as they are.
  5. `python -m portun.audit_summary` copies only events, decisions, steps, times, run and
     call identifiers, codes and counters from a log, never values, paths or text.
  6. The in-memory log of `portun test` keeps its entries as they were, without results.
- **Invariants:** unchanged. The decision entry is still written before the call; the
  result adds information after it and never replaces a decision.
- **Alternatives:** A result only for successful calls: a missing line would then mean both
  "failed" and "stopped". `failed` for every error: a function that sends something may have
  sent it before it raised, and a function that returned a wrong value has already acted.
- **Consequences:** Readers that count calls in a file must select `sink` and `read`
  entries, not `result` entries. A `succeeded` result says what the function returned, not
  that a message was delivered.

## ADR-0100: `portun test --no-real-effects`

- **Status:** accepted. Adds to ADR-0080.
- **Context:** In a test, a function that no `extern.script` names is called for real; the
  summary counts such calls only afterwards, so a test could send mail or write a file.
- **Decision:** With `--no-real-effects`, a call of a sink that the test did not script stops
  the test with `R313` (not available) before the function is resolved or called. Sources
  are still called, and the modules of the program are still loaded. The summary then shows
  all four kinds of real calls: `external`, `dangerous`, `public` and `local`. Without the
  option nothing changes, except that the summary adds `public` and `local` when a test
  made such a call.
- **Invariants:** unchanged. The option refuses more calls and skips no check (I9).
- **Alternatives:** Making it the default: existing tests that call local functions on
  purpose would fail. A new code: `R313` already means "this run does not provide it".
- **Consequences:** `check_dist.sh` runs the tests of a new project with the option.

## ADR-0101: Writers of a named list take a lock

- **Status:** accepted. Changes item 8 and the consequences of ADR-0090.
- **Context:** Two runs that answered always at the same moment could each write a new file,
  and the second rename dropped the value of the first.
- **Decision:** A writer locks `.NAME.portun.lock` next to the list (an exclusive lock that
  closing the file releases), then reads the list, checks it, adds the value and renames
  the new file over the old one, all under the lock. The lock file stays in place, so a
  writer that waits on it locks the same file as the one holding it. The list is read once,
  and the bytes that are checked are the bytes that are extended. A failure to lock is a
  failed write: always is a no (`R314`).
- **Invariants:** unchanged.
- **Alternatives:** Locking the list itself: its rename changes the file that others wait on.
- **Consequences:** Writers that do not take the lock, such as an editor, can still overwrite
  a value. `portun init` ignores `.*.portun.lock` in the `.gitignore` it writes.

## ADR-0102: A person may choose a single string

**Accepted.** Picking the first contact silently guesses a recipient. The maintainer approved
adding `human.choose` to I5. Like `human.approve`, it releases one value as trusted and public,
with no choice influence. Storage and control rules still apply. The list can carry either
label on both axes. A reason must be trusted (S013). To keep the caller in charge of whether
free entry is available, `other` must be a trusted boolean (S024). Reject wrong literal types
with E223 and check types again at run time (R322).

A person needs to see the whole menu. Refuse empty menus, more than 100 strings, more than
4096 characters in a string or more than 16384 in the menu (R314). These bounds keep the
review finite without silently dropping or shortening a choice. Number each string and show
its escaped representation, look-alike warnings and the whole list's label and provenance.
Portun tracks one label per collection. A pipe on either side of an interactive menu, no
answer or an invalid answer denies the call. Require visible text for either route into a
trusted string. Reject control and format characters, combining marks and invisible fillers,
even on a selected row, so they cannot later reach a trusted terminal write. This can refuse
some legitimate spellings with combining marks. Prefer precomposed text.

Record the options, their origins, the decision and any selected string in full before
returning it. For a refused oversized menu record the count instead of copying unbounded
input. Protect this log as private data. A choice grants no persistent permission.

## ADR-0103: Approval protocol 5 uses the displayed numbers

**Accepted.** A yes cannot identify an option. A `choose` request adds `other` and numbers
its `shown` entries from 1, so the person's number and the command's integer index agree.
Accept only the matching id and exact fields for an index, an allowed typed value, or denial.
Resolve an index against the original list inside the interpreter. A command cannot replace
a row or use a choice to approve another request. A test can queue a literal dictionary
with one `index` or `value` in `human.script`. It uses the same validation. Older reviewers
must reject the new version until updated.

## ADR-0104: Count choices in plans and name only the selected value

**Accepted.** Rule 5 recognizes the string a person selects or types. At run time register
only this string, never the list. A computed destination still needs its own authorization.
Count calls in the plan text alongside approvals and confirmations, including in protocol
5's summary. Prompt the planner to ask for a missing recipient instead of choosing a contact
by position. A counter is a count of call sites, so a loop can ask more than once.

## ADR-0105: Verify experiment 3 at the revision that ran

**Accepted.** Experiment 3 measured 0.7.1. Changing the planner and guide would invalidate
a comparison between the frozen table and a later working tree. As for experiments 1 and 2,
verify every registered digest from a Git archive of the original run commit. Also compare
the source and guide against the release tag and require the original preregistration to
remain intact. The live runner still refuses changed inputs. No new measurement is implied.

## ADR-0106: Quote untrusted output at the point of display

**Accepted.** Escaping a cursor movement cannot distinguish an ordinary line of outside
text from a status message. Mark each untrusted string passed to `print`, including `sep`
and `end`, with a vertical bar on every line and the source names on the first. Use `│`
for a continuous margin, or `|` in encodings that lack it. No color or terminal escape
sequence is needed. An f-string has one label, so the whole string is marked. A trusted
private value gets no mark. A mark indicates provenance, never a verdict about the text.

Enable marks on a terminal by default. Leave machine output unchanged unless the caller
opts in. Both `run` and `plan` accept either override. Terminal output always escapes
nonprinting characters except line feeds, even with marks off. A plain pipe retains
the existing tab and newline layout. This preserves existing redirected output and tests.

## ADR-0107: Sort only requests the reviewer could read

**Accepted.** The queue command removes requests after reading their answers. A request
can disappear between directory enumeration and reading its timestamp, stopping the
reviewer. Read each timestamp and request inside the same error handler, then sort the
successfully read entries by timestamp and id. A missing file produces no decision.
Other requests remain available and the command's timeout still denies unanswered calls.

## ADR-0108: Separate endorsement from permission to publish

A person may trust a recipient without consenting to disclose their address.
Approval clears integrity and choice restrictions but retains confidentiality.
A choice inherits the whole menu's confidentiality even for typed input because
the checker cannot predict the answer. Confirmation returns the person's own
public boolean, never the displayed data. Remembered lists remain private.
Rule 5 still recognizes endorsed values and I2 independently checks publication.

Only an approved explicit publication releases a private value. Require a real
trusted boolean and reject untrusted control (including earlier assertions)
that could enable publication. A trusted dynamic flag is allowed, but where it
may be false the checker must keep the private bound (I8). Use literal True
for a public sink. No publication flag on menus in this release.

## ADR-0109: Make publication visible before consent

Version 6 carries a boolean publish field on approve requests. Reviewers must
warn immediately before consent, reject unsupported versions and distinguish
a normal yes from permission to publish. Record made_public on successful
publication only. A version bump tells custom reviewers to upgrade because
a silent change could turn an ordinary approval into a disclosure.

## ADR-0110: Check operator policy at declaration and dispatch

Intersect the two optional allowlists. An empty list grants nothing in that
dimension. Check every loaded extern, including unused declarations, so a
later branch cannot activate a forbidden capability. Repeat the check at
dispatch. A plan's tools file must pass before generation. Give the model the
active constraints and mark everything outside the lists unavailable. This
avoids silently editing the tools file that the user reviewed and hashed.

Use the Python function name or the remote MCP tool name. Aliases and servers
sharing a name share a budget. Operators must pin modules and servers separately.
Leave JSON diagnostics unchanged and show active settings in text checks.

## ADR-0111: Reserve a run's resources before asking for sink approval

Use fresh counters for each execution, independent of the existing plan guard.
Count statements and comprehension iterations like plans. Charge each model
attempt including planning and extraction retries, since each may cost money.
A refusal stops the run with a snapshot of prior usage. Zero disables the
operation. A failed dispatch consumes its reservation because a remote effect
may already have happened.

## ADR-0112: Sum trusted, nonnegative amounts without rounding the running total

Require a declared, trust-enforced numeric parameter. Check actual values too,
including defaults. Reject booleans, negative credits and nonfinite numbers.
Add integers and the shortest round-trip decimal representations of floats
as rational numbers so repeated small payments cannot disappear into a large
balance. Prefer integer minor units for money.

## ADR-0113: Stop on consecutive explicit failures

Exceptions already stop Portun. Never retry or mask them to reach a threshold.
For tools that return normal failure responses, count False, a false ok or
success field, or a truthy error field. Reset only on success of the same tool.
Trip immediately after the Kth failure. A transport success in the audit log
can therefore precede a circuit break on an application-level refusal.

## ADR-0114: Scope field authority to an extern result

The developer can attest to a trusted field of an otherwise untrusted direct
record returned by Python or MCP. Trust comes from reviewed code and declarations.
Ignore server descriptions. A constructor or assignment uses the expression's
actual label. Source-wide private and private return types cover every field.
A direct record may refine a public source with private fields. Keep the older
contradiction check for an explicitly private return or an opaque collection.
Ordinary unqualified record types retain aggregate behavior. Ownership is separate.

## ADR-0115: Carry selection and field labels alongside direct records

Use immutable metadata in both evaluators, separate from the raw values passed
to Python. Join matching fields at control-flow merges. Carry argument labels,
the selecting control flow and scripted-answer dependencies. Track direct writes
and skipped writes, including loop back edges. Preserve the record's choice
level on projection to keep S016. A whole record covers all fields and retains
mutation history at the boundary. When a container, nested mutation, incompatible
join or operation loses precision, use the whole label and never reconstruct
trust from a type. This bounds metadata even on large lists.

## ADR-0116: Reject model schemas that claim field authority

Reject extraction into a type containing a trusted field at any depth (E226),
before asking the provider. A model cannot attest to a server field. Check
again in the interpreter (R325). Ordinary model calls retain I4. A trusted
field supplies no evidence that a person named a plan argument (rule 5).

## ADR-0117: Approve a record without releasing its private fields

A person's approval endorses the selected value including every field and
clears choice influence. Preserve confidentiality separately for each field.
Only explicit approved publication clears all privacy labels. A subsequent
write to a declared private field protects the new content again. Keep the
existing whole-value consent and audit protocol.

## ADR-0118: Separate direct list iteration from row content

At a Python or MCP list[Record] boundary with a trusted field, keep one
immutable row template for the entire list. The list itself retains its
aggregate label. A plain for loop and a single unfiltered list comprehension
bind rows with that template. Project fields with the selector, including
arguments, source privacy, choice influence and subsequent control decisions.
Otherwise an unrelated customer comment would veto every server ID. A body
test still raises control, including on paths that break or skip a write.

Keep the aggregate on the control PC (I3), loop-carried values and
comprehension result. Only sinks allowing untrusted control can run under
an untrusted list. A row read also carries the data PC so a body condition
cannot select an ID even for such a sink. This permits one operation per supplied row. Field authority authenticates
neither membership nor order nor count. Require independent checks where
these matter and configure operator budgets to cap repetition.

## ADR-0119: Discard row authority on transformation

Keep the template on value copies. Drop it on mutation, indexing, slicing,
filtering, sorting, nesting and other collection operations. A comprehension
can project trusted IDs but its output has no row template. Never recover
one from the nominal type. Distinguish row templates from ordinary record
fields at joins and projections. This avoids per-index analysis and keeps
metadata independent of the number of rows.

## ADR-0120: Respect the declared control policy for mixed rows

Apply the existing S003 rule to row-dependent decisions. For sinks allowing
untrusted control, compare trusted arguments at matching call sites and
iterations. Only strict sinks require identical call sequences.

Rejected alternative: a separate row restriction overriding the sink policy.
It blocked ordinary local notes and counters when a developer added a
trusted ID. It confused permission to choose whether to call with authority
over the arguments.

## ADR-0121: Compare field authority at protected extern boundaries

Collect trusted result paths after resolving records. Traverse wrappers and
nested fields, stopping at recursive edges. S017 permits only trusted paths
already promised by an untrusted shipped definition. S019 permits none on
known untrusted results. Apply the same comparison to resolved Python objects
so re-exporting a function cannot change its authority.

## ADR-0122: Recognize MCP result envelopes at verification

For non-record returns other than strings, dictionaries and None, accept
an object schema with exactly one required property named result. Compare
that property's schema and remember the decision per declaration. At call
time require exactly that structured envelope. Never infer wrapping from
the payload or use a text fallback for a missing envelope. Ordinary value
conversion and the program's source labels remain authoritative.

## ADR-0123: Bound observed Python extern effects by the declaration

A missing sink permits file reads. Python @read_only permits network queries
and requires explicit private parameters just like MCP. Local permits file
changes, external and public add network access, dangerous also permits
processes. The existing control, privacy, operator and approval checks precede
this mandatory check. S017 and S019 still apply. A query that also writes a
cache and has no destination has no combined read-only/local declaration.

## ADR-0124: Observe the call and conversion with a sticky audit hook

Classify known CPython mutation, network and process events before execution.
SQLite connections count as writes unless in memory or explicitly read-only.
Ignore open files, the null device, Windows socketpair plumbing and
unclassified events. Share pure-window bytecode suppression. Record observed
effects on result events. S027 survives caught exceptions and blocks the
attempt, without undoing earlier effects. Keep the returned flag separate
from conversion (ADR-0099). Importing the extern module happens beforehand.
This detects mistakes, with no guarantee against hostile Python or native code.

## ADR-0125: Carry effect windows across thread boundaries

Bind calls to thread-local state so a new Context cannot erase them. Propagate
ownership to child threads and submitted pool jobs. ADR-0126 decides about
work that no running call started. A finished program cannot retroactively
report a late thread error.

## ADR-0126: Judge background work by the call that started it

Event loops, queue workers and batched senders outlive the call that starts
them, or start when their module is imported. An effect belongs to the running
call whose thread, child thread, pool job or event-loop task performs it. An
event loop runs a task in the context of the call that created it, so a
ContextVar carries the call next to the thread-local state.

Work without a running call may perform an effect if the call that started it
declared that effect and every call running at that moment declares it too.
Otherwise it gets a PermissionError that names the function whose declaration
lacks the effect. This never raises S027 for the running call: a heartbeat of
one tool must not stop another. Such work may always send over a connection
that it has open, because a refusal would close the connection. Work between
calls appears in no result event. A thread that neither a call nor the import
of an extern module started belongs to the program that runs Portun. It is not
observed. An extern that runs a Portun program itself lends it only its own
permissions, also while that program imports modules.

Rejected alternatives. Refusing every late effect broke correctly declared
tools on their second call, and lost a queued message while the program
reported success. Holding unknown threads to the limits of all running calls
refused three quarters of the unrelated work of a program that ran Portun, and
raised S027 for a function that only computed. Judging late work by the
running call alone would let an undeclared tool act whenever a tool with more
permissions happens to run.

## ADR-0127: Observe effects that raise no event

A program can change a file, reach a server or end a process without the
events of ADR-0124. Windows copies files with CopyFile2 since Python 3.12
(shutil.copy2, copytree and move). Sending over an open connection raises no
event, so a second tool could pass on private data through a client that its
module shares. Count these copies, registry changes, ending a process and the
named pipes over which multiprocessing reaches other programs on Windows. Wrap
the functions without an event: sending over sockets, TLS sockets and Windows
IOCP, creating a named pipe, opening a file with the C libraries behind dbm and
shelve, pidfd_send_signal, and starting multiprocessing workers on POSIX before
Python 3.14.

Release the returned object before the window closes, since it may act then.
Do not count what changes nothing: a folder that exists, an in-memory SQLite
URI, or signal 0, which only asks whether a process exists. Do not count data
for the other end of a socket pair or a pipe within the process: event loops
wake themselves that way. An end that reaches another address counts. Do not
count what Python does for itself: the test file of the first search for the
temporary folder, ldconfig in find_library and the process that removes
forgotten shared memory. Recognize these by the code that runs, never by a name
or an address.

The advice of S027 follows from the whole declaration. `@read_only` and a sink
exclude each other (E218), so advice for one effect at a time led in a circle.
A function that queries a service and also writes a file is split in two.

Rejected alternative: the events that http.client, smtplib and similar modules
raise when they send. httpx and aiohttp raise none.

## ADR-0128: Do not blame a call for clean-up, log files or the console

Some effects happen in whatever call runs at that moment. Python's garbage
collector releases objects in reference cycles that other code left behind, and
such an object may remove a temporary folder. The line that finds a log file
full renames it and opens a new one. Both stopped correct functions with S027
now and then. For a query that logs, no declaration could help, because
`@read_only` and a sink exclude each other (E218).

Nobody knows which call, if any, made an object that the collector releases. It
may belong to the program that runs Portun. Let it remove files, end processes
and send over a connection that it has open. Judge everything else like work
without a running call (ADR-0126): a PermissionError unless every running call
declares the effect, and never S027. A gc callback marks the thread while it
collects.

Do not count file changes while a handler of the logging module handles a
record. Creating a handler within a call counts. So does a record that leaves
over the network, because it may carry private data.

Two more things are Python's own (ADR-0127): IDLE, which sends what a function
prints to its window over a socket, and the programs that the platform module
starts to ask for the kind of processor or the version of Windows. The latter
replaces a call to platform.platform() before the first extern call, which took
up to 0.1 seconds on Windows and did not cover every function of the module.

For a database, the advice of S027 names the way to open it for reading only.

Rejected alternatives. Pausing the collector during a call could use up the
memory. Exempting everything it runs would let a function hide a request in an
object. Refusing the clean-up would leave files of the surrounding program on
the disk, possibly with personal data.

## ADR-0129: What Python keeps holds nothing of Portun

A program with a Python extern left a lock file behind that 0.12.0 removed, and
printed nothing. Python keeps an audit hook to its last moment. A function that
replaces one of the standard library stays in its place, a callback of the
garbage collector stays in its list, and Python never releases the stack of a
daemon thread that is still at rest when the program ends. Each of them held
every module of Portun and, through the modules that those import, such as
logging, the objects of the program. Python released these objects only after
it had emptied the modules that their clean-up needs. The hook, its own module
emptied, then failed on every operation that it was told about.

All of that is now built in two modules. `portun.runtime.relay` has the hook,
the functions that stand in for those of Python, the callback, and what takes a
call along into a thread. `portun.runtime.judge` has the calls and what judges
them. What is built there uses nothing but what it carries along: no name of a
module, not even a built-in one, because Python empties those at its end, and
no function, class or module of the rest of Portun or of the program.

The work brings its judge. A pure window puts its state into the context. An
extern call puts itself into the record of its thread and into the context, and
goes along with every thread that it starts and with every job that it hands to
a thread pool. The hook reads both places and tells whatever it finds there.

The two places may name different calls. A call answers for all that happens in
the thread in which it runs, and for a job that it handed to a pool, whatever
the context says. What a task of an event loop does while a call runs the loop
in its own thread is an act of that call, also when an earlier call created the
task. The same holds for an object that keeps the context of its first use, as
`asyncio.Runner` does, and runs the work of a later call in it, and for a thread
that the later call starts to do so. A call that had ended before that thread
began, or before the job was handed over, does not count there while the later
one goes on, although the context names it: whoever has the work done answers
for it. When the calls of a thread have ended, or it has none, a task brings its
own. If that is a call that had ended before the thread began, the work may be
that of either.

A thread that a call started may serve others. Two programs may run at the same
time and share an event loop in such a thread. What the second one hands to the
loop is the work of its own call: that call needs the declaration, and its audit
entry lists the effect. Before this change the call that had started the thread
answered for it as long as it was going on, and was stopped for what the second
one had declared. But the thread may also use an object that keeps the context
of another call, and nobody can tell the two apart. So where the context names a
call that was going on when the thread began, or that began later, two readings
count. The first is the better guess: the work of that call. The second is what
counted before this change: the calls of the thread while one of them goes on,
and those of the context after that. The one that permits the act holds. Where
both do, it is the first, unless its call has ended and the second names one
that goes on: the effect stands in the audit entry of the call that goes on. If
neither does, it is taken as work that an ended call left behind, where one of
them says so, and the refusal stops nobody. Only where each of them has a
running call that lacks the declaration is one stopped: that of the first
reading. If a call ends while its act is judged, both readings are weighed
again, as things stand by then. So nothing is refused there that the rule before
this change permitted, and nobody is stopped where nobody was. An event loop
that runs as a job of a pool is no such thread: the call that handed the job
over answers for all that the loop does while it goes on, as before.

What is handed on from such a place, to a thread, to a pool or to a program,
takes both readings along. There are never more than two. Where a thread comes
into the context of yet another call, the work of that one is the better guess,
and the second reading stays. A job stays the work of the call that handed it
over as long as that one goes on, so there that call is the better guess. The
call that acts may be neither of the two: a first one started the loop, a second
one hands it work, and that work uses an object which keeps the context of a
third one. What the second one declares does not help it there. The third one is
stopped, and before this change it was the first one. A helper that a call
starts there serves later calls as any other does, and what it does after its
call has ended does not stop the other program.

Both readings have a price. The guess can be wrong, as with an object that keeps
the context of a call that only waits. Where neither reading permits the act,
that call is stopped for what it did not do, and the one that did it goes on.
Where both permit it, the audit entry of the call that waits lists it. Where
only that one declares it, the act passes as well, although the call that did it
lacks the declaration. Before this change that happened only where the calls of
the thread had ended. While one of them went on, that one was stopped, for what
it did itself and for all that others had handed to its loop.

Work that an ended call left behind may always send over a connection that it
has open (ADR-0126). A guess is not enough for that. Where a call of the second
reading goes on, and not every call of that reading declares the network, the
data may be its own. The send is then judged like anything else that an ended
call left behind: that call and those that go on have to declare it, and a
refusal stops nobody. So a heartbeat that an ended call left in the loop of a
thread which another call started is refused while that other one goes on
without the declaration, and that one is not stopped. Before this change it was.
It still is in two cases. Where the first call had ended before that thread
began, the later one has the work done there. Where the first call belongs to a
program that the other one runs, the work is that one's own as well. If a call
that declares the network ends while its heartbeat is judged, the heartbeat
still passes. Beside such another call it may be refused.

A gap stays, as before this change. A call may hand a send to the loop of a
thread that another call started, and the loop may hand it on without a context,
as `run_in_executor` or a thread does. If the other call ends after that and
before the data is sent, the send passes, although the call that asked for it
goes on and does not declare it. `asyncio.to_thread` takes the context along:
that send is refused, and the call is stopped.

A call is plain data: its name, what it may do, what it did, and whether it has
ended. The places that keep it may outlast everything else. Python never
releases the stack of a thread at rest, and a program may keep a context for
good, as an event loop does with every task and every timer. Whoever keeps a
call that way keeps nothing else alive with it, so Portun never has to let go of
one. What runs in the thread or in the context of a call is judged whenever it
runs: while the exit functions run, after a program has dropped the modules of
Portun, as a test does that puts `sys.modules` back, and in the last moments of
Python, when an object that is released may still run something in a context
that it kept. `importlib.reload` leaves the calls that are going on as they are.
A program may hand itself on from call to call, as a timer does that sets the
next one, and every round works for all rounds before it. A call that has ended
is left out where one before it may do the same, so that the list does not grow.

A call leaves its thread and its context as it found them, also when Ctrl-C
ends it. Python raises Ctrl-C where a function begins, where a call returns,
before the result is kept, and where a loop jumps back, and since Python 3.14
also after a `with` statement has taken its lock and before its block begins. A
thread that stayed marked would have all that it does next refused as work that
the call left behind. The state of a pure window that stayed in the context
would keep the thread inside the window for good, and a lock that stayed taken
would stop every other thread at its next call. So no `with` statement keeps
these books. A lock is taken and noted in one step, inside the `try` that gives
it back. The token of a context is kept inside the call that sets it. What an
end needs is made at the beginning, so that the end has no call to make before
it holds the lock. Whoever opens such a block does it inside the `try` whose
`finally` closes it: Python drops the block of a `with` statement when Ctrl-C
arrives while it opens or closes. The block of an extern call or of an import
then ended only when Python let go of the traceback, before this change. All of
that holds for an extern call, for a pure window, which 0.12.0 could leave open
in the same way, and for the moment in which Portun puts its hook in place.

A program around Portun may handle a signal itself and go on. Its handler may
run a Portun program, or wait for another thread that runs one. Python runs a
handler at the same places, so also where a call returns that has just taken a
lock. The step that takes a lock is therefore an operator and no call, and no
call and no loop comes while the lock is held. The first installation of the
hook is the one exception: a handler that runs a program in the middle of that
takes the lock again and does not wait for itself. What that program may not do
is refused as ever. The question with which Portun looks for its hook stands in
the context just then, where a window does, but a pure module does not take it
for one.

What the calls do is noted without a lock. A call enters and leaves the list of
those that are going on in one step. That relies on Python's global interpreter
lock, and so does the count of ADR-0131. A free-threaded build of Python runs
without that lock and is not supported. An effect is noted first, and then
Portun looks whether the call is still going on, because the books of a call are
read when it has ended. What came too late for one is judged again, as work that
it left behind.

A test of a program may have a double in the place of a built-in name while the
program runs (`unittest.mock.patch("builtins.map")`), and a program may have
put a function of its own there. A double that calls nothing would leave a
window unopened and a lock untaken, and a `map` that calls at once would take a
lock twice. So the steps that open a window, take a lock and note it ask no
built-in name: each module binds what these steps use when it is loaded, and
the `map` among them is the class of Python itself, found among the classes that
Python has and not under its name. No block is opened through `contextlib` of
Python, which asks for `next`: before this change nobody judged a call under a
double there that calls nothing. Nothing runs where the state of a window was
not set or a lock was not taken: the window and the call end with an internal
error, and so does the import of an extern module (I7).

What judges an event asks none of these names either: it uses what stood there
when Portun was loaded. The paths of a pure window are worked out by `os.path`
of Python, which asks for `isinstance`: under a double there that always says
yes, a read that the window permits is refused, as before this change. An
effect that nobody had declared could pass before under a double that always
gives the same answer, in the place of `all`, `any`, `bool`, `getattr`, `id`,
`isinstance` or `len`, but does not any more. Tried with ten kinds of double in
the place of each of 74 built-in functions and classes, on Python 3.11, 3.12
and 3.14: no effect that nobody declared happens, and with the double around
the effect alone every declared one does. The trial wrote files, sent data,
connected, and started programs, threads and tasks. A double that stands there
for the whole call may end it with an error where code of Python or of Portun
cannot work with it, also a declared one, as before this change. With a double
of `unittest.mock` in the place of `isinstance`, `len` or `getattr`, Python
3.11 itself fails there, in the double's own calls.

A test may also load Portun for the first time while it has a double in the
place of something in the standard library, and what is built then stays for
good. So what judges a call takes what it needs from where Python itself has
it, such as `nt` or `posix` in place of `os`, and knows the operating system by
that module and not by `sys.platform`. Two things are taken as they stand at
that moment: the built-in names, but for `map`, and `threading.local`. gevent
puts one of its own there, which keeps a record for each greenlet.

One thing stays as it was: a thread that is at rest in the middle of an extern
call or of a pure call holds that call with its stack, and with it the modules
of Portun.

Python itself keeps some modules to its last moment, with or without Portun.
In a program that loads `ast`, as Portun does and 0.12.0 did, Python 3.12 keeps
`re` and `copyreg`: it keeps the node types, `ast` hangs a function of its own
on them and imports `re`, which leads to `copyreg`. Once the program has loaded
`typing` as well, `copyreg` leads to the functions that `typing` put there, and
so to `typing` and `warnings`. A class that an annotation left in `typing` is
released that late there. Python 3.13 keeps the same modules. There `typing`
leads to `warnings` through the annotations of `importlib.resources`, which
Portun loads as 0.12.0 did. Where a process can fork, so does `threading`.

Portun no longer loads asyncio or `concurrent.futures` for the program. On
Windows a program with a pure module and an extern has the modules loaded that
it has under 0.12.0, and `gc`. Elsewhere Portun also loads the `dbm` modules
that the Python has, as 0.13.0 did before this change: their `open` raises no
event (ADR-0127). On Windows, Python 3.11 keeps asyncio to its last moment, and
with it logging and threading. A thread pool registers its clean-up with
threading, which a daemon thread at rest keeps for good. A pure module that
imports asyncio is therefore stopped by its window, as in 0.12.0 (`S011`):
Python makes a code object while it loads asyncio. On Windows that had gone
unseen, because Portun had loaded asyncio before the window opened.

The functions of the Windows event loop that raise no event (ADR-0127) and the
`submit` of a thread pool get their stand-ins when the program loads them.
Python tells the base of the pools of every class that it makes from it. So the
class of the thread pools takes its stand-in in that moment, however the
program loads its module and whatever it takes from the class at once. The rest
is found at a look. The hook is told of an import and completes it first. A
module that appears without such an event is found before Python runs the body
of the next module, at the next event of a call, at the next start of a thread
and at the start of the next call, where Portun also waits for an import that
another thread has begun. If that import fails, the thread that began it hears
of it and the call begins all the same. A module is looked for under its name in
`sys.modules` and on its package, where it stays when a program takes it out of
`sys.modules` or puts something else there. Where the two differ, both get
their stand-ins. Before the first call nothing of Portun watches. A Python
program around Portun may have loaded the pools or an event loop by then, made
what it needs and taken the modules away again, as a helper of a test does. So
the first call looks once among all the classes that Python has made right from
`object`, as it makes that of the event loop and the base of the pools, and
under that base.

A look asks a module for nothing. Its place may hold a module that loads itself
at the first question (`importlib.util.LazyLoader`) or whatever a test put
there, so every table of names is read from where Python keeps it. The table of
modules is read that way as well: a test may put another one in the place of
`sys.modules` for a while, and what the program loads meanwhile stands only
there.

The functions with which Python works for itself (ADR-0127) are looked for at
every event that has to be judged, by the code that runs, in two ways. The first
asks the code where it is from. If that is a file of Python's own library, and
the name that the code has there is that of such a function, it is that
function. So it is known behind whatever a library or a test has put in its
place, and in a module that a program took out of `sys.modules`, loaded a second
time or put an object of its own in front of. A plugin of the program may be
called `logging` too, but its code comes from another file. Code that a program
compiles under such a file name on purpose passes as well: this check finds
mistakes and does not hold malicious Python. Only the second way is left where
Python has no folder for its library, as in a program that is packed into one
file, and where the code names another place, as when `PYTHONPATH` leads to a
copy of the library or the library has come without its sources.

The second is for a function that does such work itself in the place of the one
of Python, as that of gevent does for `socketpair`. It is looked for in the
module that Python lists under its name, and a class that is found there is
asked for its method, as before this change. What stands there counts as the
function of Python in whose place it is. Where it shows what it is around
(`functools.wraps`), that counts and not the function itself, and what it does
by itself is an effect of the call, also as before. No further step is taken, as
before. An object in the place of the module that only passes its names on is
not asked for them, so a function of a library behind it does not count any
more. Two of the names stand for a class, `platform._Processor` and the
`ResourceTracker` of `multiprocessing`. A function around one of its functions
is looked through in the same way: before this change it counted itself. The
stand-in of Portun for `socketpair` shows what stood there before the first
Portun program, so a function of a library that was there by then counts as a
whole. An object that was there has no code, and what it does by itself is an
effect of the call.

All functions that an ordinary decorator makes have the same code. So where the
function of a library is one of them and does not say what it is around, all
functions of the program with the same decorator count as well, and what they do
is not checked. The same is so where the decorator stands there twice, or stood
around `socketpair` before the first Portun program. That stays open, as before
this change. What a function encloses would tell them apart, but to ask a
running function for it breaks correct programs. Python 3.11 and 3.12 then keep
all its variables until it ends, and with them a file that would have been
closed. Later versions show another value where a loop in it uses the same name.
In the two classes a function does not count that is written inside another one,
as those of a decorator are, unless it builds them with `exec`. None that Python
has there is written in that way. Before this change such a function counted if
it was there when the class was first looked at, and so did one that is not
written in that way. That one counts now whenever it was put there. Nothing that
is found is remembered: 0.13.0 before this change kept a module of asyncio in
memory that a program had deleted from `sys.modules`.

A stand-in goes only into a class that says it is of that module and has the
name of the class of Python. A class of the program's own and a class that
takes no new attribute are left as they are. An object that a library put in
the place of the method, as one that measures calls does, is taken from the
class once, as a caller would take it, and the stand-in goes around it, if the
class hands it the pool. A stand-in that leaves its class, because a library
puts back the function that it found earlier, is put in again at the next look
once nothing holds it any more. A program that keeps the method that it took
from the class (`submit = pool.submit`) keeps Portun from noticing. That is so
for the classes of a look, the thread pools and the Windows event loop. The
stand-ins that Portun puts in place once, at the first pure window or extern
call, are not looked for again: those for the functions that raise no event,
such as `send` on a socket, for `socketpair` and for the start of a thread.
Whatever puts another function in their place afterwards takes the stand-in
away for the rest of the process, as in 0.13.0 before this change: a library
that puts back what it found earlier, or a test that takes away a double that
stood there at that first call.

In the place of `submit`, a double of `unittest.mock` is left alone and the
look comes again, because a test puts it there for a while and asks it
afterwards what it was called with. So is whatever the class does not hand its
object to: an object that somebody wrote for a test, a method that has its
object already, a static method, a property and, before Python 3.14, a
`functools.partial`. A stand-in around it would hand it the pool as well, one
argument too many. 0.13.0 before this change did that to what stood there
before the first Portun program, and every `submit` of the process failed with
a TypeError.

A double that is left alone gets the job itself, and what it passes the job on
to decides the rest. One that found the stand-in there passes it on to that, and
the job belongs to its call. The stand-in is there once a program has run while
no double stood in its place. A double from before that found the function of
Python: its job belongs to the thread of the pool that runs it, and in a pool
whose threads started outside every call nobody judges it. 0.13.0 before this
change put its stand-in over a double of `unittest.mock` and judged the job, and
when the test took its double away, that stand-in was gone for the rest of the
process. Now the next look puts the stand-in in.

A function that somebody wrote for a test cannot be told from the wrapper of a
library. Where a look finds it, the stand-in goes around it, and it gets the job
inside a function of Portun, as in 0.13.0 before this change where it stood
there before the first Portun program. One that comes later gets the job itself,
as there, as long as something holds the stand-in that it replaced.
`unittest.mock.patch` and `monkeypatch` hold it, to put it back.

Where Portun keeps a table by object, for the ends of a socket pair and for the
code that runs, it asks `object` itself where the object is and not the
built-in `id`: a test may have put a double in the place of `id` that gives
another number at every question. A stand-in shows the function that it stands
for (`__wrapped__`), as the ones of 0.13.0 did before this change, and the
annotations of that function and none of its own, because a tool that asks a
function for its type hints works them out with the names of the function
behind the stand-in. Since Python 3.14 a function works its annotations out
when it is asked, and they may name what does not exist yet, so the stand-in
hands that question on and works out nothing. A function that a caller takes
from behind such a stand-in goes around it: it raises no event, or starts a
thread that works for nobody.

A program may declare such a function directly, such as `os.mkfifo` on Linux
and macOS. The declaration is compared with the function behind the stand-in
(ADR-0074), because the stand-in hands on what it gets as it comes. Before this
change its own `(*args, **kwargs)` counted, and a program that 0.12.0 ran did
not start (`S018`). A wrapper that a library puts around the stand-in counts
with its own parameters, as around any function. Python also looks for such a
function where the function says it is from, as when it pickles one as a job
for a pool of processes, and in `os.supports_dir_fd`. The stand-in stands in
both places too.

A stand-in is what it stands for also where a class keeps it. Python hands an
object of the class to a function of Python code that it finds there, and not
to its own function that starts a thread. A library may keep that one as an
attribute of a class and call it through an object. The stand-ins of 0.13.0
before this change were functions and got that object as well, one argument too
many, and no thread started. A stand-in for what gets no object is now an
object that gets none either. Python copies and pickles it by its name, as it
does with a function.

Such an object may stand around a double of `unittest.mock` that a test has put
there before the first Portun program of the process. The test asks the double
by its place how often it was called, and changes there what it answers: the
object hands on whatever it does not have itself. A double in the place of
`socketpair` may give anything. The ends are remembered if they come in a tuple
or a list and can be, and the answer is handed on as it came. 0.13.0 before this
change hid the double and failed at two ends that are no sockets, so a test
that passed after another one failed on its own. As there, a double in the
place of a function that starts a thread gets what the thread is to run inside
a function of Portun. What cannot be called is handed on as it is, so that
Python refuses it where the thread is started and not inside the new thread.

The stand-in for the jobs of a pool shows none of that, as the one of 0.13.0
before this change: it has the parameters of `submit` itself, no annotations
and no function behind it. A library that measures jobs may look through
decorators before it wraps (`inspect.unwrap`). It would find the function of
Python there, and a job that it hands to that function would belong to nobody's
call. As there, a library pays for that which put its wrapper around `submit`
before the first Portun program and takes it away later. It finds the stand-in
in the class, which is around its wrapper by then, and the wrapper stays and
goes on measuring. Taking it away by the `__wrapped__` of whatever the class
holds fails with an AttributeError. 0.12.0 put nothing there.

Left open, as before this change: what a Python program around Portun took from
one of these classes before its first Portun program ran; the module of the
event loop, or the base of the pools together with the module of the thread
pools, that a program runs again with `importlib.reload`; and a copy of such a
module that a program builds from its file and keeps out of `sys.modules` and
off its package. New, because Portun loaded these modules itself before: a call
that takes the class of the event loop out of `sys.modules` while another thread
is still importing its module, and uses it before its own next event. New as
well: the job that a double passes on to the function of Python, where Portun
leaves the double alone and it stood in the place of `submit` before the first
Portun program ran, as said above. A socket pair counts as one only if it was
made after the first pure window or extern call of the process, as before, and
by the `socketpair` that the module `socket` has from then on: a function that a
program took from the module earlier makes pairs that Portun does not know. An
audit hook of the program's own hears the import of these modules twice. A
program that drops the modules of Portun and loads them again has two copies of
them at work. Each knows only its own stand-ins and puts one more around the
start of a thread and around `submit`, as 0.13.0 did before this change around
the functions that raise no event. After some hundred copies a thread no longer
starts from deep inside nested calls. Python 3.11 fills its table of folders
(`sysconfig`) without a lock. Two threads that open the first pure windows of a
process at the same moment may meet in it, and one of the two programs then ends
with a RuntimeError of Python, as in 0.12.0.

Left open under Ctrl-C. Ctrl-C while a thread waits at the end of a call for a
lock that another thread holds in that moment skips what the end had to count
down, as in 0.12.0. A signal handler of the program's own that waits for another
thread waits for good if that thread begins a call and the signal arrived while
the main thread was putting the hook in place for the first time, as in 0.12.0,
or was importing a module that the start of a call waits for. Ctrl-C that
arrives while the garbage collector works is raised where the callback of Portun
begins, and Python drops what a callback of the collector raises. That key press
is lost, and the mark that the collector is at work may stay until the next
collection, as in 0.13.0 before this change. 0.12.0 had no such callback. Under
a trace function that is written in Python, as a debugger has one, Ctrl-C may
arrive at any line, and a `with` statement of Python leaves its lock taken there
as well. The lock of the pure window may stay taken then, and the next call of
another thread waits for it. 0.12.0 took that lock with a `with` statement. The
block of a call may stay open there until Python lets go of the traceback, and
the thread may stay marked for good if Ctrl-C arrives in the last lines of that
end, as in 0.13.0 before this change. An end that comes late, in another
context, leaves that context as it is. A first installation that Ctrl-C
interrupts is completed by the next call. The locks of Python's own library are
its own matter, and so is what that library leaves behind. A thread that Ctrl-C
keeps from starting stays in the books of `threading` for good: Python has such
moments of its own, and the stand-in for the start of a thread adds to them.
Where a thread inherits the context of its starter (Python 3.14 with
`thread_inherit_context`), it stays there with a copy of that context, and so
does the call that started it: memory, and nothing else. `asyncio.run` in the
main thread, ended by Ctrl-C while it puts the handler for Ctrl-C back, leaves
its own handler in place, with or without Portun. That handler holds the context
in which the loop was made, and with it the books of the call, until the program
sets another handler.

A job for a pool of interpreters (Python 3.14) is handed over as it is. Wrapped
in a function that carries its calls, it could not cross to the other
interpreter, and one extern call broke every such pool of the process. Such a
job raises no event in this interpreter. A class that is made from that pool
and runs its jobs in threads of this interpreter gets them unbound as well.

CI runs the tests up to Python 3.13. What is said here about 3.14 comes from
runs of the same tests on 3.14.5, where the test of such a pool is not skipped.
On 3.14 the code of a thread runs in a context of its own, which lacks the
calls of the thread unless Python is started with `thread_inherit_context`. A
job that a thread of a call hands to an event loop is then judged by whoever
started the loop and not by the call, as in 0.13.0 before this change. Handed
over by the call itself it is judged by the call.

Nobody judges what a call leaves to be done after it has ended, outside its
threads and its context: an exit function, `weakref.finalize` or the callback of
a weak reference that it registers, or what an object does when Python releases
it later. The same holds for what an object does that Python releases at the end
of a thread. That may be a value that the thread put into a `threading.local` or
a context variable; in a thread that `_thread.start_new_thread` started, its
function, the arguments, the result or the error that ended it; what an object
of a class based on `threading.Thread` keeps, as `threading.Timer` keeps its
function and its arguments, or what a program has added to a plain
`threading.Thread`, if nothing else holds that object; or whatever else Python
keeps for the thread, such as its trace function. A plain `threading.Thread`
lets go of its function and its arguments while the thread still works for the
call. A handler of `logging` counts with all that it does to files (ADR-0128),
and so does a Portun program that it runs. All of that is as in 0.13.0 before
this change.

Two texts follow what the checker enforces. The advice of S021 never puts one
qualifier inside another (E206): for a `trusted[...]` parameter it says that
`private[...]` takes its place. E212 names `@read_only` for a Python extern.

Rejected alternatives. Letting the calls go with an exit function of Portun's
own comes too early. Python lets go of its exit functions, and of all that they
hold, while daemon threads still run. A helper that writes at that moment loses
its call, and Python may end with a fatal error. Keeping the calls in one table
that knows them for as long as a thread or a context refers to them weakly
comes too early as well. The garbage collector clears the weak references to
what it is about to release before it runs the finalizers. What such an object
did then for its call, as an event loop does that a call left behind, had no
judge any more and was refused: the test of such an object fails with it.
Keeping what the hook needs in default arguments stops the failure of the hook,
and the objects that it holds are still released too late. Calls that are
objects of the other modules of Portun keep all of Portun for as long as a
thread is at rest: the test of such a thread fails with them. A hook that
stands aside once Python has begun to end leaves a call unchecked that an
object makes while it is released: the test of such an object fails with it.
Loading the thread pools and the event loop for the program, as before, keeps
logging and threading to the last moment of Python 3.11 on Windows, and what a
program hangs on them with it.

## ADR-0130: Stop when Python refuses the audit hook

Portun checks pure modules (`S011`) and extern calls (`S027`) through an audit
hook. A hook that is already there is told of every later one. If it answers
with an exception, Python adds nothing and suppresses the exception: PEP 578
says so of RuntimeError, and CPython 3.11 to 3.14 drop everything that derives
from Exception. An installation can do that for every program from its
`sitecustomize`, and so can a program that embeds Python. Portun then ran the
program without either check and ended with 0. 0.12.0 ran pure modules without
their window in the same way.

Before any Python code of a program runs, Portun has Python raise an event and
looks whether its hook is told. Where it is not, Portun asks Python for the
hook and looks again. The event is a reading that Python reports and that asks
no name: the code of a function of Portun's own. A program may have a double in
the place of a built-in function by then, as a test does with `id`, and that
must not look like a refusal. Where the hook was not told, where a hook that is
there refuses this reading, or where adding the hook failed with an error of
its own, the pure window and the extern call end with `S028` before any Python
code of the program runs: no pure module is imported, no extern module is
loaded and no extern function is called. That holds for the modules that Portun
ships (`use std.<name>`, `use demo.<name>`) as well: they are Python externs.
The worker of `isolation = "process"` reports the same error. A program without
Python code needs no hook and runs. Fail closed (I7).

Python is asked for the hook only after a clear no: granted a second time, it
would tell the hook every event twice. Ctrl-C may end an attempt when Python
has the hook already, and the next attempt hears of that before it asks. A hook
that refuses the reading leaves no answer. The hook of Portun may be there,
behind the other one, or not. Python is asked for nothing then, so that a
process that runs many programs does not get one more hook with each of them.

A hook that is there may also end the request with an error outside Exception,
such as SystemExit. That error passes, and the run ends with it and not with
`S028`: SystemExit(0) ends `portun run` with 0 and without a word. No Python
code of the program has run then either. Python has added nothing in that case,
so the next program of that process asks again.

Python's own function is asked, whatever stands under its name in `sys` when a
program runs. Something else may stand there from the moment Portun is loaded,
so that Python's own function was never seen: a double of a test, or a function
of a host that passes a hook on. That is asked instead, and the question above
shows whether Python has the hook then. Where it has not, the program ends with
`S028`, and the next one asks what stands there by then. The first calls of two
threads ask once between them: the second waits until the first has its answer.

Portun relies on the audit events of CPython. A Python that raises none for
this reading gets `S028` for every program with Python code.

Rejected alternatives. Going on with a warning leaves the program unchecked,
and nobody reads a warning where programs run unattended. Listing the case
under the limits of the threat model keeps `portun run` ending with 0 for a
program that breaks a rule. Removing the other hook is not possible: Python
never removes an audit hook.

## ADR-0131: Share the limit of nested calls

Python allows 1000 nested calls, and ADR-0020 raises that limit while a program
is parsed, checked and run. The limit belongs to the whole process, and a server
may run programs in threads. Each of them put back what it had found, so one
that had begun before the others and ended before them took the room from them,
also if it was only checked. A program that was 150 calls deep then stopped with
`R308`, although 500 are allowed, and Python 3.11 ended the whole process. The
limit could also stay raised for good, and higher each time.

There is a second danger. The end of an extern call is Python code as well and
needs room. Python drops a block that it has no room to close. The thread would
then work for good for a call that has ended: the next file that the program
around Portun writes there would be refused as an act of that call.

Whatever needs room now asks for it in one place (`portun.nesting`), which
counts who has it. Each one raises the limit if it needs more, and only the last
one to end puts back what the first one found. A program needs the same room
whatever other threads do, so the limit does not grow with their number. A
program that an extern function runs begins deep in the calls of the program
around it and gets as much again. That is counted for each thread by itself. A
thread may be deeper than Portun has counted: a host may raise the limit itself
and run a program from deep inside its own calls while another program is
running. A program that begins there gets its room from the depth of its thread,
which Python names when it refuses a limit that is too low. IDLE puts functions
of its own in the place of the two that read and change the limit. They make 31
of 1, and Python would take that for the whole process. They show the functions
of Python that they are around, so Portun uses those. Functions there that show
none are used as they are and are not asked for the depth. A program that begins
deep beside another one has no more room there than any other program.

The count takes no lock. Python may run the handler of a signal at any time, and
one that waits for a thread that runs a program would wait for good. Instead,
nothing at which Python gives the turn to another thread comes between the count
and the change of the limit. Python does that where it also raises Ctrl-C, see
ADR-0129. It also does that inside a function that is written in Python. Where
one stands in the place of those for the limit and shows none of Python's, the
limit may still stay raised, as before this change. A thread that is deeper than
the old limit when it ends last cannot put it back, because Python refuses that.
The limit then stays raised, and the program ends as usual. Under a trace
function that is written in Python, Ctrl-C may arrive between the count and the
change (ADR-0129). The limit may stay raised for good then, as before this
change.

Other code may lower the limit while a program runs, as a library does that
raises it for a while and then puts back what it knew. So every program that is
running gets the room that it needs back right before the call of a Python
extern ends, and right before a program has been parsed, checked or run. The end
has its room then. A program that had none for it would stay in the count, and
no later one would put the limit back. An effect that was refused is reported as
`S027` however few calls the function left, and the program goes on as deep as
before. A function that acts when it has left itself almost no calls leaves none
for the hook: Python raises RecursionError in the function, and the act does not
happen. Where another thread lowers the limit, or a function of a pure module,
or a module that sets it while it is imported, it stays low until the next call
of a Python extern ends, or another program begins or ends. A program that is
deeper by then, or gets deeper meanwhile, stops with `R308`. Where the program
around Portun was deeper itself when it began it, there is no room for that
either, and RecursionError comes out of Portun. Python 3.11 ends the whole
process where a thread is more than 50 calls deeper than the limit. All of that
is as in 0.12.0. An extern call that has no room to end then ends where the
program does, and nothing of it stays in the thread. Python 3.11 counts calls of
functions written in C as well, and may have no room for any call there. The
program then stops with RecursionError, and the call ends when the program
around Portun lets go of that error, as before this change. If the limit falls
in the middle of that end, Python may write no bytecode files
(`sys.dont_write_bytecode`) from then on, as before this change. The same
happens where a pure window has no room to end, and on Python 3.11 its thread
stays inside the window, as in 0.12.0.

Rejected alternatives. A thread of its own for each program does not help: the
limit is one for all threads. Leaving the limit raised for good would let an
endless recursion in the program around Portun run on until the process has no
stack left.
