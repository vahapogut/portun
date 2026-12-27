"""Process isolation for pure Python modules (SPEC §8.3, Phase 7, ADR-0061).

With ``[python] isolation = "process"`` the pure modules never run in Portun's own process. A
worker process (:mod:`portun.runtime.worker`) imports them and runs every operation inside the
same pure-call window as the default mode, and on Linux the worker runs in a **bubblewrap**
sandbox: new namespaces for everything (no network), no environment variables, a private
``/tmp``, and a read-only view of only the Python installation, Portun itself and the declared
modules. C extensions that make raw system calls bypass the audit hook (the documented limit
of the window); inside the sandbox they still cannot reach the network or the user's files.

Only plain data crosses the process boundary, encoded as tagged JSON: never pickle, because a
compromised worker must not be able to run code in Portun. Every other object stays in the
worker; Portun holds a :class:`Remote` number for it inside an ordinary
:class:`~portun.runtime.values.Handle`, so the interpreter labels each operation exactly as in
the default mode (ADR-0050). Each handle operation is one request and one reply.

Every reply is validated: anything unexpected stops the run (``R317``), and so does a worker
that dies. Without bubblewrap the run refuses to start: the configuration promises a sandbox.
"""

from __future__ import annotations

import contextlib
import json
import operator
import os
import re
import shutil
import site
import subprocess
import sys
import weakref
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, Final

import portun
from portun.config import declares_pure
from portun.diagnostics import ERROR_CODES
from portun.runtime.python_bridge import (
    call_python,
    call_python_method,
    extend_sys_path,
    module_roots,
)
from portun.runtime.sandbox import library_roots
from portun.runtime.values import (
    _PYTHON_OPERATORS,
    Builtin,
    Fault,
    Function,
    Group,
    Handle,
    Record,
    type_name,
)

MAX_DEPTH: Final = 100
"""Deepest value sent across the process boundary in either direction."""

MAX_REPLY: Final = 64 * 1024 * 1024
"""Longest reply line accepted from the worker, in bytes."""

FAULT_CODES: Final = frozenset({"R303", "R309", "R310", "R316", "R317", "S010", "S011", "S028"})
"""The errors a worker may report; any other code is an unreadable reply."""

UNREADABLE: Final = "internal error: the isolated Python process sent an unreadable reply"
STOPPED: Final = "the isolated Python process stopped unexpectedly"
UNAVAILABLE: Final = (
    '[python] isolation = "process" needs bubblewrap (bwrap) on Linux, and it is not available here'
)

Launcher = Callable[[list[str], list[str]], list[str]]
"""Turns the worker's command line and the paths it may read into the command to start."""


class IsolationUnavailable(Exception):
    """Process isolation is configured, but this machine cannot provide it."""


@dataclass(frozen=True, slots=True)
class Remote:
    """An object that lives in the worker process: only its number crosses."""

    id: int


def operations() -> dict[str, Callable[..., Any]]:
    """Every operation the interpreter performs on a handle, by name (the same in both
    processes). Anything else is refused before it reaches the worker."""
    table: dict[str, Callable[..., Any]] = {
        "getattr": getattr,
        "len": len,
        "int": int,
        "float": float,
        "bool": bool,
        "repr": repr,
        "str": str,
        "format": format,
        "call": call_python,
        "method": call_python_method,
    }
    named = (operator.neg, operator.pos, operator.contains, operator.getitem, operator.setitem)
    for fn in (*named, *_PYTHON_OPERATORS.values()):
        table[fn.__name__] = fn
    return table


_OPERATIONS: Final = operations()
_NAMES: Final = {fn: name for name, fn in _OPERATIONS.items()}


# ---------------------------------------------------------------------- the codec


