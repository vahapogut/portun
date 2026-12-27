"""Room for nested calls (ADR-0020, ADR-0131).

Python allows 1000 nested calls. The parser, the checker and the interpreter walk a program as a
tree and need more, so each raises that limit while it works. The limit belongs to the whole
process, and programs may run at the same time in threads. One that put back what it found when
it ended would take the room from another that is deep in nested calls: that one would stop
without a reason, and the end of an extern call would not run for want of room, so that later
work of the thread counted as work of that call. So everything that needs room is counted here,
and only the last one to end puts the limit back.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Generator, Iterable, Iterator
from itertools import starmap
from threading import local
from types import BuiltinFunctionType

from portun.runtime import relay

# ``importlib.reload`` runs this module again, also while a program runs: these are made once.
if "_open" not in globals():
    _open = 0  # how many blocks are open in the whole process
    _before = 0  # the limit that the first of them found
    _thread = local()  # what the open blocks of this thread asked for, in all
    needed = [0]  # the limit that is enough for each open block

# Bound here: a test may have a double in the place of ``max`` or ``type`` while a program runs.
_higher = max
_kind = type


def _functions() -> tuple[Callable[[], int], Callable[[int], None]]:
    """What reads Python's limit, and what changes it. IDLE puts two functions of its own there
    that make it 30 higher than what a program asks for. They are written in Python, so another
    thread may get the turn inside them. They show the two of Python that they are around, and
    those are used. If only one is shown, both are used as they stand: they belong together."""
    read, change = sys.getrecursionlimit, sys.setrecursionlimit
    if _kind(change) is BuiltinFunctionType:
        return read, change
    try:
        return read.__wrapped__, change.__wrapped__  # type: ignore[attr-defined]
    except AttributeError:
        return read, change


def finding() -> Iterator[int]:
    """Python's limit, asked for when it is added to a list: ``found += finding()``. Whoever
    makes it before has no call to make later."""
    return starmap(_functions()[0], ((),))


def raising(limit: Iterable[int]) -> Iterator[None]:
    """Python's limit becomes the number in ``limit`` when this is added to a list, as in
    ``finding``."""
    return relay.each(_functions()[1], limit)


def giving_back() -> Iterator[None]:
    """When this is added to a list, as in ``finding``, every open block has the limit that it
    needs. Other code may have lowered it, as a library does that raises it for a while and
    puts it back. A thread that is deeper by then has no room for a call, and Python drops a
    block that it has no room to close. So this comes right before the end of a block."""
    return raising(relay.each(_higher, finding(), needed))


def depth() -> int:
    """How deep this thread is in nested calls, as Python counts them: Python 3.11 counts those
    of functions in C as well. CPython tells it where it refuses a limit that the thread has
    reached, and 1 is always too low. 0 where it is not told. Another Python may take the
    limit: then the old one is put back in the same step. Only a function of Python itself is
    asked. One like that of IDLE makes 31 of 1. Python takes that, and every thread would have
    next to no room for a moment. A double of ``unittest.mock`` may name the class of Python's
    function as its own, so the object is not asked for its class."""
    read, change = _functions()
    if _kind(change) is not BuiltinFunctionType:
        return 0
    done: list[None] = []
    try:
        done += relay.each(change, (1, read()))
    except RecursionError as refused:
        told = f"{refused}".partition(" depth ")[2].partition(":")[0]
        if told.isdigit():
            return int(told)
    return 0


def room(calls: int) -> Generator[None]:
    """``calls`` more nested calls than Python allowed, while this block is open. A block
    inside another one of the same thread, as in a program that an extern function runs,
    begins deep in the calls of that one and gets as many again. Blocks of other threads have
    a depth of their own and share the limit: it does not grow with their number. Other code
    may have raised the limit while a block was open, and its thread may be deeper than the
    blocks tell. Then the depth counts that it has.

    The limit and the count belong together, in every thread. Python gives the turn to
    another thread and runs the handler of a signal where a call returns, where a function
    begins and where a loop jumps back, and Python 3.11 runs the collector where a list or a
    tuple is made. None of these comes between the first and the last step of a change:
    whatever calls a function there is made before and is an operator. A lock would not do. A
    handler may wait for a thread that runs a program, and would wait for good.

    Whoever opens the block does it with ``__next__`` inside a ``try`` whose ``finally`` gives
    the limit back and closes it."""
    global _open, _before
    mine = _thread.__dict__
    mine.setdefault("calls", 0)
    reached = depth()
    found: list[int] = []
    find = finding()
    raised, put_back = [0], [0]
    raise_it, end_it = raising(raised), raising(put_back)
    done: list[None] = []
    counted = False
    try:
        found += find
        if _open == 0:
            _before = found[0]
        _open += 1
        mine["calls"] += calls
        counted = True
        raised[0] = _before + mine["calls"]
        if raised[0] < reached + calls:
            raised[0] = _before + reached + calls
        if raised[0] < needed[0]:
            raised[0] = needed[0]  # other code may have lowered the limit meanwhile
        if raised[0] > found[0]:
            done += raise_it
        needed[0] = raised[0]
        yield
    finally:
        if counted:
            mine["calls"] -= calls
            _open -= 1
            if _open == 0:
                needed[0] = 0
                put_back[0] = _before
                try:  # noqa: SIM105 - `suppress` would be a call in between
                    done += end_it
                except RecursionError:
                    pass  # this thread is deeper than that by now, so Python keeps the limit
