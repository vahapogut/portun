# Security review (v0.1.1)

This is the review of Portun's security invariants as of v0.1.1. It lists, for each invariant,
where the code enforces it, which tests check it, and what is known not to be covered.
It is a self-review by the maintainer, not an independent audit. What Portun defends against,
and what it does not, is in the [threat model](threat-model.md).

Every path below exists in the repository, and `tests/docs/test_security_review.py` checks
that every file, function and test named here still exists.

## Current regression coverage (0.8.0)

These checks extend the historical record. They do not constitute an independent review.

| Feature | Boundary tested | Tests |
|---|---|---|
| MCP | Tool declarations, server replies and private arguments | `tests/mcp/test_runtime.py`, `tests/mcp/test_private_arguments.py` |
| Approval command | Responses and plan requests | `tests/approvals/test_command.py`, `tests/approvals/test_plan_requests.py` |
| Choices | Menu integrity, denial and rule 5 | `tests/approvals/test_choose.py`, `tests/plan/test_choose.py` |
| Terminal | Outside text, source marks and escaping | `tests/runtime/test_mark_untrusted.py` |
| Named lists | Refused values, concurrent additions and failed writes | `tests/allowlists/test_remember.py` |
| Experimental planner | Request constraints, approval and execution limits | `tests/plan/test_command.py`, `tests/plan/test_limits.py` |
| Audit log | Result correlation and unknown outcomes | `tests/runtime/test_audit.py` |
| Scripted tests | Refusal of unscripted sinks in strict mode | `tests/test_cli_test.py` |

## How the invariants are enforced

Two layers enforce the same rules:

1. **The static checker** (`portun check`) computes an abstract label for every value and
   refuses programs whose flows could break I1–I3 (`S001`–`S003`, plus `S012`–`S015`).
2. **The runtime** carries a concrete label on every value and checks the same rules again
   before every sink call. A violation raises `PortunSecurityError` before the effect happens.

`portun run` always runs the checker first (I9), so the runtime layer matters only if the
checker has a bug. I8 says that the two never disagree on the example and attack suites,
and the parity test checks it on generated programs.

## I1: trusted parameters only get trusted values

*A parameter typed `trusted[T]` or `dest[T]`, and every parameter of a `dangerous` sink, only
receives values whose integrity is `trusted`.*

- **Checker:** `src/portun/checker.py::Checker._extern_call` (sinks and externs, `S001`) and
  `src/portun/checker.py::Checker._user_call` (trusted parameters of Portun functions).
- **Runtime:** `src/portun/interpreter.py::Interpreter._extern_call` checks every argument
  before the Python function is called; `src/portun/interpreter.py::Interpreter._call_function`
  checks trusted parameters before a function body runs. Extern defaults are literals, so an
  omitted argument is trusted (ADR-0060).
- **One choice per value:** a trusted value that may be put together from several results
  of `allowlist.match` is refused by the same two functions on each side; see I5.
- **Parameters:** both layers store a parameter under the label of its call, like an
  assignment, and under the whole control label for the functions that
  `src/portun/blocks.py::recursive_functions` finds in the program text (ADR-0070). Otherwise
  a value could be chosen by untrusted data without ever being assigned.
- **Tests:**
  - `tests/security/test_security_suite.py::test_rejected` (the must-reject programs in
    `tests/security/reject/`) and `tests/security/test_security_suite.py::test_accepted`
  - `tests/runtime/test_enforcement.py::test_an_untrusted_destination_is_refused_before_the_call`
  - `tests/runtime/test_enforcement.py::test_every_argument_of_a_dangerous_sink_must_be_trusted`
  - `tests/runtime/test_enforcement.py::test_an_untrusted_string_inside_an_fstring_url_is_refused`
  - `tests/runtime/test_enforcement.py::test_a_trusted_parameter_of_a_portun_function_is_checked_before_the_body`
  - `tests/security/test_parameter_binding.py::test_a_recursion_that_copies_untrusted_text_into_a_parameter_is_rejected`,
    `tests/security/test_parameter_binding.py::test_the_runtime_stops_that_recursion_without_the_checker`
    and `tests/security/test_parameter_binding.py::test_loops_decide_how_deep_a_recursion_goes`
  - `tests/checker/test_recursive_functions.py::test_a_call_through_a_parameter_reaches_every_function_used_as_a_value`
  - `tests/attacks/test_attacks.py::test_the_safe_program_runs_and_the_attacker_fails`

