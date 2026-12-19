"""Plans written by a model (ADR-0084): ``portun plan``. Experimental.

A model writes one program, once, from the person's request, before any data exists. The
checker and the runtime hold it to the rules of ADR-0084; the person reads it and decides
whether it runs.
"""

from __future__ import annotations

from typing import Final

from portun import LANGUAGE_NAME

COMMAND: Final = f"{LANGUAGE_NAME.lower()} plan"

EXPERIMENTAL: Final = (
    f"{COMMAND} is experimental: a model writes the program from your request, "
    "and it runs only if you approve it"
)
