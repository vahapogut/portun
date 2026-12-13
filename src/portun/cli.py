"""Command-line interface for Portun.

Only implemented commands are registered; each later phase adds its own sub-command
(``test``, ``explain``, ``init``, ``lsp``).

``portun check`` prints diagnostics on stdout (text or JSON, SPEC §9); ``portun run`` prints
the program's output on stdout and diagnostics on stderr. Both refuse an invalid
``portun.toml`` with exit code 2.

Security (invariant I9): ``portun run`` always runs the checker first, through
:func:`portun.driver.run_source`, and refuses to execute a program with errors. There must
never be a flag, environment variable or configuration option that skips the check.

``portun run`` writes every sink call, declassification, approval and LLM call to an audit log
(I5, SPEC §10.3) and asks a person on the terminal for approvals; without a terminal every
approval is denied (ADR-0044). LLM calls go to the fake provider when ``--llm-fixture`` is given
(never a real model then), else to ``[llm] provider``; API keys only come from the environment
and are never read by Portun itself (ADR-0055). Extern modules are imported normally; the pure
modules listed in ``portun.toml`` are imported inside the pure-call window (SPEC §8, invariant
I6). Both commands take ``[python] pure`` from the same configuration, so the checker and the
runtime agree.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from portun import FILE_EXTENSION, LANGUAGE_NAME, __version__
from portun.config import (
    CONFIG_FILE,
    Config,
    ConfigError,
    config_for,
    find_config,
    load_config,
)
from portun.diagnostics import Diagnostic, Severity, render_all, to_json
from portun.driver import check_source, run_source
from portun.runtime.approval import ApprovalHandler, DenyAll, Interactive
from portun.runtime.audit import AuditLog
from portun.runtime.context import Services
from portun.runtime.llm import FixtureError, LLMProvider, NoLLM, load_fixture
from portun.runtime.providers import AnthropicProvider, OpenAIProvider
from portun.runtime.python_bridge import PureModules, PythonExterns
from portun.source import Source, display_path

DEFAULT_AUDIT_LOG = "audit.jsonl"
"""The audit log next to the program when neither ``--audit-log`` nor ``[audit] log`` is set."""

EXIT_OK = 0
"""The command succeeded."""

EXIT_FAILURE = 1
"""The command ran but found problems (for example, security errors from ``portun check``)."""

EXIT_USAGE = 2
"""The command line itself was invalid."""

Handler = Callable[[argparse.Namespace], int]


def version_string() -> str:
    """Return the text printed by ``portun version``."""
    return f"{LANGUAGE_NAME} {__version__}"


def _cmd_version(_args: argparse.Namespace) -> int:
    print(version_string())
    return EXIT_OK


class _UsageError(Exception):
    """A problem with the command line, a file or ``portun.toml`` (exit code 2)."""


def _read(path: Path) -> Source:
    shown = display_path(path)
    try:
        return Source.from_file(path)
    except OSError as exc:
        raise _UsageError(f"cannot read '{shown}': {exc.strerror or exc}") from exc
    except UnicodeDecodeError as exc:
        raise _UsageError(f"'{shown}' is not valid UTF-8") from exc


def _validate_config(program: Path) -> Config:
    try:
        return config_for(program)
    except ConfigError as exc:
        raise _UsageError(str(exc)) from exc


def _python_paths(program: Path, config: Config) -> list[Path]:
    """``[python] path``, relative to ``portun.toml`` (or to the program without one)."""
    base = config.root if config.root is not None else program.parent
    return [base / entry for entry in config.python.path]


def _audit_path(args: argparse.Namespace, program: Path, config: Config) -> Path:
    """``--audit-log``, else ``[audit] log`` (relative to ``portun.toml``), else next to the
    program."""
    if args.audit_log is not None:
        return Path(args.audit_log)
    if config.root is not None and config.audit.log is not None:
        return config.root / config.audit.log
    return program.parent / DEFAULT_AUDIT_LOG


def _llm(args: argparse.Namespace, config: Config) -> LLMProvider:
    """``--llm-fixture`` (the fake provider), else ``[llm] provider``. A fixture always wins,
    so a test run never reaches a real model."""
    if args.llm_fixture is not None:
        try:
            return load_fixture(Path(args.llm_fixture))
        except FixtureError as exc:
            raise _UsageError(str(exc)) from exc
    if config.llm.provider == "anthropic":
        return AnthropicProvider(config.llm.model)
    if config.llm.provider == "openai":
        return OpenAIProvider(config.llm.model)
    return NoLLM()


def _approvals(mode: str) -> ApprovalHandler:
    return DenyAll() if mode == "deny" else Interactive()


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" + ("" if count == 1 else "s")


def _check_paths(paths: list[str]) -> list[Path]:
    """The files named on the command line; directories are searched for programs."""
    if not paths:
        config_path = find_config(Path.cwd())
        if config_path is None:
            raise _UsageError(f"no paths given and no {CONFIG_FILE} found")
        try:
            config = load_config(config_path)
        except ConfigError as exc:
            raise _UsageError(str(exc)) from exc
        return [config_path.parent / config.project.entry]
    files: list[Path] = []
    for name in paths:
        path = Path(name)
        if path.is_dir():
            found = sorted(
                p
                for p in path.rglob(f"*{FILE_EXTENSION}")
                if p.is_file()
                and not any(part.startswith(".") for part in p.relative_to(path).parts)
            )
            files.extend(found)
        elif path.is_file():
            files.append(path)
        else:
            raise _UsageError(f"cannot read '{display_path(path)}': no such file or directory")
    return files


def _cmd_check(args: argparse.Namespace) -> int:
    try:
        files = _check_paths(args.paths)
        checked: list[tuple[Source, list[Diagnostic]]] = []
        for path in files:
            config = _validate_config(path)
            source = _read(path)
            result = check_source(source, pure_modules=config.python.pure)
            checked.append((source, result.diagnostics))
    except _UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    errors = sum(1 for _, diags in checked for d in diags if d.severity is Severity.ERROR)
    if args.format == "json":
        items = [to_json(d) for _, diags in checked for d in diags]
        print(json.dumps(items, indent=2, ensure_ascii=False))
    else:
        blocks = [render_all(diags, source) for source, diags in checked if diags]
        if blocks:
            sys.stdout.write("\n".join(blocks) + "\n")
        result = _plural(errors, "error") if errors else "no errors"
        print(f"checked {_plural(len(checked), 'file')}: {result}")
    return EXIT_FAILURE if errors else EXIT_OK


def _cmd_run(args: argparse.Namespace) -> int:
    path = Path(args.file)
    try:
        source = _read(path)
        config = _validate_config(path)
        llm = _llm(args, config)
    except _UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    audit = AuditLog(_audit_path(args, path, config), content=args.audit_content)
    paths = _python_paths(path, config)
    services = Services(
        externs=PythonExterns(paths),
        approvals=_approvals(args.approvals),
        audit=audit,
        pure=PureModules(config.python.pure, paths),
        llm=llm,
        llm_max_retries=config.llm.max_retries,
    )
    try:
        result = run_source(source, stdout=sys.stdout, services=services)
    except KeyboardInterrupt:
        print("error: interrupted", file=sys.stderr)
        return EXIT_FAILURE
    finally:
        audit.close()
    sys.stdout.flush()
    if result.diagnostics:
        sys.stderr.write(render_all(result.diagnostics, source))
    if not result.executed:
        count = len(result.check.errors)
        noun = "error" if count == 1 else "errors"
        print(f"error: {count} {noun} found; {path.name} was not run", file=sys.stderr)
    return EXIT_OK if result.ok else EXIT_FAILURE


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level argument parser with every implemented sub-command."""
    parser = argparse.ArgumentParser(
        prog=LANGUAGE_NAME.lower(),
        description=(
            f"{LANGUAGE_NAME}: a Python-compatible language for AI agents "
            "with compile-time protection against prompt injection."
        ),
    )
    parser.add_argument("-V", "--version", action="version", version=version_string())
    commands = parser.add_subparsers(dest="command", metavar="<command>")

    version_cmd = commands.add_parser("version", help="print the version and exit")
    version_cmd.set_defaults(handler=_cmd_version)

    check_cmd = commands.add_parser(
        "check",
        help="check programs for errors without running them",
        description=(
            "Check programs without running them. Directories are searched for "
            f"{FILE_EXTENSION} files. Without paths, the entry of {CONFIG_FILE} is checked."
        ),
    )
    check_cmd.add_argument("paths", nargs="*", help="files or directories to check")
    check_cmd.add_argument(
        "--format", choices=("text", "json"), default="text", help="output format"
    )
    check_cmd.set_defaults(handler=_cmd_check)

    run_cmd = commands.add_parser(
        "run",
        help="check a program, then run it if the check found no errors",
        description="Check a program, then run it. A program with errors is never run.",
    )
    run_cmd.add_argument("file", help=f"the {FILE_EXTENSION} file to run")
    run_cmd.add_argument(
        "--audit-log",
        metavar="PATH",
        help=f"where to append the audit log (default: [audit] log, else {DEFAULT_AUDIT_LOG} "
        "next to the program)",
    )
    run_cmd.add_argument(
        "--audit-content",
        action="store_true",
        help="write full values, prompts and responses to the audit log",
    )
    run_cmd.add_argument(
        "--approvals",
        choices=("interactive", "deny"),
        default="interactive",
        help="ask on the terminal (denied without one), or deny every approval",
    )
    run_cmd.add_argument(
        "--llm-fixture",
        metavar="PATH",
        help="answer every LLM call with the fake provider described by this JSON file "
        "(scripted or compromised); no real model is called",
    )
    run_cmd.set_defaults(handler=_cmd_run)

    return parser


def _exit_code(exc: SystemExit) -> int:
    """Translate the ``SystemExit`` raised by argparse (``--help``, usage errors) to a code."""
    if exc.code is None:
        return EXIT_OK
    if isinstance(exc.code, int):
        return exc.code
    return EXIT_USAGE


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return a process exit code (never calls :func:`sys.exit` itself)."""
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return _exit_code(exc)

    handler: Handler | None = getattr(args, "handler", None)
    if handler is None:
        parser.print_help(sys.stderr)
        return EXIT_USAGE
    return handler(args)