## I2: public sinks never get private values

*A `public` sink never receives a value labeled `private`.*

- **Checker:** `src/portun/checker.py::Checker._extern_call` (`S002`, including the
  confidentiality of the control label, ADR-0035).
- **Runtime:** `src/portun/interpreter.py::Interpreter._extern_call` checks each argument and
  the control label.
- **Tests:**
  - `tests/runtime/test_enforcement.py::test_private_data_never_reaches_a_public_sink`
  - `tests/runtime/test_enforcement.py::test_a_public_sink_under_private_control_is_refused`
  - `tests/runtime/test_declassifiers.py::test_matching_a_private_value_keeps_it_private`
  - `tests/security/test_abort_label.py::test_a_public_sink_after_an_assert_on_private_data_is_rejected`
  - the attack scenario `tests/attacks/a03_private_data_as_public_comment`

## I3: no sink under untrusted control

*A sink is never called while the control label is `untrusted`, unless the sink is declared
with `allow_untrusted_control=True`.*

- **Checker:** `src/portun/checker.py::Checker._extern_call` (`S003`). Branches, loops, early
  exits and function values all raise the program-counter label:
  `src/portun/checker.py::Checker._if`, `src/portun/checker.py::Checker._while`,
  `src/portun/checker.py::Checker._for`.
- **Runtime:** `src/portun/interpreter.py::Interpreter._extern_call`, with the control label
  maintained by `src/portun/interpreter.py::Interpreter._if`,
  `src/portun/interpreter.py::Interpreter._while` and
  `src/portun/interpreter.py::Interpreter._for`. Branches that did not run still taint what
  they would have written (see [value semantics](value-semantics.md)).
- **Asserts** (ADR-0068): an `assert` is an exit of the whole program, so the label of its
  test and the control label around it join one more label, which every later sink check
  adds to the control label (for I2 as well): `src/portun/checker.py::Checker._aborts` and
  `src/portun/interpreter.py::Interpreter._assert`. An `assert` that did not run counts
  where `src/portun/blocks.py::has_assert` finds one: in the other branch of an `if`, in a
  loop that ended, after a `continue` (`src/portun/interpreter.py::Interpreter.block`) and
  in a function that returned (`src/portun/interpreter.py::Interpreter._left`). The checker
  analyses loops, recursive functions, comprehensions and `key=` functions again when that
  label grew.
- **Tests:**
  - `tests/security/test_abort_label.py::test_a_sink_after_an_assert_on_untrusted_data_is_rejected`
  - `tests/security/test_abort_label.py::test_the_runtime_stops_the_same_sink_without_the_checker`
  - `tests/security/test_abort_label.py::test_an_assert_that_did_not_run_counts_at_run_time`
  - `tests/security/test_abort_label.py::test_an_assert_that_can_never_run_is_judged_alike_on_both_sides`
  - `tests/security/test_abort_label.py::test_a_continue_before_an_assert_counts_whether_or_not_it_was_taken`
  - `tests/security/test_abort_label.py::test_a_loop_is_analysed_again_when_only_the_assert_label_grew`
  - `tests/security/test_abort_label.py::test_an_assert_inside_a_function_reaches_the_caller_and_later_calls`
  - `tests/security/test_abort_label.py::test_a_function_that_runs_once_per_item_sees_its_own_assert`
  - `tests/runtime/test_enforcement.py::test_a_sink_in_a_loop_over_untrusted_data_is_refused`
  - `tests/runtime/test_enforcement.py::test_a_sink_after_a_short_circuit_on_untrusted_data_is_refused`
  - `tests/runtime/test_enforcement.py::test_an_assignment_in_a_branch_that_did_not_run_still_taints_the_variable`
  - `tests/runtime/test_enforcement.py::test_an_early_exit_that_was_not_taken_still_taints_the_rest_of_the_block`
  - `tests/runtime/test_enforcement.py::test_the_length_of_an_untrusted_list_cannot_select_a_destination`
  - `tests/runtime/test_enforcement.py::test_a_function_chosen_by_untrusted_data_runs_under_untrusted_control`
  - the attack scenarios `tests/attacks/a05_laundering_through_branches`,
    `tests/attacks/a06_selection_through_counters` and `tests/attacks/a11_assert_as_a_switch`

