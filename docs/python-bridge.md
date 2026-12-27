# The Python bridge

Portun programs use Python in two ways (SPEC §8). This page explains both, what crosses the
boundary, how labels follow Python objects, and what the pure-call window does and does not
protect against.

## Extern modules: trusted code with side effects

```portun
extern python "portun.std.http":
    @source(untrusted, private)
    @sink(external)
    def fetch(url: dest[str]) -> str
```

The module named in an `extern python` block is imported normally and its functions run
under the [extern effect rules](#observed-extern-effects). Portun checks arguments
and control before the call (I1–I3, §6.5).

* arguments are converted to plain Python values (records become dicts);
* the result is converted to the declared return type; records are filled by field name from
  dicts, dataclasses or objects with attributes (`R301` if a field is missing, `R303` for a
  value of the wrong type), and the value gets the label of the `@source`;
* an exception, including `SystemExit`, stops the program with `R317`
  (`fetch() raised URLError: ...`).

Before the first statement of a program runs, every declared extern module is imported and
every declaration is compared with its Python function (ADR-0074). The declared parameters
must be the first parameters of the function, with the same names in the same order; a
Python parameter that is left out needs a default value; a function with `*args` or
`**kwargs`, or one whose parameters Python cannot show, cannot be declared. Otherwise the
program does not start (`S018`). Arguments are passed by name, except to parameters that
Python takes by position only. A module or function that cannot be found is `R316`, also
before the program starts. For anything that does not fit, write a small Python function
of your own with named parameters and declare that one: `json.loads` takes `**kw`, so a
module of yours with `def parse_limits(text): return json.loads(text)` is what a program
declares.

### Standard library functions

For functions of the standard library whose effect is known, a declaration must say at least
what the function does (`S019`, ADR-0075): `subprocess.getoutput` is a `dangerous` sink,
`urllib.request.urlopen` an `external` one, `shutil.rmtree` a `local` one with trusted
paths, and their results are labelled as what they are. The page of
[`S019`](errors/S019.md) has the table. `portun check` goes by the declared names. At the
same moment as the comparison above, before the first statement, the bridge asks each
Python object what it is, so `from subprocess import getoutput` in a module of your own,
declared there without its sink, does not start a program. A class such as `smtplib.SMTP`
cannot be declared: wrap the one call you need in a function and give that its sink.

## Observed extern effects

The static table cannot see through a wrapper. At runtime a CPython audit hook
checks [declared permissions](spec.md) until conversion finishes, including
properties on returned objects. It observes files opened for writing, other
changes to files and to the Windows registry, DNS, connections, named pipes,
datagrams, data sent over a connection that is already open, and starting or
ending a process.
The few functions that raise no event, such as `send` on a socket, report to it.
A connection to localhost counts. Opening a SQLite database counts as a file
change, except in memory or with `mode=ro` in a `file:` URI, as in
`sqlite3.connect("file:shop.db?mode=ro", uri=True)`. The null device,
files that are already open, a socket pair within the process and what Python
does for itself, such as its first search for the temporary folder, do not
count. Neither do the log files that a handler of the `logging` module opens,
renames or removes when a function logs. Making a handler counts if it opens
its file at once, which is the default, and so does sending log records over
the network. Bytecode caching pauses during calls.

Portun knows what Python does for itself, and the log files, by the function of
Python that runs, such as `Handler.handle` of `logging`. A function that a
library puts in the place of one of these counts as that one, and what it does
itself is not checked. If a decorator has made it, what other functions with
that decorator do is not checked either. If it says which function it is around,
as `functools.wraps` does, only that one counts. There are two exceptions. A
function around `socket.socketpair` that was there before the first Portun
program counts as a whole. In the classes `platform._Processor` and
`multiprocessing.resource_tracker.ResourceTracker` a function that is written
inside another one, as those of most decorators are, does not count. Any other
file that a handler of `logging` changes is not checked either, also when it
runs a Portun program and a call of that program does it.

Portun puts the hook in place when a program first imports a pure module or
loads an extern module. If Python refuses the hook, no Python code of the
program runs ([`S028`](errors/S028.md)). A socket pair that a Python program
around Portun made before that moment is not known as one: sending over it
counts as network activity. The same holds for a pair that the program makes
later with a `socketpair` that it took from the module `socket` before that
moment.

A forbidden event raises `S027` even if the function swallows the exception.
The hook detects mistakes. Module loading before the call, writes to files that
are already open or to `syslog`, `ATTACH` in SQLite, native code that does its
own input and output, and MCP server internals are outside its coverage. It
cannot verify remote intent or source labels. Model requests, approval commands
and scripted extern answers run separately. The pure-module window remains
stricter.

The hook misses more than that:

- A SQLite name with `mode=ro` or `mode=memory` that is opened without
  `uri=True`. The hook is told only the name. Some builds of SQLite, such as the
  one in Python for Windows from python.org, then take the whole text for a file
  name and create a database there.
- The two files that SQLite keeps beside a database in WAL mode, such as
  `shop.db-wal` and `shop.db-shm`. Reading the database with `mode=ro` may
  create them and leave them there.
- `VACUUM INTO` over a connection that was opened for reading.
- Data sent over a connection of `multiprocessing` that is already open.
- Data that is written straight to the descriptor of an open connection with
  `os.write` or `os.sendfile`. Outside Windows asyncio sends a file that way
  (`loop.sendfile`, `loop.sock_sendfile`).
- Data that is sent over an open connection for a call that goes on, where the
  event loop of another call handed the work to a thread or to a pool without
  the context of the call, as `run_in_executor` does and `asyncio.to_thread`
  does not. It passes if the other call ends after that and before the data is
  sent.
- Work that is handed to another interpreter (Python 3.14) or to a worker
  process that already runs.
- What a Python program around Portun took from the class of the thread pools
  or of the Windows event loop before it ran its first Portun program, such as
  a `submit` that it keeps under a name of its own. With `portun run` nothing
  of a program is loaded before Portun is in place.
- The module of the Windows event loop, or the base of the thread pools
  together with the module of the pools, after a program has run it again with
  `importlib.reload`. A copy of such a module that a program builds from its
  file and keeps out of `sys.modules` and off its package.
- The class of the Windows event loop that a call takes out of `sys.modules`
  while another thread is still importing its module.
- A function that a caller takes from behind one of Portun's stand-ins
  (`__wrapped__`). `send` on a socket and the other functions that raise no
  event then report nothing, and a thread that is started that way works for
  nobody. The stand-in for `submit` shows no function behind it.
- The functions that raise no event, `socketpair` and the start of a thread,
  once another function stands in their place again: after a library has put
  back what it found there before the first Portun program, or a test has
  taken away a double that stood there at that moment. Portun puts these
  stand-ins in place once. Those of the thread pools and of the Windows event
  loop are put in again once nothing holds the old one any more: a program that
  keeps the method that it took from the class (`submit = pool.submit`) keeps
  Portun from noticing.
- What a call leaves to be done after it has ended, outside its threads and
  tasks: an exit function, `weakref.finalize` or the callback of a weak
  reference that it registers, or what an object does when Python releases it
  later.
- What an object does that Python releases at the end of a thread. That may be a
  value that the thread put into a `threading.local` or a context variable; in a
  thread that `_thread.start_new_thread` started, its function, the arguments,
  the result or the error that ended it; what a `threading.Timer` or an object
  of your own class based on `threading.Thread` keeps, or what you add to a
  plain `threading.Thread`, if nothing else holds that object; or whatever else
  Python keeps for the thread, such as its trace function.
- On Python 3.14, a job that a thread of a call hands to an event loop. The
  code of a thread runs in a context of its own there, and the job is judged
  by whoever started the loop. Python started with
  `-X thread_inherit_context=1` judges it by the call, as Python 3.11 to 3.13
  do. The tests run on Python 3.11 to 3.13.

Calls that run at the same time are told apart with the help of Python's global
interpreter lock. A free-threaded build of Python runs without it and is not
supported.

What `open()` opens for writing counts as a file, also when it is a named pipe
on Windows, a FIFO or a file on a network share. `@sink(local)` permits it.

### Background work

The threads and event-loop tasks that a call starts belong to that call, and so
do the jobs that it hands to a `ThreadPoolExecutor` of `concurrent.futures`,
also when a library has put a measuring wrapper around `submit`. A library that
put its wrapper there before the first Portun program and takes it away later
finds Portun's stand-in in the class, and its wrapper stays. A test double in
the place of `submit` stays as it is if it is one of `unittest.mock`, or if
Python does not hand it the pool, as with a callable object or a static method.
A job belongs to the call if such a double passes it on to what it found in that
place, and that was Portun's stand-in: it is there once a Portun program has run
while no double stood in its place. A double from before that found the function
of Python: its job belongs to the thread of the pool that runs it, as described
next, and so does a job that a double hands to the pool in a way of its own. A
function that a test puts there counts as a wrapper. When a tool hands work to
an event loop of its module that a helper thread runs, the tool needs the
declaration, whoever started the loop. That holds for two programs that run at
the same time as well, and what the call that started the thread declares passes
there too while that call goes on. A call that runs a loop itself, or as a job
of a pool, answers for all that the loop does while the call goes on, whoever
handed it over: that call needs the declaration, and its audit entry lists the
effect. So does a call that starts a thread to run a loop in which a call that
had ended by then left work. What runs in a copy of the context of a call
(`contextvars.copy_context()`) belongs to that call as well, unless another call
that is still going on runs it: in its own thread, as a job of a pool, or in a
thread that it started after the first one had ended. Where the work of two
running calls meets in a thread that one of them started, Portun cannot always
tell whose it is: an `asyncio.Runner` keeps the context of the call that used it
first. What one of the two declares passes there. What neither declares stops
the call whose context it is, and what both declare is listed in the audit entry
of that call, even if it only waits. Other work that is handed over belongs to
the helper that does it, as described next, and not to the call that hands it
over: a job for a `multiprocessing.pool.ThreadPool`, an item for a thread that
reads a queue, the function that a `Future` calls when its job is done.

A helper that outlives its call, or that starts when its module is imported,
goes on working between calls: a queue worker, a heartbeat, a batched sender. It
may do what the call that started it declares. An import sets no limit. So start
such a pool or worker when the module is imported if several tools share it:
started by the first tool that needs it, it may do only what that tool declares.
The jobs of a `ThreadPoolExecutor` do not need that, because each belongs to the
call that hands it over; what a `Future` calls when its job is done does. Such a
pool starts a thread with each job that finds none free. To start all of them
with the module, hand it that many jobs at once there, such as jobs that wait
for one another at a `threading.Barrier`. While another call runs, the helper
may do only what that call declares as well. Otherwise the helper gets a
`PermissionError` that names the function, and the call goes on. A helper may
always send over a connection that it has open. The one exception is a helper
that works in a thread which a call started that is still going on, itself or
through a program that it runs, or that work in such a thread has started. The
data may be that call's own there, so that call needs the declaration. If a call
of a program that it runs started the thread, that one needs it too, or the one
that left the helper behind. A call that runs the loop itself in which the
helper works answers for it, as described above, and so is stopped for what it
does not declare. No audit entry lists what it does between calls, and a refusal
after the last call cannot change the outcome of the program. These rules hold
until Python itself ends.

Python's garbage collector may release objects of other code in the middle of
a call. Such an object may remove its files, end its processes and use the
connection that it has open. Whatever else it does follows the rule for a
helper. The call goes on in both cases, and no audit entry lists the clean-up.
Ctrl-C that arrives in the moment in which the collector works can be lost:
Python drops what a callback of the collector raises. Press it again.

A signal handler runs in the main thread, in the middle of whatever goes on
there. If that is a call, what the handler does counts for it.

Other threads of a Python program that runs Portun are not observed.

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

A module is either pure or the home of sources and sinks, never both: if a program imports
any pure module, an `extern python` block with a `@source` or a `@sink` must not name a
module that `[python] pure` covers, a package around one, or a submodule of one (`S015`). A
source is only labelled, and a sink only checked, when it is called as an extern function.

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

### Only declared code crosses

A Python object leads to other objects, and a module leads to every module it imported:
`json.codecs.sys.modules` is the table of all modules of the process, including the ones
behind the program's sinks. A function taken from there would run as a pure call, without the
checks of a sink. So three kinds of objects become values of the program only under
conditions (ADR-0066), wherever they come from: an attribute, the result of a call, an item
of a list, tuple or dict, or a step of a loop.

| Object | Crosses if |
|---|---|
| a module | it is declared in `[python] pure`, or is a submodule of a declared package, or is imported under a declared name (`os.path` is the module `ntpath` or `posixpath`) |
| a function or a class | the module that defines it is declared; or a declared module lists it in `__all__` (`os.getcwd` is defined in `nt` or `posix`); or it is defined in a private compiled module, Python's implementation of a public one (`functools.reduce` in `_functools`); or a pure module made it for the program (`collections.namedtuple(...)`) |
| a frame (`generator.gi_frame`) | never: it holds the globals and built-ins of the code that runs in it |

Anything else is `S010`, a security error that names the module to declare. The method of a
call is checked before it runs, so `helpers.getenv("HOME")` fails if `helpers` only imported
`getenv` from `os`. Built-in functions and classes (`eval`, `getattr`, `type`) belong to the
module `builtins` and are refused like any other: use them inside your own pure module.

Instances are not checked. An object that a declared module hands out is that module's data,
and everything the program takes out of it passes the same check again. This also means that
a declared module is trusted with what it can reach: one that inspects objects for its caller
(`inspect`, `gc`, `operator.attrgetter`, `string.Formatter`) can show the program whatever
it reaches itself, as plain data.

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

The window is an audit hook (`sys.addaudithook`, installed once per process) with a mark in
the context of the running code (`contextvars`) that is set only while pure code runs
(ADR-0047) and is taken away when the call ends, also where Ctrl-C ends it. A Python that
refuses the hook runs no pure module ([`S028`](errors/S028.md)). Inside the window:

* sockets, DNS, subprocesses, `os.system`, `os.exec*`, `os.spawn*`, `os.posix_spawn`, starting
  threads, and every other audited event not on a short allow list are **violations**: the
  operation raises `PermissionError`, and the whole call fails with `S011` even if the code
  caught the error;
* files can be opened for reading, and directories listed, only under the Python installation
  (`sys.prefix`, `sys.base_prefix`, the standard library and site-packages) and the declared
  modules' own files. Other reads fail with `PermissionError` (not a violation: importers probe
  many paths), so the project directory, `.env` files and home directories stay unreadable;
