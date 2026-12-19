"""Commands that ``portun.toml`` names: how they are found and what environment they get.

MCP servers started over stdio (ADR-0085) and the approval command (ADR-0089) follow the same
rules. The command and its arguments come from ``portun.toml``, which the developer writes;
nothing a program computes reaches them.

* A path with a folder is relative to the folder of ``portun.toml``.
* A bare name is looked up in the absolute folders of PATH, never in the current folder.
* The process gets what a process needs to start and the variables the section names, nothing
  else of Portun's environment, so a key meant for one command never reaches another.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Final

_WINDOWS: Final = (
    "APPDATA",
    "HOMEDRIVE",
    "HOMEPATH",
    "LOCALAPPDATA",
    "PATH",
    "PATHEXT",
    "PROCESSOR_ARCHITECTURE",
    "SYSTEMDRIVE",
    "SYSTEMROOT",
    "TEMP",
    "USERNAME",
    "USERPROFILE",
)
_POSIX: Final = ("HOME", "LOGNAME", "PATH", "SHELL", "TERM", "USER")
BASE_ENVIRONMENT: Final = _WINDOWS if sys.platform == "win32" else _POSIX
"""The variables every started command gets, when they are set."""


def clean_environment(
    names: Iterable[str], environ: Mapping[str, str]
) -> tuple[dict[str, str], list[str]]:
    """The environment of a started command, and the ``names`` that ``environ`` does not set
    (in their order). The caller decides what a missing name means."""
    env = {key: environ[key] for key in BASE_ENVIRONMENT if key in environ}
    missing: list[str] = []
    for key in names:
        if key in environ:
            env[key] = environ[key]
        else:
            missing.append(key)
    return env, missing


def on_path(command: str, search: str) -> str | None:
    """The program ``command`` in an absolute folder of ``search``, or None.

    Not ``shutil.which``: on Windows it looks in the current folder first, and so does
    ``CreateProcess`` for a bare name, so a ``python.exe`` dropped in the folder where Portun
    was started would run instead. An empty or relative entry of PATH means the current folder
    too, and is skipped."""
    names = [command]
    if sys.platform == "win32":
        known = os.environ.get("PATHEXT") or ".COM;.EXE;.BAT;.CMD"
        extensions = [ext for ext in known.split(os.pathsep) if ext]
        if not any(command.lower().endswith(ext.lower()) for ext in extensions):
            names = [command + ext for ext in extensions]
    for entry in search.split(os.pathsep):
        if not entry or not os.path.isabs(entry):
            continue
        for candidate in (os.path.join(entry, name) for name in names):
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate
    return None


def find_command(command: str, folder: Path, search: str) -> str | None:
    """The program to start, as a full path, or None: a path with a folder is relative to
    ``folder`` (that of ``portun.toml``), and a bare name is looked up in the absolute folders
    of ``search`` (the PATH the command gets), never in the current folder."""
    if os.sep in command or (os.altsep is not None and os.altsep in command):
        path = Path(command)
        if not path.is_absolute():
            path = folder / path
        return str(path) if path.is_file() else None
    return on_path(command, search)