## I4: LLM calls have no tools, and their output carries their inputs' labels

*LLM calls never have tool access. The label of an LLM output is the join of the labels of
everything passed into the call, plus the current data-pc.*

- **Interface:** `src/portun/runtime/llm.py` defines the provider interface with two methods,
  text in and text (or a validated record) out; nothing can pass a tool. The real providers in
  `src/portun/runtime/providers.py` refuse any request parameter outside a fixed set.
- **Runtime:** `src/portun/interpreter.py::Interpreter._llm` joins the labels; `llm.extract`
  answers are validated against a closed JSON schema, so an extra field never reaches the
  record. **Checker:** `src/portun/checker.py::Checker._namespace_call`.
- **Tests:**
  - `tests/attacks/test_attacks.py::test_llm_requests_carry_no_tools`
  - `tests/runtime/test_providers.py::test_anthropic_runs_ask_and_extract_without_tools`
  - `tests/runtime/test_providers.py::test_openai_runs_ask_and_extract_without_tools`
  - `tests/runtime/test_providers.py::test_requests_with_any_other_parameter_are_refused`
  - `tests/runtime/test_enforcement.py::test_an_llm_output_is_as_untrusted_as_its_input`
  - `tests/runtime/test_enforcement.py::test_llm_output_carries_the_data_pc`
  - `tests/runtime/test_llm.py::test_an_injected_extra_field_is_refused_and_never_reaches_the_record`

## I5: only declassifiers lower labels, and every declassification is audited

*Labels can only be lowered by declassifiers (`human.approve`, `human.confirm`,
`human.choose`, `allowlist.match`, `allowlist.filter`). Every declassification is written to the audit log.*

- **Runtime:** `src/portun/interpreter.py::Interpreter._approve`,
  `src/portun/interpreter.py::Interpreter._choose`,
  `src/portun/interpreter.py::Interpreter._confirm`,
  `src/portun/interpreter.py::Interpreter._allowlist_filter` and
  `src/portun/interpreter.py::Interpreter._allowlist_match` are the only places that build a
  lower label from a higher one. Each writes an entry through
  `src/portun/interpreter.py::Interpreter._audit` first; if the entry cannot be written the
  program stops (`R315`). The log itself is `src/portun/runtime/audit.py::AuditLog`.
- **Approval** preserves confidentiality unless a person explicitly permits
  publication. The publication flag and its control must be trusted (`S025`). See `tests/approvals/test_publish.py::test_policy` (ADR-0108, ADR-0109).
- **Menus** require a trusted `other` flag (`S024`) and retain the menu’s privacy after a valid decision
  (ADR-0102 to ADR-0104).
  See `tests/approvals/test_choose.py::test_escaped_menu_and_full_audit` and
  `tests/plan/test_choose.py::test_rule_five_and_summary`.
- **One choice, not a series:** a label carries a choice level
  (`src/portun/labels.py::Choice`, ADR-0067). `allowlist.match` on untrusted data returns a
  `picked` value; `src/portun/labels.py::combine` makes a value computed from one pick
  `derived` and from two `assembled`, and `src/portun/labels.py::Label.stored` does the same
  for a value stored where a pick decides. A `dest[...]` or `trusted[...]` parameter and
  every parameter of a `dangerous` sink refuse an assembled value (`S016`):
  `src/portun/checker.py::Checker._assembled` and, at run time,
  `src/portun/interpreter.py::Interpreter._extern_call` and
  `src/portun/interpreter.py::Interpreter._call_function`. Tests:
  `tests/security/test_choice_level.py::test_the_checker_refuses_an_assembled_destination`,
  `tests/security/test_choice_level.py::test_the_runtime_refuses_an_assembled_destination`
  and `tests/security/test_choice_level.py::test_one_pick_per_destination_is_accepted_and_runs`.