def encode(value: Any, reference: Callable[[Handle], Any], depth: int = 0) -> Any:
    """A Portun value as JSON data. Scalars stay as they are; containers are tagged so that
    lists, tuples and dicts with any keys survive; handles become ``reference(handle)``."""
    if depth > MAX_DEPTH:
        raise Fault("R309", "a value is nested too deeply to pass to Python code")
    kind = type(value)
    if value is None or kind in (bool, int, float, str):
        return value
    if kind is list or kind is tuple:
        items = [encode(item, reference, depth + 1) for item in value]
        return {"l" if kind is list else "t": items}
    if kind is dict:
        pairs = value.items()
    elif kind is Record:
        pairs = value.fields.items()
    elif kind is range:
        return {"r": [value.start, value.stop, value.step]}
    elif kind is slice:
        parts = (value.start, value.stop, value.step)
        return {"s": [encode(part, reference, depth + 1) for part in parts]}
    elif kind is Handle:
        return reference(value)
    elif kind in (Function, Builtin):
        raise Fault("R303", "a Portun function cannot be passed to Python code")
    else:
        raise Fault("R303", f"a value of type {type_name(value)} cannot be passed to Python code")
    return {
        "d": [[encode(k, reference, depth + 1), encode(v, reference, depth + 1)] for k, v in pairs]
    }


class Unreadable(Exception):
    """A message that does not follow the protocol."""


def decode(data: Any, handle: Callable[[dict[str, Any]], Any], depth: int = 0) -> Any:
    """The inverse of :func:`encode`. Only plain values and handles are ever built."""
    if depth > MAX_DEPTH:
        raise Unreadable("too deep")
    kind = type(data)
    if data is None or kind in (bool, int, float, str):
        return data
    if kind is not dict:
        raise Unreadable("not a tagged value")
    if "h" in data:
        return handle(data)
    if len(data) != 1:
        raise Unreadable("not a tagged value")
    ((tag, body),) = data.items()
    if tag in ("l", "t") and type(body) is list:
        items = [decode(item, handle, depth + 1) for item in body]
        return items if tag == "l" else tuple(items)
    if tag == "d" and type(body) is list:
        result: dict[Any, Any] = {}
        for pair in body:
            if type(pair) is not list or len(pair) != 2:
                raise Unreadable("not a pair")
            key = decode(pair[0], handle, depth + 1)
            try:
                result[key] = decode(pair[1], handle, depth + 1)
            except TypeError as error:  # an unhashable key
                raise Unreadable("bad key") from error
        return result
    if tag == "r" and type(body) is list and len(body) == 3:
        if not all(type(part) is int for part in body):
            raise Unreadable("bad range")
        try:
            return range(*body)
        except ValueError as error:
            raise Unreadable("bad range") from error
    if tag == "s" and type(body) is list and len(body) == 3:
        return slice(*(decode(part, handle, depth + 1) for part in body))
    raise Unreadable("unknown tag")


_TYPE_TEXT: Final = re.compile(r"[^A-Za-z0-9_. ]")


def clean_type_name(text: str) -> str:
    """The type name a worker reports, reduced to harmless characters and a short length."""
    return _TYPE_TEXT.sub("?", text)[: len("Python ") + 80]


# ---------------------------------------------------------------------- the sandbox


def require_bubblewrap(platform: str | None = None) -> str:
    """The path of ``bwrap``, or :class:`IsolationUnavailable`."""
    platform = sys.platform if platform is None else platform
    path = shutil.which("bwrap") if platform.startswith("linux") else None
    if path is None:
        raise IsolationUnavailable(UNAVAILABLE)
    return path


_SYSTEM_PATHS: Final = (
    "/usr",
    "/lib",
    "/lib64",
    "/lib32",
    "/bin",
    "/sbin",
    "/etc/ld.so.cache",
    "/etc/alternatives",
)


