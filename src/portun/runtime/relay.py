"""What Python keeps of Portun (ADR-0129).

Python holds an audit hook to its last moment. A function that replaces one of the standard
library stays in its place, a callback of the garbage collector stays in its list, and Python
never releases the stack of a daemon thread that is at rest when the program ends, nor the
context that such a thread runs in. Whatever one of them holds stays as long, with all that it
reaches: a module of Portun leads to ``logging`` and ``typing``, and those lead to the objects
of the program. Python would release these only after it has emptied the modules that their
clean-up needs.

So all of that is built here, and it uses nothing but what it carries along: no name of a
module, not even a built-in one, because Python empties its modules at its end, and no
function, class or module of Portun or of the program. The work brings its judge instead. A
pure window puts its state into ``window``, an extern call puts its calls into ``thread`` and
``calls``, and the hook tells whatever it finds there. A thread at rest keeps its record, and
a program may keep a context for good. So the calls are built in the same way
(:mod:`portun.runtime.judge`): whoever keeps them keeps nothing else, and work for a call is
judged whenever it runs, also in the last moments of Python.

The classes of Python that need a stand-in are looked for here as well, in what the program
has loaded: Portun loads neither the thread pools nor an event loop for it. The class of the
thread pools takes its stand-in while Python makes it, because Python tells the base of the
pools of every class that it makes from it. Everything else is found at a look: when the
program imports a module, before Python runs the body of a module, at an event of a call, at
the start of a thread and at the start of a call. The first call also looks once among the
classes that Python has made right from ``object``, as it makes these, for those that the
program loaded before anything of Portun watched.

A look asks a module for nothing: it may load itself at the first question
(``importlib.util.LazyLoader``), and a test of a program may have put a double or a guard in
its place. Every table of names is read from where Python keeps it. A stand-in goes only into
a class that says it is of its module, as the class of Python does. A double of
``unittest.mock`` in the place of a method is left there, and so is whatever a class does not
hand its object to (see ``takes``): a test puts it there for a while, and the look comes
again. An object that a library put in that place is taken from the class once, as a caller
would take it, and the stand-in goes around it. A stand-in that leaves such a class is put in
again once nothing holds it any more. The stand-ins that ``put`` sets once, for the start of a
thread and for whoever asks for one, are not looked for again. A stand-in shows the function
that it stands for, except the one for the jobs of a pool (see ``job``), and becomes a method
of a class that keeps it only if that function does (see ``Alone``).

``install`` says whether Python tells the hook at all. A hook that was there before may
refuse every later one, and Python then adds nothing and says nothing (ADR-0130). If
Python's own function stood under its name in ``sys`` when Portun was loaded, that one is
asked for the hook, whatever stands there later.

This module imports nothing of Portun.
"""

from __future__ import annotations

import sys

# A test may have a double in `contextvars` or `weakref` while it loads Portun. `local` is taken
# as it stands in `threading`: gevent puts one there that keeps a record for each greenlet.
from _contextvars import ContextVar
from _weakref import ref
from threading import local

TYPE_CHECKING = False  # the names below are for annotations only, which Python never evaluates
if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from typing import Any

_STARTERS = (
    ("_thread", "start_new_thread"),
    ("_thread", "start_new"),
    ("_thread", "start_joinable_thread"),
    ("threading", "_start_new_thread"),
    ("threading", "_start_joinable_thread"),
)
# Portun does not load the thread pools for the program: ``threading`` keeps their clean-up, and
# with it ``logging``, for as long as a daemon thread is at rest.
_POOL = ("concurrent.futures.thread", "ThreadPoolExecutor", "submit")
# Python tells the base of the pools of every class that it makes from it, before anything can
# use the class.
_BASE = ("concurrent.futures._base", "Executor", "__init_subclass__")
# A pool whose jobs cross to another interpreter (Python 3.14).
_CROSSING = ("concurrent.futures.interpreter", "InterpreterPoolExecutor")
# The base of every double that ``unittest.mock`` makes, and the modules that define one.
_DOUBLE = ("NonCallableMock", ("unittest.mock", "mock.mock"))
# Where Python keeps the table of names of a module.
_MODULE_NAMES = type(sys).__dict__["__dict__"].__get__


