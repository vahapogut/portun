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

