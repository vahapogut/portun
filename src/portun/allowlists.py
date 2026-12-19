"""Named allowlists (ADR-0090): ``[allowlists]`` in ``portun.toml`` names files of the
project, and ``allowlist.named("payees")`` reads one as a list of strings.

A value of such a list is trusted: through ``allowlist.match`` it can become the
destination of a sink (I1). That is sound only if what a person reads in the file is exactly
the value. So the file has a plain format (UTF-8, one value per line, ``#`` starts a comment
line, blank lines and spaces at the end of a line are ignored) and a line that hides
something is an error before the program runs: a control character, an invisible one, a
space that is not a space, a space at the start. The values are private, since such lists
hold people and accounts (I2).

Each list is read once, when a run starts, so every line of the run sees the same values.
``human.approve(..., remember="payees")`` answered "always" adds the value to the file with
:func:`remember`, which writes a new file next to it and renames it over the old one: a
reader sees the old list or the new one, never half of it. What is added counts from the
next run.
"""

from __future__ import annotations

import contextlib
import os
import stat
import tempfile
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Final

from portun.runtime.terminal import describe_character

LIMIT: Final = 1024 * 1024
"""The largest list file, in bytes: 1 MiB."""

_SIZE: Final = "1 MiB"
_MISSING_HELP: Final = ("create it; an empty file is an empty list",)
_LINE_BREAKS: Final = frozenset("\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029")
"""What :meth:`str.splitlines` breaks a line at."""

_IGNORABLE: Final = (
    (0x00AD, 0x00AD),
    (0x034F, 0x034F),
    (0x061C, 0x061C),
    (0x115F, 0x1160),
    (0x17B4, 0x17B5),
    (0x180B, 0x180F),
    (0x200B, 0x200F),
    (0x202A, 0x202E),
    (0x2060, 0x206F),
    (0x3164, 0x3164),
    (0xFE00, 0xFE0F),
    (0xFEFF, 0xFEFF),
    (0xFFA0, 0xFFA0),
    (0xFFF0, 0xFFF8),
    (0x1BCA0, 0x1BCA3),
    (0x1D173, 0x1D17A),
    (0xE0000, 0xE0FFF),
)
"""Unicode's Default_Ignorable_Code_Point: characters that are drawn as nothing at all, among
them letters such as U+3164 HANGUL FILLER that no category marks as invisible."""


@dataclass(frozen=True, slots=True)
class NamedList:
    """One list of ``[allowlists]``, as it was when the run started."""

    name: str
    file: str
    """The path as ``portun.toml`` gives it, with ``/``: what messages name."""
    path: Path | None
    """Where it is read from and written to; ``None`` for a list given in memory (tests)."""
    values: tuple[str, ...] = ()
    problem: str | None = None
    """Why the list cannot be used (``E221``); its values are then empty."""
    help: tuple[str, ...] = ()


def named_list_text(name: object) -> str:
    """``allowlist.named("payees")``: how the checker and the runtime name the source of the
    values in a flow and in the audit log."""
    return f'allowlist.named("{name}")'


def in_memory(lists: Mapping[str, Iterable[str]]) -> dict[str, NamedList]:
    """Lists without files, for tests: nothing can be added to them."""
    return {
        name: NamedList(name, f"<{name}>", None, tuple(dict.fromkeys(values)))
        for name, values in lists.items()
    }


def load(config: Any) -> dict[str, NamedList]:
    """Every list of ``config.allowlists``, read from the folder of ``portun.toml``."""
    folder = config.root if config.root is not None else Path(".")
    return {name: read_list(name, file, folder) for name, file in config.allowlists.items()}


def read_list(name: str, file: str, folder: Path) -> NamedList:
    """The list ``name`` in ``file``, a path relative to ``folder``."""
    path = folder / PurePosixPath(file)
    values, problem, help = _read(path, file)
    return NamedList(name, file, path, values, problem, help)


def _read(path: Path, file: str) -> tuple[tuple[str, ...], str | None, tuple[str, ...]]:
    try:
        with path.open("rb") as stream:
            data = stream.read(LIMIT + 1)
    except FileNotFoundError:
        return (), f"{file} does not exist", _MISSING_HELP
    except OSError as error:
        return (), f"{file} cannot be read: {error.strerror or error}", ()
    if len(data) > LIMIT:
        return (), f"{file} is larger than {_SIZE}", ()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return (), f"{file} is not UTF-8 text", ()
    try:
        return parse(text, file), None, ()
    except ValueError as error:
        return (), str(error), ()


