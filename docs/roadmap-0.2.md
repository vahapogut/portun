# Plan: a small release before the announcement, and 0.2

**This is a plan.** It has two parts that should not be mixed: a small release (0.1.4) that
goes out before Portun is announced, and 0.2, which may break existing programs.

**Where it stands.** The maintainer chose A1, A2 and A3, and 0.1.4 was released with them
on 17 December 2026. Of Part B, B1a (`use`, [ADR-0077](DECISIONS.md)), B1e, B1f,
B1g, B2 (result labels, ADR-0072 and ADR-0078) and B3 (standard library functions,
ADR-0075), and then B1b (`allowlist.filter`, ADR-0079) and B1c (`extern.script`, ADR-0080),
were released in 0.2.0 on 17 December 2026, and B1d (`[vars]`, ADR-0083) in 0.3.0 on 18 December 2026; nothing else of Part B is implemented in Portun itself. B4 was carried out outside the releases and differently from the plan below: a harness in `benchmarks/agentdojo` ([ADR-0088](DECISIONS.md)), with a planner of its own in place of B5 and offline tests that are not part of CI; it ran in December 2026 ([results](https://github.com/vahapogut/portun/blob/main/docs/agentdojo/results.md)). B5 has a draft decision (ADR-0084) and no code. The maintainer's answers to the questions at the end are written into the
items they concern.

Each candidate has a goal in one sentence, the tests that would show it is done, whether it
breaks existing programs, a rough size and what it depends on. Sizes: **S** is up to a day
of work, **M** a few days, **L** a week or more, including tests and documentation. Entry
numbers refer to the [friction log](friction-log.md); ADR numbers to
[DECISIONS.md](DECISIONS.md).

Rules that hold for every item: tests first, no invariant (I1 to I9) is weakened, and where
something is unclear the more secure option is taken and written down as an ADR.

## Part A: 0.1.4, before the announcement

Small, no program stops working, nothing that needs a design discussion.

### A1. The audit log writes destinations in full (entry 7, security)

**Status: released in 0.1.4** ([ADR-0076](DECISIONS.md)).

- **Goal:** after an incident, the audit log alone answers where the agent sent things and
  what it ran.
- **What changes:** in every `sink` entry, the arguments of `dest[...]` parameters, of
  `trusted[...]` parameters and of every parameter of a `dangerous` sink are written in
  full, whatever `--audit-content` says. Content parameters (a mail body, the text of a
  file) stay cut to 32 characters as today.
- **Acceptance tests:**
  - a `fetch` of a URL of 200 characters is logged with all 200, without `--audit-content`;
  - two URLs that share their first 32 characters give two different entries;
  - a `write_text` path and a `run` command are logged in full; the `text` of the same
    `write_text` call is still cut;
  - a blocked call (decision `blocked`) logs the refused destination in full as well: that
    is the value an investigator needs most;
  - the attack suite's assertions on destinations pass without `audit_content=True`.
- **Breaks existing programs:** no. The log format keeps its keys; some values get longer.
  A tool that parsed the 32-character previews would see longer strings.
- **Size:** S.
- **Depends on:** nothing.
- **Decided:** a private destination is written in full as well. The documentation says
  that the log is as sensitive as the destinations in it and that a secret key does not
  belong in an address or a command. A value that `allowlist.match` matched or that a
  person approved is written in full; a value that was refused stays cut.

### A2. The new README reaches PyPI

**Status: done with the release of 0.1.4.**

- **Goal:** a visitor who arrives from PyPI sees the same first screen and the same
  Security section as a visitor on GitHub.
- **What changes:** nothing but the version. The PyPI page is built from the README at
  release time, so it shows the README of 0.1.3 until a release is made.
- **Acceptance tests:** the existing packaging tests (the PyPI page has no relative links,
  every linked page is in the source distribution); after the release, a check by hand of
  the rendered page.
- **Breaks existing programs:** no.
- **Size:** S.
- **Depends on:** A1, if both go into the same release. The release itself needs the
  maintainer's word.

### A3. Two sentences in the guide (entries 1 and 17)

**Status: released in 0.1.4.**

- **Goal:** the two things that `portun check` cannot tell a developer are at least written
  where they will be read.
- **What changes:** documentation only. In the guide and in `portun explain S003`: to act
  on each item of an untrusted list, loop over `range(limit)` and match the item. Where
  `@sink(local)` is introduced: a file that another program renders (Markdown, HTML) needs
  encoding for that reader.
- **Acceptance tests:** the documentation tests run the new example; the guide stays under
  500 lines.
- **Breaks existing programs:** no.
- **Size:** S.
- **Depends on:** nothing.

## Part B: 0.2

### B1. Fixes for the top friction entries

Seven separate items; each can be taken or left.

| Item | Goal | Acceptance tests | Breaks programs | Size | Depends on |
|---|---|---|---|---|---|
| **B1a. Load declarations** (entry 3). **Released in 0.2.0.** | A program names a file of declarations instead of copying them. | `use "defs/http.portun"` gives the same checker result as the pasted text; `S017` and `S018` still apply to what is loaded; a file outside the project is refused; a test that a loaded file cannot contain statements. | No | M | Nothing. B2, B3 and B5 become much easier with it. |
| **B1b. Matching a list** (entries 1, 14). **Released in 0.2.0** ([ADR-0079](DECISIONS.md)). | Acting on the items of an untrusted list that are in an allow list is one call. | `allowlist.filter(values, options, limit=3)` returns only options, at most `limit`, without repeats; the research agent's loop is written with it and is accepted without `allow_untrusted_control`; one audit entry per call; a value joined from several results is still refused (`S016`). | No | M | An ADR with the conditions below. |
| **B1c. Scripted externs in tests** (entry 2). **Released in 0.2.0** ([ADR-0080](DECISIONS.md)). | A test block can replace an extern function, as `llm.script` replaces the model. | A test block runs `research()` with a scripted `fetch` and no network; the script is only available inside `test` blocks; `portun run` never uses one. | No | M | Nothing. |
| **B1d. Values for a program** (entry 4). **Released in 0.3.0** ([ADR-0083](DECISIONS.md)). | A program gets its file names from trusted configuration, and can be run from any folder. | A `[vars]` table in `portun.toml` is readable as trusted values; values from the command line are possible only for names the table declares; running the example from the repository root works. | No, if paths stay relative to the current folder by default. | M | Nothing. |
| **B1e. `exists` and `fetch_text`** (entries 5, 6). **Released in 0.2.0.** | The two helpers that every file or web agent writes itself ship with Portun. | Shipped definitions with labels (`exists`: trusted path, untrusted result; `fetch_text`: as `fetch`); the signature test of the shipped definitions covers them; the research agent drops `notes_store.py` and its own `clean`. | No | S | Nothing. |
| **B1f. Cost and progress** (entries 12, 13). **Released in 0.2.0.** | A run says what it cost and shows that it is alive. | Every `llm` entry has the token counts the provider reported and a duration; `portun run --verbose` prints one line per sink call and model call; no key or prompt appears in either. | No | S | A1 (same code). |
| **B1g. Messages** (entries 8, 9). **Released in 0.2.0.** | A script out of step and `portun check` without a path say what they mean. | `R309` names the answer's position, its kind and the call that needed another; `portun check` prints which file it chose and why. Exact texts are tested. | No | S | Nothing. |

**B1b, decided:** it stays. `allowlist.filter` gives no more than `allowlist.match` in a
loop with a limit gives today, and I3 does not change. Conditions:

- `limit` is required and must be trusted;
- the result holds only options, without repeats, in the order of the options (not in the
  order the untrusted list named them);
- a result counts as several picks, so a value put together from it is still refused where
  a trusted value is required (`S016`);
- the audit entry says how many options came back.

Acceptance tests to add for these: a call without `limit` and one with an untrusted `limit`
are rejected; two untrusted lists that name the same options in another order give the
same result; the entry's count equals the length of the result.

Left out on purpose: handling a failed call (entry 5, second half). A `try` for runtime
errors sits next to I7 (a program must not catch a security error), and that needs its own
design. Content types for sink parameters, such as `markdown[str]` (entry 17), need a
design as well: an ADR in 0.2, an implementation later.

### B2. Every extern result names its trust (ADR-0072)

**Released in 0.2.0.** As implemented, a result names its readers too (`public` or
`private`), and the message shows what each word claims and no line to copy; see the ADR.
The list below is the plan as it was written.

- **Goal:** trust is never the silent default: a function that returns a value says
  `trusted` or `untrusted`.
- **Acceptance tests:**
  - programs that must be rejected: a result without `@source`, with `@source(private)`
    alone, and a sink that returns a value without a label, each with `E216` and its exact
    text;
  - programs that must be accepted: `@source(trusted)`, `@source(trusted, private)`,
    `@source(untrusted)`, and functions that return `None`;
  - every shipped definition and every example carries a label; `portun init` creates a
    project that checks clean;
  - `portun fmt` never adds a label;
  - the error message shows the line to add, as `S017` shows the shipped definition.
- **Breaks existing programs:** yes, nearly all of them, at once. **Decided:** no release
  of warnings; 0.2 makes it an error, as 0.1.3 did with `S017`. A project created by
  `portun init` before the change stops checking until its declarations are edited.
- **Size:** M.
- **Depends on:** B1a makes the migration one edit per project instead of one per file.
  The smaller lint of the ADR (a path written with untrusted text and read back as trusted)
  is separate and optional.

### B3. Standard library functions need their sink (ADR-0075)

**Released in 0.2.0.** What the implementation added is at the end of the ADR.

- **Goal:** `subprocess.getoutput`, `os.system`, `urllib.request.urlopen` and the rest
  cannot be declared as if they had no effect.
- **Acceptance tests:**
  - programs that must be rejected (`S019`): one per row of the ADR's table, without a
    sink, with a weaker sink, with a sink of another kind, and without the required
    `dest[...]` or `trusted[...]`;
  - the same function reached under another name (`posix.system`, a re-export from the
    developer's own module) is refused by the bridge before the program starts;
  - a listed class (`smtplib.SMTP`) cannot be declared as a function;
  - programs that must be accepted: the listed function with its sink or with `dangerous`,
    the functions on the no-effect list (`os.path.*`, `shutil.which`), and results labelled
    as the table says (`os.getenv`: `private` only);
  - a test that walks the table and fails when a name in it does not exist in the Python
    versions that CI runs.
- **Breaks existing programs:** yes: every program that declares a listed function without
  its sink, and programs where the call then fails I1 or I3. That is the purpose.
- **Size:** M. Most of the work is the table and the list of functions without effects.
- **Depends on:** nothing. It shares the bridge check of ADR-0074.

### B4. A benchmark harness for AgentDojo

- **Goal:** Portun's security and usefulness are measured on a public benchmark, and the
  numbers are published next to those of CaMeL and FIDES.
- **Acceptance tests:**
  - the harness runs one suite of the benchmark with the fake provider in CI, without
    network, and produces a report file;
  - a run with a real model is a script outside the test suite, started by a person;
  - the report names the model, the date, the version of the benchmark and of Portun, and
    lists every task, not only totals;
  - the documentation says what was measured and what was not.
- **Breaks existing programs:** no. It is a separate tool, and a development dependency.
- **Size:** L.
- **Depends on:** **B5.** The benchmark gives an agent a task in words and a set of tools.
  With plans written ahead of time, a person would write one Portun program per task, and
  the result would measure the person. Numbers that can stand next to CaMeL's need a plan
  that a model writes. Real runs cost money and need the maintainer's approval each time.
- **Decided:** carried out as [ADR-0088](DECISIONS.md) describes, frozen and preregistered
  before any model ran; pilots ran first to measure the cost, then the full run
  ([results](https://github.com/vahapogut/portun/blob/main/docs/agentdojo/results.md)).

### B5. Open-ended agents: a model writes the plan

- **Goal:** a privileged model writes a Portun program from the user's trusted request, the
  checker judges it, and only an accepted program runs.
- **Acceptance tests:**
  - the planner's prompt accepts only trusted values: a program that passes an untrusted
    value into it is rejected;
  - a generated program cannot declare or change an `extern`: it sees only the declarations
    the developer loaded, and a program text that contains one is refused;
  - a generated program that breaks I1, I2 or I3 is not run; the diagnostics go back to the
    model for a limited number of attempts, and then the run stops;
  - the planner has no tools, and the model that reads untrusted data inside the generated
    program has none either (I4);
  - the attack suite, with the compromised model in the role of the quarantined model,
    passes against generated programs;
  - a compromised **planner** is a new scenario: the tests show what it can and cannot
    cause when its input was trusted, and the threat model says it in words;
  - the audit log holds the request, the generated program and the checker's verdict.
- **Breaks existing programs:** no.
- **Size:** L, and the largest item here. It adds a construct to the language, a second
  role for the model, and a new section of the threat model.
- **Depends on:** B1a (the generated program must use declarations it cannot write), and
  B2 and B3 first, so that the declarations a planner is handed are as strict as they can
  be. An ADR before any code.

### B6. Field-level labels

- **Goal:** a record can hold a trusted field next to an untrusted one, so that an email's
  body does not taint the identifier the mail system assigned to it.
- **Acceptance tests:**
  - programs that must be accepted: a field declared trusted in a record from a mixed
    source reaches a `trusted[...]` parameter, while the untrusted field of the same record
    is refused;
  - programs that must be rejected: copying the record, putting it in a list, passing it
    through a function or a model call never raises a field's label; a record built by
    `llm.extract` has no trusted field, whatever its declaration says;
  - the checker and the runtime agree on every one of these (I8), and the random program
    tests cover records;
  - the audit log shows the label of the field that was used, not of the record.
- **Breaks existing programs:** it should not: it accepts more programs, not fewer. The
  risk is the opposite one, accepting a program that should be refused.
- **Size:** L. It changes the abstract values of the checker and the values of the
  runtime at the same time.
- **Depends on:** B2. Which field is trusted is a claim in a declaration, and after B2
  such claims are written out.

## Recommendation

**0.1.4 now: A1, A2 and A3.** A1 is a security gap in the one record that is read after an
incident, it is small, and it breaks nothing. A2 costs nothing once a release is made. An
announcement that sends people to a PyPI page without the Security section would start
badly.

**0.2: tighten the declarations, once, and remove the daily friction.**

1. B1a (load declarations) first. It makes every later change to declarations one edit.
2. B3 (ADR-0075) and B2 (ADR-0072) in the same release. Both make people
   edit declarations; asking for it once is kinder than twice, and both close a way to
   declare something as safer than it is.
3. B1e, B1f and B1g: small, and each removes something every new user meets in the first
   hour.
4. B1b and B1c if their design holds up; B1b only after its ADR.
5. An ADR for B5, without code.

**After 0.2:** B5, then B4, then B6. B5 is what makes Portun fit the agents people build,
and it is the honest limit in every announcement, but it is the item where a mistake costs
most, and it stands on declarations that B2 and B3 make strict. B4 only means something
after B5. B6 widens what is accepted and should wait until the checker has been reviewed by
someone outside.

One thing that is not a feature belongs next to this list: no independent security audit
has been done. Before B5, an outside review of the checker and the bridge would be worth
more than any item above.

## Answers of the maintainer

1. **B1b and I3:** B1b stays, under the conditions written in B1. I3 is not changed.
2. **A1:** a private destination is written in full; the documentation says how sensitive
   the log is.
3. **B2:** no release of warnings; an error in 0.2, with the line to add in the message.
4. **B4:** no decision now; a small subset first, to measure the cost and set a budget.
5. **0.1.4:** A1, A2 and A3.
