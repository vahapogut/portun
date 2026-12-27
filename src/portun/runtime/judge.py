"""What judges the work of an extern call (S027, ADR-0123 through ADR-0129).

An extern call puts itself into the record of its thread and into the context, and every
thread, task and job that it starts takes it along (:mod:`portun.runtime.relay`). The audit
hook finds it there and has it judge each event. Such a place may outlast everything else.
Python never releases the stack of a daemon thread that is at rest when the program ends, nor
the context that it runs in. A program may keep a context for good. And an object that Python
releases at its very end may still act in one.

So a call is plain data here: words and a flag. What judges it is built once and uses nothing
but what it carries along, as in `relay`: no name of a module, not even a built-in one, because
Python empties those at its end, and no function, class or module of the rest of Portun or of
the program. Whoever keeps a call keeps nothing else alive with it, and what runs in its thread
or in its context is judged whenever it runs. No built-in name is asked while an event is
judged: a test of a program may have a double in the place of one just then.

This is a mistake detector. Native code, and a descriptor that is open already, can be used
without an audit event, and nothing here says what a remote side does.

This module imports nothing of Portun but `relay`.
"""

from __future__ import annotations

import sys

from portun.runtime import relay

# What is built here stays for good, and a test of a program may load Portun while it has a
# double in the place of something in `os` or `sys` (``unittest.mock.patch("os.devnull")``).
# So the operating system is known by the module of Python for it, and asked there.
WINDOWS = "nt" in sys.builtin_module_names
if WINDOWS:
    import nt as system
else:
    import posix as system

TYPE_CHECKING = False  # the names below are for annotations only, which Python never evaluates
if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Any


_FILES = frozenset(
    {
        "tempfile.mkstemp",
        "tempfile.mkdtemp",
        "os.remove",
        "os.rename",
        "os.mkdir",
        "os.rmdir",
        "os.chmod",
        "os.chown",
        "os.truncate",
        "os.link",
        "os.symlink",
        "os.utime",
        "os.setxattr",
        "os.removexattr",
        "os.chflags",
        "os.mkfifo",
        "os.mknod",
        "shutil.rmtree",
        # shutil.copy2 and pathlib copy with one system call since Python 3.12 (ADR-0127).
        "_winapi.CopyFile2",
        "_winapi.CreateJunction",
        "winreg.CreateKey",
        "winreg.DeleteKey",
        "winreg.DeleteValue",
        "winreg.LoadKey",
        "winreg.SaveKey",
        "winreg.SetValue",
    }
)
_NETWORK = frozenset(
    {
        "socket.connect",
        "socket.bind",
        "socket.send",
        "socket.sendto",
        "socket.sendmsg",
        "socket.getaddrinfo",
        "socket.gethostbyname",
        "socket.gethostbyaddr",
        "socket.getnameinfo",
        "socket.gethostbyname_ex",
        # Named pipes: multiprocessing reaches other programs over them (ADR-0127).
        "_winapi.CreateFile",
        "_winapi.CreateNamedPipe",
    }
)
_PROCESS = frozenset(
    {
        "subprocess.Popen",
        "os.system",
        "os.exec",
        "os.spawn",
        "os.posix_spawn",
        "os.startfile",
        "os.startfile/2",
        "os.fork",
        "os.forkpty",
        "os.kill",
        "os.killpg",
        "signal.pidfd_send_signal",
        "_posixsubprocess.fork_exec",
        "_winapi.CreateProcess",
        "_winapi.TerminateProcess",
    }
)
_SIGNALS = frozenset({"os.kill", "os.killpg", "signal.pidfd_send_signal"})

# The garbage collector runs in whatever call needs memory at that moment. An object that it
# releases may still remove its files and end its processes (ADR-0128).
_CLEAN_UP = _SIGNALS | {
    "os.remove",
    "os.rmdir",
    "os.chmod",  # Windows removes a read-only file only after a chmod
    "os.chflags",
    "shutil.rmtree",
    "_winapi.TerminateProcess",
}

