"""What Python keeps of Portun, and what judges the work of a call: both use nothing but what
they carry along (ADR-0129)."""

import _thread
import contextvars
import copy
import dis
import functools
import gc
import importlib
import importlib.util
import inspect
import pickle
import queue
import socket
import subprocess
import sys
import threading
import types
import typing
from concurrent.futures import Executor, ThreadPoolExecutor
from contextlib import suppress
from typing import ClassVar
from unittest import mock

import pytest

from portun.runtime import judge, relay, sandbox

EVENT = "portun.test"


class Calls:
    """Stands for the calls of `judge`: `relay` tells them and asks for their heirs."""

    def __init__(self, name, heard):
        self.name, self.heard = name, heard

    def told(self, event, args):
        if event == EVENT:
            self.heard.append((self.name, *args))

    def heirs(self, started=False):
        return self


class Window:
    """Stands for the state of a pure window."""

    def __init__(self, heard):
        self.heard = heard

    def told(self, event, args):
        if event == EVENT:
            self.heard.append(("window", *args))

    def thread(self):
        raise PermissionError("no thread inside the window")


@pytest.fixture
def heard():
    relay.install()
    return []


OPEN = []


def enter(load):
    """This thread works for `load` until `leave`, as it does during an extern call."""
    work = relay.working(load)
    next(work)
    OPEN.append(work)


def leave():
    OPEN.pop().close()


def behind(found):
    """The function that a stand-in of `relay` stands for, or None where there is none. The
    stand-in for jobs shows no function behind it, so this reads what it holds."""
    if not hasattr(found, "stands_in"):
        return None
    return carried(getattr(found, "function", found), "original")


def carried(function, name):
    """What the function ``function`` of `relay` carries along under ``name``."""
    cells = dict(zip(function.__code__.co_freevars, function.__closure__, strict=True))
    return cells[name].cell_contents


PARTS = ("install", "working", "behind", "put", "put_later", "catch_up", "paired", "contents")


def built(*names, **bound):
    """The parts ``names`` of what `relay` builds, a second time and with tables of its own.
    Nothing of it is put in place: a test hands it what it is to work on."""
    parts = relay._build(
        contextvars.ContextVar("window", default=None),
        contextvars.ContextVar("calls", default=()),
        threading.local(),
        **bound,
    )
    parts = dict(zip(PARTS, parts, strict=True))
    return [parts[name] for name in names]


def test_a_double_in_the_place_of_map_is_not_bound_while_portun_is_loaded(monkeypatch):
    """A test of a program may load Portun for the first time while a double stands in the
    place of `map`. What takes a lock and sets a state in one call is Python's own `map` then
    as well: with a double that calls nothing no window would ever open."""

    def loaded_again(module):
        name = f"{module.__name__}_meanwhile"
        spec = importlib.util.spec_from_file_location(name, module.__file__)
        second = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, name, second)  # a data class looks for its module there
        with mock.patch("builtins.map"):
            spec.loader.exec_module(second)
        return second

    second = loaded_again(relay)
    bound = inspect.signature(second._build).parameters["each"].default
    assert (second.each, bound, loaded_again(sandbox)._each) == (map, map, map)


def test_a_class_of_a_program_with_the_name_of_map_is_not_taken():
    """What takes a lock and sets a state in one call is the class of Python, which was there
    before every other one of that name."""
    own = type("map", (), {})
    assert (own.__name__, relay._plain_map()) == ("map", map)


def test_the_hook_tells_the_window_of_this_context(heard):
    def inside():
        relay.window.set(Window(heard))
        sys.audit(EVENT, 1)

    contextvars.copy_context().run(inside)
    sys.audit(EVENT, 2)
    assert heard == [("window", 1)]


def test_the_hook_tells_the_calls_of_this_thread(heard):
    enter(Calls("first", heard))
    try:
        sys.audit(EVENT, 1)
        contextvars.Context().run(sys.audit, EVENT, 2)  # an empty context drops nothing
    finally:
        leave()
    sys.audit(EVENT, 3)
    assert heard == [("first", 1), ("first", 2)]


def test_the_hook_tells_the_calls_of_this_context(heard):
    """A task of an event loop runs in the context of the call that created it."""
    enter(Calls("first", heard))
    try:
        later = contextvars.copy_context()
    finally:
        leave()
    later.run(sys.audit, EVENT, 1)
    sys.audit(EVENT, 2)
    assert heard == [("first", 1)]


def test_only_a_window_is_told_of_what_somebody_reads(heard):
    """Python raises an event for every frame and every code object that somebody reads, and
    what judges a call reads many of them for one operation. It is no act of a call, so the
    calls are not told. A pure window, which starts from "deny", is told of every event."""
    told = []

    class Told:
        def __init__(self, name):
            self.name = name

        def told(self, event, args):
            told.append((self.name, event))

    def reads():
        return Told.told.__code__

    enter(Told("calls"))
    try:
        reads()
        contextvars.copy_context().run(lambda: (relay.window.set(Told("window")), reads()))
    finally:
        leave()
    reading = "object.__getattr__"
    assert [name for name, event in told if event == reading] == ["window"]


def test_calls_within_calls_end_in_their_order(heard):
    enter(Calls("outer", heard))
    enter(Calls("inner", heard))
    sys.audit(EVENT, 1)
    leave()
    sys.audit(EVENT, 2)
    leave()
    sys.audit(EVENT, 3)
    assert heard == [("inner", 1), ("outer", 2)]


def test_a_call_leaves_its_context_as_it_found_it(heard):
    """Portun keeps the calls of a task in a variable of the context. After a call the context
    has nothing of Portun that it did not have before: a program may compare contexts, and an
    event loop copies one for every task."""

    def inside():
        enter(Calls("first", heard))
        enter(Calls("second", heard))
        leave()
        between = relay.calls.get()
        leave()
        return between, [variable.name for variable in contextvars.copy_context()]

    between, after = contextvars.Context().run(inside)
    assert (between.name, after) == ("first", [])


def test_a_block_that_ends_in_another_context_leaves_that_context_as_it_is(heard):
    """Nothing of Portun ends a call in another context than the one that it began in. Python
    may: a block that nobody closed, as under a debugger that Ctrl-C ends, ends when the last
    reference to it goes, in whatever context runs then. A task of another call may run there,
    and its calls stay. The thread of the block works for nobody again."""
    began, other = contextvars.Context(), contextvars.Context()
    task = Calls("task", heard)
    other.run(relay.calls.set, task)
    work = relay.working(Calls("first", heard))
    began.run(next, work)
    other.run(work.close)
    other.run(sys.audit, EVENT, 1)
    assert (other.run(relay.calls.get) is task, heard) == (True, [("task", 1)])
    assert relay.thread.__dict__.get("owners") == ()


STARTERS = [
    ("_thread", "start_new_thread"),
    ("_thread", "start_new"),
    ("_thread", "start_joinable_thread"),
    ("threading", "_start_new_thread"),
    ("threading", "_start_joinable_thread"),
]


def starter(owner, name):
    """One of the doors of Python to a new thread, as a function of the work alone."""
    begin = getattr(sys.modules[owner], name, None)
    if begin is None:
        pytest.skip("not in this Python")
    return begin if "joinable" in name else lambda work: begin(work, ())


@pytest.mark.parametrize(("owner", "name"), STARTERS)
def test_every_door_to_a_new_thread_carries_the_calls_of_its_starter(heard, owner, name):
    """Python has several, and a later version has more. A program may use any of them."""
    begin, done = starter(owner, name), threading.Event()

    def work():
        sys.audit(EVENT, 1)
        done.set()

    enter(Calls("first", heard))
    try:
        begin(work)
    finally:
        leave()
    assert done.wait(5)
    assert heard == [("first", 1)]


@pytest.mark.parametrize(("owner", "name"), STARTERS)
def test_no_door_to_a_new_thread_opens_inside_a_window(heard, owner, name):
    begin, started = starter(owner, name), []

    def inside():
        relay.window.set(Window(heard))
        begin(lambda: started.append(1))

    with pytest.raises(PermissionError, match="no thread inside the window"):
        contextvars.copy_context().run(inside)
    assert started == []


@pytest.mark.parametrize(("owner", "name"), STARTERS)
def test_a_class_may_keep_a_door_to_a_new_thread(heard, owner, name):
    """A function of Python that is no Python code does not become a method of a class that
    keeps it under a name: called through an object, it gets no object. A library may keep the
    start of a thread like that. What stands in its place is called in the same way, and the
    thread works for the calls of its starter (ADR-0129)."""
    door, done = getattr(sys.modules[owner], name, None), threading.Event()
    if door is None:
        pytest.skip("not in this Python")

    class Worker:
        begin = door

        def go(self, work):
            return self.begin(work) if "joinable" in name else self.begin(work, ())

    def work():
        sys.audit(EVENT, 1)
        done.set()

    enter(Calls("first", heard))
    try:
        Worker().go(work)
    finally:
        leave()
    assert done.wait(5)
    assert heard == [("first", 1)]


def listed(*args):
    return [type(arg).__name__ for arg in args]


class Listing:
    def __call__(self, *args):
        return listed(*args)

    def method(self, *args):
        return listed(*args)

    def __deepcopy__(self, memo):
        return Listing()


@pytest.mark.parametrize("kind", ["report", "start"])
@pytest.mark.parametrize(
    "original",
    [listed, Listing().method, Listing(), mock.MagicMock(side_effect=listed), max],
    ids=["a function", "a method of an object", "an object", "a double", "a function in C"],
)
def test_a_class_that_keeps_a_stand_in_gives_its_object_only_to_a_function(heard, kind, original):
    """A Python function becomes a method of a class that keeps it, and gets the object that it
    is called through. Nothing else in the place of a function of a module does. The stand-in
    is what it stands for in this as well, whoever calls it. A copy of an object that holds
    it has the same one, as with every function (ADR-0129)."""

    def through_a_class(function):
        class Keeps:
            call = function

        return Keeps().call(3, 5)

    place = types.SimpleNamespace(function=original)
    before = through_a_class(place.function)
    relay.put(place, "function", kind, EVENT)
    assert place.function is not original
    assert (through_a_class(place.function), place.function(3, 5)) == (before, original(3, 5))
    assert copy.deepcopy(place.function) is place.function