def _plain_map() -> type:
    """The ``map`` of Python itself. With it Portun takes a lock and notes it in one step, and
    sets the state of a window and keeps what puts it back (ADR-0129). The name ``map`` may
    hold something else: a test of a program may have a double in its place
    (``unittest.mock.patch("builtins.map")``), and a program may have put a function there
    that calls at once and gives a list. A double that calls nothing would leave a window
    unopened and a lock untaken, and a function that calls at once would take a lock twice.
    So the name is not asked. The class is looked for among the classes that Python has, by
    the name that Python keeps for it. Python makes its own classes before any other, so the
    first of that name is the one."""
    name = type.__dict__["__name__"].__get__
    for kind in type.__subclasses__(object):
        if name(kind) == "map":
            return kind
    return map  # no such class: a Python that keeps its classes in another way


each = _plain_map()


def _build(
    window: ContextVar[Any],
    calls: ContextVar[Any],
    thread: local,
    # Bound here: at its end Python empties the built-in names as well.
    getattr: Callable[..., Any] = getattr,
    setattr: Callable[..., None] = setattr,
    issubclass: Callable[..., bool] = issubclass,
    callable: Callable[[Any], bool] = callable,
    tuple: Callable[..., tuple[Any, ...]] = tuple,
    text: type = str,
    made: type = type,
    table: type = dict,
    above: type = super,
    bound: type = classmethod,
    static: type = staticmethod,
    root: type = object,
    packs: tuple[type, ...] = (tuple, list),
    # Where an object is, as a number. ``object`` itself is asked and not ``id``: a test may
    # have a double in the place of ``id`` that gives another number at every question.
    where: Callable[[Any], int] = object.__hash__,
    born: Callable[[Any], list[Any]] = type.__subclasses__,
    each: type = each,
    keep: Callable[[list[Any], Any], None] = list.extend,
    load: Callable[[str], Any] = __import__,
    # What takes the hook. A test gives its own; otherwise Python's own function is looked for.
    add_hook: Callable[[Any], None] | None = None,
    adder: str = "addaudithook",
    weak: Callable[..., Any] = ref,
    look: Callable[..., Any] = dict.get,
    module_names: Callable[[Any], dict[str, Any]] = _MODULE_NAMES,
    starters: tuple[tuple[str, str], ...] = _STARTERS,
    pool: tuple[str, str, str] = _POOL,
    base: tuple[str, str, str] = _BASE,
    crossing: tuple[str, str] = _CROSSING,
    double: tuple[str, tuple[str, ...]] = _DOUBLE,
    refused: tuple[type[BaseException], ...] = (AttributeError, TypeError),
    moved: tuple[type[BaseException], ...] = (ValueError, RuntimeError),
    failed: type[BaseException] = Exception,
) -> tuple[Callable[..., Any], ...]:
    first_listing = sys.modules
    window_get, calls_get, calls_set, calls_reset = window.get, calls.get, calls.set, calls.reset
    module_kind, plain = made(sys), made(_build)
    # Where Python keeps the table of names of a class, the line of its bases and its name.
    class_names = made.__dict__["__dict__"].__get__
    class_line = made.__dict__["__mro__"].__get__
    class_name = made.__dict__["__name__"].__get__
    # What Python itself puts under ``__dict__`` into a class whose objects have a table.
    computed, stored = made(made.__dict__["__dict__"]), made(module_kind.__dict__["__dict__"])
    # Since Python 3.14 a function works out its annotations when somebody asks for them.
    lazy = "__annotate__" in class_names(plain)
    mine = object()  # marks the stand-ins of this copy of Portun
    waiting: dict[str, list[tuple[str, str, str, str | None]]] = {}
    homes: dict[str, tuple[str, str]] = {}  # the package of each of them, and its name there
    roll: list[tuple[tuple[str, str, str], ...]] = [()]  # both together, for the hook to read
    whole: dict[str, Any] = {}  # the modules that have all their stand-ins, weakly
    guards: dict[Any, None] = {}  # the stand-ins that a look put in, weakly
    swept: list[bool] = []
    pairs: dict[int, Any] = {}  # the sockets that socketpair() made, by where they are, weakly
    phases = {"start": True, "stop": False}  # of the garbage collector
    system = sys
    native_call = made(guards.pop)  # the kind of a function of Python that is no Python code
    own: list[Any] = []  # Python's own function that takes a hook, if it stood there

    if add_hook is not None:
        own.append(add_hook)
    else:
        # A test of a program may have a double there, and a host a function of its own.
        found = module_names(system).get(adder)
        if made(found) is native_call and found.__self__ is system and found.__name__ == adder:
            own.append(found)

    class Alone:
        """A stand-in for what does not become a method of a class that keeps it (``takes``),
        such as the function of Python that starts a thread: a library may keep that as an
        attribute of a class and call it through an object. A stand-in that is a function
        would get this object as well, one argument too many. Python copies a function as
        itself and pickles it by its name, and it does the same with this.

        A test may have a double there when the first program of the process runs, and ask it
        by its place how often it was called, or change there what it answers. So what this
        does not have itself is asked of what it stands for, and what is put on it goes there.
        Names like ``__deepcopy__``, by which Python learns what an object is, stay its own."""

        def __init__(self, function: Callable[..., Any], name: str) -> None:
            self.__dict__["function"] = function
            self.__name__ = self.__qualname__ = name

        def __call__(self, /, *args: Any, **kwargs: Any) -> Any:
            return self.function(*args, **kwargs)

        def __reduce__(self) -> str:
            return self.__name__

        def __getattr__(self, name: str) -> Any:
            if name[:2] == "__":
                return root.__getattribute__(self, name)  # raises: it has no such name
            return getattr(self.__wrapped__, name)

        def __setattr__(self, name: str, value: Any) -> None:
            if name[:2] == "__":
                self.__dict__[name] = value
            else:
                setattr(self.__wrapped__, name, value)

    method = made(Alone(_build, "").__call__)  # the kind of a method that has its object

    def takes(found: Any) -> bool:
        """Whether ``found`` becomes a method of a class that keeps it, and gets the object that
        it is called through, as a function of Python code does. A function of Python that is
        no Python code does not, nor does a method that has its object, nor an object whose
        class has no ``__get__``. Only the class of ``found`` is looked at."""
        kind = made(found)
        if kind is method:
            return False  # since Python 3.13 its class has a ``__get__`` as well
        asks = called = False
        for owner in class_line(kind):
            names = class_names(owner)
            asks = asks or "__get__" in names
            called = called or "__call__" in names
            if not lazy and names.get("__module__") == "functools" and named(owner, "partial"):
                return False  # a method since Python 3.14: 3.13 has a ``__get__`` and only warns
        return asks and called

    def working(load: Any) -> Iterator[None]:
        """This thread works for ``load`` while this block is open: for some calls, or for
        nobody. A thread keeps that in its own record and a task in its context: an empty
        context must not drop it, and an event loop runs a task in the context of the call
        that created it.

        The thread and the context are left as they were found, also when Ctrl-C ends the
        block. A thread that stayed marked would have all that it does next refused as work
        that the call left behind. Python raises Ctrl-C where a function begins, where a
        call returns, before the result is kept, and where a loop jumps back. So what the
        block found is in the record before anything changes, the token of the context is
        kept inside the call that sets it, and the end is assignments and then one call.
        Whoever opens the block does it with ``__next__`` inside a ``try`` whose ``finally``
        closes it.

        Blocks end in the order of their beginning, the last one first. Python may let go of
        one late, after Ctrl-C between its steps: an end then puts back what the innermost
        block found, whichever block it is, so that the thread works for nobody once all of
        them have ended. Python lets go of such a block in whatever context runs then. A
        task of another call may run there, so a context that is not the block's own is left
        as it is."""
        record = thread.__dict__
        found = record.setdefault("found", [])
        mine = [record.get("owners", ()), calls_get()]
        try:
            found.append(mine)
            keep(mine, each(calls_set, (load,)))
            record["owners"] = load
            yield
        finally:
            last = found[-1]
            record["owners"] = last[0]
            del found[-1]
            if last[2:]:
                try:
                    calls_reset(last[2])  # as it was before, also where it had nothing of Portun
                except moved:
                    del last[2:]  # another context by now: its calls are not this block's

    def carried(function: Callable[..., Any], load: Any) -> Callable[..., Any]:
        """``function`` as the start of a thread or as a job of a pool: it works for ``load``,
        each time it runs."""

        def run(*args: Any, **kwargs: Any) -> Any:
            work = working(load)
            try:
                work.__next__()
                return function(*args, **kwargs)
            finally:
                work.close()

        return run

    def told(event: str, args: tuple[Any, ...]) -> None:
        """The audit hook: tell the window and the calls of this thread or task."""
        state = window_get()
        if state is not None:
            state.told(event, args)
        if event == "object.__getattr__":
            return  # somebody reads a frame or a code object, as the judge of a call does
        if event == "import" and args and made(args[0]) is text and args[0] in waiting:
            brought(args[0])
        load = thread.__dict__.get("owners") or calls_get()
        if load:
            catch_up()
            load.told(event, args)
        elif event == "exec":
            # Python is about to run the body of a module, however it was loaded: what the
            # body builds on has its stand-ins first.
            catch_up()

    def collecting(phase: str, info: dict[str, int]) -> None:
        """The callback of the garbage collector: the calls must know that it runs. That may be
        at the limit of nested calls. Python 3.11 has no room to compare two words there, as it
        does to set an attribute of a ``local``."""
        thread.__dict__["collecting"] = phases[phase]

    def brought(name: str) -> None:
        """The program is about to import ``name`` and may use it before the next event:
        complete the import first."""
        record = thread.__dict__
        outer = record.get("loading")
        if outer == name:
            return  # the event of the import below
        record["loading"] = name
        try:
            load(name)
        finally:
            record["loading"] = outer
        settle(name)

    def listing() -> dict[str, Any]:
        """The table in which Python lists the modules that it has loaded. A test of a program
        may put another one into its place for a while, and what the program loads meanwhile
        stands only there. Whatever is no table is left alone, and its methods are not asked."""
        found = module_names(system).get("modules")
        return found if issubclass(made(found), table) else first_listing

    def listed(name: str) -> Any:
        """The module that Python lists under ``name``, or None."""
        return look(listing(), name)

    def catch_up(wait: bool = False) -> None:
        """Give a module its stand-ins that the program has loaded without an import event.
        With ``wait``, at the start of a call, first let an import end that another thread has
        begun, and look once for what the program loaded and took away before."""
        if wait and not swept:
            swept.append(True)
            sweep()
        modules = listing()
        for name, package, child in roll[0]:
            found = look(modules, name)
            there = found is not None
            if not there:
                home = look(modules, package)
                if home is None:
                    continue  # most of the time: the program has loaded neither
                found = hung(home, child)
                if found is None:
                    continue
            mark = whole.get(name)
            if mark is not None and mark() is found:
                continue
            if wait and there and begun(found):
                try:
                    load(name)
                except failed:
                    continue  # the thread that has begun it hears of that
            settle(name)

    def namespace(found: Any) -> Any:
        """The table of names of ``found``, or None. It is read from where Python keeps it, and
        ``found`` is not asked: a module may load itself at the first question, and a class of
        a program can make any reading an act."""
        kind = made(found)
        if kind is module_kind or issubclass(kind, module_kind):
            return module_names(found)
        for owner in class_line(kind):
            slot = class_names(owner).get("__dict__")
            if slot is not None:
                if made(slot) is computed or made(slot) is stored:
                    names = slot.__get__(found)
                    if made(names) is table:
                        return names
                break  # anything else there is the program's own way to a table
        return None

    def contents(name: str) -> Any:
        """The table of names of what Python lists as the module ``name``, or None."""
        return namespace(listed(name))

    def hung(home: Any, child: str) -> Any:
        """What hangs on the package ``home`` under the name ``child``: an import leaves a
        module there. It stays when a program takes the module out of ``sys.modules`` again or
        puts another object in its place."""
        names = namespace(home)
        return None if names is None else names.get(child)

    def begun(found: Any) -> bool:
        """Whether Python is importing the module ``found`` at this moment, in any thread. An
        import of anything else under that name would load its package for the program."""
        names = namespace(found)
        spec = None if names is None else names.get("__spec__")
        state = None if spec is None else namespace(spec)
        return state is not None and state.get("_initializing") is True

    def native(found: Any, name: str) -> bool:
        """Whether ``found`` is a class that says it is of the module ``name``, as the one of
        Python does. Whatever else a program keeps under that name is its own."""
        if not issubclass(made(found), made):
            return False
        home = class_names(found).get("__module__")
        return made(home) is text and home == name

    def named(found: Any, name: str) -> bool:
        """Whether the class ``found`` has the name ``name``."""
        own = class_name(found)
        return made(own) is text and own == name

    def doubled(found: Any) -> bool:
        """Whether ``found`` is a double of ``unittest.mock``. Its class says so, and
        ``found`` is not asked: a double has whatever it is asked for."""
        for owner in class_line(made(found)):
            home = class_names(owner).get("__module__")
            if made(home) is text and home in double[1] and named(owner, double[0]):
                return True
        return False

    def settle(name: str) -> None:
        """Give the module ``name`` the stand-ins that wait for it, where Python lists its
        modules and where it hangs on its package. A program may put any object in its place,
        for a test of its own. A stand-in goes only into a class of Python in it, and a call
        goes on if it takes none. While something of the program stands in the place of that
        class, the module is looked at again."""
        package, child = homes[name]
        home = listed(package)
        places = [listed(name)]
        if home is not None:
            other = hung(home, child)
            if other is not places[0]:
                places.append(other)
        done, first = True, None
        for place in places:
            if place is None:
                continue
            if first is None:
                first = place
            names = namespace(place)
            if names is None:
                continue  # an object without names of its own
            for holder, attr, kind, event in tuple(waiting.get(name, ())):
                found = names.get(holder)
                if found is None or not native(found, name):
                    done = False  # the import has not come to it yet, or a double is there
                    continue
                try:
                    if not fit(found, attr, kind, event):
                        done = False
                    if kind == "birth" and not late(found):
                        done = False
                except refused:
                    continue  # a class that takes no new attribute
        if done and first is not None:
            try:
                whole[name] = weak(first)
            except refused:
                return  # looked at again the next time: nothing is put in twice

    def late(found: Any) -> bool:
        """Give the classes of the thread pools their stand-ins that Python made from the base
        ``found`` before its hook was there, and say whether nothing is left to do. Python
        lists the classes that it has made from a class. One of them may stand under no name
        any more: a program keeps a class of its own under that name, or has taken the module
        away, and still has pools of the first."""
        done = True
        for kind in born(found):
            try:
                if native(kind, pool[0]) and named(kind, pool[1]):
                    done = fit(kind, pool[2], "job", None) and done
            except refused:
                continue  # a class that takes no new attribute
        return done

    def sweep() -> None:
        """Look for the classes that say they are of a module that waits, among all that
        Python has made right from ``object``, and give them their stand-ins. The classes of
        the thread pools are found under their base. Before the first call nothing of Portun
        watched: a program may have loaded the pools or an event loop, made what it needs
        from them and taken the modules out of ``sys.modules`` again, as a helper of a test
        does. Afterwards Portun is told of whatever the program loads, so this comes once
        for what waits."""
        wanted: dict[str, list[tuple[str, str, str, str | None]]] = {}
        for name, specs in tuple(waiting.items()):
            for holder, attr, kind, event in tuple(specs):
                wanted.setdefault(holder, []).append((name, attr, kind, event))
        for found in born(root):
            own = class_name(found)
            for name, attr, kind, event in wanted.get(own, ()) if made(own) is text else ():
                try:
                    if native(found, name):
                        fit(found, attr, kind, event)
                        if kind == "birth":
                            late(found)
                except refused:
                    continue  # a class that takes no new attribute

    def put_later(name: str, holder: str, attr: str, kind: str, event: str | None = None) -> None:
        """Replace ``attr`` of ``holder`` in the module ``name`` once the program loads it."""
        package, _, child = name.rpartition(".")
        homes[name] = (package, child)  # before the name waits: the hook may look at once
        specs = waiting.setdefault(name, [])
        if (holder, attr, kind, event) not in specs:
            specs.append((holder, attr, kind, event))
            whole.pop(name, None)
            del swept[:]
        roll[0] = tuple([(found, *homes[found]) for found in tuple(waiting)])
        catch_up()

    def put(holder: Any, attr: str, kind: str, event: str | None = None) -> None:
        """Replace ``attr`` of ``holder``, a module or a class, by a stand-in of ``kind``."""
        original = getattr(holder, attr, None)
        if original is None or getattr(original, "stands_in", None) is mine:
            return
        setattr(holder, attr, stand(original, kind, event, holder, attr))

    def fit(holder: Any, attr: str, kind: str, event: str | None) -> bool:
        """Give the class ``holder`` its stand-in for ``attr`` at a look, and say whether
        nothing is left to do. What stands there is read from the table of names of the class.
        A look comes at any moment, and a test of a program may have a double in that place
        for a while (``unittest.mock.patch``): it is left as it is, and the look comes again.
        So is whatever a class does not hand its object to, such as an object that somebody
        wrote for a test, or a static method: a stand-in would give it one argument too many.
        An object of a library that measures calls stays for good. The stand-in goes around
        what the class gives then, as it does where Portun is the first."""
        hook = kind == "birth"
        found = None
        for owner in (holder,) if hook else class_line(holder):
            found = class_names(owner).get(attr)
            if found is not None:
                break
        inner = found
        if hook and found is not None:
            if made(found) is not bound:
                return False
            inner = found.__func__
        if inner is None:
            if not hook:
                return True  # this Python has no such method
        elif made(inner) is plain:
            if getattr(inner, "stands_in", None) is mine:
                return True
            mocked = getattr(inner, "mock", None)
            if mocked is not None and doubled(mocked):
                return False  # a double with the signature of the method
        elif hook or doubled(inner) or issubclass(made(inner), static):
            return False
        else:
            # The class gives it, and that is code of the library. An event that it raises
            # brings another look, which leaves the object alone.
            record = thread.__dict__
            if record.get("asking"):
                return False
            record["asking"] = True
            try:
                found = getattr(holder, attr)
                if not takes(found):
                    return False
                if getattr(found, "stands_in", None) is mine:
                    return True
                stand_in = stand(found, kind, event, holder, attr)
            except failed:
                return False  # the program's own, which the class cannot give
            finally:
                record["asking"] = False
            inner = None
        if inner is not None or hook:
            stand_in = stand(found, kind, event, holder, attr)
        setattr(holder, attr, bound(stand_in) if hook else stand_in)
        guards[weak(stand_in, lost)] = None
        return True

    def lost(found: Any) -> None:
        """Python has released a stand-in: a program took it out of its class, as a library
        does that puts back the function that it found before the look. Every module is
        looked at again."""
        guards.pop(found, None)
        whole.clear()

    def stand(original: Any, kind: str, event: str | None, holder: Any, attr: str) -> Any:
        """The stand-in of ``kind`` for ``original``, under its names and with its annotations.
        A tool that asks a function for its type hints works them out with the names of the
        original (``typing.get_type_hints``) and with the type parameters of the function
        that it asks (``def keep[T]``), so the stand-in shows those of the original as well.
        The annotations of the stand-in itself name what the original does not know, so it
        shows none of its own. Those of the original are not worked out here: they may name
        what does not exist yet. The stand-in for jobs shows nothing of all that: it has the
        parameters of ``submit`` itself, and no function behind it (see ``job``)."""
        stand_in = kinds[kind](original, event, holder)
        if kind != "birth" and not takes(original):
            stand_in = Alone(stand_in, attr)
        stand_in.__annotations__ = {}
        if (original is None or kind == "job") and issubclass(made(holder), made):
            # A hook that the class did not have, or a stand-in that refuses a wrong call
            # itself: under the names of its place.
            stand_in.__name__ = attr
            stand_in.__qualname__ = class_name(holder) + "." + attr
            stand_in.__module__ = class_names(holder).get("__module__")
        if original is not None:
            for name in ("__module__", "__name__", "__qualname__", "__doc__"):
                value = getattr(original, name, None)
                if made(value) is text:
                    setattr(stand_in, name, value)
        if original is not None and kind != "job":
            if made(original) is plain:
                annotate = getattr(original, "__annotate__", None) if lazy else None
                if annotate is None:
                    stand_in.__annotations__ = original.__annotations__
                else:
                    stand_in.__annotate__ = annotate
                params = getattr(original, "__type_params__", ())
                if params:
                    stand_in.__type_params__ = params
            stand_in.__wrapped__ = original
        stand_in.__dict__["stands_in"] = mine
        return stand_in

    def report(original: Callable[..., Any], event: str, holder: Any) -> Callable[..., Any]:
        """For a function that raises no event of its own: tell the calls ``event``."""

        def replaced(*args: Any, **kwargs: Any) -> Any:
            load = thread.__dict__.get("owners") or calls_get()
            if load:
                load.told(event, args)
            return original(*args, **kwargs)

        return replaced

    def pair(original: Callable[..., Any], event: None, holder: Any) -> Callable[..., Any]:
        """For ``socket.socketpair``: both ends are in this process. A double of a test may
        give anything in their place, also what can be asked for its ends only once."""

        def replaced(*args: Any, **kwargs: Any) -> Any:
            ends = original(*args, **kwargs)
            for end in ends if made(ends) in packs else ():
                key = where(end)
                try:
                    pairs[key] = weak(end, forgotten(key))
                except refused:
                    continue  # a number, or whatever else is no socket
            return ends

        return replaced

    def forgotten(key: int) -> Callable[[Any], None]:
        def lost(found: Any) -> None:
            if pairs.get(key) is found:
                del pairs[key]

        return lost

    def paired(end: Any) -> bool:
        """Whether ``end`` is one end of a socket pair."""
        found = pairs.get(where(end))
        return found is not None and found() is end

    def start(original: Callable[..., Any], event: None, holder: Any) -> Callable[..., Any]:
        """For a function that starts a thread: not inside a pure window, where the thread
        would run outside it. Elsewhere the thread works for the calls of its starter. What
        cannot be called is handed on, and Python refuses it at once."""

        def replaced(*args: Any, **kwargs: Any) -> Any:
            catch_up()
            state = window_get()
            if state is not None:
                state.thread()
            load = thread.__dict__.get("owners") or calls_get()
            if load:
                load = load.heirs(True)
            if load:
                if args:
                    if callable(args[0]):
                        args = (carried(args[0], load), *args[1:])
                elif callable(kwargs.get("function")):
                    kwargs["function"] = carried(kwargs["function"], load)
            return original(*args, **kwargs)

        return replaced

    def job(original: Callable[..., Any], event: None, holder: Any) -> Callable[..., Any]:
        """For ``submit`` of a thread pool: a job works for the calls of whoever hands it over,
        and for nobody else's. A worker may outlive the call that started it. A job for
        another interpreter is handed over as it is: wrapped, it could not cross.

        This stand-in has the parameters of ``submit`` itself and shows no function behind
        it (``__wrapped__``). A library that measures jobs may look through decorators before
        it wraps: it would find the function of Python there, and a job that it hands to
        that function would belong to nobody's call."""

        def replaced(self: Any, fn: Any, /, *args: Any, **kwargs: Any) -> Any:
            if not crosses(self):
                load = thread.__dict__.get("owners") or calls_get()
                if load:
                    load = load.heirs()
                fn = carried(fn, load)
            return original(self, fn, *args, **kwargs)

        return replaced

    def crosses(found: Any) -> bool:
        """Whether ``found`` is a pool whose jobs go to another interpreter."""
        place = listed(crossing[0])
        names = None if place is None else namespace(place)
        kind = None if names is None else names.get(crossing[1])
        if kind is None or not native(kind, crossing[0]):
            return False
        for owner in class_line(made(found)):  # noqa: SIM110 - no built-in name is asked here
            if owner is kind:
                return True
        return False

    def birth(original: Any, event: None, holder: Any) -> Callable[..., Any]:
        """For ``__init_subclass__`` of the base of the thread pools. Python calls it for every
        class that it has made from that base, before anything can use the class. So the class
        of the thread pools has its stand-in from its first moment, however the program loads
        its module and whatever it takes from the class at once. What a class is made with
        goes on as before: to the hook that was there, or to the bases that come next."""
        home = weak(holder)

        def replaced(cls: Any, *args: Any, **kwargs: Any) -> None:
            if original is None:
                above(home(), cls).__init_subclass__(*args, **kwargs)
            else:
                original.__get__(None, cls)(*args, **kwargs)
            try:
                if native(cls, pool[0]) and named(cls, pool[1]):
                    fit(cls, pool[2], "job", None)
            except refused:
                return  # a class that takes no new attribute

        return replaced

    kinds = {"report": report, "pair": pair, "start": start, "job": job, "birth": birth}
    bodies = tuple([kinds[kind](None, None, None).__code__ for kind in ("report", "pair", "start")])

    def behind(found: Any) -> Any:
        """The function that gets what a caller hands to ``found``: for a stand-in, which hands
        it on as it comes, the one that it stands for. Whoever reads the parameters of a
        function to compare them with a declaration (S018) asks here first. A stand-in is known
        by its class or its code, also that of another copy of Portun, and not by its mark:
        ``functools.wraps`` copies the mark onto the wrapper of a library, which may do with
        its arguments what it likes."""
        while True:
            kind = made(found)
            if kind is plain:
                if found.__code__ not in bodies:
                    return found
            elif not (native(kind, class_names(Alone)["__module__"]) and named(kind, "Alone")):
                return found
            found = found.__wrapped__

    def answers() -> bool | None:
        """Whether Python tells the hook of what happens, or None if there is no telling. A
        hook that was there before may refuse every later one (PEP 578): Python then adds
        nothing and says nothing.

        The question is a reading that Python raises an event for and that asks no name: a
        program may have anything in the place of a built-in function when Portun is loaded
        (``unittest.mock.patch("builtins.id")``). Python asks its hooks in turn and stops at
        the first that raises. A hook that refuses this reading leaves the question without
        an answer: the hook of Portun may be there, behind the other one, or not.

        Ctrl-C may arrive between any two steps, and the question must not stay in the context:
        it would be told every event from then on, and keep them all. So what puts it back is
        kept inside the call that sets it, and the end makes no call. The handler of a signal
        may run a program where a call returns. If one ran between the end of the question and
        the request that follows a clear no (see ``install``), Python would get the hook of that
        program and then this one. That cannot happen with the function of Python. A program may
        have had one of its own in that place when Portun was loaded. A handler may still run
        where that one begins, and Python then tells the hook everything twice, which only takes
        time."""
        heard: list[str] = []
        tokens: list[Any] = []
        put_back: list[None] = []
        undo = each(window.reset, tokens)  # it looks at the tokens when it is asked

        def state() -> None:
            """Nobody calls it. Python raises an event when its code is read."""

        def hear(event: str, args: tuple[Any, ...]) -> None:
            heard.append(event)

        def permit() -> None:
            """A program that the handler of a signal runs just now may start a thread."""

        state.__dict__["told"] = hear  # what the hook asks of a window
        state.__dict__["thread"] = permit  # and the stand-in for the start of a thread
        try:
            keep(tokens, each(window.set, (state,)))
            read = state.__code__ is not None
        except failed:
            read = False
        finally:
            put_back += undo
        if heard:
            return True
        return False if read else None

    def install() -> bool:
        """Put the hook and the stand-ins for threads and jobs in place, once, and say whether
        Python tells the hook. Where it does not, nobody would judge a window or a call:
        nothing else is put in place, and whoever asked must not run Python code."""
        there = answers()
        if there is False:
            # Asked for a hook that it has, Python would tell it every event twice. So the
            # question comes first, and only a clear no leads here: after an attempt that
            # Ctrl-C ended, Python may have the hook. What is asked may be a double of a test,
            # or a function of a host that passes a hook on, where Python's own was never
            # seen. Whether Python has the hook then, the question shows. A double that passed
            # nothing on leaves this program without Python code, and the next one asks again.
            add = own[0] if own else module_names(system).get(adder)
            try:
                add(told)
            except failed:
                return False  # refused in its own way, or nothing stands there
            there = answers()
        if not there:
            return False
        for name, attr in starters:
            found = listed(name)
            put(load(name) if found is None else found, attr, "start")
        put_later(base[0], base[1], base[2], "birth")
        put_later(pool[0], pool[1], pool[2], "job")
        collector = listed("gc")
        if collector is None:
            collector = load("gc")
        if collecting not in collector.callbacks:
            collector.callbacks.append(collecting)
        return True

    return install, working, behind, put, put_later, catch_up, paired, contents


# ``importlib.reload`` runs this module again. What Python keeps reads the first of these.
if "window" not in globals():
    window: ContextVar[Any] = ContextVar("portun_pure_window", default=None)
    calls: ContextVar[Any] = ContextVar("portun_extern_calls", default=())
    thread = local()
    install, working, behind, put, put_later, catch_up, paired, contents = _build(
        window, calls, thread
    )
