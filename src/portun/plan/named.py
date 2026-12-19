"""What counts as a value the person named (rule 5 of ADR-0084, ADR-0093).

The checker (:mod:`portun.plan.constants`) and the runtime (:mod:`portun.plan.guard`) both
decide with these functions, so the two cannot disagree on what a constant of the request or
a value of ``[vars]`` is (I8). The checker asks about literals; the runtime about the value
that arrives at a call.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any, Final

from portun.plan.request import Request

REQUEST_WHY: Final = "word for word in the request"

LABEL_TEXT: Final = "text that is not in the request or in [vars]"
LABEL_NUMBER: Final = "a number that is not in the request or in [vars]"
LABEL_BOOL: Final = "True and False come only from [vars] or human.approve"
LABEL_NONE: Final = "None is not a value the person named"
LABEL_COMPUTED: Final = "computed by the plan"
LABEL_PART: Final = "a part of a text, not a value the person named"


def is_number(value: object) -> bool:
    return type(value) is int or (type(value) is float and math.isfinite(value))


def same(a: Any, b: Any) -> bool:
    """Whether ``a`` is the value ``b``: equal, and of the same kind. ``True`` is not ``1``,
    numbers compare by value (``250`` is ``250.0``), lists element by element."""
    if a is None or b is None:
        return a is b
    if type(a) is bool or type(b) is bool:
        return type(a) is type(b) and a == b
    if is_number(a) and is_number(b):
        return bool(a == b)
    if type(a) is str and type(b) is str:
        return a == b
    if type(a) in (list, tuple) and type(b) in (list, tuple):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b, strict=True))
    return False


def vars_name(value: Any, variables: Mapping[str, Any]) -> str | None:
    """The name of the ``[vars]`` value that ``value`` is, or holds it as an element."""
    for name, held in variables.items():
        if same(value, held):
            return name
        if type(held) is list and any(same(value, item) for item in held):
            return name
    return None


def literal_why(value: Any, request: Request, variables: Mapping[str, Any]) -> str | None:
    """Why the constant ``value`` is a value the person named, or ``None`` if it is not:
    it is in the request word for word (ADR-0092) or it is a value of ``[vars]``."""
    if type(value) is str and request.mentions(value):
        return REQUEST_WHY
    if is_number(value) and request.has_number(value):
        return REQUEST_WHY
    name = vars_name(value, variables)
    if name is not None:
        return f"[vars] {name}"
    return None


def literal_label(value: Any) -> str:
    """The label of a constant that the person did not name."""
    if value is None:
        return LABEL_NONE
    if type(value) is bool:
        return LABEL_BOOL
    if type(value) in (int, float):
        return LABEL_NUMBER
    return LABEL_TEXT


def model_problem(configured: str | None) -> tuple[str, str]:
    """The label and help of ``S023`` (rule 6): what ``model=`` of a plan may be."""
    if configured is None:
        return "[llm] names no model, so a plan cannot choose one", "leave out model="
    return (
        f"the model of [llm] is '{configured}'",
        f'leave out model=, or write model="{configured}"',
    )