@pytest.mark.parametrize("kind", ["report", "start", "pair"])
def test_a_double_behind_a_stand_in_is_asked_by_its_place(heard, kind):
    """A test may have a double in the place of a function when the first program of the
    process runs. It asks the double by that place how often it was called, and changes there
    what it answers. The stand-in that is around it hands both on (ADR-0129)."""
    double = mock.Mock(return_value=())
    place = types.SimpleNamespace(function=double)
    relay.put(place, "function", kind, EVENT if kind == "report" else None)
    assert place.function is not double
    assert place.function(3, 5) == ()
    place.function.assert_called_once_with(3, 5)
    assert place.function.call_count == 1
    place.function.return_value = (7,)
    assert place.function() == (7,)
    assert double.call_args_list == [mock.call(3, 5), mock.call()]


def test_a_stand_in_has_and_takes_no_attribute_that_a_function_of_python_lacks(heard):
    door = _thread.start_new_thread
    for ask in (
        lambda: door.call_count,
        lambda: setattr(door, "call_count", 1),
        lambda: door.__x__,
    ):
        with pytest.raises(AttributeError):
            ask()
    assert "call_count" not in vars(door)


def test_an_object_that_holds_a_door_to_a_new_thread_is_copied_as_before(heard):
    """The copy of an object that holds a function has the same function, and a pickle names
    it. That stays so for what stands in the place of the start of a thread."""
    door = _thread.start_new_thread
    holder = types.SimpleNamespace(begin=door)
    assert copy.copy(holder).begin is door
    assert copy.deepcopy(holder).begin is door
    assert b"start_new_thread" in pickle.dumps(door)  # Python looks for it under that name
    assert (door.__module__, door.__name__) == ("_thread", "start_new_thread")
    assert door.__doc__ == door.__wrapped__.__doc__


def test_what_this_python_lacks_gets_no_stand_in():
    """An earlier Python must not get a door that only a later one has."""
    holder = types.SimpleNamespace()
    relay.put(holder, "absent", "start")
    assert not hasattr(holder, "absent")


def test_python_tells_the_hook_once_it_is_in_place():
    assert relay.install() is True


@pytest.mark.parametrize("answer", ["adds nothing", "raises"])
def test_a_python_that_takes_no_more_hooks_is_noticed(answer):
    """A hook that is there already may refuse every later one (PEP 578): Python then adds
    nothing and says nothing. Nobody would judge a window or a call, so whoever asked for the
    hook hears of it, and nothing else of Portun is put in place. The next program asks again."""
    asked = []

    def add_hook(hook):
        asked.append(hook)
        if answer == "raises":
            raise ValueError("this Python takes no more hooks")

    def doors():
        return [getattr(sys.modules[owner], name, None) for owner, name in STARTERS]

    before = (doors(), list(gc.callbacks))
    [install] = built("install", add_hook=add_hook)
    assert (install(), install()) == (False, False)
    assert len(asked) == 2
    assert (doors(), gc.callbacks) == before


def test_a_request_that_python_did_not_finish_is_made_again():
    """A hook that is there may end the request with an error outside `Exception`, as Ctrl-C
    does that arrives while it runs. Python has added nothing then. The error passes, and
    the next attempt asks again: it must not take the question for asked and the hook for
    refused, for the rest of the process."""
    asked = []

    def add_hook(hook):
        asked.append(hook)
        if len(asked) == 1:
            raise KeyboardInterrupt

    [install] = built("install", add_hook=add_hook)
    with pytest.raises(KeyboardInterrupt):
        install()
    assert (install(), len(asked)) == (False, 2)


def test_ctrl_c_where_the_question_of_portun_opens_or_closes_does_not_leave_it():
    """The question that shows whether Python tells the hook stands in the context for a
    moment. `map` puts it there and takes it away, and Ctrl-C may arrive where the call of
    `map` returns, before it has done anything. No watcher hears of that place. Whoever waits
    for Ctrl-C gets it, and the question does not stay: it would be told every event from
    then on, and keep them all."""
    places = 0
    while True:
        steps = []

        def step(function, values, steps=steps, at=places + 1):
            steps.append(function)
            if len(steps) == at:
                raise KeyboardInterrupt
            return map(function, values)

        window = contextvars.ContextVar("window", default=None)
        calls = contextvars.ContextVar("calls", default=())
        install = relay._build(
            window, calls, threading.local(), each=step, add_hook=lambda hook: None
        )[0]
        try:
            assert install() is False  # nobody added the hook
            break
        except KeyboardInterrupt:
            places += 1
        assert window.get() is None, places
    assert places > 1


QUESTION_REFUSED = """
import sys

own, requests = sys.addaudithook, []


def veto(event, args):
    if event == "object.__getattr__" and args[1:] == ("__code__",):
        raise RuntimeError("nobody reads the code of a function here")


def add(hook):  # of the host: Portun finds it in the place of Python's own function
    requests.append(1)
    own(hook)
    own(veto)


sys.addaudithook = add

from portun.runtime import relay

if WHERE == "before":
    own(veto)
try:
    print(relay.install(), relay.install(), len(requests))
except BaseException as error:
    print(type(error).__name__)
"""


