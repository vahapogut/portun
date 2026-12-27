"""Python has one limit of nested calls for the whole process. Portun needs more nested calls
than it allows, and programs may run at the same time in threads (ADR-0131)."""

import dis
import functools
import importlib
import inspect
import itertools
import os
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from unittest import mock

import pytest

from portun import interpreter, nesting
from portun.driver import run_source
from portun.runtime.context import Services
from portun.source import Source

ROOM = interpreter.MAX_CALL_DEPTH * interpreter._PYTHON_FRAMES_PER_CALL


def run(task):
    """How a program ends that calls ``task`` as an extern function."""

    class Shop:
        def resolve(self, module, name):
            return task

    program = "extern python 'shop':\n    def task()\ntask()"
    result = run_source(Source(program), services=Services(externs=Shop()))
    return "ran" if result.ok else result.diagnostics[0].code


def said(program, folder=None):
    """What a process of its own prints. It must not complain, crash or wait for good."""
    done = subprocess.run(
        [sys.executable, "-c", program],
        cwd=folder,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert (done.stderr[-600:], done.returncode) == ("", 0)
    return done.stdout.splitlines()


DEEP = """
import sys, threading, time

from portun import checker, parser
from portun.driver import run_source
from portun.runtime import judge, relay, sandbox
from portun.runtime.context import Services
from portun.source import Source

PROGRAM = '''
extern python "shop":
    def rest()


def down(n: int) -> int:
    if n == 0:
        rest()
        return 0
    return 1 + down(n - 1)


print(down(300))
'''


class Shop:
    def resolve(self, module, name):
        return globals()[name]


def run(text):
    result = run_source(Source(text), services=Services(externs=Shop()))
    return result, "ran" if result.ok else result.diagnostics[0].code
"""

# What IDLE puts in the place of the functions of Python for the limit (idlelib/run.py).
IDLE = """
import functools, sys


@functools.wraps(sys.setrecursionlimit)
def setrecursionlimit(limit):
    return setrecursionlimit.__wrapped__(limit + 30)


@functools.wraps(sys.getrecursionlimit)
def getrecursionlimit():
    return getrecursionlimit.__wrapped__() - 30


sys.setrecursionlimit, sys.getrecursionlimit = setrecursionlimit, getrecursionlimit
"""

TOGETHER = """
begun, deep, ended = threading.Event(), threading.Event(), threading.Event()


def wait():
    begun.set()
    deep.wait(60)


def rest():
    deep.set()
    ended.wait(60)


def waiting(work):
    def replaced(self):
        if threading.current_thread() is first:
            wait()
        return work(self)

    return replaced


def one():
    run("extern python 'shop':\\n    def wait()\\nwait()" if ENDS == "run" else "x = 1")
    ended.set()


if ENDS == "check":
    checker.Checker.run = waiting(checker.Checker.run)
elif ENDS == "parse":
    parser.Parser.parse_module = waiting(parser.Parser.parse_module)
limit = sys.getrecursionlimit()
first = threading.Thread(target=one)
first.start()
begun.wait(60)
print(run(PROGRAM)[1])
first.join()
print(sys.getrecursionlimit() == limit)
"""


@pytest.mark.parametrize("ends", ["run", "check", "parse"])
def test_a_program_keeps_its_room_when_another_one_ends(ends):
    """A server may run programs in threads. While one is deep in nested calls, another one ends
    that began before it, or is checked or parsed to its end. The first goes on: it has made no
    more nested calls than Portun allows. Python 3.11 would end the whole process here."""
    assert said(f"ENDS = {ends!r}\n" + DEEP + TOGETHER) == ["300", "ran", "True"]


def test_the_program_that_ends_last_puts_the_limit_back():
    """The one that ends first leaves the room to the other one, and the limit is as before when
    both have ended, whoever began first."""
    before, seen = sys.getrecursionlimit(), []
    both, first_ended = threading.Barrier(2, timeout=60), threading.Event()

    def ends_last():
        both.wait()
        first_ended.wait(60)
        seen.append(sys.getrecursionlimit())

    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(run, both.wait)
        first.add_done_callback(lambda _: first_ended.set())
        assert run(ends_last) == "ran"
    assert (first.result(), seen, sys.getrecursionlimit()) == ("ran", [before + ROOM], before)


def test_the_limit_does_not_grow_with_the_number_of_programs():
    """A server may never be without a running program. Python takes a limit up to a number that
    85,000 programs would reach if each raised it further. One program inside another, in the
    same thread, begins deep in the calls of the first and has room of its own."""
    before, seen = sys.getrecursionlimit(), []
    all_there = threading.Barrier(5, timeout=60)

    def meet():
        all_there.wait()
        seen.append(sys.getrecursionlimit())
        all_there.wait()

    with ThreadPoolExecutor(5) as pool:
        assert list(pool.map(run, [meet] * 5)) == ["ran"] * 5
    assert (seen, sys.getrecursionlimit()) == ([before + ROOM] * 5, before)

    def inside():
        seen.append(sys.getrecursionlimit())

    def around():
        assert run(inside) == "ran"
        inside()

    del seen[:]
    assert run(around) == "ran"
    assert (seen, sys.getrecursionlimit()) == ([before + 2 * ROOM] * 2, before)


def test_the_checker_has_room_for_a_chain_of_calls():
    """The checker follows a call into the body of the function, through every block and bracket
    on its way. This chain of 40 functions needs more nested calls than Python allows."""
    text = "def f0(x: int) -> int:\n    return x\n"
    for number in range(1, 41):
        text += f"def f{number}(x: int) -> int:\n"
        for depth in range(1, 6):
            text += "    " * depth + "if x > 0:\n"
        text += "    " * 6 + f"return 1 + (1 + (1 + f{number - 1}(x)))\n    return 0\n"
    result = run_source(Source(text + "f40(1)"))
    assert result.ok, result.diagnostics


def test_a_program_that_begins_takes_no_room_from_another_one():
    """A program inside another one needs more than a program of its own. One that begins
    meanwhile in another thread leaves the limit where it is."""
    before, seen = sys.getrecursionlimit(), []

    def inside():
        with ThreadPoolExecutor(1) as pool:
            assert pool.submit(run, lambda: seen.append(sys.getrecursionlimit())).result() == "ran"
        seen.append(sys.getrecursionlimit())

    assert run(lambda: seen.append(run(inside))) == "ran"
    assert (seen, sys.getrecursionlimit()) == ([before + 2 * ROOM] * 2 + ["ran"], before)


def test_a_limit_that_python_does_not_take_leaves_nothing_counted():
    """A program that runs Portun may have set the highest limit that there is. Python takes no
    higher one, and Portun ends with that error, as before. Later programs find the limit and
    the count as they were."""
    before = sys.getrecursionlimit()
    sys.setrecursionlimit(2**31 - 1)
    try:
        with pytest.raises(OverflowError):
            run(lambda: None)
        assert (nesting._open, sys.getrecursionlimit()) == (0, 2**31 - 1)
    finally:
        sys.setrecursionlimit(before)
    assert run(lambda: None) == "ran"
    assert (nesting._open, sys.getrecursionlimit()) == (0, before)


def test_a_limit_that_python_does_not_take_changes_nothing_for_the_program_around_it():
    """The same for a program that runs inside a call: the one around it has room, and the
    second one would need more than Python takes. The first goes on with what it has."""
    before, high = sys.getrecursionlimit(), 2**31 - 1 - 30_000
    seen = []

    def inside():
        seen.append((nesting._open, nesting.needed[0], sys.getrecursionlimit()))

    def call():
        inside()
        with pytest.raises(OverflowError):
            run(lambda: None)
        inside()

    sys.setrecursionlimit(high)
    try:
        assert run(call) == "ran"
        assert seen[0] == seen[1]
        assert (nesting._open, sys.getrecursionlimit()) == (0, high)
    finally:
        sys.setrecursionlimit(before)


def test_a_thread_that_is_deeper_than_the_old_limit_ends_its_program():
    """The thread that ends last may be deeper than the old limit allows: it got there while
    another program ran. Python refuses the old limit then. The program ends as it would, the
    limit stays where it is, and later programs run."""
    program = """
opened, go, closed = threading.Event(), threading.Event(), threading.Event()


def other():
    opened.set()
    go.wait(60)


def last():
    go.set()
    closed.wait(60)


def one():
    run("extern python 'shop':\\n    def other()\\nother()")
    closed.set()


def deeper(n):
    if n:
        return deeper(n - 1)
    return run("extern python 'shop':\\n    def last()\\nlast()")[1]


threading.Thread(target=one).start()
opened.wait(60)
print(deeper(1500), sys.getrecursionlimit() > 1500)
rest = int
print(run(PROGRAM)[1])
"""
    assert said(DEEP + program) == ["ran True", "300", "ran"]


@pytest.mark.parametrize("python", ["Python alone", "IDLE"])
@pytest.mark.parametrize("where", ["in a call", "beside another program"])
def test_a_program_that_begins_deep_in_the_calls_of_its_thread_has_its_room(where, python):
    """A function or a host may raise the limit itself, go deep and run a program there, also
    while another program is running that has raised the limit before. That program gets as
    many nested calls more as any other one, and so do its functions. A second one at the same
    depth needs no higher limit than the first. What the limit was is put back at the end."""
    program = """
from portun import nesting

begun, over, needs, rooms = threading.Event(), threading.Event(), [], []


def rest():
    rooms.append(sys.getrecursionlimit() - nesting.depth())


def wait():
    begun.set()
    over.wait(60)


def deeper(calls):
    if calls:
        return deeper(calls - 1)
    for _ in range(2):
        print(run(PROGRAM)[1])
        needs.append(nesting.needed[0])


def task():
    old = sys.getrecursionlimit()
    sys.setrecursionlimit(60_000)
    deeper(59_800)
    sys.setrecursionlimit(old)


limit = sys.getrecursionlimit()
print(run(PROGRAM)[1])
if WHERE == "in a call":
    print(run("extern python 'shop':\\n    def task()\\ntask()")[1])
else:
    first = threading.Thread(target=run, args=("extern python 'shop':\\n    def wait()\\nwait()",))
    first.start()
    begun.wait(60)
    second = threading.Thread(target=task)
    second.start()
    second.join()
    over.set()
    first.join()
    print("ran")
print(needs[0] == needs[1], min(rooms) == rooms[0], sys.getrecursionlimit() == limit)
"""
    ran = ["300", "ran"] * 3 + ["ran", "True True True"]
    begins = f"WHERE = {where!r}\n" + (IDLE if python == "IDLE" else "")
    assert said(begins + DEEP + program) == ran


def test_a_module_that_is_loaded_again_keeps_the_count():
    """A development tool may load a module again while a program runs (`importlib.reload`).
    The program ends its room in the count that it began with, and the limit is as before."""
    before = sys.getrecursionlimit()
    assert run(lambda: importlib.reload(nesting)) == "ran"
    assert (nesting._open, sys.getrecursionlimit()) == (0, before)
    assert run(lambda: None) == "ran"
    assert (nesting._open, sys.getrecursionlimit()) == (0, before)


def test_python_gives_the_turn_to_nobody_while_the_limit_changes():
    """The limit and the count of those that need it belong together. Python gives the turn to
    another thread, and runs the handler of a signal, where a call returns, where a function
    begins and where a loop jumps back, and Python 3.11 runs the collector where a list or a
    tuple is made. A lock would keep other threads out, but a handler that waits for one of
    them would wait for good. So no such step comes in between."""
    lines, start = inspect.getsourcelines(nesting.room)
    at = {line.strip(): start + number for number, line in enumerate(lines)}
    steps = [(step.positions.lineno, step.opname) for step in dis.get_instructions(nesting.room)]
    for begins, ends in (("found += find", "done += raise_it"), ("if counted:", "done += end_it")):
        between = [name for line, name in steps if at[begins] <= (line or 0) <= at[ends]]
        assert len(between) > 10
        other = ("CALL", "BACKWARD", "BUILD", "MAKE", "YIELD")
        assert [name for name in between if any(part in name for part in other)] == []


@pytest.mark.parametrize("more", [3, 4, 5, 10, 19])
def test_a_function_that_leaves_little_room_is_held_to_its_declaration(more):
    """An extern function sets the limit just above its own depth, and has not told of an
    effect that was refused. The end of the call needs some room. The program gets its limit
    back first, so the end of the call has it and tells what the function did (ADR-0131)."""

    def task(effect=True):
        if effect:
            with suppress(PermissionError):
                os.mkdir("portun-no-such-folder/made")
        for lowest in itertools.count(1):  # Python refuses a limit that is not above the depth
            with suppress(RecursionError):
                sys.setrecursionlimit(lowest)
                break
        sys.setrecursionlimit(lowest + more)

    before = sys.getrecursionlimit()
    assert run(task) == "S027"
    assert run(functools.partial(task, effect=False)) == "ran"
    assert (nesting._open, sys.getrecursionlimit()) == (0, before)


def test_a_function_that_lowers_the_limit_takes_no_room_from_the_program(tmp_path):
    """A library may set the limit to the 1000 calls that are usual. Only the program knows
    that it needs more, also after that call."""
    program = """
def rest():
    sys.setrecursionlimit(1000)


limit = sys.getrecursionlimit()
text = PROGRAM.replace("        rest()\\n", "").replace("print(", "rest()\\nprint(")
print(run(text)[1])
print(sys.getrecursionlimit() == limit)
"""
    assert said(DEEP + program, tmp_path) == ["300", "ran", "True"]


def test_what_a_call_puts_back_is_enough_for_every_program():
    """A program inside another one needs more than a program of its own. While it runs, a
    program in another thread calls a function that lowers the limit. What is put back then is
    what all of them need, not only what that program needs itself."""
    before, seen = sys.getrecursionlimit(), []

    def inside():
        with ThreadPoolExecutor(1) as pool:
            lower = functools.partial(sys.setrecursionlimit, before)
            assert pool.submit(run, lower).result(60) == "ran"
        seen.append(sys.getrecursionlimit())

    def around():
        assert run(inside) == "ran"

    assert run(around) == "ran"
    assert (seen, sys.getrecursionlimit()) == ([before + 2 * ROOM], before)


def test_what_a_call_puts_back_is_enough_for_a_program_that_began_during_the_call():
    """The program that needs more may begin while the call is going on that lowers the
    limit, and in another thread. What it needs then counts, not what was needed when the
    call began."""
    before, seen = sys.getrecursionlimit(), []
    running, lowered = threading.Event(), threading.Event()

    def inside():
        running.set()
        assert lowered.wait(60)
        seen.append(sys.getrecursionlimit())

    def lower():
        others.append(pool.submit(run, lambda: seen.append(run(inside))))
        assert running.wait(60)
        sys.setrecursionlimit(before)

    others = []
    with ThreadPoolExecutor(1) as pool:
        assert run(lower) == "ran"
        lowered.set()
        assert others[0].result(60) == "ran"
    assert (seen, sys.getrecursionlimit()) == ([before + 2 * ROOM, "ran"], before)


def test_a_python_that_tells_no_depth(monkeypatch):
    """Another Python may refuse a limit in other words, or take any. Portun does not know how
    deep the thread is then, and the limit stays as it was."""
    before, taken = sys.getrecursionlimit(), []

    def refuse(limit):
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(sys, "setrecursionlimit", refuse)
    assert nesting.depth() == 0
    monkeypatch.setattr(sys, "setrecursionlimit", taken.append)
    assert (nesting.depth(), taken) == (0, [1, before])


@pytest.mark.parametrize("shown", ["both", "one reads", "one changes", "none", "a double"])
def test_a_program_in_idle_never_lowers_the_limit(monkeypatch, shown):
    """IDLE puts functions of its own in the place of those of Python, so that the limit is 30
    higher than what a program asks for. Python takes 1 there in a thread that is not 30 calls
    deep. Then the whole process would have next to no room for a moment, and a program that
    runs in another thread would stop for no reason, or the process on Python 3.11. IDLE's own
    are written in Python as well, and another thread may get the turn inside them. They show
    those of Python, and Portun uses these. The two belong together: where only one of them is
    shown, both are used as they stand there, and the limit is as before at the end. A double
    that a test makes after the function of Python says that it is of the same class."""
    read, change, taken = sys.getrecursionlimit, sys.setrecursionlimit, []

    def getrecursionlimit():
        return read() - 30

    def setrecursionlimit(limit):
        change(limit + 30)
        taken.append(limit + 30)

    if shown in ("both", "one reads"):
        getrecursionlimit = functools.wraps(read)(getrecursionlimit)
    if shown in ("both", "one changes"):
        setrecursionlimit = functools.wraps(change)(setrecursionlimit)
    if shown == "a double":
        setrecursionlimit = mock.create_autospec(change, side_effect=setrecursionlimit)
    monkeypatch.setattr(sys, "getrecursionlimit", getrecursionlimit)
    monkeypatch.setattr(sys, "setrecursionlimit", setrecursionlimit)
    before, ends = read(), []
    thread = threading.Thread(target=lambda: ends.append(run(lambda: None)), daemon=True)
    thread.start()
    thread.join(60)
    assert (ends, read(), min(taken, default=before)) == (["ran"], before, before)
    assert (taken == []) is (shown == "both")


def test_a_program_that_begins_does_not_lower_a_limit_that_other_code_has_raised():
    """A host may raise the limit itself for what it does, also while a program is running."""
    before, seen = sys.getrecursionlimit(), []

    def host():
        sys.setrecursionlimit(before + 3 * ROOM)
        assert run(lambda: seen.append(sys.getrecursionlimit())) == "ran"
        seen.append(sys.getrecursionlimit())

    assert run(host) == "ran"
    assert (seen, sys.getrecursionlimit()) == ([before + 3 * ROOM] * 2, before)


def test_a_program_that_begins_gives_the_others_their_room_back():
    """Other code has lowered the limit while a program runs that needs much. A program that
    begins now raises it for itself, and to what the other one needs."""
    before, seen = sys.getrecursionlimit(), []

    def inside():
        sys.setrecursionlimit(before)
        with ThreadPoolExecutor(1) as pool:
            assert pool.submit(run, lambda: seen.append(sys.getrecursionlimit())).result() == "ran"

    def around():
        assert run(inside) == "ran"

    assert run(around) == "ran"
    assert (seen, sys.getrecursionlimit()) == ([before + 2 * ROOM], before)


@pytest.mark.parametrize("where", ["parsed", "checked", "running"])
def test_a_program_leaves_nothing_counted_where_python_has_no_room_to_end_it(where):
    """Other code may lower the limit below the depth of a thread that works on a program, as a
    library does that raises it for a while and puts it back. The program ends with that
    error. What it asked for ends as well. If it counted for good, no later program would put
    the limit back."""
    program = """
from portun import interpreter, nesting

depth, ends = 0, []


def waiting(work):
    def replaced(self, *rest):
        global depth
        depth = nesting.depth()
        while depth:
            pass  # until the limit is lower: a call would need room itself
        return work(self, *rest)

    return replaced


def deeper(calls):
    return deeper(calls - 1) if calls else run("x = 1")


def one():
    try:
        deeper(100)
    except RecursionError:
        ends.append("no room")


place, name = {
    "parsed": (parser.Parser, "parse_module"),
    "checked": (checker.Checker, "run"),
    "running": (interpreter.Interpreter, "exec"),
}[WHERE]
setattr(place, name, waiting(getattr(place, name)))
limit = sys.getrecursionlimit()
for less in (2, 3, 5, 20):  # Python 3.11 ends the process if the limit is far lower
    thread = threading.Thread(target=one)
    thread.start()
    while not depth and thread.is_alive():
        time.sleep(0.001)
    if not depth:
        break  # the limit is still low, so the thread did not get so far
    sys.setrecursionlimit(depth - less)
    depth = 0
    thread.join()
    print(nesting._open, nesting.needed[0], sys.getrecursionlimit() == limit)
print(*ends, sep=", ")
"""
    done = ["0 0 True"] * 4 + ["no room, no room, no room, no room"]
    assert said(f"WHERE = {where!r}\n" + DEEP + program) == done


def test_a_call_ends_also_where_python_has_no_room_to_end_it(tmp_path):
    """Other code may lower the limit below the depth of a running call, as a library does that
    raises it for a while and puts it back. The program gets its limit back when the function
    returns. If Python has no room for that either, the program stops (R308), and the call
    ends where the program does. Nothing of it stays in the thread, whose later work would be
    refused as work of that call."""
    program = """
depth = 0


def rest():
    global depth
    frame, deep = sys._getframe(), 0
    while frame is not None:
        frame, deep = frame.f_back, deep + 1
    depth = deep
    while depth:
        pass  # until the limit is lower: a call would need room itself


def one():
    result, code = run(PROGRAM)
    owners = relay.thread.__dict__["owners"]
    ends.append((more, code, any((owners, judge.active, sandbox._open_windows))))
    open("made.txt", "w").close()  # `result` is still there, and what stopped the program with it


limit, ends = sys.getrecursionlimit(), []
for more in (-20, 1, 2, 3, 4):  # Python 3.11 ends the process if the limit is far lower
    thread = threading.Thread(target=one)
    thread.start()
    while not depth and thread.is_alive():
        time.sleep(0.001)
    sys.setrecursionlimit(depth + more)
    depth = 0
    thread.join()
    sys.setrecursionlimit(limit)
print(*ends, sep="\\n")
"""
    assert said(DEEP + program, tmp_path) == [
        *["300"] * 4,
        "(-20, 'R308', False)",
        *[f"({more}, 'ran', False)" for more in (1, 2, 3, 4)],
    ]


@pytest.mark.parametrize("less", [1, 20])
def test_a_call_leaves_nothing_in_a_thread_that_is_deeper_than_other_programs_need(tmp_path, less):
    """A function that needs deep recursion raises the limit itself and works in a thread of its
    own. It runs a small program deep in the calls of that thread, and other code lowers the
    limit meanwhile. The thread is deeper than what the program around them asked for. The
    small program has room to end all the same. If its call stayed in the thread, the function
    could not do there what it declares.

    If the limit is far below the thread, the small program stops, and Python 3.11 has no room
    there for any call. The program ends then when the function lets go of the error, and does
    not wait for the garbage collector."""
    program = """
import gc, os

from portun import nesting

depth, ends = 0, []
SMALL = "extern python 'shop':\\n    def rest()\\nrest()"
AROUND = "extern python 'shop':\\n    @sink(local)\\n    def write()\\nwrite()"


def rest():
    global depth
    depth = nesting.depth()
    while depth:
        pass  # until the limit is lower: a call would need room itself


def deeper(calls):
    return deeper(calls - 1) if calls else run(SMALL)[1]


def work():
    try:
        ends.append(deeper(27_000))
    except RecursionError:
        ends.append("no room")
    open("made.txt", "w").close()


def write():
    global deep, depth
    gc.disable()
    sys.setrecursionlimit(1_000_000)
    thread = threading.Thread(target=work)
    thread.start()
    while not depth and thread.is_alive():
        time.sleep(0.001)
    deep = depth
    sys.setrecursionlimit(deep - LESS)
    depth = 0
    thread.join()


limit = sys.getrecursionlimit()
print(run(AROUND)[1], ends, deep > limit + 25_000, os.path.exists("made.txt"))
print(nesting._open, nesting.needed[0], sys.getrecursionlimit() == limit)
"""
    end = "ran" if less == 1 else "R308" if sys.version_info >= (3, 12) else "no room"
    done = [f"ran ['{end}'] True True", "0 0 True"]
    assert said(f"LESS = {less}\n" + DEEP + program, tmp_path) == done
