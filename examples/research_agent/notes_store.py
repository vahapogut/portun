"""The one thing this agent needs that Portun's file definitions do not have: a way to ask
whether the notes file exists before the first run has written it.

Declared in main.portun as an ``@source(untrusted)``: whether the file is there depends on
what earlier runs did.
"""

from pathlib import Path


def exists(path: str) -> bool:
    return Path(path).is_file()
