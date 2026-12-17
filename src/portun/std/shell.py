"""Commands for ``defs/shell.portun`` (SPEC §8.4, ADR-0052).

``run`` is a ``@sink(dangerous)``: only trusted values reach it (I1). It is also a
``@source(untrusted, private)``: what a command prints comes from files, the network and other
programs, not from the program text, and the person who approves the command sees the command,
not what its output will be used for (ADR-0071). Even so, the command is
not given to a shell, so a value that slipped in cannot add ``;``, ``|``, ``&&``, ``$(...)`` or
redirections: the more secure of the two readings of "run a command". On POSIX the command is
split into words with :func:`shlex.split`; on Windows the program parses its own command line
(``CreateProcess``), still without ``cmd.exe``.
"""

from __future__ import annotations

import os
import shlex
import subprocess
from typing import Final

TIMEOUT_SECONDS: Final = 60


class CommandError(Exception):
    """The command could not be started, or it failed."""


def run(cmd: str) -> str:
    """Run ``cmd`` and return what it wrote to standard output."""
    if not cmd.strip():
        raise CommandError("the command is empty")
    args: str | list[str] = cmd if os.name == "nt" else shlex.split(cmd)
    try:
        completed = subprocess.run(  # noqa: S603 - no shell; the sink only takes trusted values
            args, capture_output=True, text=True, timeout=TIMEOUT_SECONDS, check=False
        )
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        raise CommandError(f"cannot run {cmd!r}: {error}") from None
    if completed.returncode != 0:
        raise CommandError(f"the command exited with status {completed.returncode}")
    return completed.stdout