* opening a file for writing, appending or updating is a violation;
* building a code object is a violation. Python builds one itself while it loads `asyncio`,
  so a pure module cannot be the first to import `asyncio` or `unittest.mock`;
* `sys.dont_write_bytecode` is set, so imports leave no `.pyc` files behind.

Outside the window these rules do not hold. The audit hook only observes extern calls there,
as described above.

### Limits

The window keeps honest, well-behaved libraries from having effects by accident or through a
compromised input. It is **not** a sandbox against malicious Python code:

* C extensions can make system calls without raising audit events;
* code in the same process can reach interpreter internals and change the hook's state;
* code that a module runs in an empty context (`contextvars.Context().run`) is outside the
  window, which lives in the context. A copy of the context (`contextvars.copy_context()`)
  stays inside;
* environment variables can be read (with `isolation = "process"`, the worker has none);
* a finalizer, an `atexit` function or a signal handler that runs after the call is outside
  the window. One that runs while the call is going on is inside it, also that of other code,
  and what it does counts for the call.

Only declare modules you trust as pure, or use process isolation. The rules above
([Only declared code crosses](#only-declared-code-crosses)) limit what a *program* can take
out of Python; they do not limit what the Python code of a declared module does.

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

Portun ships declarations for common effects, backed by modules in `portun.std` and
`portun_demo`. A program loads them: `use std.http`, `use std.files`, `use std.shell`,
`use std.markdown`,
`use demo.mail`, `use demo.issues`. They are read from the installed package, so an upgrade
changes what every program is checked against, and `portun explain std.http` prints one. A
project keeps its own declarations in a file and loads it with `use "defs/crm.portun"`
([ADR-0077](DECISIONS.md)).

| File | Function | Result | Why |
|---|---|---|---|
| `files.portun` | `read_text(path: trusted[str])` | untrusted, private | a file holds whatever was last written to it, by this run, an earlier run, a download or another person |
| | `exists(path: trusted[str])` | untrusted, private | whether there is a file to read; earlier runs, downloads and other people decide which files are there |
| | `read_trusted_text(path: trusted[str])` | trusted, private | only for a file that only the developer writes, such as a list of recipients kept with the program |
| | `write_text(path: trusted[str], text)` | none (`local` sink) | untrusted data may be the text, never the path |
| `http.portun` | `fetch(url: dest[str])` | untrusted, private (`external` sink) | the server writes the page; Portun cannot know whether an address is open to everyone, so the page cannot reach a public sink; only `http` and `https`, at most 1 MB, with a timeout |
| | `fetch_text(url: dest[str])` | untrusted, private (`external` sink) | `fetch`, then the text without markup, scripts, styles and comments; the address of a link stays in brackets before its text. The result is text, not safe markup: a page that writes `&lt;img src=x&gt;` gives `<img src=x>`, so escape it before it goes into a page |
| | `fetch_public(url: dest[str])` | untrusted, public (`external` sink) | only for a page that anyone can read without signing in: never an address inside your network, one that needs a login, a key or a cookie, or one whose answer depends on who asks. It refuses an address that is not on the public internet (loopback, private, link-local), checked on the connection itself, and it refuses to work through a proxy, where that check cannot be made |
| | `post(url: dest[str], data)` | untrusted, private (`external` sink) | the server chooses the status code that is returned |
| | all four | | a redirect to another server (another host or port) is not followed: the call stops and the error names that server ([ADR-0078](DECISIONS.md)) |
| `shell.portun` | `run(cmd)` | untrusted, private (`dangerous` sink) | a command prints what files, the network and other programs give it; started without a shell (ADR-0052), after a person approved it |
| `markdown.portun` | `defuse(text, listed: trusted[list[str]])` | the labels of its arguments (declared `trusted, public`) | it reads nothing, so it adds no label and lowers none: `text` without HTML, images, link definitions, and Markdown links to addresses outside `listed`. A bare address stays as text, and some viewers show it as a link ([ADR-0082](DECISIONS.md)) |
| `mail.portun` | `read_inbox(limit)` | untrusted, private | anyone can send an email |
| | `my_contacts()` | trusted, private | the user's own address book: what senders are checked against. An address book that others can add to must be declared untrusted |
| | `send_email(to: dest[str], subject, body)` | none (`external` sink) | an in-memory demo outbox |
| `issues.portun` | `list_issues()` | untrusted, public | anyone can open an issue |
| | `post_comment(issue_id: trusted[int], text)` | none (`public` sink) | an in-memory demo tracker |

A program may also write the block of one of these modules itself, for example to add
`allow_untrusted_control=True` to a sink. The checker compares every written
declaration of these modules with the shipped one and reports `S017` when the program asks
for less: a missing `untrusted` or `private`, a sink that is gone or of another kind, a
missing `trusted[...]` or `dest[...]`, parameters with other names or in another order, or a
function that the table does not have (ADR-0073). Asking for more is allowed. These modules
cannot be imported or listed under `[python] pure`.

`defuse` is the one shipped function that is no source. An extern result always has the
labels of the arguments joined with the declared ones, so `trusted, public` on a function
that only computes means "nothing added": defused untrusted text is still refused where a
trusted value is required, and defused private text at a public sink. The test suite runs
it inside the pure-call window to show that it touches no file, network or process.

A result is trusted only when nobody but the developer can decide it (ADR-0071). The label is
a claim about everything that can ever be behind the function: data that a program reads back
from a file, a database, a cache or its own notes is untrusted, because an earlier run may
have stored what a web page or a model told it. Every function that
returns a value says both things: `trusted` or `untrusted`, and `public` or `private`
(`E216`, [ADR-0072](DECISIONS.md)). Neither is a default. When you write a declaration of
your own and are unsure, write `@source(untrusted, private)`: it claims nothing.

```portun
extern python "portun.std.files":
    @source(untrusted, private)
    def read_text(path: trusted[str]) -> str

    @source(trusted, private)
    def read_trusted_text(path: trusted[str]) -> str

extern python "portun_demo.mail":
    @sink(external)
    def send_email(to: dest[str], subject: str, body: str) -> None

notes = read_text("notes.md")
send_email(notes.strip(), "Notes", "Here they are.")
```

```error
error[S001]: untrusted value reaches a trusted parameter
  --> example.portun:13:12
   |
13 | send_email(notes.strip(), "Notes", "Here they are.")
   |            ^^^^^^^^^^^^^ parameter `to: dest[str]` requires a trusted value
   |
   = flow: read_text() [untrusted] (line 12) -> notes.strip()
   = help: check it against a trusted list:  allowlist.match(notes.strip(), <trusted list>)
   = help: or ask a person:                  human.approve(notes.strip(), reason="...")
```

`read_trusted_text("recipients.txt")` in place of `read_text("notes.md")` is accepted: that
line says that only the developer writes `recipients.txt`, and a reviewer can check it.