def parse(text: str, file: str) -> tuple[str, ...]:
    """The values of a list file; ``ValueError`` names the first line that hides something.

    Lines are split at ``\\n`` only, so every other line break is a character of a value and
    refused with it. A value written twice is one value."""
    found: dict[str, None] = {}
    for number, raw in enumerate(text.split("\n"), start=1):
        line = raw.rstrip(" \t\r")
        stripped = line.lstrip(" \t")
        if not stripped or stripped.startswith("#"):
            continue
        if stripped != line:
            raise ValueError(f"{file} line {number} starts with a space or a tab")
        problem = character_problem(line)
        if problem is not None:
            raise ValueError(f"{file} line {number} has {problem}")
        found[line] = None
    return tuple(found)


def character_problem(value: str) -> str | None:
    """``a control character, U+0007`` and the like: the first character of ``value`` that a
    person would not see as written, or None. A space (U+0020) is a character like any
    other here; where it may stand is the caller's rule."""
    for ch in value:
        category = unicodedata.category(ch)
        if category == "Cc":
            return f"a control character, {describe_character(ch)}"
        if category == "Zs" and ch != " ":
            return f"a character that looks like a space, {describe_character(ch)}"
        if category in ("Cf", "Zl", "Zp") or _ignorable(ch):
            return f"an invisible character, {describe_character(ch)}"
        if category in ("Co", "Cn", "Cs"):
            return f"a private or unassigned character, {describe_character(ch)}"
    return None


def _ignorable(ch: str) -> bool:
    point = ord(ch)
    return any(low <= point <= high for low, high in _IGNORABLE)


def remember_problem(named: NamedList, value: object) -> str | None:
    """Why ``value`` cannot be added to ``named``, before anything is written, or None.

    A value is added only if the file reads it back as exactly that value, so the next run
    trusts what the person approved and nothing else. The file is read again: another run may
    have changed it, and it must still be a valid list, with room for one more line."""
    name = named.name
    if not isinstance(value, str):
        return f"the value is not a string, so it cannot be added to {name}"
    if not value:
        return f"the value is empty, so it cannot be added to {name}"
    if any(ch in _LINE_BREAKS for ch in value):
        return f"the value has a line break, so it cannot be added to {name}"
    problem = character_problem(value)
    if problem is not None:
        return f"the value has {problem}, so it cannot be added to {name}"
    if value != value.strip(" "):
        return f"the value starts or ends with a space, so it cannot be added to {name}"
    if value.startswith("#"):
        return f"the value starts with #, which marks a comment, so it cannot be added to {name}"
    current = _current(named)
    if isinstance(current, str):
        return f"the value could not be added to {name}: {current}"
    known = parse(current.decode("utf-8-sig"), named.file)
    if value not in known and len(_appended(current, value)) > LIMIT:
        return f"the value would make {name} larger than {_SIZE}"
    return None


def remember(named: NamedList, value: str) -> str | None:
    """Add ``value`` to the file of ``named`` and return None, or why it was not added.

    :func:`remember_problem` must have accepted ``value``. The new content is written to a
    temporary file in the same folder, with the mode of the old file, and renamed over it,
    so a reader never sees a list cut in half. A value already on the list is not added
    again."""
    current = _current(named)
    if isinstance(current, str) or named.path is None:
        return f"the value could not be added to {named.name}: {current}"
    if value in parse(current.decode("utf-8-sig"), named.file):
        return None
    target = named.path.resolve()
    temporary: str | None = None
    try:
        mode = stat.S_IMODE(target.stat().st_mode)
        handle, temporary = tempfile.mkstemp(
            prefix=f".{target.name}.", suffix=".tmp", dir=target.parent
        )
        with os.fdopen(handle, "wb") as stream:
            stream.write(_appended(current, value))
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, target)
        temporary = None
    except OSError as error:
        return f"the value could not be added to {named.name}: {error.strerror or error}"
    finally:
        if temporary is not None:
            with contextlib.suppress(OSError):
                os.unlink(temporary)
    return None


def _current(named: NamedList) -> bytes | str:
    """The bytes of the file now, if it is still a valid list; else why not."""
    if named.path is None:
        return "the list has no file"
    path = named.path.resolve()
    _, problem, _ = _read(path, named.file)
    if problem is not None:
        return problem
    try:
        return path.read_bytes()
    except OSError as error:
        return f"{named.file} cannot be read: {error.strerror or error}"


def _appended(current: bytes, value: str) -> bytes:
    start = b"" if not current or current.endswith(b"\n") else b"\n"
    return current + start + value.encode("utf-8") + b"\n"
