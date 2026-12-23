# Contributing to Portun

Thank you for helping. Portun is a security tool, so the bar for correctness is high, but the
process is simple. The reasons behind the design are in [`docs/why.md`](docs/why.md), and
the decisions taken along the way in [`docs/DECISIONS.md`](docs/DECISIONS.md).

## Ground rules

1. **Never weaken a security invariant.** The invariants I1–I9 are listed in
   [`SECURITY.md`](SECURITY.md#what-counts-as-a-vulnerability). A change that would weaken one needs an explicit discussion with
   the maintainers first. When in doubt, choose the more restrictive behavior.
2. **Tests first for every security rule.** Write the programs that must be rejected and the
   programs that must be accepted before implementing the rule
   (`tests/security/reject/` and `tests/security/accept/`).
3. **No network and no real LLM calls in tests.** Use the fake LLM provider. A shared fixture
   in `tests/conftest.py` fails any test that tries to reach the network.
4. **Record decisions.** If the expected behavior is unclear, pick the more secure option and add a short
   entry to [`docs/DECISIONS.md`](docs/DECISIONS.md) (context, decision, consequence).
5. **Report vulnerabilities privately** as described in [`SECURITY.md`](SECURITY.md), never in
   a public issue.

## Development setup

You need Python 3.11 or newer.

```bash
git clone <repository-url> portun
cd portun
python -m venv .venv
source .venv/bin/activate        # Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -e ".[dev,lsp]"
portun version
```

## Before you open a pull request

Run the same checks as CI:

```bash
ruff check .
ruff format --check .            # or `ruff format .` to fix formatting
python -m pytest
```

All three must pass. Add or update tests for every behavior you change.

## Coding standards

- Python 3.11+, type hints everywhere, dataclasses for the AST, small modules.
- The core uses the **standard library only**. Optional features (LSP, LLM providers) live in
  extras declared in `pyproject.toml`.
- No global mutable state outside the runtime context.
- **Never use `assert` for a security check**: `python -O` removes asserts. Raise an explicit
  error instead (ruff's `S101` rule enforces this in `src/`).
- Write docstrings that explain the *security reasoning* wherever a piece of code enforces or
  relies on an invariant.
- The parser is hand-written so that error messages can be precise. Every new error message
  needs a test with the exact expected text.

## Commits and pull requests

- Use short, imperative commit subjects (`checker: reject untrusted loop counters`).
  Roadmap phases are committed as `phase N: <summary>`.
- Keep pull requests focused. Describe what changed, why, and how you tested it. Point out any
  change that touches the checker, the runtime enforcement, the Python bridge or the audit log,
  so reviewers can give it extra attention.

## Code of conduct

Everyone taking part in this project is expected to follow the
[Code of Conduct](CODE_OF_CONDUCT.md).

## License

By contributing, you agree that your contributions are licensed under the
[Apache License 2.0](LICENSE), the same license as the project.
