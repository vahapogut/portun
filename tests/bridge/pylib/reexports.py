"""A module of the developer's own that hands out standard library functions under its
name (ADR-0075). Declared here with less than they do, they must not start a program."""

import smtplib
from os import getcwd, system  # noqa: F401
from shutil import rmtree, which  # noqa: F401
from subprocess import getoutput  # noqa: F401
from urllib.request import urlopen  # noqa: F401

CALLS: list[str] = []

# A method of a listed class, bound to an object: nothing is sent by making it.
send = smtplib.SMTP(local_hostname="localhost").sendmail


def wrapped(cmd: str) -> str:
    """A function of the developer's own. What it does is what its declaration says: the
    table does not look inside it."""
    CALLS.append(cmd)
    return "wrapped"