# What Python does for itself is no effect of the function that needs it (ADR-0127): on Windows
# a socket pair and a pipe connect the process to itself, an event loop wakes itself over such
# a pair, the first search for the temporary folder writes a test file, find_library() runs
# ldconfig, and a process of its own removes forgotten shared memory. The platform module runs
# uname, file or ver, and IDLE sends what a function prints to its window (ADR-0128).
# Two of these helpers are classes: there it is each function of the class.
_CLASSES = (
    ("platform", "_Processor"),
    ("multiprocessing.resource_tracker", "ResourceTracker"),
)
_PYTHON_ITSELF = (
    *_CLASSES,
    ("socket", "socketpair"),
    ("multiprocessing.connection", "Pipe"),
    ("asyncio.windows_utils", "pipe"),
    ("asyncio.selector_events", "BaseSelectorEventLoop", "_write_to_self"),
    ("asyncio.proactor_events", "BaseProactorEventLoop", "_write_to_self"),
    ("tempfile", "_get_default_tempdir"),
    ("ctypes.util", "find_library"),
    ("platform", "_syscmd_file"),
    ("platform", "_syscmd_ver"),
    ("idlelib.rpc", "SocketIO", "putmessage"),
)
# What the code of such a function has as its name where that is another one than above.
_NAMES_IN_CODE = (
    ("socket", "_fallback_socketpair"),  # `socketpair` on Windows, since 3.11.10 and 3.12.5
    ("platform", "_Processor", "from_subprocess"),
    ("multiprocessing.resource_tracker", "ResourceTracker", "ensure_running"),
    ("multiprocessing.resource_tracker", "ResourceTracker", "_ensure_running_and_write"),
)
# Any line may be the one that opens, renames or removes a log file (ADR-0128).
_LOG_FILE = ("logging", "Handler", "handle")

# The folder of Python's library, or None where it is no folder, as in a frozen program.
_LIBRARY = getattr(sys, "_stdlib_dir", None)

_NULL_DEVICE = "nul" if WINDOWS else "/dev/null"
_WRITE_FLAGS = (
    system.O_WRONLY
    | system.O_RDWR
    | system.O_APPEND
    | system.O_CREAT
    | system.O_TRUNC
    | system.O_EXCL
    | getattr(system, "O_TEMPORARY", 0)
)