def bubblewrap_command(bwrap: str, argv: list[str], roots: Iterable[str]) -> list[str]:
    """The sandbox: every namespace new (so no network), no capabilities, no environment, a
    fresh ``/proc``, ``/dev`` and ``/tmp``, and read-only binds of the system libraries and
    ``roots``. Nothing is writable; of the home directory, only what ``roots`` names is there."""
    command = [
        bwrap,
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--cap-drop",
        "ALL",
        "--clearenv",
        "--setenv",
        "PATH",
        "/usr/bin:/bin",
        "--setenv",
        "LANG",
        "C.UTF-8",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",  # noqa: S108 - a private, empty /tmp inside the sandbox
    ]
    mounts = (*_SYSTEM_PATHS, *roots)
    for path in mounts:
        command += ["--ro-bind-try", path, path]
    # A managed venv can point through an alias for a versioned installation.
    # Recreate only links to roots already exposed. Keep argv[0] inside the venv.
    if argv and argv[0] == sys.executable:
        executable = Path(sys.executable)
        seen: set[Path] = set()
        aliases: dict[Path, Path] = {}
        while executable.is_symlink() and executable not in seen:
            seen.add(executable)
            executable = Path(os.path.abspath(executable.parent / executable.readlink()))
            for parent in executable.parents:
                if parent.is_symlink() and str(parent.resolve()) in mounts:
                    if not any(parent.is_relative_to(root) for root in mounts):
                        aliases[parent] = parent.resolve()
                    break
        for alias, target in aliases.items():
            command += ["--symlink", str(target), str(alias)]
    return [*command, "--chdir", "/", "--", *argv]


def bubblewrap(argv: list[str], roots: list[str]) -> list[str]:
    """The default launcher: the worker inside bubblewrap."""
    return bubblewrap_command(require_bubblewrap(), argv, roots)


def package_root() -> str:
    """The directory that contains the ``portun`` package (site-packages or ``src``)."""
    return str(Path(portun.__file__).resolve().parent.parent)


_BOOTSTRAP: Final = (
    "import sys; sys.path.insert(0, {root!r}); from portun.runtime.worker import main; main()"
)


# ---------------------------------------------------------------------- the bridge


