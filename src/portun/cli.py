"""Command-line interface for Portun.

Only implemented commands are registered; each later phase adds its own sub-command
(``check``, ``run``, ``test``, ``explain``, ``init``, ``lsp``).

Security note for future phases (invariant I9): ``portun run`` must always run the static
checker first and refuse to execute a program with security errors. There must never be a
flag, environment variable or configuration option that skips the check.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence

from portun import LANGUAGE_NAME, __version__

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
