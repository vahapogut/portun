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
