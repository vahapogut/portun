"""The approval command (ADR-0089): ``portun run --approvals command`` asks a command that
``[approvals]`` in ``portun.toml`` names, instead of a person on the terminal.

The command is started once for every request. Portun writes one JSON object on one line to
its stdin, then closes it, and reads one JSON object from its stdout::

    {"id": "<the id of the request>", "answer": "yes" | "no" | "always"}

For a menu, use "choose" and an integer index or "other" and a value (ADR-0103).
Anything else is a no (I7: fail closed): an answer for another id, output that is not one
JSON object, an unknown answer, ``always`` where the request does not offer it, a non-zero
exit code, a crash, more than 64 KiB of output, or no answer within the time limit of
``[approvals]``. The time limit is for the whole answer, so output that trickles in does not
extend it, and the command has to exit for its answer to count.

The command is trusted like an MCP server's: it decides what runs, and it is found and
started by the same rules (:mod:`portun.runtime.commands`). Only a validated decision and
any selected value reach the log. Stderr is discarded, so it cannot put text that looks
like Portun's own on the terminal, and the reason for a no is one of the fixed sentences
here, never a quote of its output. When the command exits or is stopped, everything it
started is stopped too: on POSIX its process group, on Windows its job object.
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import IO, Any, Final

from portun.runtime.approval import (
    ANSWERS,
    ApprovalRequest,
    Decision,
    look_alike_warnings,
    validate_choice,
)
from portun.runtime.choice import INVALID_CHOICE

PROTOCOL_VERSION: Final = 6
"""Version 2 added the ``warnings`` of every shown value (ADR-0091); version 3 the kind
``plan`` and the ``plan`` of a request, ``null`` for every other kind (ADR-0096); version 4
the ``excerpts`` of every origin in the summary of a plan: the sentences of the request that
a value comes from (ADR-0097). Version 5 added choices. Version 6 adds publication (ADR-0109)."""
MAX_ANSWER: Final = 64 * 1024
"""The most a command may write to stdout, in bytes."""
_CHUNK: Final = 8192
_POLL: Final = 0.02
_AFTER_EXIT: Final = 2.0
"""How long the output may stay open after the command and its children are stopped."""

NOT_JSON: Final = "the approval command's answer is not valid JSON"
TOO_LONG: Final = "the approval command wrote more than 64 KiB"


class CommandApprover:
    """Ask the command ``argv`` about every request, with the environment ``env`` and the
    folder of ``portun.toml`` as its working folder. ``program`` and ``program_sha256`` say
    which program asks: its path from that folder and the SHA-256 of the file."""

    def __init__(
        self,
        name: str,
        argv: Sequence[str],
        env: Mapping[str, str],
        *,
        folder: str | os.PathLike[str],
        program: str,
        program_sha256: str,
        timeout: float,
        ids: Callable[[], str] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.source = f"command {name}"
        self.argv = list(argv)
        self.env = dict(env)
        self.folder = Path(folder)
        self.program = program
        self.program_sha256 = program_sha256
        self.timeout = timeout
        self._ids = ids if ids is not None else _new_id
        self._clock = clock

    def decide(self, request: ApprovalRequest) -> bool:
        return self.answer(request).approved

    def answer(self, request: ApprovalRequest) -> Decision:
        request_id = self._ids()
        start = self._clock()
        message = request_json(request, request_id, self.program, self.program_sha256)
        data = (json.dumps(message, ensure_ascii=True) + "\n").encode("ascii")
        output, problem = self._run(data)
        decision = (
            Decision("no", self.source, problem=problem)
            if problem is not None
            else _parse(output, request_id, request)
        )
        return replace(
            decision, by=self.source, request_id=request_id, seconds=self._clock() - start
        )

    def _run(self, data: bytes) -> tuple[bytes, str | None]:
        """Start the command, give it ``data``, and wait for it to exit: its output, and the
        problem that makes the answer a no regardless of what it says."""
        posix = sys.platform != "win32"
        flags = 0 if posix else getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            # The command and its arguments come from portun.toml, which the developer
            # writes; nothing a program computes reaches them.
            process = subprocess.Popen(  # noqa: S603
                self.argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=self.folder,
                env=self.env,
                creationflags=flags,
                start_new_session=posix,
            )
        except (OSError, ValueError) as error:
            text = getattr(error, "strerror", None) or "the command is not valid"
            return b"", f"the approval command could not be started: {text}"
        group = _Group(process)
        output = bytearray()
        oversized = threading.Event()
        stdin, stdout, stderr = process.stdin, process.stdout, process.stderr
        threads = [
            threading.Thread(target=_write, args=(stdin, data), daemon=True),
            threading.Thread(target=_read, args=(stdout, output, oversized), daemon=True),
            threading.Thread(target=_drain, args=(stderr,), daemon=True),
        ]
        for thread in threads:
            thread.start()
        problem: str | None = None
        deadline = self._clock() + self.timeout
        try:
            while not group.exited():
                if oversized.is_set():
                    problem = TOO_LONG
                    break
                remaining = deadline - self._clock()
                if remaining <= 0:
                    problem = f"the approval command did not answer within {_seconds(self.timeout)}"
                    break
                time.sleep(min(remaining, _POLL))
        finally:
            # Whatever is still running: the command itself after a problem, and any child
            # it left behind after it exited, which may still hold its output open.
            group.stop()
            for thread in threads:
                thread.join(_AFTER_EXIT)
            group.close()
        if any(thread.is_alive() for thread in threads):
            return bytes(output), problem or "the approval command left its output open"
        for stream in (stdin, stdout, stderr):
            _close(stream)
        if problem is None and oversized.is_set():
            problem = TOO_LONG
        if problem is None:
            code = process.returncode
            if code is not None and code < 0:
                problem = f"the approval command was stopped by signal {-code}"
            elif code != 0:
                problem = f"the approval command exited with code {code}"
        return bytes(output), problem


def request_json(
    request: ApprovalRequest, request_id: str, program: str, sha256: str
) -> dict[str, Any]:
    """The request as the command reads it. ``always`` says whether the answer ``always`` is
    offered; ``remember`` names the allowlist it would add the value to (ADR-0090). Every
    shown value carries the warnings the terminal writes under it (ADR-0091), so a command
    that shows the value to a person somewhere else can show them too."""
    return {
        "version": PROTOCOL_VERSION,
        "id": request_id,
        "kind": request.kind,
        **({"publish": request.publish} if request.kind == "approve" else {}),
        **({"other": request.other} if request.kind == "choose" else {}),
        "function": request.function,
        "location": request.location,
        "prompt": request.prompt,
        "program": {"path": program, "sha256": sha256},
        "shown": [
            {
                "name": shown.name,
                "text": shown.text,
                "label": {
                    "integrity": shown.label.integrity.name.lower(),
                    "confidentiality": shown.label.confidentiality.name.lower(),
                },
                "provenance": [
                    {"name": ref.name, "file": ref.file, "line": ref.line}
                    for ref in sorted(shown.label.provenance)
                ],
                "warnings": [warning.json() for warning in look_alike_warnings(shown.text)],
            }
            for shown in request.shown
        ],
        "always": request.remember is not None,
        "remember": request.remember,
        "plan": request.plan.json() if request.plan is not None else None,
    }


class _DuplicateKey(Exception):
    pass


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for key, value in pairs:
        if key in found:
            raise _DuplicateKey
        found[key] = value
    return found


def _constant(name: str) -> Any:
    raise ValueError(name)  # NaN and Infinity are not JSON


def _parse(output: bytes, request_id: str, request: ApprovalRequest) -> Decision:
    """Only the exact answer shape for this request can authorize it (ADR-0103)."""
    try:
        text = output.decode("utf-8")
    except UnicodeDecodeError:
        return Decision("no", "command", problem="the approval command's answer is not UTF-8 text")
    if not text.strip():
        return Decision("no", "command", problem="the approval command wrote no answer")
    try:
        value = json.loads(text, object_pairs_hook=_pairs, parse_constant=_constant)
    except _DuplicateKey:
        return Decision("no", "command", problem="the approval command's answer has a key twice")
    except (ValueError, RecursionError):
        return Decision("no", "command", problem=NOT_JSON)
    if not isinstance(value, dict):
        return Decision(
            "no", "command", problem="the approval command's answer is not a JSON object"
        )
    if value.get("id") != request_id:
        return Decision(
            "no",
            "command",
            problem="the approval command's answer does not carry the id of this request",
        )
    answer = value.get("answer")
    if request.kind == "choose":
        if answer == "no" and set(value) == {"id", "answer"}:
            return Decision("no", "command")
        if answer == "choose" and set(value) == {"id", "answer", "index"}:
            return validate_choice(request, Decision("choose", "command", index=value["index"]))
        if answer == "other" and set(value) == {"id", "answer", "value"}:
            return validate_choice(request, Decision("other", "command", value=value["value"]))
        return Decision("no", "command", problem=INVALID_CHOICE)
    if set(value) - {"id", "answer"}:
        return Decision(
            "no",
            "command",
            problem="the approval command's answer has a key other than id and answer",
        )
    if not isinstance(answer, str) or answer not in ANSWERS:
        return Decision(
            "no", "command", problem="the approval command's answer is not yes, no or always"
        )
    if answer == "always" and request.remember is None:
        return Decision(
            "no",
            "command",
            problem="the approval command answered always, which this request does not offer",
        )
    return Decision(answer, "command")


def _new_id() -> str:
    return secrets.token_hex(16)  # 128 random bits


def _seconds(value: float) -> str:
    number: float = int(value) if float(value).is_integer() else value
    return f"{number} second" + ("" if number == 1 else "s")


def _write(stream: IO[bytes] | None, data: bytes) -> None:
    if stream is None:
        return
    try:
        stream.write(data)
        stream.flush()
    except (OSError, ValueError):
        pass  # the command stopped reading: what it answers, if anything, decides
    _close(stream)


def _read(stream: IO[bytes] | None, into: bytearray, oversized: threading.Event) -> None:
    """Collect stdout, up to the limit. Each reader closes its own pipe when it is done: a
    child out of reach may hold the pipe open after the answer is given, and only the reader
    knows when it lets go."""
    if stream is None:
        return
    try:
        while chunk := stream.read1(_CHUNK):  # type: ignore[attr-defined]
            if len(into) + len(chunk) > MAX_ANSWER:
                oversized.set()
                return
            into.extend(chunk)
    except (OSError, ValueError):
        return
    finally:
        _close(stream)


def _drain(stream: IO[bytes] | None) -> None:
    """Read stderr and throw it away: never shown, never kept."""
    if stream is None:
        return
    try:
        while stream.read1(_CHUNK):  # type: ignore[attr-defined]
            pass
    except (OSError, ValueError):
        return
    finally:
        _close(stream)


def _close(stream: IO[bytes] | None) -> None:
    if stream is None:
        return
    with contextlib.suppress(OSError, ValueError):
        stream.close()


class _Group:
    """The command and every process it starts.

    On POSIX the command leads a process group of its own (``start_new_session``). Its exit is
    seen without collecting it (``WNOWAIT``), so the group's id cannot be given to another
    process before the group is stopped. On Windows the command is put in a job object, and
    stopping the job stops everything in it."""

    def __init__(self, process: subprocess.Popen[bytes]) -> None:
        self.process = process
        self._job = _Job(process.pid) if sys.platform == "win32" else None

    def exited(self) -> bool:
        if sys.platform == "win32":
            return self.process.poll() is not None
        try:
            found = os.waitid(  # type: ignore[attr-defined,unused-ignore]
                os.P_PID,  # type: ignore[attr-defined,unused-ignore]
                self.process.pid,
                os.WEXITED | os.WNOHANG | os.WNOWAIT,  # type: ignore[attr-defined,unused-ignore]
            )
        except ChildProcessError:
            return True
        return found is not None

    def stop(self) -> None:
        if self._job is not None:
            self._job.terminate()
        else:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(self.process.pid, signal.SIGKILL)  # type: ignore[attr-defined,unused-ignore]
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait()

    def close(self) -> None:
        if self._job is not None:
            self._job.close()


class _Job:
    """A Windows job object that kills its processes when it is closed or terminated. If one
    cannot be made (an old system, a job that forbids it), only the command itself is
    stopped."""

    def __init__(self, pid: int) -> None:
        import ctypes
        from ctypes import wintypes

        self._handle: int | None = None
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined,unused-ignore]
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.SetInformationJobObject.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel32.TerminateJobObject.restype = wintypes.BOOL
        kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        self._kernel32 = kernel32

        class IoCounters(ctypes.Structure):
            _fields_ = [
                (name, ctypes.c_ulonglong)
                for name in ("read", "write", "other", "read_bytes", "write_bytes", "other_bytes")
            ]

        class BasicLimits(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class ExtendedLimits(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", BasicLimits),
                ("IoInfo", IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return
        limits = ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        extended = 9  # JobObjectExtendedLimitInformation
        process = kernel32.OpenProcess(0x0100 | 0x0001, False, pid)  # SET_QUOTA | TERMINATE
        ok = bool(process) and bool(
            kernel32.SetInformationJobObject(
                job, extended, ctypes.byref(limits), ctypes.sizeof(limits)
            )
        )
        ok = ok and bool(kernel32.AssignProcessToJobObject(job, process))
        if process:
            kernel32.CloseHandle(process)
        if not ok:
            kernel32.CloseHandle(job)
            return
        self._handle = job

    def terminate(self) -> None:
        if self._handle is not None:
            self._kernel32.TerminateJobObject(self._handle, 1)

    def close(self) -> None:
        if self._handle is not None:
            self._kernel32.CloseHandle(self._handle)
            self._handle = None