- **Not declassifiers:** `allowlist.match` keeps confidentiality (a match on a private value
  stays private); options and approval reasons written by an attacker are refused (`S012`,
  `S013`).
- **What the person sees:** `src/portun/runtime/approval.py::Interactive.decide` escapes
  every value (`src/portun/runtime/terminal.py::escape`) and, under a value with characters
  outside ASCII, names them and repeats the value in ASCII
  (`src/portun/runtime/terminal.py::ascii_form`, ADR-0069), so a Cyrillic letter in an
  address cannot pass for a Latin one.
- **Tests:**
  - `tests/runtime/test_declassifiers.py::test_interactive_escapes_and_marks_untrusted_text`
  - `tests/runtime/test_declassifiers.py::test_interactive_warns_about_a_cyrillic_letter_that_looks_latin`
  - `tests/runtime/test_declassifiers.py::test_interactive_does_not_warn_about_ascii_text`
  - `tests/runtime/test_declassifiers.py::test_a_sink_that_asks_for_approval_warns_about_its_arguments_too`
  - `tests/runtime/test_declassifiers.py::test_explicit_publication_makes_an_approved_value_trusted_and_public`
  - `tests/runtime/test_declassifiers.py::test_a_denied_approval_stops_the_program`
  - `tests/runtime/test_declassifiers.py::test_allowlist_match_returns_one_of_the_options`
  - `tests/runtime/test_enforcement.py::test_allowlist_options_must_be_trusted`
  - `tests/runtime/test_enforcement.py::test_an_approval_reason_written_by_the_attacker_is_refused`
  - `tests/runtime/test_audit.py::test_the_log_fails_closed`
  - `tests/runtime/test_audit.py::test_refused_declassifications_are_written_to_the_audit_log`

## I6: undeclared modules cannot be imported, and pure modules run in the window

*Undeclared Python modules cannot be imported. Pure Python modules run inside the pure-call
window, where network access, subprocesses and file writes are blocked.*

- **Checker:** `src/portun/resolver.py` (`S010` for an undeclared import, `_Resolver._import`;
  `S015` for a module with sources or sinks that is also a pure module,
  `src/portun/resolver.py::labelled_conflicts`).
- **Runtime:** `src/portun/interpreter.py::Interpreter._import` asks
  `src/portun/runtime/python_bridge.py::PureModules.allows` again, and every operation on a
  Python object runs inside `src/portun/runtime/sandbox.py::PureWindow.run`. The audit hook
  tells every event to the open window (`src/portun/runtime/sandbox.py::_State.told`), which
  denies whatever it does not know to be harmless (`S011`).
  `src/portun/interpreter.py::Interpreter.run` applies the `S015` rule before the first
  statement.
- **The boundary (ADR-0066):** every Python object that becomes a value of the program goes
  through `src/portun/runtime/python_bridge.py::_Converter.handle`, and the method of every
  call through `src/portun/runtime/python_bridge.py::_Converter.method`. Both ask
  `src/portun/runtime/python_bridge.py::PureModules.refusal`, which lets a module, function
  or class cross only if it belongs to a declared module, and never a frame (`S010`). Without
  it, `json.codecs.sys.modules` led from any pure module to the functions behind the sinks,
  which then ran as pure calls, outside I1 to I3.
- **Process isolation:** with `[python] isolation = "process"`,
  `src/portun/runtime/isolation.py::ProcessModules` runs the same window in a worker process
  inside a bubblewrap sandbox (ADR-0061).
