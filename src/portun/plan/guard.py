"""The runtime side of the rules of a generated plan (ADR-0093, ADR-0095).

One :class:`PlanGuard` belongs to one run of one plan (it is part of the runtime context,
:class:`portun.runtime.context.Services`). The interpreter asks it:

* before every call of an extern function, for each argument it passes to a ``dest[...]`` or
  ``trusted[...]`` parameter or to any parameter of a ``dangerous`` sink, whether the value
  is one the person named (rule 5, ``S022``). The checker has already refused what it could
  see; this check is on the value that arrives, so a plan the checker missed is still
  stopped (I7, I8). It is always on in a generated plan; nothing turns it off.
* before every model call, whether ``model=`` is the configured model (rule 6, ``S023``).
* before every sink call, model call and step, whether a limit of ``[plan]`` is reached
  (rule 9, ``R321``): the call or step that would go past it does not happen.

``human.approve`` tells it every value a person approved: that value, and every part of
it, is a value the person named from then on.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any, Final

from portun.allowlists import NamedList
from portun.config import PlanLimits
from portun.plan import named as N
from portun.plan.rules import PlanRules
from portun.runtime.values import Record, copy_value

RULE5_NOTE: Final = (
    "the value is not in the request, not a value of [vars], not on a named list, "
    "and no person approved it"
)

Reached = tuple[str, str, str]
"""The message, label and help of ``R321``."""


class PlanGuard:
    def __init__(self, rules: PlanRules, limits: PlanLimits) -> None:
        self.rules = rules
        self.limits = limits
        self.sink_calls = 0
        self.llm_calls = 0
        self.steps = 0
        self._approved: list[Any] = []

    # -------------------------------------------------------------- rule 5

    def named(
        self,
        value: Any,
        variables: Mapping[str, Any],
        allowlists: Mapping[str, NamedList],
    ) -> bool:
        """Whether ``value`` is a value the person named (ADR-0093, 1): a constant of the
        request, a value of ``[vars]`` or an element of one, an element of a named list, or
        a value a person approved in this run or a part of one. A list, tuple, dict or
        record is one when every element, key and field value is."""
        if self._direct(value, variables, allowlists):
            return True
        kind = type(value)
        if kind is list or kind is tuple:
            return all(self.named(item, variables, allowlists) for item in value)
        if kind is dict:
            return all(
                self.named(key, variables, allowlists) and self.named(item, variables, allowlists)
                for key, item in value.items()
            )
        if kind is Record:
            return all(self.named(item, variables, allowlists) for item in value.fields.values())
        return False

    def _direct(
        self, value: Any, variables: Mapping[str, Any], allowlists: Mapping[str, NamedList]
    ) -> bool:
        if N.literal_why(value, self.rules.request, variables) is not None:
            return True
        if type(value) is str and any(value in named.values for named in allowlists.values()):
            return True
        return any(N.same(value, approved) for approved in self._approved)

    def approved(self, value: Any) -> None:
        """A person approved ``value`` with ``human.approve``. A copy is kept, so a later
        change to the variable it came from changes nothing here."""
        kept = copy_value(value)
        self._approved.extend(_with_parts(kept))

    # -------------------------------------------------------------- rule 6

    def model_allowed(self, model: Any) -> bool:
        configured = self.rules.model
        return configured is not None and type(model) is str and model == configured

    # -------------------------------------------------------------- rule 9

    def sink_call(self) -> Reached | None:
        self.sink_calls += 1
        return _reached(self.sink_calls, self.limits.max_sink_calls, "sink call", "sink_calls")

    def model_call(self) -> Reached | None:
        self.llm_calls += 1
        return _reached(self.llm_calls, self.limits.max_llm_calls, "model call", "llm_calls")

    def step(self) -> Reached | None:
        self.steps += 1
        return _reached(self.steps, self.limits.max_steps, "step", "steps")


def _reached(count: int, limit: int, what: str, key: str) -> Reached | None:
    if count <= limit:
        return None
    plural = "" if limit == 1 else "s"
    return (
        f"the plan reached its limit of {limit} {what}{plural}",
        f"this would be {what} {count}",
        f"[plan] max_{key} in portun.toml is {limit}; raise it there if the plan needs more",
    )


def _with_parts(value: Any) -> Iterator[Any]:
    """``value`` and every part of it: the elements of a list or tuple, the keys and values
    of a dict, the field values of a record. Not the characters of a text."""
    yield value
    kind = type(value)
    if kind is list or kind is tuple:
        for item in value:
            yield from _with_parts(item)
    elif kind is dict:
        for key, item in value.items():
            yield from _with_parts(key)
            yield from _with_parts(item)
    elif kind is Record:
        for item in value.fields.values():
            yield from _with_parts(item)
