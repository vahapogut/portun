# Changelog

All notable changes to Portun are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[PEP 440](https://peps.python.org/pep-0440/).

## [Unreleased]

## [0.13.0] - 2027-01-02

### Added

- Python extern calls and result conversion now check observed file changes,
  network activity, including data sent over an open connection, and starting
  or ending processes. [S027](docs/errors/S027.md) stops a forbidden operation
  even if Python catches the error. Audit results include observed effects.
  Earlier actions are not rolled back.
- Event loops, queue workers and other background helpers of a module go on
  working between calls. While a call runs, they may send over connections that
  they have open, unless that call started their thread, and otherwise do only
  what it declares as well ([background
  work](docs/python-bridge.md#background-work)).
- A line that a function logs may open or rotate a log file of the `logging`
  module, and Python's garbage collector may clean up during a call. Neither
  stops the call.
- The [Python bridge](docs/python-bridge.md#observed-extern-effects) documents
  coverage and blind spots. This check detects mistakes and cannot isolate
  malicious Python.

### Changed

Python externs that query the network must add `@read_only`. For example,
before 0.13.0 a catalog query could use this declaration.

```portun
extern python "catalog":
    @source(untrusted, public)
    def lookup(code: str) -> str
```

In 0.13.0 declare the query explicitly.

```portun
extern python "catalog":
    @read_only
    @source(untrusted, public)
    def lookup(code: str) -> str
```

`portun check` does not look into a Python function of your own, so it cannot
tell that its `@read_only` is missing. `S027` stops the call when it runs.

A read-only extern accepts private inputs only through `private[T]` parameters
(`S021`). Declare an appropriate sink for sending data or changing remote state.
A query that also writes a file, such as a cache, needs two functions: the
`@read_only` query, and one declared `@sink(local)` that writes its result.

A function that only reads a SQLite database must open it with `mode=ro`, as in
`sqlite3.connect("file:shop.db?mode=ro", uri=True)`. Otherwise declare
`@sink(local)`.

### Fixed

- The advice of `S021` for a `trusted[...]` parameter named a type that `E206`
  rejects. It now says that `private[...]` takes the place of `trusted[...]`.
- Ctrl-C in the middle of a call into a pure module could leave the thread
  inside the pure-call window. A Python program around Portun that went on
  afterwards, such as a test runner or an interactive session, then had its own
  file writes and network use refused, and on Python 3.14 a lock could stay
  taken. A call now leaves the window as it found it.
- A package may load a part of it only when a function of that part is asked
  for. If the part could not be imported, `portun run` ended with a traceback of
  Python. It now reports `R316`, as for any module that cannot be imported.
- A program that was stopped before its first statement, for example because an
  extern module could not be imported, left Python's limit of nested calls
  raised for the whole process, and each such program raised it again. A Python
  program around Portun now gets its limit back.
- When two programs ran at the same time in threads, the one that ended first
  could take the raised limit from the other. A program about a hundred calls
  deep, or about forty where the calls stand inside blocks, then stopped with
  `R308`, although 500 are allowed, and Python 3.11 could end the whole process.
  Programs now share the limit, and the last one to end puts it back.
- An extern function may leave Python's limit of nested calls lower than it
  found it, as a library does that puts back what it knew. The program around
  the call then stopped with `R308` once it was deeper than that. It now gets
  its limit back when the call ends.
- A Python program around Portun, such as a test runner, may have a function of
  its own in the place of `len` or `bool` while a pure module runs. One that
  always gives the same answer let the module write a file into a folder that
  it may read. Portun now judges with the functions that stood there when it
  was loaded.

### Security

- A Python whose own audit hook refuses every later hook ran pure modules
  without the pure-call window, in every version so far: Python adds no hook
  then and reports nothing. Portun now notices that its hook is not told and
  stops with [S028](docs/errors/S028.md) before any Python code of the program
  runs, the modules of `use std.<name>` included. A program without Python
  code runs as before.

## [0.12.0] - 2026-12-23

### Added

- Direct iteration over an extern's `list[Record]` preserves [field labels](docs/spec.md#field-labels)
  in a plain loop or a single unfiltered list comprehension. Indexes, transformations
  and mutations still use the aggregate. Use [budgets](docs/operators.md) to cap calls.
- MCP tools can declare list, number and boolean results directly when the output
  schema is an object with a single property, `result`, marked as required.
  Servers built with official MCP SDKs use this format. A response that does
  not match the envelope raises `R320`. See [Structured result envelopes](docs/mcp.md#structured-result-envelopes).
- The [refund example](examples/field_labels/refunds/) uses a server-assigned
  order ID, limits the model's decision with `allowlist.match` and caps calls
  with a tool budget.

### Fixed

- S017 and S019 reject unsupported trusted fields in shipped and known
  untrusted results, including standard library re-exports. The `urlopen`
  path also affected 0.11.0. It required the program itself to declare
  a response field as `trusted[...]`.
- Contributor setup installs the language server extra. Loading tests that
  require it now skip when pygls is absent.

## [0.11.0] - 2026-12-22

### Added

- [Field labels](docs/spec.md#field-labels) on direct records. A reviewed `trusted[T]`
  field can identify a server-supplied value in a mixed Python or MCP result.
  The field still carries selection and argument labels. Incorrect declarations
  can break protection. A trusted ID alone gives no permission to access an order.
- Field writes, copies, branch and loop joins, and approval preserve field information.
  A private source protects all fields. Whole-record operations use the aggregate.
  See the [local example](examples/field_labels/main.portun).
- In 0.11.0, extern results preserve field labels only for a single record returned
  directly. When an extern returns `list[Record]`, each element carries the list's
  aggregate label, including when read in a `for` loop.
- `llm.extract` rejects schemas containing trusted fields at any depth (`E226`,
  runtime guard `R325`).

### Changed

- Direct records can mark individual fields `private[T]` under a public source.
  Reading a public sibling can now pass a public sink. Use a private source when
  every field must stay private.

## [0.10.0] - 2026-12-22

### Added

- [Operator policy and budgets](docs/operators.md) for programs and generated plans.
  `[policy]` restricts sink kinds and tools, including Python and MCP declarations
  (`S026`). `allowed_sinks = []` forbids all declared sinks.
- `[limits]` caps sink calls, model attempts and execution steps. `[budgets.<tool>]`
  caps calls and trusted numeric totals and can stop consecutive failures.
  Invalid bindings fail the check (`E225`). A blocked operation records its reason
  and counters (`R324`) before dispatch or sink approval. Existing plan limits
  continue to apply. Projects without the new settings retain their behavior.
- Text output from `portun check` shows active constraints. The VS Code language
  server reports policy and budget declaration errors.

## [0.9.0] - 2026-12-21

### Changed (breaking)

- `human.approve` and `human.choose` preserve confidentiality. This includes typed
  choices from private menus. Programs that pass an approved private value to a
  public sink now fail checking with `S002`. For intentional disclosure, ask
  `human.approve(value, reason="Post publicly?", publish=True)`. A yes makes
  the returned copy public and records `made_public` in the audit. Confirmation
  still returns a public boolean and remembered lists stay private.
- Authors of custom approval commands must upgrade to request version 6.
  Read the boolean `publish` on every `approve` request and show the warning
  "This makes the value public" before accepting publication. The terminal and
  example reviewer both show it. Invalid flags give `E224` or `R323`. Untrusted
  flags or control over publication give `S025`.


## [0.8.0] - 2026-12-20

### Added

- [`human.choose`](docs/approvals.md#choosing-a-value) lets a person select one string
  from a numbered list of any label or enter one when `other=True`. Only that string
  becomes trusted and public. A missing or invalid choice stops the program with `R314`.
  Menus show labels, sources and look-alike warnings. The audit log stores all displayed
  choices and the selected value in full. Protect it as private data.
- New diagnostics cover invalid menu arguments (`E223` and `R322`) and an untrusted
  free-entry flag (`S024`). The VS Code extension 0.8.0 highlights `human.choose`.
- Generated plans can use the selected value under rule 5. The summary counts choice
  calls. The planner is prompted to ask when the request leaves the recipient unnamed.

### Changed

- **Approval requests now use version 5.** If you wrote a custom approval command,
  update it to handle version 5 before upgrading Portun. A `choose` request takes
  a one-based integer `index` or an explicitly allowed `other` value. A yes cannot
  select a row. See the [complete request](docs/approvals.md#a-complete-choice-request).
- On terminals, `print` marks every untrusted line and names its sources on the first.
  Pipes and files keep their previous format. Both `run` and `plan` accept
  `--mark-untrusted` and `--no-mark-untrusted`. Terminal escaping stays on, including
  for tabs, carriage returns and bidi controls.

### Fixed

- The example reviewer keeps processing requests when the queue command removes a
  completed request during a directory scan.

## [0.7.1] - 2026-12-20

Outcomes in the audit log, a strict mode for tests, and fixes. Nothing was removed or renamed;
a program written for 0.7.0 runs as before. A tool that counts calls in an audit file must
now leave out the new `result` entries.

### Added

- Audit files pair each call with its outcome (schema 2, ADR-0099): every line has
  `schema_version`, `portun_version` and a `run_id`, and an allowed sink call or MCP read has
  a `call_id` and is followed by a `result` entry: `succeeded`, `failed` (the function of a
  `local` sink raised before it returned) or `unknown`. If the result cannot be written,
  `R315` says that the call may have taken effect. New log files are readable by their owner
  only where the system supports it.
- `python -m portun.audit_summary` copies events, decisions, times, identifiers, codes and
  counters from an audit file, never values, paths or text.
- `portun test --no-real-effects` (ADR-0100): a sink call that the test did not script stops
  the test with `R313` before the function is called. The summary of `portun test` also
  counts real `public` and `local` calls.
- `portun plan` prints the path of its audit log, which holds the full request and answers
  even with `--print-only`, and writes the time of each attempt and, when the provider
  reports them, its tokens.
- `portun init` writes a `.gitignore` for audit logs and lock files where there is none.

### Changed

- The invoice example checks that an email comes from the contact and that the invoice is
  theirs: before, one contact could get the invoice of another. The threat model describes
  this limit ("Allowed recipient, wrong content"), and the README lists three limits under
  its first paragraph.
- The payment example checks the invoice, payee, currency and amount in cents against the
  orders, pays an invoice once per run, and a person approves the whole invoice.
- The optional extras need pygls 2.0, anthropic 1.17.0 and openai 1.55.3 or later; CI tests
  the lowest and the latest versions.
- The release workflow tests the built wheel and source archive in a job of its own
  (`scripts/check_dist.sh`) before it publishes them. The source archive holds the files that
  its tests read.
- `portun check --format json` writes characters outside ASCII as JSON escapes.
- The VS Code extension is 0.7.1. It checks again after a short pause in typing, and when
  `portun.toml` or a `.portun`, `.txt` or `.list` file changes.

### Fixed

- Two runs that add to the same named list at the same moment no longer lose a value: a
  writer takes a lock (ADR-0101).
- Process isolation works when the Python of a virtual environment is reached through a
  link to the folder of a managed installation.
- `check`, `test`, `fmt`, `init`, `explain` and `mcp` no longer stop with a traceback when the
  terminal cannot show a character.
- The language server places diagnostics after characters outside the Basic Multilingual
  Plane in the position encoding that the editor chose. `portun lsp` says when pygls is too
  old instead of saying that it is missing.
- The starter program of `portun init` is formatted as `portun fmt` formats it.
- `SECURITY.md` names 0.7 as the supported release.

## [0.7.0] - 2026-12-20

Plans written by a model, as an experimental command: `portun plan` asks the model of
`[llm]` for a Portun program from a request, once, before any data is read, and runs it
only if the checker accepts it and a person approves it. Nothing was removed or renamed; a
program written for 0.6.0 runs as before. An approval command written for version 3 of the
request answers no until it reads version 4.

### Added

- `portun plan`, experimental (ADR-0084, ADR-0092 to ADR-0098, `docs/plans.md`): a model
  writes a program from a request, once, before any data exists, and it runs only if a
  person approves it. `portun plan --tools TOOLS.portun "request"` (or `--request-file`);
  the tools file of `use` lines and `extern` blocks is all a plan can call, and the command
  puts its `use` line before the plan. The planner is the provider and model of `[llm]`,
  with no tools; its prompt is the request, `[vars]`, the tools file and the files it loads,
  and the guide. If the checker refuses the first plan, its messages go back once: two
  attempts in all. The command says it is experimental each time it runs, and its help says
  that text passed as the request gets the person's trust.
- Rule 5 of a plan, in the checker and at run time on every call (`S022`): a value that
  reaches a `dest[...]` or `trusted[...]` parameter, or a parameter of a `dangerous` sink,
  must be written word for word in the request (case and characters exact, whole words),
  a value of `[vars]`, an element of a named list, a choice of `allowlist.match` or
  `allowlist.filter` among such values, or approved with `human.approve`. Values built with
  `+` or an f-string, and options the plan writes itself, are refused. There is no flag that
  turns it off.
- A plan cannot declare anything (`E222`: `use`, `extern`, `import`, `test`) and cannot
  choose a model other than the one of `[llm]` (`S023`).
- `[plan]` in `portun.toml`: `max_sink_calls` (10), `max_llm_calls` (25), `max_steps`
  (10000). A plan that reaches one stops (`R321`); a sink call is counted before a person is
  asked about it.
- The person sees the plan with line numbers and a summary (the sinks it can call, every
  value of rule 5 and where it comes from, the number of `human.approve` and `human.confirm`
  calls, the limits) and answers `Run this plan? [y/N]`. Rule 5 checks that a value is in the
  request, not what the request says about it ("never write to X" names X too), so every
  value of the request is shown with each sentence it is in, the value marked (ADR-0097).
  With `--approvals command` the approval command gets a request of kind `plan`;
  `--print-only` shows the plan and runs nothing. No option skips the check or the approval.
- The planner is told the names of the lists of `[allowlists]`, with one sentence on their
  use (`allowlist.match(x, allowlist.named("contacts"))`), and only their names: the values
  of a list and the path of its file are private and are never in the prompt (ADR-0098).
- The planner's prompt says that the line the command adds loads the tools file and every
  file it loads, and that a plan writes no `use` line, not even one copied from the tools
  file. A plan that writes one is still refused (`E222`), never repaired.
- The audit log gets the request, the planner's provider and model, the tools file and the
  files it loads with their SHA-256, the limits, the names of the named lists the planner
  was told, every attempt in full with the checker's decision, and the answer, before
  anything runs.
- `examples/plans`: a tools file, a named list and a fake planner.
- `docs/threat-model.md` says what a compromised planner can still do. The attack suite runs
  against generated plans too, and a hostile fake planner tries to make up an address,
  build one, declare its own tools, choose another model, pass the limits and get a third
  attempt: each is refused or stopped.

### Changed

- The request to the approval command is version 4: it has a `plan` field, the text of the
  plan, its SHA-256, the request and the summary (with the sentences of the request every
  value comes from, `excerpts`) for a request of kind `plan`, and `null` otherwise. A plan is
  never offered always. `examples/approvals/approver/review.py` shows plans and their
  sentences, checks their SHA-256 and answers no to a request of another version.
- The table of codes in `docs/spec.md` lists every code: `E217` to `E222`, `S020` to `S023`,
  `R320` and `R321` were missing. A test keeps it complete.
- The VS Code extension is 0.7.0, to match the package.

## [0.6.0] - 2026-12-19

Approvals that a person can answer away from the terminal, and that are asked less often: a
command named in `portun.toml` answers them, a named list holds the values a person has
checked, and an answer of always adds to it. Nothing was removed or renamed; a program
written for 0.5.0 runs as before, and `--approvals interactive` stays the default.

### Added

- Approvals answered by a command (ADR-0089, `docs/approvals.md`): with
  `portun run --approvals command`, every `human.approve`, `human.confirm` and approval of a
  sink goes to the command of `[approvals]` in `portun.toml` (`command`, `args`, `env` with
  names only, `timeout` from 1 to 86400 seconds, default 300). The command is found and
  started like an MCP server's, with a clean environment, once per request. It reads one
  JSON request (a random 128-bit id, the kind, function, place and prompt, the program's path
  and SHA-256, and every value with its label and provenance) and writes
  `{"id": ..., "answer": "yes" | "no" | "always"}`. A wrong id, invalid JSON, an unknown
  answer, a timeout, a nonzero exit, a crash or more than 64 KiB of output is a no; the
  reason is written to the audit log and shown under `R314`, the command's own output never
  is. Without `[approvals]`, `--approvals command` is a usage error. Example:
  `examples/approvals`, a queue in a folder, without network.
- The request to the approval command is version 2: every shown value carries `warnings`,
  the warning the terminal writes under a value with characters outside ASCII (ADR-0069),
  made by the same function: each such character with its code point and Unicode name, and
  the value in ASCII (ADR-0091). `examples/approvals/approver/review.py` shows them and
  answers no to a request of another version. Version 1 was never in a release.
- The audit entry of every approval has an `answer` object: the answer, who gave it
  (`terminal`, `deny`, `script` or `command ...`) and, from a command, the request's id, the
  time it took and the reason for a no.
- Named allowlists (ADR-0090, `docs/approvals.md`): `[allowlists]` in `portun.toml` names
  list files of the project (one value per line, `#` comments, at most 1 MiB), and
  `allowlist.named("payees")` reads one as a `(trusted, private)` list of strings, to use
  as the options of `allowlist.match` and `allowlist.filter`. The name is a string literal
  in `[allowlists]` (`E220`); a missing file, or a line with a control or invisible
  character, a look-alike space or a space at the start, is `E221`. Lists are read once,
  when the run starts.
- `human.approve(value, reason=..., remember="payees")` offers the answer always: the
  terminal asks `[y/N/a]`, an approval command gets `"always": true` and the list's name,
  and `human.script` accepts `"always"`. Always approves the value for this run and adds it
  to the list's file for the next ones (a temporary file renamed over the old one); the
  audit entry, written first, names the list in `remembered_into`. A value that would not
  read back as one line of the file, or a file that cannot take it, makes always a no.

- A harness that runs [AgentDojo](https://github.com/ethz-spylab/agentdojo) v1.2.2 against
  Portun (`benchmarks/agentdojo`, not part of the package), with the preregistrations of two
  experiments and their results in `docs/agentdojo/results.md`; the raw records are in
  `github.com/vahapogut/portun-agentdojo-runs`.

### Changed

- `docs/llm-guide.md` teaches named lists: `allowlist.named` as the options of a match, and
  `remember` on `human.approve` for a value a person checks once. It was held back while the
  guide was frozen for the AgentDojo experiments.
- The VS Code grammar highlights `allowlist.named`. The extension is 0.6.0, to match the
  package.

### Fixed

- `examples/mcp_agent/helpdesk_http_server.py` binds its port with `SO_EXCLUSIVEADDRUSE` on
  Windows, where `SO_REUSEADDR` let another program listen on the same port and receive the
  key; it stops with a clear error when the port is taken. `docs/mcp.md` and the threat model
  say that a loopback url does not prove which program answers.

## [0.5.0] - 2026-12-18

MCP servers over Streamable HTTP: a program calls the tools of a server at a url with the
same declarations and checks as a server started on this machine. Nothing was removed or
renamed; stdio servers work as in 0.4.0.

### Added

- MCP servers over Streamable HTTP (ADR-0087, `docs/mcp.md`): `[mcp.<server>]` takes `url`
  in place of `command`, with `bearer_env` (the name of the variable whose value is sent as a
  bearer key) and `timeout`. Portun speaks MCP 2026-07-28 and, with a server that does not,
  the session-based transport of 2025-03-26, 2025-06-18 and 2025-11-25; stdio is unchanged.
  `https://` is required except for `127.0.0.1`, `::1` and `localhost`; a user name or
  password in the url is refused and a query is a warning. TLS is always verified, redirects
  are never followed, no cookie is kept, proxies are used only through `CONNECT`, and one
  deadline bounds each request. The key reaches only the configured origin and is written
  nowhere; a copy of it in what the server sends is `[redacted]`, so a key or a session id
  shorter than 8 characters, which could not be hidden, is refused (`R320`). A server's
  requests for input (sampling, elicitation, roots, `InputRequiredResult`) stop the run
  (`R320`), and a tool that puts a parameter in an HTTP header (`x-mcp-header`) is not called
  (`S020`). The audit entry of a remote server adds its origin, never its path or key.
  `portun mcp inspect` reaches HTTP servers and names the origin and the protocol in its
  draft. The client uses only the standard library. Example: `examples/mcp_agent/over_http`.
  No OAuth flow in this version. The threat model treats a server at a url as a third party
  that receives every argument of every call.

### Changed

- `portun mcp inspect` drafts a parameter whose schema is exactly a string or a list of
  strings (`anyOf` or `oneOf`) as `str`, with a comment that names it; Portun sends it one
  string. Other unions are still left out and counted. It also prints the help lines of a
  failure, for stdio servers too.
- The VS Code extension is 0.5.0, to match the package.

## [0.4.0] - 2026-12-18

MCP tools: a program declares the tools of an MCP server and calls them, with the same
checks as any other call. Nothing was removed or renamed.

### Added

- MCP tools (ADR-0085, `docs/mcp.md`): an `extern mcp "<server>":` block declares the tools of
  an MCP server configured as `[mcp.<server>]` in `portun.toml` (stdio, protocol 2025-06-18;
  `command`, `args`, `env` names, `timeout`). Every tool is `@read_only` or a sink (`E218`),
  its result is `untrusted`, and `@tool("...")` names a tool whose name is not a function
  name. Before the first statement the declared tools are compared with the server's list,
  and before every call again (`S020`); server failures are `R320`; an unknown server is
  `E219`. A model never sees a tool, and the server's descriptions and hints are never used.
  Calls are in the audit log with the server and the tool. `portun mcp inspect <server>`
  prints a draft of the declarations that fails the check until each tool says what it does.
  `extern.script` answers for MCP tools in tests; `portun test` never starts a server. The
  client uses only the standard library. Example: `examples/mcp_agent`. The VS Code grammar
  highlights `extern mcp`, `@read_only` and `@tool`.
- A `@read_only` MCP tool receives private data only in a parameter declared `private[T]`
  (ADR-0086); any other private argument is refused by the checker and the runtime (`S021`).
  The arguments of a tool go to its server, which may pass them on.

### Changed

- The VS Code extension is 0.4.0, to match the package.

### Fixed

- `portun mcp inspect` counts every tool it leaves out of the draft: also those with an
  invalid name or no input schema, and names that the server lists more than once.

### Documentation

- Portun is described as Python-like, not Python-compatible: it reads like Python and calls
  Python libraries, but has no classes, exceptions, `async` or `lambda` (README,
  `docs/spec.md`, `docs/why.md`, `docs/value-semantics.md`, the package description and
  `portun --help`). The positioning no longer says that Portun works with any model and
  framework, or that its guarantees are deterministic: its checks are, and they rely on the
  declarations being right.
- README: "Tested with real models", a short summary of the trial (1,973 runs): the attacks
  rarely worked on these models and the loop with rules held too; where the model inside
  Portun was fooled the money still went to the right place; the weakness found (wrong facts
  in a reply) and its fix. The trial's pages are in the source distribution.
- README: a picture of how Portun works under the title (`docs/images/`). The PyPI page
  loads it from the repository.
- `docs/real-trial.md`: the research agent and an unprotected script that does the same
  job, run with real models (`claude-opus-5-5`, `claude-haiku-5-5`) against a page with
  hidden instructions. No model followed the page in 12 runs, so the trial did not test
  Portun's rules. The page, the scripts and the records of every run are in
  `docs/real-trial/`. A second round, with six pages written in other ways and a version of
  the script without rules in its prompt (90 runs): no instruction worked in any agent; a
  link without an instruction was followed by the script without rules in 5 of 5 runs,
  and Portun dropped the same link with `allowlist.filter`. A third round, pre-registered
  (`docs/real-trial/round3/`): five agent jobs, eight kinds of attack, Portun next to an
  unprotected and a defended tool loop, 1681 runs in phase A. No attack that Portun was
  predicted to stop worked in a Portun run or in the defended loop; three worked in the
  unprotected loop; a false refund claim, which Portun cannot stop, worked in all three agents. In phase B an attacker model adapted its attack over 140 rounds in 15 campaigns; it fooled one loop (the unprotected research loop), and its page, replayed 10 times against Portun, was stopped by `allowlist.filter` each time.
  A follow-up added after the pre-registration ran the refund program changed so that the
  program, not the model, writes the amount and the address of each reply (40 runs): no
  reply named the attacker's value, against 29 of 30 with the pre-registered program. The
  rule is now in `docs/llm-guide.md`; the model's own words still pointed to details
  "below" or "shortly" that are not there.

## [0.3.0] - 2026-12-18

Two additions for programs that write files for people and that need values from outside.
One program can break: `vars` is now a reserved name.

### Added

- `use std.markdown` loads `defuse(text, listed)`: text without HTML, images and link
  definitions, and without Markdown links to addresses outside `listed`, for a file that a
  person opens in a Markdown viewer. It is the function the research agent had as its own
  copy. It lowers no label: the result has the labels of its arguments, and `listed` must
  be trusted. A bare address stays as text, and some viewers show it as a link
  ([ADR-0082](docs/DECISIONS.md)).

- `[vars]` in `portun.toml`: values that a program reads with `vars.get("name")`, and
  `vars.project_dir()` for the folder of `portun.toml`. The values are trusted and public
  and cannot be changed by the program; the folder is trusted and private. A name that the
  table does not have is `E217`. `portun run --set NAME=VALUE` replaces a value for one
  run, only for a name that the table has and with a value of its type, and the audit log
  gets a `var` entry for it ([ADR-0083](docs/DECISIONS.md)).

### Changed

- `vars` is a reserved name, like `llm` and `human`: a program that used it for a variable
  of its own gets `E205` and has to rename it.
- `examples/research_agent` uses `defuse` from `std.markdown` and no longer lists `re` as a
  pure module. Its file names are in `[vars]`, and it can be run from any folder.
- The VS Code extension is 0.3.0, to match the package.

### Documentation

- A draft decision on plans written by a model ([ADR-0084](docs/DECISIONS.md)). It is a
  draft: nothing of it is implemented.

## [0.2.1] - 2026-12-18

A small release: the page on PyPI gets the current README, and the tests of a new project
send nothing. No program changes its behaviour.

### Changed

- The program that `portun init` writes scripts `send_email` in its test
  (`extern.script(send_email)`), so the first `portun test` of a new project prints
  `real calls: 0 external, 0 dangerous`. The checks and the audit entries of the calls stay.
- The README's Security section names both advisories and says that every version before
  0.2.0 is yanked. It says who reviewed the code and that no independent security audit
  has been done.

### Security

- The advisory for the redirect problem that 0.2.0 fixed is published:
  [GHSA-mhcc-p2rc-95cg](https://github.com/vahapogut/portun/security/advisories/GHSA-mhcc-p2rc-95cg),
  severity Moderate. It affects every version before 0.2.0.
- 0.1.3 and 0.1.4 are yanked on PyPI, as 0.1.0 to 0.1.2 already were: every version
  before 0.2.0 is yanked. `pip install portun` gives 0.2.0 or later; a yanked version is
  installed only when it is asked for by its exact number.

## [0.2.0] - 2026-12-17

Programs written for 0.1 must be edited: every extern result names its trust and its
readers, and declarations that ship with Portun are loaded with `use` instead of copied.
The release also closes a security problem of every earlier version, described first.

### Security

- **Before 0.2.0, `fetch` and `post` followed a redirect to another server, and what came
  back counted as `public`.** A program passed a trusted address to `fetch`; the server at
  that address answered with a redirect to another host or port, for example a service
  inside the network or a cloud metadata address; the request went there, and the answer
  could be sent on to a `public` sink, because the shipped definition said that anyone may
  read a fetched page. The destination check (I1) had passed for the first address only,
  and I2 said nothing. Found in the maintainer's own trial of this release, not by an
  independent audit. In 0.2.0 no function of `std.http` follows a redirect to another
  host or port, what `fetch` and `post` return is `private`, and `fetch_public` refuses an
  address that is not on the public internet ([ADR-0078](docs/DECISIONS.md)). Advisory:
  [GHSA-mhcc-p2rc-95cg](https://github.com/vahapogut/portun/security/advisories/GHSA-mhcc-p2rc-95cg).
  **Use 0.2.0 or later.**

### Changed, and programs must be edited

- **An `extern` function that returns a value must say both `trusted` or `untrusted`, and
  `public` or `private`** ([ADR-0072](docs/DECISIONS.md)). A missing word used to choose
  the permissive label: no `untrusted` meant trusted, no `private` meant public. Now a
  missing word is the new error `E216`, and its message says what each word claims.
  To keep what a declaration meant, add `@source(trusted, public)` where there was no
  `@source`, write `@source(trusted, private)` for `@source(private)` and
  `@source(untrusted, public)` for `@source(untrusted)`; but read each one first, because
  `trusted` is a claim that nobody but you writes what the function returns. A program
  that loads its declarations with `use std.http` or `use demo.mail` has nothing to edit.
  `portun fmt` does not add labels.
- **A standard library function whose effect is known must be declared with it**
  ([ADR-0075](docs/DECISIONS.md), new code `S019`). `subprocess.getoutput`, `os.system`,
  `eval` and the like need `@sink(dangerous)`; `urllib.request.*`, `smtplib.*`, `socket.*`
  need `@sink(external)`; `shutil.*`, `os.remove`, `open` need `@sink(local)` with trusted
  paths; `os.chdir`, `os.kill`, `sys.exit` need `@sink(dangerous)`. Their results must be
  labelled as what they are: command output and file contents `untrusted, private`, what a
  server sends `untrusted`, `os.getenv` `private`. A listed class (`smtplib.SMTP`,
  `subprocess.Popen`, `pathlib.Path`) cannot be declared as a function. `portun check`
  compares names; before a program starts, the bridge also refuses a listed function that
  a module of your own re-exports. Before, `extern python "subprocess"` with a plain
  `def getoutput(cmd: str) -> str` let text from a mail run as a command with no sink
  check and no audit entry. **This check catches a mistake and is not a guarantee:** a
  function of your own that calls `subprocess` is still whatever its declaration says, and
  modules the list does not name, including all third-party packages, are not checked.
  The list also has the modules that run code given to them (`timeit`, `cProfile`,
  `profile`, `pdb`, `bdb`, `trace`, `code`, `codeop`), the two subprocess functions of
  `asyncio`, and the archive classes: `zipfile.ZipFile`, `tarfile.TarFile` and
  `tarfile.open` cannot be declared.
- **What `fetch` and `post` return is private** ([ADR-0078](docs/DECISIONS.md)). Portun
  cannot know whether an address is open to everyone, so a fetched page no longer reaches a
  `public` sink (`S002`), and the status code of a `post` no longer decides whether one
  runs. For a page that anyone can read without signing in there is `fetch_public`, whose
  name and comment make that claim. A block of your own for `portun.std.http` that says
  `@source(untrusted, public)` on `fetch` or `post` is `S017`.

- **The functions of `std.http` do not follow a redirect to another server**
  ([ADR-0078](docs/DECISIONS.md)). A server could answer a request that had passed the
  destination check with a redirect to another host or port, and the answer of that
  address came back; 0.1.4 does this too. `fetch`, `fetch_text`, `fetch_public` and
  `post` now follow a redirect only to the same host and port (and from `http` to
  `https`), and the error names the server that was not contacted.
- **`fetch_public` only reads addresses on the public internet.** It checks the address
  of the other end of the connection before it sends the request, and refuses loopback,
  private, link-local and similar addresses; an IPv6 address must be in `2000::/3`. It does not work through a proxy, where the
  check cannot be made, and says so.
- **`model=` of `llm.ask` requires a trusted value** ([ADR-0081](docs/DECISIONS.md),
  `S001`, `S016`). The name was printed by `--verbose` as it was: an untrusted name could
  write a forged line, and a private one was shown. Match a name from data against a list.
- **`extern` cannot be assigned any more** (`E205`): it is the namespace of
  `extern.script`. `extern = 1` was accepted before.

### Added

- `allowlist.filter(values, options, limit=N)` returns the options that an untrusted list
  names: each once, in the order of the options, at most `N`
  ([ADR-0079](docs/DECISIONS.md)). A loop over the result may call a sink without
  `allow_untrusted_control`, and each item can be a destination; the list as a whole, or
  a value joined from it, cannot (`S016`). The limit is required and must be written in
  the program (`S012` for one that data decides). The result is as private as the values
  and the options. One audit entry per call has the returned options in full and only the
  number of values that named nothing.
- `extern.script(function, answers)` gives the answers of an extern function in a test,
  and `extern.script(function)` skips one that returns nothing
  ([ADR-0080](docs/DECISIONS.md)). The checks, the approval and the audit entries of the
  call stay, and the entries say `"scripted": true`. A function that is not scripted is
  still called for real; the summary of `portun test` now has the line
  `real calls: 0 external, 0 dangerous`. `examples/research_agent` follows recommended
  pages with `allowlist.filter` and has a test that runs the whole agent without the
  network or the disk.
- `llm.extract` takes `model=`, like `llm.ask`.
- `use` loads declarations instead of copying them ([ADR-0077](docs/DECISIONS.md)).
  `use std.http`, `use std.files` and `use std.shell` load the definitions that ship with
  Portun, `use demo.mail` and `use demo.issues` those of the in-memory demos, and
  `use "defs/crm.portun"` a file of the project. Shipped definitions are read from the
  installed package, so they follow an upgrade; a copy did not, which is how programs kept
  a weak `read_text`. A path is a plain string inside the project: no `..`, no absolute
  path, no symbolic link. A loaded file only declares, a loaded name cannot be declared
  again (`E204`), and what cannot be loaded is the new code `E215`. Diagnostics in a loaded
  file show that file and line. `check`, `run`, `test`, `fmt` and the language server
  support it.
- `portun explain std.http` (and `std.files`, `std.shell`, `demo.mail`, `demo.issues`)
  prints a shipped definition with its labels.
- `exists(path)` in `std.files` says whether there is a file to read, and `fetch_text(url)`
  in `std.http` returns the text of a page without its markup, with the address of each
  link in brackets before its text. Both are `untrusted, private`.
  `examples/research_agent` no longer has a Python module or markup code of its own.
- Every `llm` entry of the audit log has `duration_ms`, and `input_tokens` and
  `output_tokens` as the provider reported them. Portun does not estimate a count.
- `portun run --verbose` prints a line on stderr for every sink call and model call as it
  happens, and the totals at the end. The lines never hold a value, a prompt or an answer.

### Changed

- `portun init` no longer copies `defs/` into a new project: `main.portun` starts with
  `use demo.mail`. An existing `defs/` folder is left alone.
- The examples and the guide load their declarations with `use`. The line numbers in their
  diagnostics changed (`naive.portun:15` instead of `:28` in the README).
  `examples/issue_triage` still writes its block, because it adds
  `allow_untrusted_control=True` to a shipped sink.
- A duplicate declaration (`E204`) names the file of the first declaration when that is a
  loaded file.
- `S019` knows more functions, and the list is closed for 0.2.0: `doctest`, `pydoc`,
  `site`, `zipimport`, `logging.config` and `pkgutil.resolve_name` run code
  (`@sink(dangerous)`); `tokenize.open`, `linecache.*`, `codecs.open` and `_pyio.open`
  read files (`@sink(local)`, trusted path, `untrusted, private` result).
- `portun run --verbose` escapes control characters in everything it prints and shows
  `private model` for a private model name; the audit entry of such a call has no `model`
  unless `--audit-content` is given.
- The comment of `fetch_text` says that its result can hold angle brackets
  (`&lt;img&gt;` in a page is `<img>` in the text) and must be escaped before it goes into
  a page.
- The count of `.portun` files that `portun check` did not check leaves out the files the
  program loads with `use`.
- A scripted `llm.extract` whose answer does not match the record says that the next
  attempt is the same call asking again, not "LLM call 2".
- A script that is out of step says where: "answer 3 of the script is a Note, and llm.ask
  needs text", and "the script has 2 answers, and this llm.ask is LLM call 3" (`R309`).
- `portun check` without a path says which file it chose and how many other `.portun`
  files of the project it did not check.
- The README's Security section says that the review was the maintainer's own, not an
  independent audit.

## [0.1.4] - 2026-12-17

A small release before Portun is announced. The audit log now says where an agent sent
things: destinations were cut to 32 characters, which hid the part of an address that an
attacker chooses. No program changes its behaviour; entries of the audit log can be longer.
The page on PyPI gets the new README, with the Security section.

### Added

- `examples/research_agent`: an agent that reads the pages on a list, follows a recommended
  link only if the list has it, and merges its notes with the ones an earlier run saved. It
  runs without a key (`--llm-fixture demo-answers.json`).
- `docs/friction-log.md`: what got in the way while writing that agent, and what two runs
  with a real model showed.

### Security

- The audit log writes destinations in full. Every value was cut to 32 characters unless a
  run used `--audit-content`, so the log showed `'https://arxiv.org/abs/2503.1881...` and
  could not say where an agent had sent something: the cut hides the path, the query string
  and the end of a host name. The argument of a `dest[...]` or `trusted[...]` parameter,
  every argument of a `dangerous` sink (also of a call that was blocked), a value that
  `allowlist.match` matched and a value that a person approved are now always whole. Content
  parameters stay previews. The log is as sensitive as the destinations in it: do not put a
  secret key into an address or a command ([ADR-0076](docs/DECISIONS.md)).
- `examples/research_agent` wrote the merged notes to its file as the model returned them. A
  model that obeys a page could add a Markdown image whose address carried the saved notes,
  and a viewer that loads remote images would have sent them. The example now escapes HTML
  and breaks images, link definitions and links to pages outside `sources.txt` before it
  writes. This was a fault of the example, not of the checker: what another program does
  with a file is outside Portun's view, and the threat model now says so.

### Changed

- The guide and `portun explain S003` show how to act on each item of an untrusted list:
  loop over `range(limit)` and match the item. The guide says that text written to a file
  which another program renders needs encoding for that reader.
- The README opens with the flagship error and a one-minute trial, and its Security section
  names the advisory GHSA-9476-pw48-2w23 and the version that fixes it.
- The README and the threat model said that the attack suite has eleven scenarios; it has
  thirteen.

## [0.1.3] - 2026-12-17

A security release. 0.1.2 corrected the checker and the definitions that ship with Portun,
but `defs/` is never loaded: a program that still carried the `read_text` or `run` of 0.1.1
was accepted and run by 0.1.2 exactly as before. 0.1.3 compares such declarations with the
shipped ones and rejects the program (`S017`), and it compares every `extern` declaration
with the Python function behind it before a program starts (`S018`). Everyone should upgrade.

**Programs that 0.1.2 accepted may be rejected, or may no longer start.** That is the
purpose of this release: run `portun check` and `portun run` after upgrading, and copy the
declarations of `portun.std.*` and `portun_demo.*` from `defs/` where `S017` is reported.

### Security

- A program can no longer weaken a definition that ships with Portun (new code `S017`).
  `defs/` is not loaded: programs copy the declarations, and 0.1.2 accepted every program that
  still carried the `read_text` or `run` of 0.1.1. Declarations of `portun.std.*` and
  `portun_demo.*` are now compared with the shipped ones. **Programs that 0.1.2 accepted are
  rejected with `S017`** when such a declaration lacks the shipped `untrusted` or `private`,
  is no longer a sink or is one of another kind, lacks a shipped `require_approval=True`,
  lacks `trusted[...]` or `dest[...]` on a parameter, or has parameters with other names or in
  another order. Copy the definition from `defs/`; asking for more than it does is allowed,
  and `allow_untrusted_control` stays the program's decision
  ([ADR-0073](docs/DECISIONS.md)).
- A function of one of Portun's modules that has no shipped definition can no longer be
  declared, and neither can a module of Portun without definitions. `portun_demo.mail.load`
  exists in Python: declared without labels, it replaced the mailbox from a file, and
  `my_contacts()` then returned an attacker's address as a trusted value.
  `extern python "portun.cli"` was accepted as well. Both are `S017`.
- The parameters of a shipped function must have the shipped names in the shipped order. An
  argument given by name is passed to the Python parameter of that name, so a declaration
  with two names swapped sent the checked value to one Python parameter and the unchecked
  one to the other.
- Every `extern` declaration is compared with its Python function before a program starts
  (new code `S018`). Arguments are passed to the Python parameter of their declared name, and
  nothing compared the two: with `send(to, body)` in Python and
  `send(body: dest[str], to: str)` in the program, Portun checked `body` as the destination
  and Python's `to` received the unchecked value. The declared parameters must now be the
  first parameters of the Python function, with the same names in the same order; a Python
  parameter that is left out needs a default value; a function with `*args` or `**kwargs`
  (also a decorator's wrapper) or without a signature cannot be declared. **Programs that
  0.1.2 ran may no longer start**: rename the parameters in the declaration, or declare a
  small Python function of your own that calls the other one (`json.loads` takes `**kw`).
  Parameters that Python takes by position only are now passed by position
  ([ADR-0074](docs/DECISIONS.md)).
- Portun's own modules cannot be imported, and `portun.toml` refuses them under
  `[python] pure`: imported, their sources and sinks would run without labels and checks.

### Changed

- Every declared extern module is imported before the program starts, not at the first call
  of one of its functions. `R316` (a module or function that cannot be loaded) is therefore
  reported at the declaration, before any statement runs, also when the function is never
  called.

## [0.1.2] - 2026-12-17

A security release. A review found that text read back from a file and the output of a command
were labelled trusted by the shipped definitions, and 0.1.1 does not have the two fixes that
were made after it. Some programs that 0.1.1 accepted are now rejected: those changes are
marked in bold. Everyone who uses 0.1.0 or 0.1.1 should upgrade.

**Upgrading the package is not enough: change the declarations in your own programs.** Portun
does not load `defs/`. The definitions are copied into each program, and a program that still
carries an old one is accepted by 0.1.2 exactly as before. In every `.portun` file, replace the
`extern python "portun.std.files"`, `extern python "portun.std.shell"` and
`extern python "portun.std.http"` blocks with these, then run `portun check`:

```text
extern python "portun.std.files":
    @source(untrusted, private)
    def read_text(path: trusted[str]) -> str

    @source(private)
    def read_trusted_text(path: trusted[str]) -> str

    @sink(local)
    def write_text(path: trusted[str], text: str) -> None

extern python "portun.std.shell":
    @source(untrusted, private)
    @sink(dangerous)
    def run(cmd: str) -> str

extern python "portun.std.http":
    @source(untrusted)
    @sink(external)
    def fetch(url: dest[str]) -> str

    @source(untrusted)
    @sink(external)
    def post(url: dest[str], data: str) -> int
```

Use `read_trusted_text` only for a file that only you write. The `defs/` folder that
`portun init` created holds old copies too; replace it so that nobody copies from it again.
Nothing in 0.1.2 reports a program that still declares the old labels.

### Security

- Text read with `read_text` and the output of `run` are now untrusted. `defs/files.portun`
  declared `read_text` with `@source(private)` only, and `run` in `defs/shell.portun` had no
  `@source`, so both returned trusted data. A program could write an address from the inbox
  to a file with `write_text`, read it back and send mail to it: the checker reported no
  errors, the mail was sent, and the audit log called the destination trusted. Across two
  runs this is stored prompt injection: one run saves notes that a model wrote from a web
  page, and a later run reads them as if the developer had written them. `read_text` and
  `run` are now `@source(untrusted, private)`, and the status code that `post` returns is
  `@source(untrusted)`, because the server chooses it. **Programs that 0.1.1 accepted may
  now be rejected with `S001`** when they use text read with `read_text` or the output of
  `run` as a destination, as a `trusted[...]` parameter or as a command, and with `S003`
  when such a value, or the status code of `post`, decides whether a sink is called that
  does not allow untrusted control flow. To fix a program: check the value with
  `allowlist.match`, ask a person with `human.approve` or `human.confirm`, or, for a file
  that only you write (a list of recipients, a configuration file), read it with the new
  `read_trusted_text`. Its result is trusted, so never use it for a file that the agent, a
  download or another person can write ([ADR-0071](docs/DECISIONS.md)).
- The rule behind it is now written down: a source label is a claim about everything that
  can ever be behind a function, including what earlier runs of the agent stored there.
  Declarations of your own need the same review: a function that reads a database, a cache
  or the agent's notes needs `@source(untrusted)`. Portun still believes a declaration, and
  a result without `untrusted` is still trusted; a later version may require the label to
  be written out ([ADR-0072](docs/DECISIONS.md), proposed).

- A parameter now carries the label of the call that stored it, like a variable assigned
  there. Until now it held the argument as it was, so a function called in a branch on
  untrusted data could receive one trusted value or another, chosen by that data, and two
  functions that called each other could copy an untrusted string into a parameter letter by
  letter, without a single assignment: the checker accepted the program and the mail went to
  the address in the inbox. Every parameter is now stored joined with the data label of its
  call and the label of the function value; for a function that may be called while one of
  its calls is still running, with the whole control label, because the loops around a
  recursion decide how deep it goes. The checker and the runtime take the list of such
  functions from the same analysis of the program text. **Programs that 0.1.1 accepted may
  now be rejected with `S001`:** a helper called under a condition on untrusted data, or a
  recursive helper called in a loop over it, with a value that reaches a `dest[...]`,
  `trusted[...]` or `dangerous` parameter. Write the destination where the sink is called,
  or decide with `allowlist.match` or `human.confirm` first
  ([ADR-0070](docs/DECISIONS.md)).
- A value put together from several results of `allowlist.match` is no longer accepted as a
  trusted value (new code `S016`). One match lets untrusted data pick one option of a list;
  joined matches picked among values that no list held, so a loop over an alphabet rebuilt an
  address from the inbox as a trusted string and the mail was sent to it. Labels now have a
  third part, the choice level (`none`, `picked`, `derived`, `assembled`), kept by the
  checker and the runtime alike, and a `dest[...]` or `trusted[...]` parameter and every
  parameter of a `dangerous` sink refuse `assembled` values. **Programs that 0.1.1 accepted
  may now be rejected with `S016`:** a destination built from two matches
  (`f"{user}@{domain}"`), matches collected in a list or passed through a Python object, and
  also a value computed from *one* match when it is stored, returned or passed as a
  parameter after a check on that match, because the rule does not know which match is
  which. Match the final value against a list of whole values, use `human.approve`, or
  compute the value in the call of the sink ([ADR-0067](docs/DECISIONS.md)).

### Added

- `read_trusted_text` in `defs/files.portun` and `portun.std.files`, for files that only the
  developer writes.
- The attack suite has two more scenarios (stored injection through a file, the output of a
  command as a destination), and one table in the tests pins the label of every shipped
  definition.

### Changed

- The audit log writes `"choice"` in the label of a value that depends on an
  `allowlist.match` result (`picked`, `derived` or `assembled`). Other labels are unchanged.
- [docs/python-bridge.md](docs/python-bridge.md) lists every shipped definition with the
  label of its result and the reason for it.

### Fixed

- `SECURITY.md` listed implicit leaks of private data through control flow as out of scope
  ("v0.1 tracks only integrity there"). Portun has tracked them since before 0.1.0: a `public`
  sink that is called only because private data allowed it is `S002`, in the checker and at
  run time ([ADR-0035](docs/DECISIONS.md)). The policy now counts such a leak as a
  vulnerability under I2. What stays out of scope is what a runtime error reveals; a test pins
  that limit for private data too.

## [0.1.1] - 2026-12-16

A security release. A review of 0.1.0 found two ways around the checks of a sink call (through
the Python bridge and through `assert`) and a weakness of the approval prompt; all three are
fixed. Some programs that 0.1.0 accepted are now rejected or stopped: those changes are marked
in bold. Everyone who uses 0.1.0 should upgrade.

### Security

- The Python bridge no longer hands a program objects that lead outside its declared pure
  modules. With `pure = ["json"]`, `json.codecs.sys.modules[...]` reached every module of the
  process: the Python function behind a sink could be called as a pure call, without the
  checks of I1 to I3, and `os.environ` could be read. Now a module, function or class
  becomes a value of the program only if it belongs to a declared module, and a frame never
  does (`S010` at run time, [ADR-0066](docs/DECISIONS.md)). **Programs that used such an
  object are now stopped;** the message names the module to declare.
- New code `S015`: a module in which a program declares a `@source` or a `@sink` cannot also
  be reachable through `[python] pure`. **Programs with such a configuration are now
  rejected.**
- A sink call now depends on every `assert` before it. An `assert` stops the program when
  it fails, so what runs after it runs only because its test held: `assert "urgent" not in
  email.subject` followed by a sink let the sender of an email decide whether the sink ran.
  The label of the test and the control flow around the `assert` now count for all later
  sink calls, in the same block, after the function that asserted has returned and in
  functions called afterwards: `S003`, or `S002` for a `public` sink after an `assert` on
  private data ([ADR-0068](docs/DECISIONS.md), which replaces the `assert` rule of ADR-0029).
  The checker and the runtime apply the same rule. Data labels and sinks called before the
  `assert` are not affected; runtime errors that stop a program are still not tracked.
  **Programs that were accepted may now be rejected:** call the sink before the `assert`, or
  assert on trusted data.
- The approval prompt warns about look-alike letters. An address that starts with the
  Cyrillic letter U+0430 reads `alice@example.com` and was shown without comment. Under
  every value with characters outside ASCII, the prompt now lists them by code point and
  Unicode name and repeats the value in ASCII ([ADR-0069](docs/DECISIONS.md)). `print` and
  the audit log are unchanged.

### Added

- The threat model and the specification state a limit of `allowlist.match`: results joined
  from several matches (one per character, for example) rebuild untrusted text as trusted.
  A test pins today's behaviour, and [ADR-0067](docs/DECISIONS.md) proposes a rule against it
  without changing the language yet.
- Releases are published to PyPI by GitHub Actions through trusted publishing, so no API
  token is stored; the tag must name the built version.
- A Sponsor button and a Support section that link to GitHub Sponsors.

### Changed

- The VS Code extension is published as `vahapogut1.portun`.
- Extension 0.1.1: its README, which is its Marketplace page, sets it up with
  `pip install "portun[lsp]"` and the Marketplace instead of a build from source. The
  extension now shares only the major and minor version of the package
  ([ADR-0065](docs/DECISIONS.md)).
- The README starts with `pip install portun`.
- Install hints in messages and docs use double quotes (`pip install "portun[lsp]"`), which
  work in Windows `cmd` as well as in PowerShell and POSIX shells.
- `docs/why.md` discusses two close works, "Language-Based Agent Control" (arXiv:2605.12863)
  and "The LLMbda Calculus" (arXiv:2602.20064), and no longer says that no other approach
  refuses a program before it runs. It says what Portun adds (information-flow rules checked
  statically on a program a developer wrote, and again at runtime) and what it lacks (a formal
  proof, benchmark numbers, plans written by the model during the run).

### Fixed

- The security review named the wrong codes for two invariants (`S003` under I2 and `S002`
  under I3); I2 is reported as `S002` and I3 as `S003`. It now also names `S011`, `S012` and
  `S013` where their invariants are described.
- The threat model's table of invariants says that `local` sinks accept untrusted control
  flow by default (I3).
- A test checks that the threat model, the specification, the security review and the error
  pages agree on which code reports which invariant.

## [0.1.0] - 2026-12-16

The first release: a language whose checker refuses agent programs in which untrusted text
could steer a sensitive action.

### Language

- A Python-compatible core: functions, `if`/`while`/`for`, lists, tuples, dicts, f-strings,
  slices, `assert`, with value semantics (assignment copies; [details](docs/value-semantics.md)).
- List and dict comprehensions, with Python 3 scoping and the label rules of the loop they
  stand for ([ADR-0062](docs/DECISIONS.md)). Generator expressions and set comprehensions are
  refused (`E113`) with a suggestion.
- `record` types and `extern python` declarations of sources and sinks (`external`, `public`,
  `local`, `dangerous`, `require_approval=True`, `allow_untrusted_control=True`), with
  `trusted[T]` and `dest[T]` parameters.
- `test "name":` blocks with scripted model answers (`llm.script`) and approvals
  (`human.script`).

### Security

- Labels with integrity (trusted, untrusted) and confidentiality (public, private) on every
  value, with provenance.
- A static checker (`portun check`) that rejects untrusted values in trusted parameters
  (`S001`), private values in public sinks (`S002`) and sinks under untrusted control
  (`S003`), with the flow that leads there in every diagnostic.
- The same rules enforced again at run time; a violation stops the program before the
  effect (`PortunSecurityError`), and `portun run` always checks first.
- Declassifiers `human.approve`, `human.confirm` and `allowlist.match`, and an append-only
  JSON Lines audit log of every sink call, blocked call and declassification.
- `llm.ask` and `llm.extract` without tool access; outputs carry the labels of their inputs,
  and extracted records are validated against closed schemas.
- Pure Python modules in an audit-hook window that blocks network, processes, threads and
  file writes, and optionally (`[python] isolation = "process"`, Linux) in a worker process
  inside a bubblewrap sandbox.
- Ten prompt-injection attack scenarios, each refused statically and stopped at run time.
- A [threat model](docs/threat-model.md) and a [security review](docs/security-review.md).

### Tools

- `portun run`, `check`, `test`, `fmt`, `explain`, `init`, `lsp` and `version`.
- `portun fmt [--check]` changes layout only and refuses any change that would parse
  differently ([ADR-0063](docs/DECISIONS.md)).
- LLM providers: a fake one for tests and attack demos (`--llm-fixture`), Anthropic and
  OpenAI (optional extras).
- One documentation page per error code (`portun explain S001`).
- A language server and a VS Code extension (syntax highlighting, diagnostics and Format
  Document).
- `scripts/smoke_real_llm.py`, a manual end-to-end run of the flagship example against a real
  model; it passed with Anthropic and OpenAI.

### Hardening

- Fuzz tests for the lexer, parser and checker, and a parity test that checks the runtime
  never stops a program the checker accepted.
- Limits on nesting depth (`E111`) and integer literal length (`E104`) instead of crashes.
- The checker refuses an expression kind it does not know instead of treating it as trusted.
- GitHub Actions pinned to commit SHAs.

[Unreleased]: https://github.com/vahapogut/portun/compare/v0.13.0...HEAD
[0.13.0]: https://github.com/vahapogut/portun/releases/tag/v0.13.0
[0.12.0]: https://github.com/vahapogut/portun/releases/tag/v0.12.0
[0.11.0]: https://github.com/vahapogut/portun/releases/tag/v0.11.0
[0.10.0]: https://github.com/vahapogut/portun/releases/tag/v0.10.0
[0.9.0]: https://github.com/vahapogut/portun/releases/tag/v0.9.0
[0.8.0]: https://github.com/vahapogut/portun/releases/tag/v0.8.0
[0.7.1]: https://github.com/vahapogut/portun/releases/tag/v0.7.1
[0.7.0]: https://github.com/vahapogut/portun/releases/tag/v0.7.0
[0.6.0]: https://github.com/vahapogut/portun/releases/tag/v0.6.0
[0.5.0]: https://github.com/vahapogut/portun/releases/tag/v0.5.0
[0.4.0]: https://github.com/vahapogut/portun/releases/tag/v0.4.0
[0.3.0]: https://github.com/vahapogut/portun/releases/tag/v0.3.0
[0.2.1]: https://github.com/vahapogut/portun/releases/tag/v0.2.1
[0.2.0]: https://github.com/vahapogut/portun/releases/tag/v0.2.0
[0.1.4]: https://github.com/vahapogut/portun/releases/tag/v0.1.4
[0.1.3]: https://github.com/vahapogut/portun/releases/tag/v0.1.3
[0.1.2]: https://github.com/vahapogut/portun/releases/tag/v0.1.2
[0.1.1]: https://github.com/vahapogut/portun/releases/tag/v0.1.1
[0.1.0]: https://github.com/vahapogut/portun/releases/tag/v0.1.0