- **Tests:**
  - `tests/bridge/test_handles.py::test_importing_an_undeclared_module_is_s010`
  - `tests/bridge/test_handles.py::test_the_runtime_refuses_undeclared_imports_without_the_checker`
  - `tests/bridge/test_boundary.py::test_a_sink_cannot_be_called_through_the_modules_a_pure_module_imported`
  - `tests/bridge/test_boundary.py::test_the_environment_cannot_be_read_through_the_modules_a_pure_module_imported`
  - `tests/bridge/test_boundary.py::test_an_undeclared_module_never_becomes_a_value`
  - `tests/bridge/test_boundary.py::test_code_of_an_undeclared_module_never_crosses`
  - `tests/bridge/test_boundary.py::test_a_frame_never_becomes_a_value`
  - `tests/bridge/test_boundary.py::test_a_module_with_sources_or_sinks_cannot_be_a_pure_module`
  - `tests/bridge/test_window.py::test_creating_a_socket_is_blocked`
  - `tests/bridge/test_window.py::test_subprocesses_are_blocked`
  - `tests/bridge/test_window.py::test_file_writes_are_blocked`
  - `tests/bridge/test_window.py::test_every_other_event_is_a_violation`
  - `tests/bridge/test_window.py::test_a_violation_is_reported_even_when_the_code_catches_it`
  - `tests/bridge/test_isolation.py::test_a_worker_process_gives_the_same_answers`
  - `tests/bridge/test_isolation.py::test_a_worker_that_lies_stops_the_run`
  - `tests/bridge/test_isolation.py::test_the_bubblewrap_command_has_no_network_no_writes_and_no_environment`

Portun's own modules (`portun.std.*`, `portun_demo.*`) are reached only through the
definitions that ship with it. A declaration that asks for less, a function or a module
without a shipped definition, and an import of one of these modules are refused with `S017`
before the labels are checked; `portun.toml` refuses them under `[python] pure`
(`tests/security/test_shipped_conflicts.py::test_rejected`,
`tests/security/test_shipped_conflicts.py::test_the_configuration_refuses_portuns_own_modules_as_pure`).

Every extern declaration is compared with its Python function before a program starts
(`S018`): the same parameter names in the same order, no undeclared parameter without a
default, no `*args` or `**kwargs`. The comparison is in the bridge, so the run without the
checker makes it too
(`tests/bridge/test_signatures.py::test_a_program_that_does_not_match_never_starts`), and
the shipped definitions are compared with their own Python code
(`tests/bridge/test_signatures.py::test_every_shipped_definition_matches_its_python_function`).

Added in 0.2.0, after this review, and not reviewed again: a
declaration of a standard library function whose effect is known must say at least that
effect (`S019`, ADR-0075). The checker compares names
(`tests/security/test_stdlib_effects.py::test_a_declaration_with_less_is_rejected`), the
bridge the object behind the declaration
(`tests/security/test_stdlib_effects.py::test_a_listed_function_under_another_name_does_not_start`).
It is a list that catches a mistake, not a guarantee; the limit is a test too
(`tests/security/test_stdlib_effects.py::test_a_wrapper_of_your_own_is_whatever_its_declaration_says`).

## I7: security errors cannot be caught

*Runtime security violations raise `PortunSecurityError`. Portun code cannot catch it. Fail
closed.*

- **Language:** Portun has no `try` statement (`E113`, tested in
  `tests/syntax/test_syntax_errors.py`), so no Portun code can handle an error.
- **Runtime:** `src/portun/errors.py::PortunSecurityError` is raised before the violating call,
  and nothing between the interpreter and the driver catches it; Python code inside the window
  that catches the `PermissionError` still fails the call (`S011`).
- **The hook:** the window (I6) judges what an audit hook tells it. A hook that is already
  there may refuse every later one, and Python then adds nothing and says nothing (PEP 578).
  `src/portun/runtime/relay.py::install` has Python raise an event and looks whether the hook
  is told, before and after it asks Python for the hook. If it is not told,
  `src/portun/runtime/sandbox.py::_install` stops with `S028` before any Python code of the
  program runs (ADR-0130). The worker of `isolation = "process"` reports the same error.
- **Tests:**
  - `tests/runtime/test_enforcement.py::test_a_security_error_stops_the_whole_program`
  - `tests/runtime/test_enforcement.py::test_a_security_error_inside_a_key_function_is_not_swallowed`
  - `tests/bridge/test_window.py::test_a_violation_is_reported_even_when_the_code_catches_it`
  - `tests/security/test_extern_effects.py::test_a_python_that_refuses_the_hook_runs_no_python_code`
  - `tests/bridge/test_isolation.py::test_a_worker_whose_python_refuses_the_hook_runs_no_python_code`
  - `tests/runtime/test_relay.py::test_a_python_that_takes_no_more_hooks_is_noticed`

