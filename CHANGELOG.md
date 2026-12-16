# Changelog

All notable changes to Portun are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[PEP 440](https://peps.python.org/pep-0440/).

## [Unreleased]

### Added

- List and dict comprehensions, with Python 3 scoping and the label rules of the loop they
  stand for ([ADR-0062](docs/DECISIONS.md)). Generator expressions and set comprehensions are
  still refused (`E113`) with a suggestion.
- `portun fmt [paths] [--check]`: a formatter that changes layout only and refuses any change
  that would parse differently ([ADR-0063](docs/DECISIONS.md)); the language server offers it as
  Format Document.

### Fixed

- The VS Code extension could not start the language server: the client appended `--stdio`,
  which `portun lsp` refused. The client no longer adds it, and `portun lsp` accepts it.

### Changed

- The checker refuses an expression kind it does not know instead of treating it as trusted.
- The flagship example gives the model the sender's address with the email (`From:` line). With
  only the body, a real model answered with the sender's name, so no invoice was sent; the
  scripted fakes in the tests had hidden this. `scripts/smoke_real_llm.py` now also fails when a
  known sender gets no invoice.

## [0.1.0] - 2026-12-14

The first release: a language whose checker refuses agent programs in which untrusted text
could steer a sensitive action.

### Language

- A Python-compatible core: functions, `if`/`while`/`for`, lists, tuples, dicts, f-strings,
  slices, `assert`, with value semantics (assignment copies; [details](docs/value-semantics.md)).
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

- `portun run`, `check`, `test`, `explain`, `init`, `lsp` and `version`.
- LLM providers: a fake one for tests and attack demos (`--llm-fixture`), Anthropic and
  OpenAI (optional extras).
- One documentation page per error code (`portun explain S001`).
- A language server and a VS Code extension (syntax highlighting and diagnostics).

### Hardening

- Fuzz tests for the lexer, parser and checker, and a parity test that checks the runtime
  never stops a program the checker accepted.
- Limits on nesting depth (`E111`) and integer literal length (`E104`) instead of crashes.
- GitHub Actions pinned to commit SHAs.

[0.1.0]: https://github.com/vahapogut/portun/releases/tag/v0.1.0
