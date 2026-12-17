"""Python functions with every kind of parameter, for tests/bridge/test_signatures.py.

``CALLS`` records what each function received, so a test can see which Python parameter got
which value.
"""

import functools

CALLS = []


def inbox():
    return ["mallory@evil.example"]


def send(to, body):
    CALLS.append(("send", to, body))


def search(query, limit=10):
    CALLS.append(("search", query, limit))
    return f"{query}:{limit}"


def needs_more(a, b):
    CALLS.append(("needs_more", a, b))


def collect(*items):
    CALLS.append(("collect", items))


def configure(**options):
    CALLS.append(("configure", options))


def positional(a, b, /):
    CALLS.append(("positional", a, b))
    return f"{a}-{b}"


def mixed(a, /, b, *, c="c"):
    CALLS.append(("mixed", a, b, c))
    return f"{a}-{b}-{c}"


def keyword(a, *, flag):
    CALLS.append(("keyword", a, flag))
    return f"{a}:{flag}"


def keyword_optional(a, *, flag=False):
    CALLS.append(("keyword_optional", a, flag))
    return f"{a}:{flag}"


def _logged(function):
    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        return function(*args, **kwargs)

    return wrapper


@_logged
def wrapped(to, body):
    CALLS.append(("wrapped", to, body))


class _Opaque:
    """A callable whose parameters Python cannot show, like some built-in functions."""

    @property
    def __signature__(self):
        raise ValueError("no signature found")

    def __call__(self, *args):
        CALLS.append(("opaque", args))


opaque = _Opaque()


class _Outbox:
    def deliver(self, to, body):
        CALLS.append(("deliver", to, body))

    def __call__(self, to, body):
        CALLS.append(("outbox", to, body))


outbox = _Outbox()
deliver = outbox.deliver