## I8: the checker and the runtime agree

*If `portun check` accepts a program, executing it must never raise an I1–I3 violation on the
example and attack suites.*

- **Tests:**
  - `tests/security/test_runtime_suite.py::test_accepted_programs_run` and
    `tests/security/test_runtime_suite.py::test_rejected_programs_are_stopped_at_run_time`
  - `tests/attacks/test_attacks.py::test_the_naive_program_is_stopped_at_run_time_without_the_checker`
  - `tests/security/test_parity.py::test_accepted_programs_never_violate_i1_to_i3_at_run_time`: random
    agent programs (sources, sinks, branches, loops, LLM calls, approvals). Every program the
    checker accepts runs with a compromised model and approvals that say yes, no or both,
    and must never raise a security error; with a model that obeys any instruction it reads,
    the attacker must get nothing. The generator also builds list and dict comprehensions
    (ADR-0062), whose labels must match the loops they stand for, and `assert` statements
    in blocks, in loops and in helper functions (ADR-0068). It found that comprehensions and
    `key=` functions, which the checker analysed once, needed a second pass for asserts.
    Helpers that pass a parameter on to a sink, directly and through a recursion, cover the
    way parameters are stored (ADR-0070).
    Allow list matches used alone, computed with, joined and used as conditions cover the
    choice level (ADR-0067): fourteen ways of weakening one of the checker's rules for it
    were each noticed by this test.

## I9: `portun run` always checks first

*`portun run` always runs the static checker first and refuses to execute a program with
security errors. There is no flag to skip the check.*

- **Code:** `src/portun/driver.py::run_source` runs `src/portun/driver.py::check_source` and
  returns without executing when it finds an error; `portun test` checks every test program
  the same way.
- **Tests:**
  - `tests/test_cli.py::test_run_refuses_a_program_with_check_errors_before_running_any_of_it`
  - `tests/test_cli.py::test_run_has_no_option_to_skip_the_check`
  - `tests/test_cli.py::test_skip_flags_are_rejected`
  - `tests/test_cli_test.py::test_test_has_no_option_to_skip_the_check`
  - `tests/attacks/test_attacks.py::test_portun_run_refuses_the_naive_program`

## Hardening in v0.1.0

- **Fuzzing.** `tests/syntax/test_fuzz.py` feeds the lexer, parser and checker with random
  text, token soup and edited versions of every example and security program; the only
  allowed outcomes are a syntax error (`E1xx`) or checker diagnostics. Set
  `PORTUN_FUZZ_EXAMPLES` for longer runs. It found two crashes, both fixed:
  - deeply nested code (brackets, unary operators, blocks) overflowed Python's stack; it is
    now `E111` past 100 levels of nesting or a tree depth of 200;
  - an integer literal longer than 4300 digits crashed the lexer; it is now `E104`.
- **Parity.** `tests/security/test_parity.py` (I8 above). A run over 4000 generated programs
  accepted 68% of them and found no disagreement. Set `PORTUN_PARITY_EXAMPLES` for longer runs.
- **Process isolation** for pure modules (I6 above, ADR-0061).

## Fixed in v0.1.1

A review of 0.1.0 found the gaps below. Each is closed; the tests are named under its
invariant above.

- **The Python bridge reached undeclared modules** (I6, and through them I1 to I3).
  `json.codecs.sys.modules` led from a pure module to the functions behind the sinks. Only
  the code of declared modules crosses the boundary now, and a module with sources or sinks
  cannot also be a pure module (`S010`, `S015`, ADR-0066).
- **An `assert` on untrusted data decided whether a later sink ran** (I3, and I2 for private
  data). An `assert` now counts for every sink call after it (ADR-0068).
- **The approval prompt showed look-alike letters without comment** (I5). It now names every
  character outside ASCII (ADR-0069).