@pytest.mark.parametrize(
    ("where", "told"), [("before", "False False 0"), ("behind", "True True 1")]
)
def test_a_hook_that_refuses_the_question_of_portun(where, told):
    """To see whether Python tells its hook, Portun reads the code of a function of its own:
    Python raises an event for that and asks no name that a program may have replaced. Python
    asks the hooks in turn and stops at the first that raises. A hook of the program that
    refuses this reading and comes before the one of Portun leaves Portun without an answer:
    nothing runs unchecked, and no program adds one more hook that nobody can take away. A
    hook that comes behind changes nothing: Python tells the one of Portun first."""
    done = subprocess.run(
        [sys.executable, "-c", f"WHERE = {where!r}\n" + QUESTION_REFUSED],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert (done.stdout, done.stderr, done.returncode) == (f"{told}\n", "", 0)


FIRST_TIME = """
import contextvars, faulthandler, gc, sys

from portun.runtime import relay

NOWHERE = ("portun_no_such_module", "Nothing", "nothing")
passed, aim, place, requests = 0, 0, [], []
faulthandler.dump_traceback_later(300, exit=True)  # an attempt that never ends must not wait for good


def counting(event, args):
    if event == "sys.addaudithook":
        requests.append(1)


own = sys.addaudithook
own(counting)  # Python tells of every request for a hook


def wrapper(hook):
    own(hook)


ASKED = {"Python's own function": None, "a function that passes it on": wrapper}[HOW]


def watch(frame, event, value):
    global passed
    code = frame.f_code
    if event in ("call", "c_return") and (
        code.co_filename == relay.__file__ or code is wrapper.__code__
    ):
        passed += 1
        if passed == aim:
            place.append(f"{frame.f_code.co_name} {event}")
            if not HANDLED:
                raise KeyboardInterrupt  # Python takes a watcher away that raises
            place.append(install())  # for a program that the handler of the signal runs


gc.disable()  # Python drops what is raised in a callback of the collector
wrong, at = [], 0
while not wrong:
    at += 1
    window = contextvars.ContextVar("window", default=None)  # or an earlier hook would answer
    install = relay._build(
        window, relay.calls, relay.thread, starters=(), base=NOWHERE, pool=NOWHERE, add_hook=ASKED
    )[0]
    passed, aim = 0, at
    del place[:], requests[:]
    sys.setprofile(watch)
    try:
        install()
    except KeyboardInterrupt:
        pass
    finally:
        sys.setprofile(None)
    if not place:
        break
    found = [*place[1:], window.get() is None, install(), len(requests)]
    if found != [True] * HANDLED + [True, True, 1]:
        wrong.append(f"{place[0]}: {found}")
print(at > 5, wrong)
"""


def first_time(how, handled):
    done = subprocess.run(
        [sys.executable, "-c", f"HOW, HANDLED = {how!r}, {handled}\n" + FIRST_TIME],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    return done.stdout, done.stderr, done.returncode


@pytest.mark.parametrize("how", ["Python's own function", "a function that passes it on"])
def test_ctrl_c_while_the_hook_is_put_in_place_leaves_the_next_attempt_whole(how):
    """Whoever catches Ctrl-C goes on, and the next program asks for the hook again. The
    question that showed whether Python tells the hook must not stay in the context: a pure
    window would take it for a window around itself and judge nothing. And Python must have
    been asked for the hook exactly once: not at all, and nothing could run again; twice, and
    every event would be told twice. Python's own function is asked here, so that Ctrl-C can
    arrive at its return, and Python itself tells how often it was asked. A host may keep a
    function of its own in that place, and Ctrl-C may arrive in there as well."""
    assert first_time(how, handled=False) == ("True []\n", "", 0)


def test_a_program_that_runs_while_the_hook_is_put_in_place_asks_for_the_same_hook():
    """A host may handle Ctrl-C itself and run a program of Portun in its handler. That may be
    in the middle of the first attempt to put the hook in place. The program of the handler
    finds no hook and asks for it. The attempt that it interrupted must see that, or Python
    would tell the hook every event twice, to the end of the process."""
    assert first_time("Python's own function", handled=True) == ("True []\n", "", 0)


def test_a_thread_works_for_the_calls_of_its_starter(heard):
    go = threading.Event()

    def work():
        sys.audit(EVENT, 1)
        go.wait(5)
        sys.audit(EVENT, 2)  # the call has ended: the thread still works for it

    enter(Calls("first", heard))
    try:
        thread = threading.Thread(target=work)
        thread.start()
    finally:
        leave()
    go.set()
    thread.join()
    unowned = threading.Thread(target=sys.audit, args=(EVENT, 3))
    unowned.start()
    unowned.join()
    assert heard == [("first", 1), ("first", 2)]


def test_a_thread_and_a_job_get_what_they_are_given_by_name(heard):
    """Inside a call and outside of one, where the stand-ins stay for the rest of the process."""
    got = queue.SimpleQueue()

    def work(first, *, second):
        sys.audit(EVENT, first)
        got.put((first, second))

    def act(first):
        _thread.start_new_thread(work, (first,), {"second": "by name"})
        assert got.get(timeout=5) == (first, "by name")
        pool.submit(work, first + 1, second="by name").result(5)
        assert got.get(timeout=5) == (first + 1, "by name")

    with ThreadPoolExecutor(1) as pool:
        enter(Calls("first", heard))
        try:
            act(1)
        finally:
            leave()
        act(3)
    assert heard == [("first", 1), ("first", 2)]


def test_a_thread_of_something_that_cannot_be_called_is_refused_as_before(heard):
    """Python refuses it at once. Inside a function that carries calls it would fail in the
    new thread, where nobody hears of it."""
    enter(Calls("first", heard))
    try:
        with pytest.raises(TypeError, match="must be callable"):
            _thread.start_new_thread(1, ())
    finally:
        leave()


def test_a_thread_works_for_its_starter_when_its_function_is_given_by_name(heard):
    """Python 3.13 starts a thread with `start_joinable_thread(function, handle=None,
    daemon=True)`, and a program may name the first of them. Here the function goes to a
    thread of nobody, so that only its name can say whom it works for."""
    jobs = queue.SimpleQueue()
    worker = threading.Thread(target=lambda: jobs.get(timeout=5)())
    worker.start()

    class Starter:
        @staticmethod
        def begin(function, daemon=True):
            jobs.put(function)

    relay.put(Starter, "begin", "start")
    enter(Calls("first", heard))
    try:
        Starter.begin(function=lambda: sys.audit(EVENT, 1))
    finally:
        leave()
    worker.join()
    assert heard == [("first", 1)]


@pytest.mark.skipif(not hasattr(_thread, "start_joinable_thread"), reason="since Python 3.13")
def test_python_starts_a_thread_whose_function_is_given_by_name(heard):
    enter(Calls("first", heard))
    try:
        handle = _thread.start_joinable_thread(function=lambda: sys.audit(EVENT, 1))
    finally:
        leave()
    handle.join()
    assert heard == [("first", 1)]


def test_no_thread_starts_inside_a_window(heard):
    started = []

    def inside():
        relay.window.set(Window(heard))
        threading.Thread(target=started.append, args=(1,)).start()

    with pytest.raises(PermissionError, match="no thread inside the window"):
        contextvars.copy_context().run(inside)
    assert started == []


def test_a_job_works_for_the_calls_of_whoever_handed_it_over(heard):
    with ThreadPoolExecutor(1) as pool:
        enter(Calls("first", heard))
        try:
            pool.submit(sys.audit, EVENT, 1).result(5)  # its thread starts within this call
        finally:
            leave()
        pool.submit(sys.audit, EVENT, 2).result(5)  # handed over by nobody's call
        enter(Calls("second", heard))
        try:
            pool.submit(sys.audit, EVENT, 3).result(5)
        finally:
            leave()
    assert heard == [("first", 1), ("second", 3)]


@pytest.mark.parametrize("kept", ["the record of the thread", "the context"])
@pytest.mark.parametrize("way", ["a thread", "a job", "a silent function"])
def test_work_is_handed_on_from_wherever_its_calls_are_kept(heard, way, kept):
    """A thread keeps its calls in its own record, so that an empty context drops nothing. A
    task of an event loop has them only in its context. The start of a thread, a job for a
    pool and a function that raises no event find them in either place."""

    class Box:
        def send(self, data):
            return data

    relay.put(Box, "send", "report", EVENT)
    done = threading.Event()

    def work():
        sys.audit(EVENT, "a")
        done.set()

    with ThreadPoolExecutor(1) as pool:
        pool.submit(int).result(5)  # its thread starts for nobody
        act = {
            "a thread": lambda: threading.Thread(target=work).start(),
            "a job": lambda: pool.submit(work),
            "a silent function": lambda: (Box().send("a"), done.set()),
        }[way]
        enter(Calls("first", heard))
        try:
            if kept == "the context":
                later = contextvars.copy_context()
            else:
                contextvars.Context().run(act)
        finally:
            leave()
        if kept == "the context":
            later.run(act)
        assert done.wait(5)
    assert [(said[0], said[-1]) for said in heard] == [("first", "a")]


@pytest.mark.parametrize("end", ["returns", "fails"])
def test_a_worker_of_a_pool_works_for_nobody_once_its_job_is_done(heard, end):
    """What a `Future` calls when its job is done runs in the worker, after the job. It
    belongs to the pool and not to the call that handed the job over. That holds after a job
    that failed as well: Python keeps the failure then, and with it the place where the job
    ran, so the job must have ended there and not when Python lets go of that place."""
    gate, told = threading.Event(), threading.Event()

    def job():
        gate.wait(5)
        sys.audit(EVENT, "the job")
        if end == "fails":
            raise ValueError("the job failed")

    def after(future):
        sys.audit(EVENT, "after the job")
        told.set()

    with ThreadPoolExecutor(1) as pool:
        pool.submit(int).result(5)  # its thread starts for nobody
        enter(Calls("first", heard))
        try:
            pool.submit(job).add_done_callback(after)
        finally:
            leave()
        gate.set()
        assert told.wait(5)
    assert heard == [("first", "the job")]


def test_a_job_for_a_pool_of_interpreters_is_handed_over_as_it_is(heard, monkeypatch):
    """It crosses to another interpreter (Python 3.14), where a function that carries calls
    cannot go. Here a thread pool stands for such a pool, so the job can say who called it."""

    class InterpreterPoolExecutor(ThreadPoolExecutor):
        __module__ = "concurrent.futures.interpreter"

    stand_in = types.ModuleType("concurrent.futures.interpreter")
    stand_in.InterpreterPoolExecutor = InterpreterPoolExecutor
    monkeypatch.setitem(sys.modules, stand_in.__name__, stand_in)

    def caller():
        return sys._getframe(1).f_globals["__name__"]

    enter(Calls("first", heard))
    try:
        with InterpreterPoolExecutor(1) as crossing, ThreadPoolExecutor(1) as staying:
            found = crossing.submit(caller).result(5), staying.submit(caller).result(5)
    finally:
        leave()
    assert found == ("concurrent.futures.thread", relay.__name__)


@pytest.mark.parametrize("stub", ["a double", "without names", "with names", "a module"])
def test_a_double_in_place_of_the_pools_of_interpreters_stops_no_job(heard, monkeypatch, stub):
    """A test of a program may have put anything in place of that module, and the thread pool
    in place of its class. A job stays in this process then and works for its call."""
    name = "concurrent.futures.interpreter"
    stubs = {
        "a double": Double(),
        "without names": object(),
        "with names": types.SimpleNamespace(),
        "a module": types.ModuleType(name),
    }
    double = stubs[stub]
    if stub in ("with names", "a module"):
        double.InterpreterPoolExecutor = ThreadPoolExecutor
    monkeypatch.setitem(sys.modules, name, double)
    with ThreadPoolExecutor(1) as pool:
        pool.submit(int).result(5)  # its thread starts for nobody
        enter(Calls("first", heard))
        try:
            pool.submit(sys.audit, EVENT, 1).result(5)
        finally:
            leave()
    assert (heard, getattr(double, "asked", [])) == ([("first", 1)], [])


def test_both_ends_of_a_socket_pair_are_remembered(heard):
    relay.put(socket, "socketpair", "pair")
    left, right = socket.socketpair()
    other = socket.socket()
    try:
        assert [relay.paired(end) for end in (left, right, other, None)] == [
            True,
            True,
            False,
            False,
        ]
    finally:
        for end in (left, right, other):
            end.close()


@pytest.mark.parametrize(
    "answer",
    [(1, "two"), [1, "two"], iter([1, "two"]), None, mock.Mock()],
    ids=["a pair", "a list", "an iterator", "nothing", "a double"],
)
def test_what_a_double_gives_for_a_socket_pair_is_handed_on(heard, answer):
    """A test may put a double there that gives no sockets: two numbers, or something that
    can be asked for its ends only once."""
    sockets = types.SimpleNamespace(socketpair=lambda: answer)
    relay.put(sockets, "socketpair", "pair")
    found = sockets.socketpair()
    assert found is answer
    if hasattr(answer, "__iter__"):
        assert list(found) == [1, "two"]


def test_the_ends_of_a_pair_that_comes_as_a_list_are_remembered(heard):
    """A library may put its own function there, which gives the ends in a list."""
    left, right = ends = [Listing(), Listing()]
    sockets = types.SimpleNamespace(socketpair=lambda: ends)
    relay.put(sockets, "socketpair", "pair")
    assert sockets.socketpair() is ends
    assert [relay.paired(left), relay.paired(right), relay.paired(ends)] == [True, True, False]


def test_a_socket_pair_is_forgotten_with_its_ends(heard):
    """An event loop makes a pair for itself each time it starts, and a program may start many."""
    relay.put(socket, "socketpair", "pair")
    remembered = carried(relay.paired, "pairs")
    gc.collect()  # what earlier tests left behind must not be forgotten in between
    before = len(remembered)
    left, right = socket.socketpair()
    during = len(remembered)
    left.close()
    right.close()
    del left, right
    assert (during - before, len(remembered) - before) == (2, 0)


@pytest.mark.parametrize("kind", ["report", "pair", "start"])
def test_a_stand_in_has_the_type_hints_of_what_it_stands_for(kind):
    """A tool may ask any function for its type hints: a helper that checks arguments, one
    that writes documents. Python works them out with the names of the function that the
    stand-in stands for. So the stand-in shows the annotations of that function and none of
    its own, which name what the other function does not know."""

    def bare(first, *rest):
        return first

    def kept(first: "types.SimpleNamespace", *rest: "Window") -> "Calls":
        return first

    holder = types.SimpleNamespace(bare=bare, kept=kept, of_python=len)
    for name in ("bare", "kept", "of_python"):
        relay.put(holder, name, kind, EVENT if kind == "report" else None)
    assert holder.bare is not bare
    assert holder.kept is not kept
    assert holder.of_python is not len  # a function of Python itself has no annotations
    wanted = {"first": types.SimpleNamespace, "rest": Window, "return": Calls}
    for ask in (typing.get_type_hints, lambda found: inspect.get_annotations(found, eval_str=True)):
        assert [ask(holder.bare), ask(holder.kept), ask(holder.of_python)] == [{}, wanted, {}]


def test_the_stand_in_for_jobs_shows_no_annotations():
    """Python works type hints out with the names of the function behind a stand-in, and the
    stand-in for jobs shows no function behind it. Its own names know nothing of what a
    library wrote on a wrapper of `submit`. So it shows no annotations: a tool that asks gets
    none, and no error."""

    def kept(self: "types.SimpleNamespace", fn: "Window", /, *args: "Calls") -> "Calls":
        return fn

    holder = types.SimpleNamespace(kept=kept)
    relay.put(holder, "kept", "job")
    assert holder.kept is not kept
    assert getattr(holder.kept, "__type_params__", ()) == ()
    for ask in (typing.get_type_hints, lambda found: inspect.get_annotations(found, eval_str=True)):
        assert ask(holder.kept) == {}


@pytest.mark.skipif(sys.version_info < (3, 12), reason="type parameters, since Python 3.12")
@pytest.mark.parametrize("kind", ["report", "pair", "start"])
def test_a_stand_in_has_the_type_parameters_of_what_it_stands_for(kind, monkeypatch, tmp_path):
    """A function may name type parameters of its own in its annotations (`def keep[T]`).
    Python works out a type hint that is written as text with the type parameters of the
    function that it is asked about. So the stand-in shows those of the function that it
    stands for, or a tool that asks for the hints would fail where the program does not."""
    text = 'def keep[T](first: "T", *rest: "list[T]") -> "T":\n    return first\n'
    (tmp_path / "portun_relay_params.py").write_text(text)
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delitem(sys.modules, "portun_relay_params", raising=False)
    import portun_relay_params

    keep = portun_relay_params.keep
    [param] = keep.__type_params__
    relay.put(portun_relay_params, "keep", kind, EVENT if kind == "report" else None)
    found = portun_relay_params.keep
    assert found is not keep
    assert found.__type_params__ == (param,)
    wanted = {"first": param, "rest": list[param], "return": param}
    for ask in (typing.get_type_hints, lambda found: inspect.get_annotations(found, eval_str=True)):
        assert ask(found) == wanted


@pytest.mark.skipif(sys.version_info < (3, 14), reason="since Python 3.14")
def test_a_stand_in_works_out_no_annotation_of_what_it_stands_for(monkeypatch, tmp_path):
    """Since Python 3.14 the annotations of a function are worked out when somebody asks for
    them, and they may name what does not exist yet. A stand-in asks for none: it would fail
    where the program does not."""
    text = "def later(first: NotYet) -> NotYet:\n    return first\n"
    (tmp_path / "portun_relay_hints.py").write_text(text)
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delitem(sys.modules, "portun_relay_hints", raising=False)
    import portun_relay_hints

    later = portun_relay_hints.later
    relay.put(portun_relay_hints, "later", "report", EVENT)
    assert portun_relay_hints.later is not later
    portun_relay_hints.NotYet = int
    assert typing.get_type_hints(portun_relay_hints.later) == {"first": int, "return": int}


def test_an_object_with_the_number_of_an_end_is_no_end():
    """Python gives the number of an object that is gone to a later one."""
    put, paired = built("put", "paired", where=lambda found: 0)

    class End:
        pass

    sockets = types.SimpleNamespace(socketpair=lambda: (End(),))
    put(sockets, "socketpair", "pair")
    [end] = sockets.socketpair()
    assert [paired(end), paired(End())] == [True, False]


def module(monkeypatch, tmp_path, name):
    """A module that the program may load: its `Box.send` raises no event of its own."""
    text = "class Box:\n    def send(self, data):\n        return data\n"
    (tmp_path / f"{name}.py").write_text(text)
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delitem(sys.modules, name, raising=False)
    relay.put_later(name, "Box", "send", "report", EVENT)


def test_what_waits_for_a_module_is_put_in_when_the_program_imports_it(
    heard, monkeypatch, tmp_path
):
    """The hook is told about the import and completes it first: the program may use the
    module before the next event."""
    module(monkeypatch, tmp_path, "portun_relay_imported")
    import portun_relay_imported

    enter(Calls("first", heard))
    try:
        assert portun_relay_imported.Box().send("a") == "a"
    finally:
        leave()
    assert [said[2:] for said in heard] == [("a",)]


@pytest.mark.parametrize("another", [False, True], ids=["as it is", "in another table"])
def test_every_import_of_a_module_that_is_waited_for_is_completed(
    heard, monkeypatch, tmp_path, another
):
    """A program may take a module out of `sys.modules` and import it again on the same
    thread. The second import is completed like the first, before the program can use it. So
    is one while another table stands in the place of `sys.modules`: Python lists the module
    only there."""
    name = f"portun_relay_twice_{another}"
    module(monkeypatch, tmp_path, name)
    if another:
        monkeypatch.setattr(sys, "modules", dict(sys.modules))
    fitted = []
    for _ in range(2):
        found = __import__(name)
        fitted.append(hasattr(found.Box.send, "__wrapped__"))  # before any other event
        del sys.modules[name]
    assert fitted == [True, True]


@pytest.mark.parametrize("args", [(), (["a list"],), (None,), (b"bytes",)])
def test_an_import_event_that_a_program_raises_itself_stops_nothing(heard, args):
    """Any code may raise an event under the name of Python's own, with whatever it likes."""
    enter(Calls("first", heard))
    try:
        sys.audit("import", *args)
    finally:
        leave()
    sys.audit("import", *args)


def test_what_waits_for_a_module_is_put_in_at_the_next_event_of_a_call(
    heard, monkeypatch, tmp_path
):
    """Python raises no import event for `importlib.import_module`."""
    module(monkeypatch, tmp_path, "portun_relay_unseen")
    found = importlib.import_module("portun_relay_unseen")
    original = found.Box.send
    enter(Calls("first", heard))
    try:
        sys.audit("portun.other")
        assert found.Box().send("a") == "a"
    finally:
        leave()
    assert found.Box.send.__wrapped__ is original
    assert [said[2:] for said in heard] == [("a",)]


def test_what_waits_for_a_module_is_put_in_at_the_next_start_of_a_thread(
    heard, monkeypatch, tmp_path
):
    """A pool cannot have a thread at rest before one of its threads has started."""
    module(monkeypatch, tmp_path, "portun_relay_before_thread")
    found = importlib.import_module("portun_relay_before_thread")
    original = found.Box.send
    thread = threading.Thread(target=int)
    thread.start()
    thread.join()
    assert found.Box.send.__wrapped__ is original


def test_an_import_that_another_thread_has_begun_is_awaited(heard, monkeypatch, tmp_path):
    """At the start of a call: the other thread may finish while the call runs, and the call
    may then use the module before its next event."""
    name = "portun_relay_begun"
    module(monkeypatch, tmp_path, name)
    begun, finish = threading.Event(), threading.Event()
    monkeypatch.setattr(sys, "portun_relay_begun", (begun, finish), raising=False)
    text = (tmp_path / f"{name}.py").read_text()
    slow = "import sys\n\nbegun, finish = sys.portun_relay_begun\nbegun.set()\nfinish.wait(5)\n"
    (tmp_path / f"{name}.py").write_text(slow + text)
    importer = threading.Thread(target=__import__, args=(name,))
    importer.start()
    assert begun.wait(5)
    relay.catch_up()
    assert name in sys.modules
    assert not hasattr(sys.modules[name], "Box")
    threading.Timer(0.2, finish.set).start()
    relay.catch_up(wait=True)
    done = hasattr(getattr(sys.modules[name], "Box", None), "send")
    importer.join()
    assert done
    assert hasattr(sys.modules[name].Box.send, "__wrapped__")


def test_a_call_begins_although_the_import_that_it_waited_for_fails(monkeypatch, tmp_path):
    """The thread that imports hears of the failure. The call may never use that module: 0.12.0
    did not wait for it. Python imports it anew in the thread that waited, and what comes of
    that is no error of the call."""
    name = "portun_relay_damaged"
    module(monkeypatch, tmp_path, name)
    begun, finish = threading.Event(), threading.Event()
    monkeypatch.setattr(sys, "portun_relay_begun", (begun, finish), raising=False)
    whole = (tmp_path / f"{name}.py").read_text()
    damaged = "import sys\n\nbegun, finish = sys.portun_relay_begun\nbegun.set()\nfinish.wait(5)\n"
    (tmp_path / f"{name}.py").write_text(damaged + "raise RuntimeError('damaged')\n")
    said = []

    def imports():
        try:
            __import__(name)
        except RuntimeError as error:
            said.append(str(error))

    importer = threading.Thread(target=imports)
    importer.start()
    assert begun.wait(5)
    threading.Timer(0.2, finish.set).start()
    relay.catch_up(wait=True)
    importer.join()
    assert said == ["damaged"]
    assert name not in sys.modules
    (tmp_path / f"{name}.py").write_text(whole)
    importlib.invalidate_caches()
    assert hasattr(importlib.import_module(name).Box, "send")
    relay.catch_up(wait=True)
    assert hasattr(sys.modules[name].Box.send, "__wrapped__")


def test_what_an_import_raises_that_portun_waits_for_is_no_error_of_a_call(monkeypatch):
    """Python 3.14 imports a module anew whose import has failed in another thread, and older
    ones do so with its package. The part that another thread is loading may be missing then."""

    def load(name):
        raise NameError("name 'base_events' is not defined")

    put_later, catch_up = built("put_later", "catch_up", load=load)
    name = "portun_relay_begun_elsewhere"
    found = types.ModuleType(name)
    found.__spec__ = importlib.util.spec_from_loader(name, None)
    found.__spec__._initializing = True
    monkeypatch.setitem(sys.modules, name, found)
    put_later(name, "Box", "send", "report", EVENT)
    catch_up(wait=True)
    found.Box = boxed(name)
    original = found.Box.send
    catch_up()
    assert found.Box.send.__wrapped__ is original


def test_the_start_of_a_call_waits_only_for_an_import_that_has_begun(monkeypatch):
    """Whatever else Python lists under such a name is not imported again: a module that the
    program made itself, or one that stands in place of the real one. For a name with a dot
    Python would import its package as well, which the program may not have loaded."""
    loaded = []

    def load(name):
        loaded.append(name)
        return sys.modules[name]

    put_later, catch_up = built("put_later", "catch_up", load=load)
    name = "portun_relay_made.child"
    monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    put_later(name, "Box", "send", "report", EVENT)
    catch_up(wait=True)
    assert loaded == []


class Asked(types.ModuleType):
    """A module that would load itself at the first question, as `importlib.util.LazyLoader`
    makes one. It notes what it is asked for."""

    asked: ClassVar[list] = []

    def __getattribute__(self, name):
        Asked.asked.append(name)
        return super().__getattribute__(name)


@pytest.mark.parametrize("place", ["the module", "its package"])
def test_a_module_that_loads_itself_when_it_is_asked_is_not_asked(heard, monkeypatch, place):
    """A program may put such a module into `sys.modules` and never use it. Portun looks there
    at the start of a call, at every event of a call and at the start of a thread. It reads
    the names of a module without asking the module, so the module stays as it is. Once the
    program has loaded it, the stand-ins go in."""
    monkeypatch.setattr(Asked, "asked", [])
    home = f"portun_relay_asked_{len(place)}"
    name = f"{home}.child"
    relay.put_later(name, "Box", "send", "report", EVENT)
    package, child = Asked(home), Asked(name)
    monkeypatch.setitem(sys.modules, home, package)
    if place == "the module":
        monkeypatch.setitem(sys.modules, name, child)
    else:
        types.ModuleType.__setattr__(package, "child", child)
    relay.catch_up(wait=True)  # the start of a call
    enter(Calls("first", heard))
    try:
        sys.audit("portun.other")
        thread = threading.Thread(target=int)
        thread.start()
        thread.join()
        found = boxed(name)
        types.ModuleType.__setattr__(child, "Box", found)  # the program has loaded it
        sys.audit("portun.other")
        assert found().send("a") == "a"
    finally:
        leave()
    assert (Asked.asked, [said[2:] for said in heard]) == ([], [("a",)])


def test_a_module_of_the_lazy_loader_is_not_loaded(heard, monkeypatch, tmp_path):
    """The recipe "Implementing lazy imports" of the `importlib` documentation."""
    name = "portun_relay_lazy"
    module(monkeypatch, tmp_path, name)
    spec = importlib.util.find_spec(name)
    loader = importlib.util.LazyLoader(spec.loader)
    spec.loader = loader
    found = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, found)
    loader.exec_module(found)
    lazy = type(found)
    relay.catch_up(wait=True)  # the start of a call
    enter(Calls("first", heard))
    try:
        sys.audit("portun.other")
        thread = threading.Thread(target=int)
        thread.start()
        thread.join()
        still = type(found)
        box = found.Box()  # the program uses it: now it loads itself
        sys.audit("portun.other")
        assert box.send("a") == "a"
    finally:
        leave()
    assert (still, type(found), [said[2:] for said in heard]) == (
        lazy,
        types.ModuleType,
        [("a",)],
    )


class Asking:
    """An object of the program that notes what it is asked for."""

    asked: ClassVar[list] = []

    def __getattribute__(self, name):
        Asking.asked.append(name)
        return object.__getattribute__(self, name)


def test_what_stands_under_the_name_of_a_class_is_not_asked(heard, monkeypatch):
    """A program may keep any object under the name of the class that Portun waits for."""
    monkeypatch.setattr(Asking, "asked", [])
    name = "portun_relay_asking"
    found = types.ModuleType(name)
    found.Box = Asking()
    monkeypatch.setitem(sys.modules, name, found)
    relay.put_later(name, "Box", "send", "report", EVENT)
    relay.catch_up(wait=True)  # the start of a call
    enter(Calls("first", heard))
    try:
        sys.audit("portun.other")
    finally:
        leave()
    assert Asking.asked == []


def test_a_table_of_names_that_a_class_computes_is_not_read(heard, monkeypatch):
    """A class of a program can make any reading an act: here its table of names is a property.
    Portun reads only the table that Python itself keeps for an object."""
    name = "portun_relay_odd"
    looks = []

    class Odd:
        @property
        def __dict__(self):
            looks.append(1)
            return {"Box": boxed(name)}

    monkeypatch.setitem(sys.modules, name, Odd())
    relay.put_later(name, "Box", "send", "report", EVENT)
    relay.catch_up(wait=True)  # the start of a call
    enter(Calls("first", heard))
    try:
        sys.audit("portun.other")
    finally:
        leave()
    assert looks == []


def test_a_double_under_the_name_of_a_class_does_not_end_the_look(heard, monkeypatch):
    """A test of a program may put a class of its own under the name for a while
    (`unittest.mock.patch`). It is left as it is, and the class of Python takes its stand-in
    when it is back."""
    name = "portun_relay_doubled"
    found, real = types.ModuleType(name), boxed(name)
    original = real.send
    found.Box = Box
    monkeypatch.setitem(sys.modules, name, found)
    relay.put_later(name, "Box", "send", "report", EVENT)
    relay.catch_up(wait=True)  # the start of a call, while the double is in place
    found.Box = real
    enter(Calls("first", heard))
    try:
        sys.audit("portun.other")
        assert real().send("a") == "a"
    finally:
        leave()
    assert getattr(real.send, "__wrapped__", None) is original
    assert (Box.send.__name__, [said[2:] for said in heard]) == ("send", [("a",)])


@pytest.mark.parametrize(
    "how",
    [{}, {"autospec": True}, {"new_callable": mock.PropertyMock}],
    ids=["an object", "a function", "a property"],
)
def test_a_double_in_place_of_a_method_is_left_as_it_is(heard, monkeypatch, how):
    """A test of a program may replace the method itself for a while and count its calls. A
    stand-in around the double would be called in its place and would keep it after the test.
    The double is left as it is, and the function of Python takes its stand-in when it is
    back. `unittest.mock` makes a function of its own when the test asks for the signature of
    the method (`autospec`): that is a double as well. A double of a property counts every
    time that somebody takes it from its class, so it is not taken."""
    name = f"portun_relay_method_{len(how)}_{'autospec' in how}"
    found = types.ModuleType(name)
    found.Box = real = boxed(name)
    original = real.send
    monkeypatch.setitem(sys.modules, name, found)
    with mock.patch.object(real, "send", **how) as double:
        relay.put_later(name, "Box", "send", "report", EVENT)
        relay.catch_up(wait=True)  # the start of a call, while the double is in place
        enter(Calls("first", heard))
        try:
            sys.audit("portun.other")
            during = real.__dict__["send"]
        finally:
            leave()
        double.assert_not_called()
    enter(Calls("first", heard))
    try:
        sys.audit("portun.other")
        assert real().send("a") == "a"
    finally:
        leave()
    assert (during, getattr(real.send, "__wrapped__", None)) == (double, original)
    assert [said[2:] for said in heard] == [("a",)]


def test_a_double_of_the_package_mock_is_left_as_it_is(heard, monkeypatch):
    """The package `mock` brings the doubles of `unittest.mock` to every Python. Its classes
    say that they are of another module. Such a double, too, makes a function of its own when
    the test asks for the signature of the method, and hangs itself on that function."""
    name = "portun_relay_mocked"
    found = types.ModuleType(name)
    found.Box = boxed(name)
    base = type("NonCallableMock", (), {"__module__": "mock.mock"})

    def send(self, data):
        return "the double"

    send.mock = type("MagicMock", (base,), {"__module__": "mock.mock"})()
    monkeypatch.setitem(sys.modules, name, found)
    monkeypatch.setattr(found.Box, "send", send)
    relay.put_later(name, "Box", "send", "report", EVENT)
    relay.catch_up(wait=True)
    assert vars(found.Box)["send"] is send


class Recorder:
    """A double that somebody wrote for a test. It is no function: a class does not give it the
    object that it is called through."""

    def __init__(self):
        self.asked = []

    def __call__(self, *args):
        self.asked.append(args)
        return "recorded"

    def method(self, *args):
        return self(*args)


@pytest.mark.filterwarnings("ignore:functools.partial will be:FutureWarning")  # 3.13
@pytest.mark.parametrize(
    "way",
    [
        "an object",
        "a method of an object",
        "a static method",
        "a class method",
        "a property",
        pytest.param(
            "a partial",
            marks=pytest.mark.skipif(sys.version_info >= (3, 14), reason="a method since 3.14"),
        ),
    ],
)
def test_what_gets_no_object_in_place_of_a_method_is_left_as_it_is(heard, monkeypatch, way):
    """A stand-in for a method passes on the object that it was called through. What somebody
    put there for a test may be something that gets none: it would find one argument too many.
    It is left as it is, and the function of Python takes its stand-in when it is back."""
    name = "portun_relay_recorded"
    found = types.ModuleType(name)
    found.Box = real = boxed(name)
    monkeypatch.setitem(sys.modules, name, found)
    recorder = Recorder()
    double = {
        "an object": recorder,
        "a method of an object": recorder.method,
        "a static method": staticmethod(lambda *args: recorder(*args)),
        "a class method": classmethod(lambda owner, *args: recorder(*args)),
        "a property": property(lambda box: recorder),
        "a partial": functools.partial(recorder),
    }[way]
    with monkeypatch.context() as patch:
        patch.setattr(real, "send", double)
        relay.put_later(name, "Box", "send", "report", EVENT)
        relay.catch_up(wait=True)  # the start of a call, while the double is in place
        assert (real().send("a"), recorder.asked) == ("recorded", [("a",)])
        assert real.__dict__["send"] is double
    enter(Calls("first", heard))
    try:
        sys.audit("portun.other")
        assert real().send("b") == "b"
    finally:
        leave()
    assert [said[2:] for said in heard] == [("b",)]


class Wrapping:
    """As a library that measures calls puts one in place of a method (`wrapt`): an object and
    no function. It calls what it wraps and has all the names of it."""

    def __init__(self, wrapped):
        self.__wrapped__ = wrapped
        self.calls = 0

    def __get__(self, found, owner):
        return self if found is None else types.MethodType(self, found)

    def __call__(self, *args, **kwargs):
        self.calls += 1
        return self.__wrapped__(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self.__wrapped__, name)


def test_an_object_that_a_library_put_in_place_of_a_method_takes_a_stand_in(heard, monkeypatch):
    """A library that measures calls may have put an object of its own in place of the method
    before Portun looks, and for good. The stand-in goes around what the class gives then, as
    it does where Portun is the first, and the library is called as before."""
    name = "portun_relay_measured"
    found = types.ModuleType(name)
    found.Box = real = boxed(name)
    real.send = wrapping = Wrapping(real.__dict__["send"])
    monkeypatch.setitem(sys.modules, name, found)
    relay.put_later(name, "Box", "send", "report", EVENT)
    enter(Calls("first", heard))
    try:
        assert real().send("a") == "a"
    finally:
        leave()
    assert (wrapping.calls, [said[2:] for said in heard]) == (1, [("a",)])
    assert real.__dict__["send"].__wrapped__ is wrapping


def test_a_job_that_an_object_without_a_name_gets_is_refused_under_the_name_of_the_method(
    heard, monkeypatch
):
    """An object that a library put in place of the method need not have a name. The stand-in
    around it refuses a wrong call itself, so it says what Python says for the method."""

    class Nameless(Wrapping):
        def __getattr__(self, name):
            raise AttributeError(name)

    name = "portun_relay_nameless"
    found = types.ModuleType(name)
    found.Box = real = boxed(name)
    real.send = wrapping = Nameless(real.__dict__["send"])
    monkeypatch.setitem(sys.modules, name, found)
    relay.put_later(name, "Box", "send", "job")
    relay.catch_up(wait=True)  # the start of a call
    assert real.__dict__["send"] is not wrapping
    with pytest.raises(TypeError) as refused:
        real().send()
    assert str(refused.value) == "Box.send() missing 1 required positional argument: 'fn'"


def test_a_stand_in_inside_what_a_library_put_around_it_is_not_put_in_again(heard, monkeypatch):
    """The library may come after Portun and wrap the stand-in. A later look finds the
    stand-in through the object of the library and leaves both as they are."""
    name = "portun_relay_measured_later"
    found = types.ModuleType(name)
    found.Box = real = boxed(name)
    monkeypatch.setitem(sys.modules, name, found)
    relay.put_later(name, "Box", "send", "report", EVENT)
    relay.put_later(name, "Absent", "send", "report", EVENT)  # the module is looked at again
    relay.catch_up(wait=True)  # the start of a call
    real.send = wrapping = Wrapping(real.__dict__["send"])
    enter(Calls("first", heard))
    try:
        sys.audit("portun.other")
        assert real().send("a") == "a"
    finally:
        leave()
    assert (real.__dict__["send"], [said[2:] for said in heard]) == (wrapping, [("a",)])


@pytest.mark.parametrize("error", [RuntimeError, AttributeError])
def test_an_object_in_place_of_a_method_that_cannot_be_taken_stops_nothing(
    heard, monkeypatch, error
):
    """Whatever a program keeps in place of the method is its own. If the class cannot give
    it, the call goes on without a stand-in there."""

    class Guarded:
        def __get__(self, found, owner):
            raise error("this method must not be used here")

    name = f"portun_relay_guarded_{error.__name__}"
    found = types.ModuleType(name)
    found.Box = real = boxed(name)
    real.send = guarded = Guarded()
    monkeypatch.setitem(sys.modules, name, found)
    relay.put_later(name, "Box", "send", "report", EVENT)
    relay.catch_up(wait=True)  # the start of a call
    enter(Calls("first", heard))
    try:
        sys.audit("portun.other")
    finally:
        leave()
    assert real.__dict__["send"] is guarded


def test_an_object_in_place_of_a_method_is_asked_once_at_a_look(heard, monkeypatch):
    """The class gives what a library put there, and that is code of the library. It may
    raise an event of its own, at which Portun looks again: the look inside the look leaves
    the object alone, or the two would call each other without end."""
    asked = []

    class Telling(Wrapping):
        def __get__(self, found, owner):
            asked.append(owner)
            sys.audit("portun.other")
            return super().__get__(found, owner)

    name = "portun_relay_telling"
    found = types.ModuleType(name)
    found.Box = real = boxed(name)
    real.send = Telling(real.__dict__["send"])
    relay.put_later(name, "Box", "send", "report", EVENT)
    enter(Calls("first", heard))
    try:
        monkeypatch.setitem(sys.modules, name, found)
        sys.audit("portun.other")  # an event of the call, at which Portun looks
        during = len(asked)
        assert real().send("a") == "a"
    finally:
        leave()
    assert (during, [said[2:] for said in heard]) == (1, [("a",)])


def test_what_waits_later_is_looked_for_among_all_classes_as_well():
    """Something may come to wait after the first call: it gets its own look."""
    (put_later, catch_up), _, _ = pools("afterwards")
    catch_up(wait=True)  # the start of the first call
    box = boxed("portun_relay_afterwards_loop")
    original = box.send
    put_later("portun_relay_afterwards_loop", "Box", "send", "report", EVENT)
    catch_up(wait=True)  # the start of the next call
    assert getattr(box.send, "__wrapped__", None) is original


def test_a_stand_in_that_a_program_took_away_is_put_in_again(heard, monkeypatch):
    """A library may keep the function that it found before Portun looked, and put it back
    when its own work ends. The stand-in is gone with that. Python tells Portun when one of
    its stand-ins is released, and the module is looked at again."""
    name = "portun_relay_put_back"
    found = types.ModuleType(name)
    found.Box = real = boxed(name)
    original = real.__dict__["send"]
    monkeypatch.setitem(sys.modules, name, found)
    relay.put_later(name, "Box", "send", "report", EVENT)
    relay.catch_up(wait=True)  # the start of a call
    before = real.__dict__["send"] is not original
    real.send = original  # the library puts back what it kept
    enter(Calls("first", heard))
    try:
        sys.audit("portun.other")
        assert real().send("a") == "a"
    finally:
        leave()
    assert (before, getattr(real.send, "__wrapped__", None)) == (True, original)
    assert [said[2:] for said in heard] == [("a",)]


def test_a_module_that_the_program_loads_anew_gets_its_stand_ins_again(heard, monkeypatch):
    """A program may take a module out of `sys.modules` and load it again: what Python lists
    then is another module with classes of its own."""
    name = "portun_relay_anew"
    relay.put_later(name, "Box", "send", "report", EVENT)
    fitted = []
    for _ in range(2):
        found = types.ModuleType(name)
        found.Box = boxed(name)
        original = found.Box.send
        monkeypatch.setitem(sys.modules, name, found)
        relay.catch_up()  # an event of a call
        fitted.append(getattr(found.Box.send, "__wrapped__", None) is original)
    assert fitted == [True, True]


def test_a_look_comes_before_python_runs_a_module(heard, monkeypatch, tmp_path):
    """Python raises an event before it runs the body of a module, however the module is
    loaded. Portun looks then as well, with no call at work: a module that got into
    `sys.modules` without an import event has its stand-ins before the next module can build
    on it."""
    name = "portun_relay_silent"
    found = types.ModuleType(name)
    found.Box = boxed(name)
    original = found.Box.send
    relay.put_later(name, "Box", "send", "report", EVENT)
    monkeypatch.setitem(sys.modules, name, found)
    (tmp_path / "portun_relay_next.py").write_text("")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delitem(sys.modules, "portun_relay_next", raising=False)
    before = getattr(found.Box.send, "__wrapped__", None)
    importlib.import_module("portun_relay_next")
    assert (before, getattr(found.Box.send, "__wrapped__", None)) == (None, original)


def pool_class(module):
    """A class as Python makes the one of its thread pools: it runs a job at once."""
    names = {"__module__": module, "submit": lambda self, job, *args: job(*args)}
    return type("ThreadPoolExecutor", (Executor,), names)


def test_a_pool_class_has_its_stand_in_from_the_moment_it_is_made(heard):
    """A program may load the module of the pools by its name, for which Python raises no
    import event, and take a method from the class at once: Portun would find the module only
    at the next event. So the class takes its stand-in while Python makes it. A class of the
    program with that name is left as it is."""
    real, own = pool_class("concurrent.futures.thread"), pool_class(__name__)
    taken = real().submit  # before any event
    enter(Calls("first", heard))
    try:
        taken(sys.audit, EVENT, 1)
    finally:
        leave()
    taken(sys.audit, EVENT, 2)  # handed over by nobody's call
    assert (hasattr(real.submit, "stands_in"), hasattr(own.submit, "stands_in"), heard) == (
        True,
        False,
        [("first", 1)],
    )


def test_the_stand_in_for_jobs_shows_no_function_behind_it(heard):
    """A library that measures jobs may look through decorators before it wraps
    (`inspect.unwrap`) and call what it finds. Behind the stand-in for jobs that would be the
    function of Python, and a job that is handed to it belongs to nobody's call. So this
    stand-in has the parameters of `submit` itself and shows no function behind it."""
    kept = []
    names = {
        "__module__": "concurrent.futures.thread",
        "submit": lambda self, fn, /, *args, **kwargs: kept.append(fn),
    }
    real = type("ThreadPoolExecutor", (Executor,), names)
    found = real.__dict__["submit"]
    through = inspect.unwrap(found)
    enter(Calls("first", heard))
    try:
        through(real(), lambda: sys.audit(EVENT, 1))
    finally:
        leave()
    kept[0]()  # the pool runs it later, in a thread that works for nobody
    assert (through is found, str(inspect.signature(found)), heard) == (
        True,
        "(self, fn, /, *args, **kwargs)",
        [("first", 1)],
    )


def test_the_stand_in_for_jobs_refuses_a_call_as_submit_does(heard):
    """Whoever calls `submit` without a job is told so in the words of Python."""
    pool = ThreadPoolExecutor(1)
    with pool, pytest.raises(TypeError) as refused:
        pool.submit()
    assert str(refused.value) == (
        "ThreadPoolExecutor.submit() missing 1 required positional argument: 'fn'"
    )


def pools(part):
    """A copy of what `relay` builds that takes two modules of a test for the base of the
    pools and for the thread pools, and those two modules: a class `Base`, and a class `Pool`
    that Python made from it before anything of Portun was there."""
    home, leaf = f"portun_relay_{part}_base", f"portun_relay_{part}_pool"
    bound = {"base": (home, "Base", "__init_subclass__"), "pool": (leaf, "Pool", "submit")}
    base = type("Base", (), {"__module__": home})
    names = {"__module__": leaf, "submit": lambda self, job, *args: job(*args)}
    real = type("Pool", (base,), names)
    return built("put_later", "catch_up", **bound), (home, base), (leaf, real)


def test_a_pool_class_that_stands_under_no_name_is_found_under_its_base(monkeypatch):
    """A program may keep a class of its own under the name of the thread pools for good. The
    class of Python that it replaced is still what earlier pools are made of. Python lists
    the classes that it has made from a class, so Portun finds that one under the base of
    the pools, and it takes its stand-in."""
    (put_later, _), (home, base), (leaf, real) = pools("unnamed")
    original = real.submit
    own = type("Recording", (real,), {"__module__": __name__})
    for name, kept in ((home, base), (leaf, own)):
        found = types.ModuleType(name)
        setattr(found, "Base" if kept is base else "Pool", kept)
        monkeypatch.setitem(sys.modules, name, found)
    put_later(home, "Base", "__init_subclass__", "birth")
    put_later(leaf, "Pool", "submit", "job")
    assert behind(real.submit) is original
    assert "submit" not in own.__dict__


def test_another_class_of_the_module_of_the_pools_takes_no_stand_in(monkeypatch):
    """The stand-in for jobs goes into the class of the thread pools and into no other class
    of its module, whenever Python made it: what such a class does with a job is its own."""
    (put_later, _), (home, base), (leaf, real) = pools("other")

    def other():
        names = {"__module__": leaf, "submit": lambda self, job, *args: job(*args)}
        return type("Other", (base,), names)

    early = other()
    for name, kept in ((home, base), (leaf, real)):
        found = types.ModuleType(name)
        setattr(found, "Base" if kept is base else "Pool", kept)
        monkeypatch.setitem(sys.modules, name, found)
    put_later(home, "Base", "__init_subclass__", "birth")
    put_later(leaf, "Pool", "submit", "job")
    later = other()
    assert [hasattr(found.submit, "stands_in") for found in (real, early, later)] == [
        True,
        False,
        False,
    ]


def test_classes_whose_modules_the_program_took_away_are_found_among_all_classes():
    """A helper of a test may put `sys.modules` back as it was after the program loaded the
    pools or an event loop, and the program goes on with the pools that it made. Nothing of
    Portun watched before the first call. So the first call looks once among all the classes
    that Python has, for those that say they are of a module that Portun waits for."""
    (put_later, catch_up), (home, base), (leaf, real) = pools("gone")
    box = boxed("portun_relay_gone_loop")
    originals = real.submit, box.send
    put_later(home, "Base", "__init_subclass__", "birth")
    put_later(leaf, "Pool", "submit", "job")
    put_later("portun_relay_gone_loop", "Box", "send", "report", EVENT)
    catch_up()  # an event
    before = [hasattr(found, "stands_in") for found in (real.submit, box.send)]
    catch_up(wait=True)  # the start of the first call
    assert before == [False, False]
    assert (behind(real.submit), box.send.__wrapped__) == originals
    later = type("Pool", (base,), {"__module__": leaf, "submit": lambda self, job: job()})
    assert hasattr(later.submit, "stands_in")  # the base has its hook as well


def test_the_look_among_all_classes_comes_once():
    """It reads every class that Python has. After the first call Portun is told of whatever
    the program loads."""
    (put_later, catch_up), _, _ = pools("once")
    put_later("portun_relay_once_loop", "Box", "send", "report", EVENT)
    catch_up(wait=True)  # the start of the first call
    box = boxed("portun_relay_once_loop")
    catch_up(wait=True)  # the start of the second
    assert not hasattr(box.send, "__wrapped__")


def test_a_class_is_made_from_the_base_of_the_pools_as_before(heard):
    """What a class is made with still goes on to its other bases, and what none of them takes
    is still an error with the name of the new class."""
    seen = []

    class Mixin:
        def __init_subclass__(cls, flag=None, **kwargs):
            super().__init_subclass__(**kwargs)
            seen.append((cls.__name__, flag))

    class Mine(Executor, Mixin, flag=1):
        pass

    class Hooked(Executor):
        def __init_subclass__(cls, **kwargs):
            super().__init_subclass__(**kwargs)
            seen.append((cls.__name__, "hooked"))

    class Sub(Hooked):
        pass

    with pytest.raises(TypeError, match=r"Odd\.__init_subclass__\(\) takes no keyword arguments"):
        type("Odd", (Executor,), {}, flag=1)
    assert (seen, Mine.__mro__[1:3]) == ([("Mine", 1), ("Sub", "hooked")], (Executor, Mixin))


def test_the_hook_of_the_base_of_the_pools_has_the_names_of_its_place(heard):
    """Python defines none there: the stand-in is the only one, and it says where it is."""
    found = Executor.__dict__["__init_subclass__"]
    assert (type(found), found.__func__.__name__, found.__func__.__qualname__) == (
        classmethod,
        "__init_subclass__",
        "Executor.__init_subclass__",
    )
    assert found.__func__.__module__ == Executor.__module__
    assert inspect.isfunction(found.__func__)


def test_a_hook_that_the_base_of_the_pools_has_already_goes_on(monkeypatch):
    """A later Python or a program may give that base a hook of its own, and a second copy of
    Portun finds the stand-in of the first. It is called as before, and then the class of the
    pools takes its stand-in."""
    [put_later] = built("put_later")
    seen = []
    name = "portun_relay_base"

    class Base:
        __module__ = name

        def __init_subclass__(cls, **kwargs):
            super().__init_subclass__(**kwargs)
            seen.append(cls.__name__)

    own = Base.__dict__["__init_subclass__"]
    found = types.ModuleType(name)
    found.Base = Base
    monkeypatch.setitem(sys.modules, name, found)
    put_later(name, "Base", "__init_subclass__", "birth")
    names = {"__module__": "concurrent.futures.thread", "submit": lambda self, job: job()}
    pool = type("ThreadPoolExecutor", (Base,), names)
    assert (Base.__dict__["__init_subclass__"].__func__.__wrapped__, seen) == (
        own,
        ["ThreadPoolExecutor"],
    )
    assert hasattr(pool.submit, "stands_in")


class Box:
    """A class of the program that only has the name of the one that Portun waits for."""

    def send(self, data):
        return data


class Double:
    """As a mock is: it has whatever it is asked for, and it remembers that it was asked."""

    def __init__(self):
        self.asked = []

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        self.asked.append(name)
        return Double()


def frozen(error):
    """The class of a class that takes no new attribute and says so with `error`."""

    class Frozen(type):
        def __setattr__(cls, name, value):
            raise error("this class takes no new attribute")

    return Frozen


def boxed(name, kind=type):
    """A class that says it is of the module `name`, as the one of Python does."""
    return kind("Box", (), {"__module__": name, "send": lambda self, data: data})


STUBS = {
    "takes no weak reference": lambda name: types.SimpleNamespace(Box=boxed(name)),
    "takes no new attribute": lambda name: types.SimpleNamespace(
        Box=boxed(name, frozen(TypeError))
    ),
    "is read-only": lambda name: types.SimpleNamespace(Box=boxed(name, frozen(AttributeError))),
    "has no such class": lambda name: types.SimpleNamespace(),
    "has no names of its own": lambda name: object(),
}


@pytest.mark.parametrize("stub", STUBS)
def test_what_a_program_puts_in_place_of_a_module_stops_nothing(heard, monkeypatch, stub):
    """Python takes any object in `sys.modules`, and a test of a program may put one there in
    place of a module. It need not take a weak reference or a new attribute."""
    name = f"portun_relay_stub_{len(stub)}"
    monkeypatch.setitem(sys.modules, name, STUBS[stub](name))
    relay.put_later(name, "Box", "send", "report", EVENT)
    relay.catch_up(wait=True)  # the start of a call
    enter(Calls("first", heard))
    try:
        sys.audit("portun.other")
    finally:
        leave()
    thread = threading.Thread(target=int)
    thread.start()
    thread.join()


def test_a_stand_in_goes_into_what_a_program_put_in_place_of_a_module(heard, monkeypatch):
    """The class in it may be the one of Python, under another roof."""
    name = "portun_relay_roof"
    found = boxed(name)
    original = found.send
    monkeypatch.setitem(sys.modules, name, types.SimpleNamespace(Box=found))
    relay.put_later(name, "Box", "send", "report", EVENT)
    enter(Calls("first", heard))
    try:
        assert found().send("a") == "a"
    finally:
        leave()
    assert found.send.__wrapped__ is original
    assert [said[2:] for said in heard] == [("a",)]


def test_a_double_in_place_of_a_module_is_left_as_it_is(heard, monkeypatch):
    """A test of a program may put a double in place of a module and look at it afterwards:
    Portun asks it for nothing. A class in it that only has the name is the program's own.
    A stand-in goes into the class that says it is of that module, and into no other."""
    name = "portun_relay_double"
    double, original = Double(), Box.send
    monkeypatch.setattr(Box, "send", original)
    relay.put_later(name, "Box", "send", "report", EVENT)
    for found in (double, types.SimpleNamespace(Box=Box)):
        monkeypatch.setitem(sys.modules, name, found)
        relay.catch_up(wait=True)  # the start of a call
        enter(Calls("first", heard))
        try:
            sys.audit("portun.other")
            assert Box().send("a") == "a"
        finally:
            leave()
        thread = threading.Thread(target=int)
        thread.start()
        thread.join()
    assert (double.asked, Box.send, heard) == ([], original, [])


@pytest.mark.parametrize("stub", [object, Double])
def test_what_a_program_puts_in_place_of_a_package_stops_nothing(heard, monkeypatch, stub):
    """The package of such a module may be a double as well. It is asked for nothing."""
    home = "portun_relay_double_home"
    found = stub()
    monkeypatch.setitem(sys.modules, home, found)
    relay.put_later(f"{home}.child", "Box", "send", "report", EVENT)
    relay.catch_up(wait=True)  # the start of a call
    enter(Calls("first", heard))
    try:
        sys.audit("portun.other")
    finally:
        leave()
    assert getattr(found, "asked", []) == []


IN_THE_TABLE = {
    "nothing": lambda name: None,
    "another object": lambda name: types.ModuleType(name),
}


@pytest.mark.parametrize("moment", ["the start of a call", "an event of a call"])
@pytest.mark.parametrize("in_the_table", IN_THE_TABLE)
def test_a_module_that_left_the_table_is_found_on_its_package(
    heard, monkeypatch, in_the_table, moment
):
    """A program may take a module out of `sys.modules` again or put another object there in
    its place, as a helper of a test does. The module stays on its package, where the import
    left it, and the program goes on using it. Portun does not load it a second time."""
    home = f"portun_relay_home_{len(in_the_table)}_{len(moment)}"
    name = f"{home}.child"
    relay.put_later(name, "Box", "send", "report", EVENT)
    package, child = types.ModuleType(home), types.ModuleType(name)
    child.Box = boxed(name)
    original = child.Box.send
    package.child = child
    monkeypatch.setitem(sys.modules, home, package)
    other = IN_THE_TABLE[in_the_table](name)
    if other is not None:
        monkeypatch.setitem(sys.modules, name, other)
    if moment == "the start of a call":
        relay.catch_up(wait=True)
    enter(Calls("first", heard))
    try:
        if moment == "an event of a call":
            sys.audit("portun.other")
        assert child.Box().send("a") == "a"
    finally:
        leave()
    assert getattr(child.Box.send, "__wrapped__", None) is original
    assert [said[2:] for said in heard] == [("a",)]


class OwnTable(dict):
    """A table of modules with methods of the program."""

    def get(self, *args):
        raise AssertionError("the methods of the table were asked")


TABLES = {
    "a copy": dict,
    "a table with methods of its own": OwnTable,
    "no table": types.MappingProxyType,
}


@pytest.mark.parametrize("listed", [True, False], ids=["in the table", "on its package"])
@pytest.mark.parametrize("kind", TABLES)
def test_a_look_reads_the_table_that_stands_in_sys(heard, kind, listed):
    """A test of a program may put another table in the place of `sys.modules` for a while
    (`monkeypatch.setattr(sys, "modules", ...)`). Python lists there what it loads meanwhile,
    and only there. A look reads that table, without asking a method of it. What is no table
    is not read, and the look goes to the one that Python had at the beginning."""
    home = f"portun_relay_table_{len(kind)}_{listed}"
    name = f"{home}.child"
    relay.put_later(name, "Box", "send", "report", EVENT)
    relay.catch_up(wait=True)  # nothing is there yet
    package, child = types.ModuleType(home), types.ModuleType(name)
    child.Box = boxed(name)
    package.child = child
    original = child.Box.send
    found = {home: package, name: child} if listed else {home: package}
    with mock.patch.object(sys, "modules", TABLES[kind]({**sys.modules, **found})):
        relay.catch_up(wait=True)  # the start of a call
    behind = getattr(child.Box.send, "__wrapped__", None)
    assert behind is (None if kind == "no table" else original)


def test_a_stand_in_is_put_in_once(heard):
    class Box:
        def send(self, data):
            """Sends."""
            return data

    original = Box.send
    relay.put(Box, "send", "report", EVENT)
    relay.put(Box, "send", "report", EVENT)
    stand_in = Box.send
    assert (stand_in.__wrapped__, stand_in.__name__, stand_in.__doc__) == (
        original,
        "send",
        "Sends.",
    )
    enter(Calls("first", heard))
    try:
        assert Box().send("a") == "a"
    finally:
        leave()
    assert [said[2:] for said in heard] == [("a",)]


def test_a_module_that_has_its_stand_ins_is_looked_at_no_more(monkeypatch):
    """Every event of a call passes here. Once a module has what waited for it, an event costs
    one look into `sys.modules`: the module is not read again, and no call imports it again."""
    read, loaded = [], []
    names_of = types.ModuleType.__dict__["__dict__"].__get__

    def module_names(found):
        if found is not sys:  # which has the table of modules
            read.append(found)
        return names_of(found)

    def load(name):
        loaded.append(name)
        return sys.modules[name]

    put_later, catch_up = built("put_later", "catch_up", module_names=module_names, load=load)
    name = "portun_relay_whole"
    found = types.ModuleType(name)
    found.Box = boxed(name)
    monkeypatch.setitem(sys.modules, name, found)
    put_later(name, "Box", "send", "report", EVENT)
    before = len(read)
    catch_up()  # an event of a call
    catch_up(wait=True)  # the start of a call
    assert hasattr(found.Box.send, "__wrapped__")
    assert (before > 0, len(read) - before, loaded) == (True, 0, [])


def test_a_method_that_this_python_lacks_gets_no_stand_in(monkeypatch):
    """Portun names the methods of every Python that it runs on, and the class of this one
    may lack one of them. Nothing is put in its place, and the module has all that it gets:
    it is read no more."""
    read = []
    names_of = types.ModuleType.__dict__["__dict__"].__get__

    def module_names(found):
        if found is not sys:  # which has the table of modules
            read.append(found)
        return names_of(found)

    put_later, catch_up = built("put_later", "catch_up", module_names=module_names)
    name = "portun_relay_lacking"
    found = types.ModuleType(name)
    found.Box = boxed(name)
    monkeypatch.setitem(sys.modules, name, found)
    put_later(name, "Box", "sendto", "report", EVENT)
    before = len(read)
    catch_up()  # an event of a call
    assert ("sendto" in vars(found.Box), before > 0, len(read) - before) == (False, True, 0)


def test_a_job_that_a_pool_runs_again_works_for_the_same_calls(heard):
    """A pool may keep a job and run it more than once, as one does that tries again after a
    failure. Each time it works for the calls of whoever handed it over."""
    kept = []
    names = {
        "__module__": "concurrent.futures.thread",
        "submit": lambda self, job: kept.append(job),
    }
    pool = type("ThreadPoolExecutor", (Executor,), names)()
    enter(Calls("first", heard))
    try:
        pool.submit(lambda: sys.audit(EVENT, len(heard)))
    finally:
        leave()
    kept[0]()
    kept[0]()
    assert heard == [("first", 0), ("first", 1)]


def test_a_collection_is_marked_as_deep_as_python_calls_a_function(heard):
    """Python may start a collection when a program has come close to the limit of nested
    calls. The callback of Portun needs no more room there than any function: on Python 3.11
    a comparison of two words takes one more level."""
    own = [found for found in gc.callbacks if getattr(found, "__globals__", 0) is vars(relay)]

    def nested(depth, function):
        return nested(depth - 1, function) if depth else function("stop", {})

    def reach(function):
        depth = 0
        with suppress(RecursionError):
            while True:
                nested(depth, function)
                depth += 1
        return depth

    [collecting] = own
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(1000)  # whatever ran before in this process may have raised it
    try:
        assert reach(collecting) == reach(lambda phase, info: None) > 100
    finally:
        sys.setrecursionlimit(limit)


def test_a_collection_is_marked_in_the_record_of_its_thread(heard):
    """The garbage collector runs in whatever call needs memory at that moment (ADR-0128)."""
    seen = []

    class Noted:
        def __del__(self):
            seen.append(relay.thread.collecting)

    noted = Noted()
    noted.me = noted
    del noted
    gc.collect()
    assert (seen, relay.thread.collecting) == ([True], False)


@pytest.mark.parametrize(
    ("module", "names"),
    [
        (relay, " ".join(["window", "calls", "thread", *PARTS])),
        (judge, "Window inside writes active"),
    ],
    ids=["relay", "judge"],
)
def test_what_python_keeps_stays_when_the_module_is_loaded_again(heard, module, names):
    """A development tool may load a module again (`importlib.reload`). The hook that Python
    keeps reads the first window and the first calls, and a call that is going on ends in the
    first list of them, so the module must go on with these."""
    before = [getattr(module, name) for name in names.split()]
    importlib.reload(module)
    after = [getattr(module, name) for name in names.split()]
    assert [old is new for old, new in zip(before, after, strict=True)] == [True] * len(before)


def kept():
    """All that Python keeps of Portun: the functions of `relay`, the calls of `judge` that a
    thread at rest or a context works for, and what those reach, up to `sys` and its table of
    modules, which are Python's own."""
    modules = (relay, judge)
    own = [vars(module) for module in modules]
    relay.put(socket, "socketpair", "pair")  # as the first extern call does
    todo = [judge.inside(judge.Window("task", frozenset({"files"})))]
    todo += [value for found in own for name, value in found.items() if not name.startswith("__")]
    todo += [value for value in gc.callbacks if getattr(value, "__globals__", None) is own[0]]
    stand_ins = [socket.socketpair, socket.socket.send, ThreadPoolExecutor.submit]
    stand_ins += [Executor.__init_subclass__.__func__]
    stand_ins += [
        getattr(sys.modules[owner], name)
        for owner, name in relay._STARTERS
        if hasattr(sys.modules.get(owner), name)
    ]
    todo += [value for value in stand_ins if hasattr(value, "stands_in")]
    functions, classes, originals, rest = [], [], [], []
    while todo:
        value = todo.pop()
        if any(value is seen for seen in (sys, sys.modules, *modules, *functions, *classes, *rest)):
            continue
        if isinstance(value, types.MethodType):
            todo += [value.__self__, value.__func__]
        if isinstance(value, type) and value.__module__ in {module.__name__ for module in modules}:
            classes.append(value)
            todo += [found for found in vars(value).values() if callable(found)]
            continue  # a class of `relay` or `judge`: its functions
        if type(value).__module__ == judge.__name__:
            todo += [type(value), *(getattr(value, name) for name in type(value).__slots__)]
            continue  # the calls that some work is done for, or one of them
        if type(value).__module__ == relay.__name__:
            todo += [type(value)]
            todo += [found for name, found in vars(value).items() if name != "__wrapped__"]
            originals.append(getattr(value, "__wrapped__", None))
            continue  # an object of such a class: a stand-in for what is no method
        if isinstance(value, types.FunctionType) and any(value.__globals__ is one for one in own):
            functions.append(value)
            cells = dict(zip(value.__code__.co_freevars, value.__closure__ or (), strict=True))
            todo += [cell.cell_contents for cell in cells.values()]
            todo += [*(value.__defaults__ or ()), *(value.__kwdefaults__ or {}).values()]
            todo += [found for name, found in vars(value).items() if name != "__wrapped__"]
            originals += [found for name, found in vars(value).items() if name == "__wrapped__"]
            # A stand-in holds the function that it stands for, shown or not.
            originals += [cell.cell_contents for name, cell in cells.items() if name == "original"]
        else:
            rest.append(value)
            if isinstance(value, (list, tuple, set, frozenset)):
                todo += value
            elif isinstance(value, dict):
                todo += [*value, *value.values()]
    return functions, originals, rest


def codes(code):
    yield code
    for constant in code.co_consts:
        if isinstance(constant, types.CodeType):
            yield from codes(constant)


def test_what_python_keeps_reads_no_name_of_a_module(heard):
    """Python empties its modules one after the other at its end, the built-in names too. A
    hook that reads one of them fails then, and every operation that it is told about with it.
    So does what judges the work of a call, which may run as late: an object that Python
    releases then may still act in a context of the call."""
    functions = [
        function
        for function in kept()[0]
        if function.__closure__ or function.__qualname__.startswith("_build.")
    ]
    names = {function.__name__ for function in functions}
    assert {"working", "catch_up", "__call__", "__reduce__"} < names  # of `relay`
    assert {"told", "heirs", "inside", "writes", "classify", "by_python_itself"} < names
    reads = {
        (function.__name__, step.opname, step.argval)
        for function in functions
        for code in codes(function.__code__)
        for step in dis.get_instructions(code)
        if "GLOBAL" in step.opname
        or step.opname.endswith("_NAME")
        or step.opname.startswith("IMPORT_")
        or step.opname == "LOAD_BUILD_CLASS"
    }
    assert reads == set()


def test_what_python_keeps_holds_nothing_of_portun_or_of_the_program(heard):
    """Whatever it held would stay to the last moment of Python, with all that it reaches: a
    module leads to every object of the program, and so does a function or a class through its
    module. A stand-in holds the function that it stands for, which was there before. The
    calls that a thread or a context works for hold words and what judges them."""
    plain = {"builtins", "_thread", "_contextvars", "_weakref", "weakref", "__future__"}
    plain |= {"nt", "posix"}  # Python's own modules of the operating system
    _, originals, rest = kept()

    def home(value):
        if isinstance(value, types.ModuleType):
            return value.__name__
        if isinstance(value, (type, types.FunctionType)):
            return value.__module__
        return type(value).__module__

    foreign = [
        value
        for value in rest
        if not any(value is original for original in originals) and home(value) not in plain
    ]
    assert foreign == []