class ProcessModules:
    """The pure modules of a program, run in a worker process. Same interface as
    :class:`~portun.runtime.python_bridge.PureModules`; the worker starts with the first
    import and stops with :meth:`close` (or when this object is collected)."""

    def __init__(
        self,
        declared: Iterable[str] = (),
        path: Iterable[str | os.PathLike[str]] = (),
        launcher: Launcher | None = None,
    ) -> None:
        self.declared = tuple(declared)
        self.path = tuple(os.fspath(Path(p).resolve()) for p in path)
        self._launcher = launcher if launcher is not None else bubblewrap
        self.process: subprocess.Popen[bytes] | None = None
        self._finalizer: weakref.finalize[Any, Any] | None = None

    def allows(self, module: str) -> bool:
        return declares_pure(self.declared, module)

    # ------------------------------------------------------------------ the worker

    def _start(self) -> subprocess.Popen[bytes]:
        extend_sys_path(self.path)
        # ``-I`` leaves the user's site-packages off the path, so it stays out of the sandbox.
        user_site = os.path.normcase(os.path.normpath(os.path.abspath(site.getusersitepackages())))
        roots = [root for root in library_roots() if root != user_site]
        roots.append(package_root())
        for name in self.declared:
            roots += module_roots(name.split(".")[0])
        config = json.dumps({"declared": list(self.declared), "path": list(self.path)})
        argv = [sys.executable, "-I", "-B", "-c", _BOOTSTRAP.format(root=package_root()), config]
        command = self._launcher(argv, list(dict.fromkeys(roots)))
        process = subprocess.Popen(  # noqa: S603 - our own interpreter, no shell
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        self.process = process
        self._finalizer = weakref.finalize(self, _stop, process)
        return process

    def close(self) -> None:
        if self._finalizer is not None:
            self._finalizer()
            self._finalizer = None
        self.process = None

    def _request(self, message: dict[str, Any]) -> Any:
        process = self.process if self.process is not None else self._start()
        stdin, stdout = process.stdin, process.stdout
        if stdin is None or stdout is None:  # pragma: no cover - Popen always sets both
            raise Fault("R317", STOPPED)
        line = json.dumps(message, ensure_ascii=True).encode("ascii") + b"\n"
        try:
            stdin.write(line)
            stdin.flush()
            reply = stdout.readline(MAX_REPLY)
        except OSError:
            reply = b""
        if not reply.endswith(b"\n"):
            self.close()
            if len(reply) >= MAX_REPLY:
                raise Fault("R317", UNREADABLE)
            raise Fault(
                "R317",
                STOPPED,
                help=[f"check that {sys.executable} and its links resolve inside the sandbox"],
            )
        try:
            data = json.loads(reply)
        except (ValueError, RecursionError):
            raise self._unreadable() from None
        if type(data) is not dict:
            raise self._unreadable()
        if "fault" in data:
            raise self._fault(data["fault"])
        if "ok" not in data:
            raise self._unreadable()
        return data["ok"]

    def _unreadable(self) -> Fault:
        self.close()  # a worker that breaks the protocol is not asked anything again
        return Fault("R317", UNREADABLE)

    def _fault(self, raw: Any) -> Fault:
        if type(raw) is list and len(raw) == 3:
            code, message, help = raw
            if (
                type(code) is str
                and code in FAULT_CODES
                and code in ERROR_CODES
                and type(message) is str
                and type(help) is list
                and all(type(line) is str for line in help)
            ):
                return Fault(code, message, help=help)
        return self._unreadable()

    def _decode(self, data: Any, group: Group) -> Any:
        def handle(ref: dict[str, Any]) -> Handle:
            number, name = ref.get("h"), ref.get("t")
            if type(number) is not int or type(name) is not str or len(ref) != 2:
                raise Unreadable("bad handle")
            return Handle(Remote(number), group, self, clean_type_name(name))

        try:
            return decode(data, handle)
        except (Unreadable, RecursionError):
            raise self._unreadable() from None

    def _reference(self, handle: Handle) -> dict[str, int]:
        if type(handle.obj) is not Remote or handle.bridge is not self:
            raise Fault("R303", "a Python object from another run cannot be used here")
        return {"h": handle.obj.id}

    # ------------------------------------------------------------------ the bridge interface

    def load(self, module: str) -> Handle:
        if not self.allows(module):  # the interpreter checks first; fail closed regardless
            raise Fault("S010", f"Python module '{module}' is not declared as a pure module")
        return self._decode(self._request({"op": "load", "module": module}), Group())

    def apply(self, group: Group, fn: Callable[..., Any], args: list[Any]) -> Any:
        name = _NAMES.get(fn)
        if name is None:
            raise Fault(
                "R303", "internal error: this Python operation cannot run in an isolated process"
            )
        payload = [encode(arg, self._reference) for arg in args]
        return self._decode(self._request({"op": "apply", "fn": name, "args": payload}), group)

    def iterate(self, handle: Handle) -> Iterator[Any]:
        group = handle.group.find()
        number = self._request({"op": "iter", "h": self._reference(handle)["h"]})
        if type(number) is not int:
            raise self._unreadable()
        try:
            while True:
                reply = self._request({"op": "next", "it": number})
                if reply == {"done": True}:
                    return
                if type(reply) is not dict or set(reply) != {"item"}:
                    raise self._unreadable()
                yield self._decode(reply["item"], group)
        finally:
            if self.process is not None:
                with contextlib.suppress(Fault):
                    self._request({"op": "drop", "it": number})


def _stop(process: subprocess.Popen[bytes]) -> None:
    """End the worker: closing its input ends its loop; kill it if it does not stop."""
    streams: tuple[IO[bytes] | None, ...] = (process.stdin, process.stdout)
    for stream in streams:
        if stream is not None:
            with contextlib.suppress(OSError):
                stream.close()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


__all__ = [
    "IsolationUnavailable",
    "ProcessModules",
    "Remote",
    "bubblewrap",
    "bubblewrap_command",
    "decode",
    "encode",
    "operations",
    "require_bubblewrap",
]
