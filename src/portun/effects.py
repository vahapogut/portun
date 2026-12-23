"""Standard library functions whose effect is known, and what a declaration of one must say
(ADR-0075, ``S019``).

A declaration says what a Python function does, and Portun believes it (I1 to I3 are only as
true as the declarations). For the standard library nothing has to be believed: what
``subprocess.getoutput`` or ``shutil.rmtree`` does is known. This table says, for those
functions, which sink a declaration needs and how its result is labelled. A declaration may
ask for more than the table, never for less.

Two places use it. The checker compares by name and imports nothing (:func:`conflicts`), so
the error appears in an editor and in CI. Names are not enough: ``posix.system`` is
``os.system``, and a module of the developer's own can hand out
``from subprocess import getoutput``. So the bridge, which has the object, asks the object
what it is (:func:`behind`) before a program starts.

**This catches a mistake and a shortcut. It is not a guarantee.** It does not look inside a
function: ``def run_it(cmd): return subprocess.getoutput(cmd)`` in a module of the
developer's own, declared without a sink, is accepted, as any declaration of an own module
is. The list is also a list: a module it does not name is not checked. Whoever writes the
program and its Python modules is trusted (threat model); the table removes the easiest way
to be wrong by accident.

Fail closed where the table can: a function it does not name, in a module it names as a
whole, gets the module's requirement, so a function of a later Python version is refused
until someone has looked at it."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any, Final

from portun import ast as A
from portun.declarations import Declarations, ExternInfo
from portun.diagnostics import Diagnostic
from portun.shipped import own_module
from portun.source import Source

DANGEROUS: Final = "dangerous"
EXTERNAL: Final = "external"
LOCAL: Final = "local"

TITLE: Final = "declaration says less than the standard library function does"
MORE: Final = "a declaration may ask for more than this, never for less"
NOT_A_GUARANTEE: Final = (
    "this check catches a mistake, it is not a guarantee: a function of your own that calls "
    "this one is whatever its declaration says"
)
WRAP_A_CLASS: Final = (
    "write a Python function that does the one thing you need, and declare that function "
    "with its sink"
)

RUNS: Final = "runs a command or code"
SENDS: Final = "sends data out of this machine"
FILES: Final = "writes, moves or deletes files"
PROCESS: Final = "changes the running process"
ENVIRONMENT: Final = "reads the environment of the process"
READS: Final = "reads what is in a file"


@dataclass(frozen=True, slots=True)
class Rule:
    """What a declaration of one function must say."""

    sink: str | None = None
    """The kind of sink; ``dangerous`` is accepted wherever another kind is required."""
    why: str = ""
    paths: tuple[str, ...] | None = None
    """For a ``local`` sink: the parameters that must be ``trusted[...]``. ``None``: all."""
    untrusted: bool = False
    private: bool = False


@dataclass(frozen=True, slots=True)
class Module:
    default: Rule | None = None
    """For a function the table does not name. ``None``: only the named ones are checked."""
    functions: dict[str, Rule | None] = field(default_factory=dict)
    """Named functions; ``None`` marks one without effects."""
    prefixes: dict[str, Rule] = field(default_factory=dict)
    classes: frozenset[str] = frozenset()
    """Classes that cannot be declared as a function: their methods would be called through
    a handle, where no sink is declared."""
    returns: dict[str, str] = field(default_factory=dict)
    """Functions that return an object of one of the classes: the same problem."""
    subpackages: bool = False
    optional: frozenset[str] = frozenset()
    """Names that only some platforms or Python versions have."""
    missing_on_some_platforms: bool = False


def _all(rule: Rule | None, *names: str) -> dict[str, Rule | None]:
    return dict.fromkeys(names, rule)


_COMMAND = Rule(DANGEROUS, RUNS, untrusted=True, private=True)
_CODE = Rule(DANGEROUS, RUNS)
_REQUEST = Rule(EXTERNAL, SENDS, untrusted=True)
_CHANGES = Rule(DANGEROUS, PROCESS)
_CONTENTS = Rule(None, READS, untrusted=True, private=True)


def _path(*names: str) -> Rule:
    return Rule(LOCAL, FILES, paths=names)


_OPEN = Rule(LOCAL, FILES, paths=("file",), untrusted=True, private=True)
_READ = Rule(LOCAL, READS, paths=("filename",), untrusted=True, private=True)
"""``open`` for reading under another name: the program chooses the file, as it does for
``read_text``, so the path is trusted and the call is a ``local`` sink."""

MODULES: Final[dict[str, Module]] = {
    # ------------------------------------------------------------- runs a command or code
    "subprocess": Module(
        default=_COMMAND,
        functions=_all(None, "list2cmdline"),
        classes=frozenset({"Popen"}),
    ),
    "pty": Module(default=_COMMAND, missing_on_some_platforms=True),
    "runpy": Module(default=_CODE),
    "importlib": Module(default=_CODE, subpackages=True),
    "importlib.metadata": Module(),
    "importlib.resources": Module(),
    "ctypes": Module(
        default=_CODE,
        subpackages=True,
        classes=frozenset({"CDLL", "PyDLL", "WinDLL", "OleDLL", "LibraryLoader"}),
        optional=frozenset({"WinDLL", "OleDLL"}),
    ),
    "pickle": Module(functions=_all(_CODE, "load", "loads"), classes=frozenset({"Unpickler"})),
    "marshal": Module(functions=_all(_CODE, "load", "loads")),
    "shelve": Module(default=_CODE, classes=frozenset({"Shelf", "BsdDbShelf", "DbfilenameShelf"})),
    "builtins": Module(
        functions={
            **_all(_CODE, "eval", "exec", "compile", "__import__", "breakpoint"),
            "open": _OPEN,
        }
    ),
    "io": Module(
        functions={"open": _OPEN, "open_code": Rule(LOCAL, FILES, ("path",), True, True)},
        classes=frozenset({"FileIO"}),
    ),
    # Code given as text or as a callable, run under another name; a debugger or a console
    # hands the process to whoever types.
    "timeit": Module(
        default=_CODE, functions=_all(None, "default_timer"), classes=frozenset({"Timer"})
    ),
    "cProfile": Module(default=_CODE, classes=frozenset({"Profile"})),
    "profile": Module(default=_CODE, classes=frozenset({"Profile"})),
    "pdb": Module(default=_CODE, classes=frozenset({"Pdb"})),
    "bdb": Module(default=_CODE, classes=frozenset({"Bdb", "Breakpoint"})),
    "trace": Module(default=_CODE, classes=frozenset({"Trace", "CoverageResults"})),
    "code": Module(
        default=_CODE, classes=frozenset({"InteractiveInterpreter", "InteractiveConsole"})
    ),
    "codeop": Module(default=_CODE, classes=frozenset({"Compile", "CommandCompiler"})),
    # Imports, runs or configures by a name or a text it is given. A doctest is code in a
    # docstring; `pydoc` imports what it documents and pages through a command; a `.pth`
    # file in a site directory is run line by line; a logging configuration names
    # callables, and `listen` takes one from a socket.
    "doctest": Module(
        default=_CODE,
        classes=frozenset({"DocTestRunner", "DebugRunner", "DocTestFinder", "DocTestParser"}),
    ),
    "pydoc": Module(
        default=_CODE, classes=frozenset({"Helper", "HTMLDoc", "TextDoc", "ModuleScanner"})
    ),
    "site": Module(
        default=_CODE,
        functions=_all(None, "getsitepackages", "getuserbase", "getusersitepackages"),
    ),
    "zipimport": Module(default=_CODE, classes=frozenset({"zipimporter"})),
    "logging.config": Module(
        default=_CODE, classes=frozenset({"DictConfigurator", "BaseConfigurator"})
    ),
    "pkgutil": Module(functions=_all(_CODE, "resolve_name")),
    # Only the two functions that start a program; the rest of asyncio is not judged.
    "asyncio": Module(
        functions=_all(_COMMAND, "create_subprocess_exec", "create_subprocess_shell")
    ),
    "asyncio.subprocess": Module(default=_COMMAND, classes=frozenset({"Process"})),
    # ------------------------------------------------------------- sends data out
    "urllib.request": Module(
        default=_REQUEST,
        functions=_all(
            None,
            "pathname2url",
            "url2pathname",
            "getproxies",
            "parse_http_list",
            "parse_keqv_list",
            "quote",
            "unquote",
            "urlparse",
            "urlsplit",
            "urljoin",
            "urlunparse",
        ),
        classes=frozenset(
            {"Request", "OpenerDirector", "HTTPHandler", "HTTPSHandler", "ProxyHandler"}
        ),
    ),
    "http.client": Module(
        default=_REQUEST,
        classes=frozenset({"HTTPConnection", "HTTPSConnection", "HTTPResponse"}),
    ),
    "smtplib": Module(
        default=_REQUEST,
        functions=_all(None, "quoteaddr", "quotedata"),
        classes=frozenset({"SMTP", "SMTP_SSL", "LMTP"}),
    ),
    "ftplib": Module(default=_REQUEST, classes=frozenset({"FTP", "FTP_TLS"})),
    "poplib": Module(default=_REQUEST, classes=frozenset({"POP3", "POP3_SSL"})),
    "imaplib": Module(default=_REQUEST, classes=frozenset({"IMAP4", "IMAP4_SSL", "IMAP4_stream"})),
    "socket": Module(
        default=_REQUEST,
        functions=_all(
            None,
            "gethostname",
            "getdefaulttimeout",
            "inet_aton",
            "inet_ntoa",
            "inet_pton",
            "inet_ntop",
            "htons",
            "htonl",
            "ntohs",
            "ntohl",
            "has_dualstack_ipv6",
        ),
        classes=frozenset({"socket", "SocketIO"}),
    ),
    "ssl": Module(
        default=_REQUEST,
        functions=_all(
            None,
            "get_default_verify_paths",
            "cert_time_to_seconds",
            "DER_cert_to_PEM_cert",
            "PEM_cert_to_DER_cert",
        ),
        classes=frozenset({"SSLContext", "SSLSocket", "SSLObject"}),
    ),
    "xmlrpc.client": Module(
        default=_REQUEST,
        functions=_all(None, "dumps", "loads", "escape"),
        classes=frozenset({"ServerProxy", "Transport", "SafeTransport"}),
    ),
    "webbrowser": Module(default=Rule(EXTERNAL, SENDS)),
    # ------------------------------------------------------------- writes, moves, deletes
    "shutil": Module(
        default=Rule(LOCAL, FILES),
        functions=_all(
            None,
            "which",
            "disk_usage",
            "get_terminal_size",
            "get_archive_formats",
            "get_unpack_formats",
            "ignore_patterns",
        ),
    ),
    "tempfile": Module(
        default=Rule(LOCAL, FILES),
        functions={
            **_all(None, "gettempdir", "gettempdirb", "gettempprefix", "gettempprefixb"),
            **_all(
                Rule(LOCAL, FILES, untrusted=True, private=True),
                "TemporaryFile",
                "NamedTemporaryFile",
            ),
        },
        classes=frozenset({"TemporaryDirectory", "SpooledTemporaryFile"}),
    ),
    "pathlib": Module(
        classes=frozenset({"Path", "PosixPath", "WindowsPath"}),
    ),
    # Archives: the object does the work, and `extractall` writes wherever the archive
    # says. `shutil.unpack_archive` is a function and a `local` sink above.
    # `open` under other names.
    "codecs": Module(functions={"open": Rule(LOCAL, FILES, ("filename",), True, True)}),
    "tokenize": Module(functions={"open": _READ}),
    "linecache": Module(default=_READ, functions=_all(None, "clearcache")),
    "zipfile": Module(classes=frozenset({"ZipFile", "PyZipFile", "Path"})),
    "tarfile": Module(classes=frozenset({"TarFile"}), returns={"open": "TarFile"}),
    # ------------------------------------------------------------- os: a little of each
    "os": Module(
        # Fail closed: `os` is where most effects live, so a function nobody has looked at
        # is refused, not accepted.
        default=Rule(DANGEROUS, "is not on the list of `os` functions without effects"),
        prefixes={"exec": _COMMAND, "spawn": _COMMAND},
        functions={
            **_all(_COMMAND, "system", "popen", "startfile", "posix_spawn", "posix_spawnp"),
            **_all(_CODE, "fork", "forkpty"),
            **_all(
                _path("path"),
                "remove",
                "unlink",
                "rmdir",
                "mkdir",
                "chmod",
                "lchmod",
                "chown",
                "lchown",
                "truncate",
                "utime",
                "mkfifo",
                "mknod",
                "open",
            ),
            **_all(_path("name"), "removedirs", "makedirs"),
            **_all(_path("src", "dst"), "rename", "replace", "link", "symlink"),
            "renames": _path("old", "new"),
            "write": _path("fd"),
            **_all(
                _CHANGES,
                "putenv",
                "unsetenv",
                "chdir",
                "fchdir",
                "kill",
                "killpg",
                "abort",
                "_exit",
                "umask",
            ),
            **_all(Rule(None, ENVIRONMENT, private=True), "getenv", "getenvb"),
            "read": _CONTENTS,
            **_all(
                None,
                "getcwd",
                "getcwdb",
                "listdir",
                "scandir",
                "walk",
                "stat",
                "lstat",
                "fstat",
                "access",
                "readlink",
                "getpid",
                "getppid",
                "getuid",
                "getgid",
                "geteuid",
                "getegid",
                "getlogin",
                "cpu_count",
                "process_cpu_count",
                "uname",
                "times",
                "urandom",
                "fspath",
                "fsencode",
                "fsdecode",
                "get_terminal_size",
                "strerror",
                "get_exec_path",
                "getloadavg",
                "isatty",
            ),
        },
        optional=frozenset(
            {
                "startfile",
                "posix_spawn",
                "posix_spawnp",
                "fork",
                "forkpty",
                "lchmod",
                "chown",
                "lchown",
                "mkfifo",
                "mknod",
                "fchdir",
                "killpg",
                "getenvb",
                "getuid",
                "getgid",
                "geteuid",
                "getegid",
                "uname",
                "getloadavg",
                "process_cpu_count",
            }
        ),
    ),
    # ------------------------------------------------------------- changes the process
    "sys": Module(functions=_all(_CHANGES, "exit", "settrace", "setprofile")),
    "signal": Module(
        default=_CHANGES, functions=_all(None, "getsignal", "strsignal", "valid_signals")
    ),
}

ALIASES: Final[dict[str, str]] = {
    # The modules that define what a public module hands out. `os.system` is `posix.system`
    # or `nt.system`: declared under that name, it is the same function.
    "posix": "os",
    "nt": "os",
    "_socket": "socket",
    "_ssl": "ssl",
    "_signal": "signal",
    "_pickle": "pickle",
    "_ctypes": "ctypes",
    "_io": "io",
    "_pyio": "io",
    "_posixsubprocess": "subprocess",
}


def _module(name: str) -> tuple[str, Module] | None:
    """The table entry for the Python module ``name``, with the name the table uses."""
    canonical = ALIASES.get(name, name)
    entry = MODULES.get(canonical)
    if entry is not None:
        return canonical, entry
    parts = canonical.split(".")
    for end in range(len(parts) - 1, 0, -1):
        parent = ".".join(parts[:end])
        entry = MODULES.get(parent)
        if entry is not None:
            return (canonical, entry) if entry.subpackages else None
    return None


def rule(module: str, name: str) -> Rule | None:
    """What a declaration of ``module.name`` must say; ``None`` if nothing."""
    found = _module(module)
    if found is None:
        return None
    _, entry = found
    if name in entry.functions:
        return entry.functions[name]
    for prefix, prefixed in entry.prefixes.items():
        if name.startswith(prefix):
            return prefixed
    return entry.default


def is_class(module: str, name: str) -> bool:
    found = _module(module)
    return found is not None and name in found[1].classes


def shown(module: str) -> str:
    """The module name a message uses: the public one (``os``, not ``nt``)."""
    return ALIASES.get(module, module)


def named() -> Iterator[tuple[str, str, bool]]:
    """Every function and class the table names: ``(module, name, optional)``. A test walks
    this and fails when a name does not exist in the Python that runs it."""
    for module, entry in MODULES.items():
        for name in (*entry.functions, *entry.classes, *entry.returns):
            yield module, name, entry.missing_on_some_platforms or name in entry.optional


def _article(kind: str) -> str:
    return "an" if kind[0] in "aeiou" else "a"


def shortfall(info: ExternInfo, wanted: Rule) -> list[str]:
    """What the declaration ``info`` lacks of ``wanted``, in words. Empty: it says enough."""
    found: list[str] = []
    kind = info.sink.kind.value if info.sink is not None else None
    if wanted.sink is not None and kind != DANGEROUS:
        if kind != wanted.sink:
            text = f"it must be {_article(wanted.sink)} `{wanted.sink}` sink"
            if kind is not None:
                text += f", not {_article(kind)} `{kind}` one"
            found.append(text)
        elif wanted.sink == LOCAL:
            for param in info.params:
                if wanted.paths is not None and param.name not in wanted.paths:
                    continue
                if param.qualifier != "trusted":
                    found.append(f"parameter `{param.name}` must be `trusted[...]`")
    if info.returns is not None and info.returns.name != "None":
        flags = [
            flag
            for flag, need, given in (
                ("untrusted", wanted.untrusted, info.source_untrusted),
                ("private", wanted.private, info.source_private or info.returns_private),
            )
            if need and not given
        ]
        if flags:
            found.append("the result must be " + " and ".join(f"`{flag}`" for flag in flags))
    if wanted.untrusted:
        for path in sorted(info.trusted_fields):
            found.append(f"field `{path}` of the result must not be `trusted[...]`")
    return found


@dataclass(frozen=True, slots=True)
class Finding:
    label: str
    help: list[str]


def _judge(info: ExternInfo, module: str, name: str) -> Finding | None:
    """Compare ``info`` with what the table says about ``module.name``."""
    where = f"{shown(module)}.{name}"
    if is_class(module, name):
        label = f"`{where}` is a class: its methods would be called without a sink"
        return Finding(label, [WRAP_A_CLASS, NOT_A_GUARANTEE])
    found = _module(module)
    if found is not None and name in found[1].returns:
        made = f"{shown(module)}.{found[1].returns[name]}"
        label = f"`{where}` returns a `{made}`: its methods would be called without a sink"
        return Finding(label, [WRAP_A_CLASS, NOT_A_GUARANTEE])
    wanted = rule(module, name)
    if wanted is None:
        return None
    lacking = shortfall(info, wanted)
    if not lacking:
        return None
    hints = [f"{where} {wanted.why}", MORE, NOT_A_GUARANTEE]
    if wanted.untrusted and info.trusted_fields:
        hints.insert(1, "the other party controls the response, including its fields")
    return Finding("; ".join(lacking), hints)


def conflicts(module: A.Module, declarations: Declarations, source: Source) -> list[Diagnostic]:
    """``S019`` for every declared function that the table names and that says less.

    By name only: nothing is imported, so ``portun check`` stays a check. Portun's own
    modules are compared with their shipped definitions instead (``S017``)."""
    found: list[Diagnostic] = []
    for block in module.body:
        if not isinstance(block, A.ExternBlock) or block.kind != "python":
            continue  # a server name is not a Python module (ADR-0085)
        if own_module(block.module):
            continue
        for fn in block.functions:
            info = declarations.externs.get(fn.name)
            if info is None or info.node is not fn:
                continue
            finding = _judge(info, block.module, fn.name)
            if finding is not None:
                found.append(
                    Diagnostic(
                        code="S019",
                        message=TITLE,
                        file=source.path,
                        span=fn.name_span,
                        label=finding.label,
                        help=finding.help,
                    )
                )
    return found


def _identity(function: Any) -> tuple[str, str, bool] | None:
    """What a Python object says it is: ``(module, top-level name, is a part of it)``.

    A function names the module that defines it (``os.system`` says ``nt`` or ``posix``),
    whatever module handed it out. A bound method names its class."""
    target = getattr(function, "__func__", function)
    module = getattr(target, "__module__", None)
    qualname = getattr(target, "__qualname__", None)
    if not isinstance(module, str) or not isinstance(qualname, str):
        owner = getattr(function, "__self__", None)
        cls = type(owner) if owner is not None and not _is_module(owner) else type(function)
        module, qualname = cls.__module__, cls.__qualname__ + ".<object>"
        if not isinstance(module, str):
            return None
    top, _, rest = qualname.partition(".")
    return module, top, bool(rest)


def _is_module(value: Any) -> bool:
    return type(value).__name__ == "module"


def behind(info: ExternInfo, function: Any) -> Finding | None:
    """``S019`` for the Python object behind a declaration (ADR-0075, the bridge's half).

    The checker saw the declared name. This sees the object: a listed function that a
    module of the developer's own re-exports, a method of a listed class, or a class of a
    listed module that the table does not name."""
    identity = _identity(function)
    if identity is None:
        return None
    module, top, part = identity
    if _module(module) is None:
        return None
    where = f"{shown(module)}.{top}"
    same = shown(info.module) == shown(module) and info.name == top and not part
    prefix = "" if same else f"`{info.module}.{info.name}` is `{where}`: "
    if is_class(module, top) or (isinstance(function, type) and rule(module, top) is not None):
        if part:
            label = (
                f"`{info.module}.{info.name}` is a method of the class `{where}`: declare a "
                "function of your own that does the one thing you need"
            )
        else:
            label = prefix + (f"`{where}` is a class: its methods would be called without a sink")
        return Finding(label, [WRAP_A_CLASS, NOT_A_GUARANTEE])
    finding = _judge(info, module, top)
    if finding is None:
        return None
    return Finding(prefix + finding.label, finding.help)


__all__ = [
    "MODULES",
    "Finding",
    "Rule",
    "behind",
    "conflicts",
    "is_class",
    "named",
    "rule",
    "shortfall",
]
