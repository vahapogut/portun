"""Command-line interface for Portun.

Only implemented commands are registered; each later phase adds its own sub-command
(``check``, ``test``, ``explain``, ``init``, ``lsp``).

Security (invariant I9): ``portun run`` always runs the checker first, through
:func:`portun.driver.run_source`, and refuses to execute a program with errors. There must
never be a flag, environment variable or configuration option that skips the check.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from portun import FILE_EXTENSION, LANGUAGE_NAME, __version__
from portun.diagnostics import render_all
from portun.driver import run_source
from portun.source import Source, display_path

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


def _cmd_run(args: argparse.Namespace) -> int:
    path = Path(args.file)
    shown = display_path(path)
    try:
        source = Source.from_file(path)
    except OSError as exc:
        print(f"error: cannot read '{shown}': {exc.strerror or exc}", file=sys.stderr)
        return EXIT_USAGE
    except UnicodeDecodeError:
        print(f"error: '{shown}' is not valid UTF-8", file=sys.stderr)
        return EXIT_USAGE
    try:
        result = run_source(source, stdout=sys.stdout)
    except KeyboardInterrupt:
        print("error: interrupted", file=sys.stderr)
        return EXIT_FAILURE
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

    run_cmd = commands.add_parser(
        "run",
        help="check a program, then run it if the check found no errors",
        description="Check a program, then run it. A program with errors is never run.",
    )
    run_cmd.add_argument("file", help=f"the {FILE_EXTENSION} file to run")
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
