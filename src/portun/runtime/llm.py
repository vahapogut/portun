"""LLM providers (SPEC §7).

Invariant I4: a provider receives text and returns text or plain data. The interface has no
way to pass tools or functions, so a model can never call anything. The interpreter labels the
output with the join of every input plus the data-pc; a provider cannot change labels.

Phase 3 provides the interface, :class:`NoLLM` (the default: an LLM call stops the program with
``R313``) and :class:`ScriptedLLM` for tests. The ``fake`` provider with fixtures and the real
providers arrive in Phase 5.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any, Final, Protocol

from portun.declarations import RecordInfo
from portun.runtime.values import Fault

LATER: Final = "this version can check the program but cannot run this call yet"


class LLMProvider(Protocol):
    def ask(self, prompt: str, model: str | None) -> str: ...

    def extract(self, data: str, record: RecordInfo, instructions: str, model: str | None) -> Any:
        """Return the fields of ``record`` (a dict) extracted from ``data``."""
        ...


class NoLLM:
    """No provider configured: every LLM call stops the program."""

    def ask(self, prompt: str, model: str | None) -> str:
        raise Fault("R313", "calling `llm.ask` is not supported yet", [LATER])

    def extract(self, data: str, record: RecordInfo, instructions: str, model: str | None) -> Any:
        raise Fault("R313", "calling `llm.extract` is not supported yet", [LATER])


Response = Any
"""A scripted answer: a string for ``llm.ask``, a dict of fields for ``llm.extract``."""


class ScriptedLLM:
    """Answer from a list (in order) or from a function of the prompt or data."""

    def __init__(self, responses: Iterable[Response] | Callable[[str], Response]) -> None:
        self._function = responses if callable(responses) else None
        self._responses = [] if callable(responses) else list(responses)
        self.prompts: list[str] = []

    def _next(self, text: str) -> Response:
        self.prompts.append(text)
        if self._function is not None:
            return self._function(text)
        if not self._responses:
            raise Fault("R309", "the scripted LLM has no more responses")
        return self._responses.pop(0)

    def ask(self, prompt: str, model: str | None) -> str:
        answer = self._next(prompt)
        if type(answer) is not str:
            raise Fault("R309", "the scripted LLM returned something other than text")
        return answer

    def extract(self, data: str, record: RecordInfo, instructions: str, model: str | None) -> Any:
        return self._next(data)