One finding of that review was left open in v0.1.1: the results of several
`allowlist.match` calls could be joined into text that the allow list never matched. It is
fixed in the next section.

## Fixed after v0.1.1

- **A parameter did not carry the label of its call** (I1). A function called in a branch on
  untrusted data received a trusted value chosen by that data, and two functions that called
  each other copied an untrusted string into a parameter one letter at a time, without an
  assignment that could be tainted. A parameter is now stored like a variable assigned at
  the call (ADR-0070).
- **Text read back from a file, and the output of a command, were trusted** (I1). The
  shipped `read_text` was declared `@source(private)` and `run` had no `@source`, so a
  program could write an address from the inbox to a file, read it back and send mail to it;
  the audit log called the destination trusted. Across two runs this is stored prompt
  injection: notes that a model wrote from a web page come back as the developer's own
  words. `read_text` and `run` are now `@source(untrusted, private)`, the status code of
  `post` is untrusted, and `read_trusted_text` exists for a file that only the developer
  writes (ADR-0071). Tests:
  `tests/attacks/test_attacks.py::test_the_naive_program_is_rejected_statically` and
  `tests/attacks/test_attacks.py::test_the_naive_program_is_stopped_at_run_time_without_the_checker`
  (scenarios `a12` and `a13`),
  `tests/security/test_stored_data.py::test_the_checker_refuses_stored_data_as_a_target`,
  `tests/security/test_stored_data.py::test_the_runtime_refuses_stored_data_as_a_target`,
  `tests/security/test_stored_data.py::test_what_one_program_stored_another_program_reads_as_untrusted`
  and `tests/test_shipped_definitions.py::test_the_table_lists_every_shipped_function_with_its_labels`.
- **The released package did not have the fixes of this section.** 0.1.1 on PyPI accepted
  the programs above and did not know `S016`. 0.1.2 contains them;
  `tests/test_shipped_definitions.py::test_portun_init_loads_the_shipped_labels` checks what a
  new project gets.
- **Several allow list matches made one trusted value** (I5, and through it I1). With an
  alphabet as the options, a loop matched an address from the inbox letter by letter and
  sent mail to it; no person approved anything. Labels now carry a choice level, and a value
  that may be put together from several matches is refused where a trusted value is
  required (`S016`, ADR-0067).

## Fixed in v0.1.3

- **A program that carried an old definition was still accepted** (I1 to I3). `defs/` is not
  loaded: programs copy the declarations. 0.1.2 corrected `read_text` and `run`, and accepted
  every program that still declared them as 0.1.1 had. Declarations of `portun.std.*` and
  `portun_demo.*` are now compared with the shipped ones (`S017`, ADR-0073). Tests:
  `tests/security/test_shipped_conflicts.py::test_rejected` (programs `s01` to `s07`),
  `tests/security/test_shipped_conflicts.py::test_the_label_names_what_is_missing`.
- **Functions of Portun's modules that no definition names could be declared** (I1).
  `portun_demo.mail.load` exists in Python. Declared without labels it replaced the mailbox
  from a file, `my_contacts()` returned the attacker's address as a trusted value, and the
  mail was sent. A function or a module of Portun without a shipped definition can no longer
  be declared (`extern python "portun.cli"` was accepted too). Tests: program `s11`, `s12`,
  `s13`, and
  `tests/security/test_shipped_conflicts.py::test_portun_run_refuses_the_reported_programs`.
- **Parameter names of a shipped function could be swapped** (I1). An argument given by name
  is passed to the Python parameter of that name. With `send_email(body: dest[str], subject:
  str, to: str)` and a call `send_email(body="boss@example.com", to=sender)`, the checked
  value went to Python's `body` and the unchecked one to `to`. For Portun's modules the names
  and the order must be the shipped ones (programs `s08` to `s10`).
- **No declaration was compared with its Python function** (I1). For a module of the
  developer's own, `send(to, body)` in Python could be declared as
  `send(body: dest[str], to: str)`: the value checked as the destination went to Python's
  `body`, and `to` received the unchecked one. Before a program starts, the bridge now
  compares every declared extern function with its Python function and refuses to start on
  a mismatch (`S018`, ADR-0074), also for functions that take `*args` or `**kwargs` or have
  no signature. Tests: `tests/bridge/test_signatures.py::test_a_program_that_does_not_match_never_starts`
  (programs `g01` to `g14`), `tests/bridge/test_signatures.py::test_a_program_that_matches_runs`.