def _build(
    thread: Any,
    calls: Any,
    paired: Callable[[Any], bool],
    contents: Callable[[str], Any],
    # Bound here: at its end Python empties the built-in names as well.
    getattr: Callable[..., Any] = getattr,
    isinstance: Callable[..., bool] = isinstance,
    issubclass: Callable[..., bool] = issubclass,
    len: Callable[[Any], int] = len,
    empty: Callable[[], set[Any]] = set,
    made: type = type,
    number: type = int,
    text: type = str,
    raw: type = bytes,
    look: Callable[..., Any] = dict.get,
    # Where an object is, as a number. ``object`` itself is asked and not ``id``: a test may
    # have a double in the place of ``id`` that gives another number at every question.
    where: Callable[[Any], int] = object.__hash__,
    path_of: Callable[[Any], Any] = system.fspath,
    status: Callable[[Any], Any] = system.stat,
    missing: tuple[type[BaseException], ...] = (OSError, ValueError),
    no_text: type[BaseException] = TypeError,
    refused: type[BaseException] = PermissionError,
    windows: bool = WINDOWS,
    null_device: str = _NULL_DEVICE,
    write_flags: int = _WRITE_FLAGS,
    files: frozenset[str] = _FILES,
    network: frozenset[str] = _NETWORK,
    process: frozenset[str] = _PROCESS,
    signals: frozenset[str] = _SIGNALS,
    clean_up: frozenset[str] = _CLEAN_UP,
    python_itself: tuple[tuple[str, ...], ...] = _PYTHON_ITSELF,
    names_in_code: tuple[tuple[str, ...], ...] = _NAMES_IN_CODE,
    log_file: tuple[str, ...] = _LOG_FILE,
    classes: tuple[tuple[str, ...], ...] = _CLASSES,
    library: str | None = _LIBRARY,
    nested: int = 0x10,  # CO_NESTED: a function that is written inside another one
) -> tuple[Any, ...]:
    task_calls = calls.get
    class_names = made.__dict__["__dict__"].__get__  # where Python keeps the names of a class
    plain = made(_build)  # the kind of a function that is written in Python
    # What Python does for itself, by the module and by the file that its code comes from.
    helpers: dict[str, list[tuple[str, ...]]] = {}
    sources: dict[str, dict[str, tuple[str, ...]]] = {}
    for helper in (*python_itself, log_file):
        helpers.setdefault(helper[0], []).append(helper)
    for helper in (*python_itself, *names_in_code, log_file):
        if library is not None:
            slash = "\\" if windows else "/"
            source = library + slash + helper[0].replace(".", slash)
            for file in (source + ".py", source + slash + "__init__.py"):
                sources.setdefault(file, {})[".".join(helper[1:])] = helper
    # The calls that are going on. They need no lock: Python changes and copies a set in one
    # step. A thread that waited here might wait for one that waits for it, as for a signal
    # handler that asks another thread to do something (ADR-0129).
    active: set[Any] = empty()
    ended = [0]  # how many calls have ended

    class Window:
        """A running call: its name, what it may do and what it did. The work that it leaves
        behind keeps it after it has ended: then ``closed`` is the number of its end."""

        __slots__ = ("allowed", "blocked", "closed", "effects", "name")

        def __init__(self, name: str, allowed: frozenset[str]) -> None:
            self.name = name
            self.allowed = allowed
            self.effects = empty()
            self.blocked: tuple[str, str] | None = None  # the first effect and its event
            self.closed = 0

    class Calls:
        """The calls that some work is done for, the innermost last. A thread has them in its
        record and a task in its context, and the audit hook tells them every event. Where
        nobody can tell whose work it is, there are two readings of it (``working``)."""

        __slots__ = ("began", "readings", "started")

        def __init__(self, readings: tuple[Any, ...], started: bool = False) -> None:
            self.readings = readings
            self.started = started  # for a thread that one of them started
            self.began = ended[0]  # how many calls had ended by then

        def told(self, event: str, args: tuple[Any, ...]) -> None:
            """Judge ``event``: note what a running call does, and refuse what no declaration
            allows."""
            effect = classify(event, args)
            if effect is None:
                return
            collecting = thread.__dict__.get("collecting")
            keeps = over_connection(event, args)
            if collecting and (keeps or event in clean_up):
                return
            # A heartbeat keeps the connection that it has. A guess is not enough for that while
            # a call goes on that may be the one that sends. Then all calls of the thread have to
            # allow it, or those of the context if none of the thread goes on. This look comes
            # first: a call that ends after it had not ended when the data was sent.
            for load in (thread.__dict__.get("owners"), task_calls()) if keeps else ():
                reading = load.readings[-1] if load else ()
                if [window for window in reading if not window.closed]:
                    keeps = not [window for window in reading if effect not in window.allowed]
                    break
            # Not always the readings of these calls: a thread and a task may differ.
            readings = working()
            while True:
                # The reading that permits the act holds. If none does, one that stops nobody
                # goes first.
                owners: tuple[Any, ...] = ()
                current: list[Any] = []
                best = -1
                for reading in readings:
                    running = [window for window in reading if not window.closed]
                    found = standing(reading, running, effect, keeps)
                    if found > best:
                        owners, current, best = reading, running, found
                if collecting:
                    current = []
                else:
                    # Each call is asked in turn, and no built-in name: what a double of
                    # ``all`` answers must not pass for "permitted".
                    for window in owners:
                        if (
                            window.closed
                            or effect not in window.effects
                            or effect not in window.allowed
                        ):
                            break
                    else:
                        return  # permitted and recorded before
                # Work that outlived its call, or that an import started, may do what its call
                # declared if the running calls declare it as well (ADR-0126). It is not their
                # act.
                left_over = not current
                if left_over and keeps:
                    return
                if by_python_itself(effect):
                    return
                current = current or [*active]
                lacking = [window for window in (*owners, *current) if effect not in window.allowed]
                for window in current:
                    if not left_over or not lacking:
                        window.effects.add(effect)
                    if not left_over and effect not in window.allowed:
                        window.blocked = window.blocked or (effect, event)
                # The books of a call are read when it has ended. So what was noted before its
                # end is not missed. Another thread may have ended one meanwhile: what came too
                # late for it is judged again, as work that it left behind (I7). Then the other
                # reading may be the one that permits it.
                for window in current:
                    if window.closed:
                        break
                else:
                    break
            if not lacking:
                return
            said = f"blocked extern effect: {effect}"
            if left_over:
                who = "the garbage collector" if collecting else "a background thread"
                said += f" ({who} may do only what {lacking[0].name}() declares)"
            raise refused(said)

        def heirs(self, started: bool = False) -> Any:
            """The calls that a job works for which this thread hands to a pool, or a thread
            that it starts, including delayed work."""
            readings = working()
            return Calls(readings, started) if readings else ()

    def working() -> tuple[Any, ...]:
        """Whose act it is what this thread does now: the calls that it is done for. Where
        nobody can tell, these are two readings. The first is the better guess. The second is
        what there is without a guess: the calls of the thread while one of them goes on, and
        otherwise those of the context. So whatever passes by that alone still passes.

        A call answers for all that happens in the thread in which it runs, and for the job
        that it handed to a pool. The context may be that of another call there: of the one
        that made a task which waited in the loop, or of the one that used an object first
        which keeps a context, as `asyncio.Runner` does. When the calls of the thread have
        ended, a task brings its own.

        A thread that a call started may serve others, as an event loop does. What runs there
        in the context of another call is the act of that one. But the thread may also use an
        object that keeps such a context, and nobody can tell the two apart. Whatever is handed
        on from there, to a job, a thread or a program, is in the same doubt and takes both
        readings along.

        A call that had ended before the thread began, or before the job was handed over,
        cannot have asked it for anything. Its context is there because somebody kept it. And
        a call around one that goes on waits for that one, and asks for nothing."""
        owners, task = thread.__dict__.get("owners") or (), task_calls()
        if not owners or not task:
            only = owners or task
            return only.readings if only else ()
        guess, plain = owners.readings[0], owners.readings[-1]
        if not [window for window in plain if not window.closed]:
            plain = task.readings[-1]
        last, call = guess[-1], task.readings[0][-1]  # who had this done, whose context it is
        asks = not call.closed or call.closed > owners.began
        if [window for window in guess if not window.closed]:
            asks = asks and owners.started and (last.closed or call not in guess)
        if asks:
            guess = task.readings[0]
        return (guess,) if guess == plain else (guess, plain)

    def standing(windows: Any, running: list[Any], effect: str, keeps: bool) -> int:
        """What it means for ``effect`` to be work for these calls, of which some may go on. 3:
        a running call does it, and each of them declares it. 2: they left it behind and
        declare it, or it ``keeps`` a connection. 1: only calls that have ended did not
        declare it, so that a refusal stops nobody. 0: a running call is stopped."""
        for window in running:
            if effect not in window.allowed:
                return 0
        for window in windows:
            if effect not in window.allowed:
                return 1 if running or not keeps else 2
        return 3 if running else 2

    def inside(window: Any) -> Any:
        """The calls that ``window`` works for, a call that begins here, and itself. A call
        may hand its program to an event loop or a timer, which runs it again, for good. Every
        round then works for all rounds before it. What such work may do depends on nothing
        but what they declared, so a call that has ended is left out if one before it may do
        the same."""
        readings = []
        for reading in working():
            kept: list[Any] = []
            for owner in reading:
                for known in kept if owner.closed else ():
                    if known.allowed == owner.allowed:
                        break
                else:
                    kept.append(owner)
            readings.append((*kept, window))
        return Calls((*readings,) or ((window,),))

    def writes(args: tuple[Any, ...]) -> bool:
        """Whether an ``open`` that these arguments describe may change a file."""
        mode = args[1] if len(args) > 1 else None
        flags = args[2] if len(args) > 2 else 0
        if isinstance(mode, text):
            for char in "wax+":
                if char in mode:
                    return True
        if not isinstance(flags, number):
            return True
        return (flags & write_flags) != 0

    def over_connection(event: str, args: tuple[Any, ...]) -> bool:
        """Whether the data can only go to the peer that the socket has already."""
        return event == "socket.send" or (event == "socket.sendmsg" and not args[1])

    def classify(event: str, args: tuple[Any, ...]) -> str | None:
        """What ``event`` does that a declaration has to allow, or None."""
        if event == "open":
            if not args or isinstance(args[0], number) or not writes(args):
                return None
            path = as_text(args[0])
            try:
                # With the methods of ``str`` itself: an object that names a file (``io.FileIO``
                # hands it on as it is) may have others, and it does not say what file it is.
                # Windows knows the null device in capital and in small letters.
                name = text.lower(path) if windows else path
                return None if text.__eq__(name, null_device) else "files"
            except no_text:
                return "files"  # such an object
        if event == "os.mkdir" and args[2:] == (-1,) and folder(args[0]):
            return None  # the folder exists: os.makedirs(path, exist_ok=True) changes nothing
        if event == "os.truncate" and isinstance(args[0], number):
            return None  # an open file, or shared memory, which gets its size this way
        if event in files:
            return "files"
        if event == "sqlite3.connect":
            database = text.__str__(as_text(path_of(args[0])))
            return None if only_read(database) else "files"
        if event == "dbm.open":
            reads = not args[1:] or (isinstance(args[1], text) and text.startswith(args[1], "r"))
            return None if reads else "files"
        if event in process:
            if event in signals and args[1:2] == (0,) and not windows:
                return None  # signal 0 only asks whether the process exists
            return "process"
        if event not in network:
            return None
        if over_connection(event, args):
            for arg in args[:2]:
                if paired(arg):
                    return None  # to the other end of a socket pair: both are in this process
        return "network"

    def as_text(path: Any) -> Any:
        """A name in bytes as text, one character for each byte: what is looked for in a name
        is ASCII in every encoding that a file system has. Anything else stays as it is."""
        return raw.decode(path, "latin-1") if isinstance(path, raw) else path

    def folder(path: Any) -> bool:
        """Whether ``path`` is a folder that exists."""
        try:
            return (status(path).st_mode & 0o170000) == 0o040000
        except missing:
            return False

    def only_read(database: str) -> bool:
        """Whether SQLite keeps ``database`` in memory, or only reads it: its URI has one
        ``mode``, and that one says so. SQLite takes the last one, reads escapes (``%6d``) in
        the name of an option and stops at a ``#``. A name with escapes may be any name, so it
        counts as one that changes something."""
        if not database.startswith("file:"):
            return database == ":memory:"  # anything else is the name of a file as it stands
        name, _, options = database.partition("#")[0].partition("?")
        if name == "file::memory:":
            return True
        modes = []
        for option in options.split("&"):
            key, _, value = option.partition("=")
            if "%" in key:
                return False
            if key == "mode":
                modes.append(value)
        return modes in (["ro"], ["memory"])

    def by_python_itself(effect: str) -> bool:
        """Whether one of the helpers of Python is running: matched by its code. That says
        which file of Python's library it comes from and what its name is there. So a function
        of Python is known behind whatever a library or a test has put in its place, and in a
        module that a program has taken away or put an object of its own in front of. A library
        may also have one of its own in that place that does the work. It is looked for in the
        module that Python lists under its name. What is found there is not remembered. It would
        stay to the last moment of Python, and `logging` leads to the objects of the program."""
        # An exception leads to the frames without a question to `sys`.
        try:
            raise refused
        except refused as error:
            frame = error.__traceback__.tb_frame.f_back
        running: dict[int, Any] = {}
        while frame:
            runs = frame.f_code
            running[where(runs)] = runs
            source = runs.co_filename
            if made(source) is text and source in sources:
                helper = sources[source].get(runs.co_qualname)
                if helper is not None and (helper is not log_file or effect == "files"):
                    return True
            frame = frame.f_back
        for home in helpers:
            names = contents(home)
            if names is None:
                continue
            for helper in helpers[home]:
                if helper is log_file and effect != "files":
                    continue
                found = look(names, helper[1])
                for part in helper[2:]:
                    found = getattr(found, part, None)
                # All functions that an ordinary decorator makes have the same code, also those of
                # the program. They are written inside another function. None that Python has in
                # one of the two classes is, so there such a function does not count.
                skipped = nested if helper in classes else 0
                for code in codes(found):
                    runs = code is not None and running.get(where(code)) is code
                    if runs and not code.co_flags & skipped:
                        return True
        return False

    def codes(found: Any) -> list[Any]:
        """The code that counts for ``found``, which is in the place of a helper: that of a
        function, or of each function of a class, and None for what has none. A stand-in of
        Portun shows what it is around, and so does the wrapper of a library
        (``functools.wraps``), also one of a class. Then that counts, and nothing further
        inside. Behind the stand-in may be a function that shows the one of Python and works
        without it."""
        inner = getattr(found, "__wrapped__", found)
        if not issubclass(made(inner), made):
            return [getattr(inner, "__code__", None)]
        # An object among them may show the code of a function as its own. A class method has
        # none: all that it calls would count with it.
        members = [
            getattr(member, "__wrapped__", member) if made(member) is plain else member
            for member in class_names(inner).values()
        ]
        return [getattr(member, "__code__", None) for member in members]

    return Window, inside, writes, active, ended


# ``importlib.reload`` runs this module again, also while a call is going on. The calls in
# progress are kept once: the end of a call must find the ones that its beginning found.
if "Window" not in globals():
    Window, inside, writes, active, ended = _build(
        relay.thread, relay.calls, relay.paired, relay.contents
    )
