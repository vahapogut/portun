# The Python bridge

Portun programs use Python in two ways (SPEC §8). This page explains both, what crosses the
boundary, how labels follow Python objects, and what the pure-call window does and does not
protect against.

## Extern modules: trusted code with side effects

```portun
extern python "portun.std.http":
    @source(untrusted)
    @sink(external)
    def fetch(url: dest[str]) -> str
```

The module named in an `extern python` block is imported normally and its functions run
**outside** the window: they are the program's hands, written or chosen by the developer, and
they reach the network, the disk and other services. Every call is checked first (I1–I3,
§6.5) and written to the audit log. Then:

* arguments are converted to plain Python values (records become dicts);
* the result is converted to the declared return type; records are filled by field name from
  dicts, dataclasses or objects with attributes (`R301` if a field is missing, `R303` for a
  value of the wrong type), and the value gets the label of the `@source`;
* an exception, including `SystemExit`, stops the program with `R317`
  (`fetch() raised URLError: ...`); a module or function that cannot be found is `R316`.

Python objects from pure modules (below) cannot be passed to an extern (`R303`): an extern
only ever sees plain data.

`[python] path` in `portun.toml` (default `["."]`, relative to the file) is appended to the
**end** of `sys.path`, so a project file can never shadow a standard or installed module.

## Pure modules: computation without effects

```toml
[python]
pure = ["pandas"]
```

```portun
import pandas as pd

df = pd.DataFrame({"a": [1, 2, 3]})
print(int(df["a"].sum()))
```

A program may import a Python module only if `[python] pure` lists it or a package it belongs
to (`pandas` allows `pandas.io`, not `pandas_extra`). Anything else is `S010`, from the checker
and again at run time (invariant I6). Imports are only allowed at the top level of a program
(`E114`).

All code of a pure module runs inside the **pure-call window**: the import, every attribute,
method call, operator, iteration and conversion to text.

### What crosses the boundary

| From Python | In Portun |
|---|---|
| `str`, `int`, `float`, `bool`, `None` (exact types; subclasses are converted to them) | a copy |
| `list`, `tuple`, `dict` of plain data (plain keys) | a copy: value semantics, as always |
| anything else (modules, objects, functions, numpy arrays, data frames) | a **handle** |
| self-referencing data, or nesting deeper than 100 levels | `R309` |

A handle is an opaque reference to the Python object. It has reference semantics:
`b = a` makes both names refer to the same object, and a method call through either changes
it. Containers that hold handles cannot be compared with `==` (Python would call the objects'
own `__eq__` outside any label check), and handles cannot be dictionary keys (`R303`).

Values going into Python are copied the other way: records become dicts, handles become their
objects. Portun functions cannot be passed to Python (`R303`): Python must never call back into
a Portun program.

Other rules:

* attributes whose name starts with `_` are private to the module and unreachable (`R310`),
  which also keeps `__class__`, `__globals__` and friends out of reach;
* `obj.attr = value` is refused (`R303`); a part read from a Python object can be changed only
  if it is itself a Python object, because plain data arrives as a copy
  (`b.items.append(2)` would change nothing, so it is `R303`);
* an exception raised by Python code is `R317`, with its text escaped;
* a blocked effect (below) is `S011`, a security error, even if the Python code catches the
  error it received.

### How labels follow Python objects

Python code can store anything it is given and change its objects at any time, so Portun
cannot track labels inside them. Instead (ADR-0050):

* **At run time**, handles that may reach each other form an *alias group*. Every operation on
  a handle joins the groups of the handles involved, and the group's label absorbs the labels
  of all inputs and the current control label (the call may have changed the objects). The
  result carries the group's label.
* **In the checker**, one *handle label* covers every Python object of the program: the join of
  the inputs and control labels of every operation on a Python object anywhere in the program.
  The checker repeats its analysis until that label is stable (at most three runs).
* **The runtime uses the checker's handle label as a floor.** An object that was *not* changed
  because a branch did not run still reveals which branch ran; a run-time monitor alone cannot
  see that, the static label can. Both always agree (invariant I8).

The consequence is coarse but sound: once untrusted data enters any Python object, every value
that comes out of a Python object is untrusted. Untrusted data may still flow through Python
to a parameter that accepts it (a message body to a fixed URL); it may not choose a
destination, a command or a branch that guards a sink.

## The pure-call window

The window is an audit hook (`sys.addaudithook`, installed once per process) with a per-thread
flag that is set only while pure code runs (ADR-0047). Inside the window:

* sockets, DNS, subprocesses, `os.system`, `os.exec*`, `os.spawn*`, `os.posix_spawn`, starting
  threads, and every other audited event not on a short allow list are **violations**: the
  operation raises `PermissionError`, and the whole call fails with `S011` even if the code
  caught the error;
* files can be opened for reading, and directories listed, only under the Python installation
  (`sys.prefix`, `sys.base_prefix`, the standard library and site-packages) and the declared
  modules' own files. Other reads fail with `PermissionError` (not a violation: importers probe
  many paths), so the project directory, `.env` files and home directories stay unreadable;
* opening a file for writing, appending or updating is a violation;
* `sys.dont_write_bytecode` is set, so imports leave no `.pyc` files behind.

Outside the window the hook does nothing.

### Limits

The window keeps honest, well-behaved libraries from having effects by accident or through a
compromised input. It is **not** a sandbox against malicious Python code:

* C extensions can make system calls without raising audit events;
* code in the same process can reach interpreter internals and change the hook's state;
* environment variables can be read (with `isolation = "process"`, the worker has none);
* finalizers, `atexit` and signal handlers run outside the window.

Only declare modules you trust as pure, or use process isolation.

### Process isolation

With `isolation = "process"` in `[python]`, pure modules run in a separate worker process
instead of Portun's own. Every operation still runs inside the same window, and on Linux the
worker runs in a [bubblewrap](https://github.com/containers/bubblewrap) sandbox:

* new namespaces for everything, so there is no network at all;
* no environment variables (only `PATH`, `LANG` and `PWD=/`), no capabilities;
* a read-only view of the Python installation, Portun itself and the declared modules; an
  empty private `/tmp`; nothing else from the file system. If a declared module lives in
  your home directory, that module is visible and the rest of the directory is not.

This closes the gaps listed above for the worker: a C extension that makes raw system calls
still cannot reach the network or your files, and code that disables the audit hook only
changes the worker. Portun and the worker exchange plain data as JSON (never pickle); Python
objects stay in the worker, and Portun holds a numbered reference to each one. Labels are
computed by the interpreter exactly as in the default mode. A worker that crashes or sends
anything unexpected stops the program (`R317`).

Process isolation needs Linux and the `bwrap` command (`apt install bubblewrap`,
`dnf install bubblewrap`). Without it, `portun run` and `portun test` refuse to start (exit
code 2) instead of quietly running with less protection; `portun check` does not need it.

Differences from the default mode: integers longer than 4300 digits cannot be returned from
the worker (`R317`), each operation costs a round trip between processes, and the worker
starts with the first import, so module state lasts for one run (one test, with
`portun test`).

## Starter definitions

`defs/` holds declarations for common effects, backed by modules in `portun.std` and
`portun_demo` (SPEC §8.4): `http.portun` (`fetch`, `post`; only `http` and `https`, responses
up to 1 MB, a timeout), `files.portun` (`read_text`, `write_text` with trusted paths),
`shell.portun` (`run`, a dangerous sink that starts the command without a shell, ADR-0052),
`mail.portun` and `issues.portun` (in-memory demo services). Copy what a program needs into it.