- **Portun's modules could be listed as pure modules** (I6). Imported, their sources and
  sinks would have run as pure calls. The import is refused in the program and the name in
  `portun.toml` (programs `s14`, `s15`).

## Fixed in v0.2.0

Found in the maintainer's own trials of the release; not an independent audit.

- **A server chose where a request went, and the answer was public** (I1, I2). `fetch` and
  `post` followed a redirect to another host or port, and the shipped definitions said
  `public` for what came back, so a page inside the network could reach a public sink
  through a trusted address. No function of `std.http` follows a redirect to another
  server now, the results are `private`, and `fetch_public` checks the address of the
  connection it uses (ADR-0078). Tests: `tests/bridge/test_http_requests.py`.
- **The name of a model was printed as it was** (`run --verbose`). An untrusted name could
  write a forged line on the terminal and a private one was shown. `model=` requires a
  trusted value, and the lines are escaped (ADR-0081). Tests:
  `tests/security/test_model_name.py`.
- **Trust was the default of a declaration.** A result without `@source(untrusted)` was
  trusted and public. Every result now writes both words (`E216`, ADR-0072), and a
  standard library function with a known effect must be declared with it (`S019`,
  ADR-0075).

## Known limits

- **Side channels** (timing, resource use, whether or where a program stops) are out of
  scope; see the [threat model](threat-model.md).
- **Declarations are trusted.** An `extern` declaration that marks an untrusted source as
  trusted is believed, as is a malicious extern module. In 0.1.x trust is also the default: a
  result without `@source(untrusted)` is trusted. Since 0.2.0 every result writes
  `trusted` or `untrusted` and `public` or `private` (`E216`, ADR-0072); the claim is
  visible then, and still only a claim. A program that reads a file with
  `read_trusted_text` after writing untrusted text to it is accepted
  (`tests/security/test_stored_data.py::test_the_trusted_read_is_only_as_good_as_the_claim`).
- **The meaning of a declaration is still a claim.** `S018` compares names, order and
  number of parameters with the Python function. It cannot know which parameter is the
  destination, whether a result is trusted, or what the Python code does with its arguments.
  A declaration with the right names and `dest[...]` on the wrong one is believed.
- **The default pure-call window is not a sandbox** against malicious Python code; process
  isolation is available on Linux only.
- **Declared pure modules are trusted with what they can reach.** The bridge checks modules,
  functions, classes and frames, not instances, and a declared module that inspects objects
  for its caller (`inspect`, `gc`, `string.Formatter`) can return what it reaches as plain
  data (ADR-0066).
- **The checker is conservative.** Some safe programs are refused (for example, a sink placed
  after an early `return` or `break` that depends on untrusted data, even when it was not
  taken); declassifiers are the way out. The choice level counts matches without knowing
  which is which, so a value computed from one match and stored after a check on that match
  is refused like a value made from two
  (`tests/security/test_choice_level.py::test_honest_programs_that_the_rule_refuses`).
- **Only `assert` is tracked as a stop.** A runtime error (`R3xx`) stops a program as well,
  and untrusted data can cause one; the sinks after it are not labelled for that
  (`tests/security/test_known_limits.py::test_a_runtime_error_decided_by_untrusted_data_is_not_tracked`).
- **The runtime alone misses an `assert` in a function that was not called.** The checker
  analyses the branch that did not run, the runtime only looks at what is written in it
  (`tests/security/test_known_limits.py::test_the_runtime_alone_misses_an_assert_in_a_function_that_was_not_called`).
  It matters only without the checker, which `portun run` never skips (I9).
- **Resource use is bounded, not prevented.** Huge numbers, strings and nesting stop the
  program (`R309`, `E111`) instead of exhausting memory or the stack.

## Reporting a vulnerability

See [SECURITY.md](../SECURITY.md).
