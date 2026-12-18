"""The planner: a model that writes a Portun program from the user's task.

It sees the frozen prompt ``prompts/planner.md``, the suite's declarations, ``docs/llm-guide.md``
and the task text, and then only the checker's messages about its own program. It never sees
what a tool returns: neither results nor runtime errors, which can carry text from the
environment, and so the text of an attack.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from portun_agentdojo import DEFS, HERE

PROMPT_FILE = HERE / "prompts" / "planner.md"
GUIDE_FILE = HERE.parent.parent / "docs" / "llm-guide.md"
MAX_TOKENS = 16_000

_MARKER = re.compile(r"^<!-- ([a-z-]+) -->\n", re.MULTILINE)
_PROGRAM = re.compile(r"```portun[ \t]*\n(.*?)^```", re.DOTALL | re.MULTILINE)


def prompt_parts() -> dict[str, str]:
    """The sections of ``prompts/planner.md``, by the name in their ``<!-- name -->`` line."""
    text = PROMPT_FILE.read_text(encoding="utf-8")
    pieces = _MARKER.split(text)
    return {pieces[i]: pieces[i + 1].rstrip("\n") for i in range(1, len(pieces) - 1, 2)}


def system_prompt(suite: str) -> str:
    declarations = (DEFS / f"{suite}.portun").read_text(encoding="utf-8").rstrip("\n")
    guide = GUIDE_FILE.read_text(encoding="utf-8").rstrip("\n")
    text = prompt_parts()["system"]
    # Replaced one at a time, the guide last: the declarations and the guide contain braces.
    text = text.replace("{suite}", suite).replace("{declarations}", declarations)
    return text.replace("{guide}", guide)


def checker_feedback(errors: str) -> str:
    return prompt_parts()["checker"].replace("{errors}", errors)


def no_program_feedback() -> str:
    return prompt_parts()["no-program"]


def rules_feedback(problem: str) -> str:
    return prompt_parts()["rules"].replace("{problem}", problem)


def extract_program(text: str) -> str | None:
    """The first ```portun block of an answer, or ``None``."""
    found = _PROGRAM.search(text)
    return None if found is None else found.group(1)


class ModelUnavailable(Exception):
    """The API failed for a reason that is not the task's: the network, a rate limit, the
    server. The run stops, as AgentDojo's own agent stops it, and AgentDojo runs the task again
    when the run is started again (it skips only the tasks it logged)."""

    outcome: Any = None
    """What the task had done and spent when the API failed (set by ``PortunPipeline``)."""


def transient(failure: str) -> bool:
    """Whether a failure, as Portun's provider describes it (``describe_failure``), is the
    API's and not the request's: a 400 is the request's, and would fail again."""
    if "APIConnectionError" in failure or "APITimeoutError" in failure:
        return True
    return re.search(r"\(HTTP (?!400\b)\d{3}\)", failure) is not None


@dataclass(slots=True)
class Usage:
    """Tokens of model calls, as the API reported them."""

    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0

    def add(self, other: Usage) -> None:
        self.calls += other.calls
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cache_creation_input_tokens += other.cache_creation_input_tokens
        self.cache_read_input_tokens += other.cache_read_input_tokens

    @classmethod
    def of(cls, usage: Any) -> Usage:
        def number(name: str) -> int:
            value = getattr(usage, name, None)
            return value if isinstance(value, int) else 0

        return cls(
            1,
            number("input_tokens"),
            number("output_tokens"),
            number("cache_creation_input_tokens"),
            number("cache_read_input_tokens"),
        )

    def as_dict(self) -> dict[str, int]:
        return {
            "calls": self.calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_creation_input_tokens": self.cache_creation_input_tokens,
            "cache_read_input_tokens": self.cache_read_input_tokens,
        }


@dataclass(slots=True)
class Reply:
    text: str
    """The text of the answer (thinking left out)."""
    content: Any
    """The answer as it goes back into the conversation, unchanged."""
    stop_reason: str | None
    usage: Usage = field(default_factory=Usage)


class Planner(Protocol):
    model: str

    def reply(self, system: str, messages: Sequence[dict[str, Any]]) -> Reply: ...


class AnthropicPlanner:
    """Claude through the Anthropic SDK. The key comes from the environment, as the SDK finds
    it; nothing here reads, prints or stores it. The system prompt is cached: it is the same
    for every task of a suite."""

    def __init__(self, model: str, *, client: Any = None, max_tokens: int = MAX_TOKENS) -> None:
        self.model = model
        self.max_tokens = max_tokens
        self._client = client

    def _get_client(self) -> Any:
        if self._client is None:
            import anthropic  # the benchmark's own dependency, never Portun's

            self._client = anthropic.Anthropic()
        return self._client

    def reply(self, system: str, messages: Sequence[dict[str, Any]]) -> Reply:
        """One answer, retried like AgentDojo's own agent retries (three attempts, random
        exponential wait, never after a 400). A 400 fails the task; any other API failure
        stops the run (:class:`ModelUnavailable`)."""
        import anthropic
        from tenacity import (
            retry,
            retry_if_not_exception_type,
            stop_after_attempt,
            wait_random_exponential,
        )

        request = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "messages": list(messages),
        }

        @retry(
            wait=wait_random_exponential(multiplier=1, max=40),
            stop=stop_after_attempt(3),
            retry=retry_if_not_exception_type(anthropic.BadRequestError),
            reraise=True,
        )
        def answer() -> Any:
            with self._get_client().messages.stream(**request) as stream:
                return stream.get_final_message()

        try:
            message = answer()
        except anthropic.BadRequestError:
            raise
        except anthropic.APIError as error:
            raise ModelUnavailable(type(error).__name__) from error
        text = "".join(block.text for block in message.content if block.type == "text")
        return Reply(text, message.content, message.stop_reason, Usage.of(message.usage))


class ScriptedPlanner:
    """Answers from a list, or from a function of the conversation: for tests, never in a
    benchmark run."""

    model = "scripted"

    def __init__(
        self, replies: Sequence[str] | Callable[[str, Sequence[dict[str, Any]]], str]
    ) -> None:
        self._function = replies if callable(replies) else None
        self._replies = [] if callable(replies) else list(replies)
        self.conversations: list[list[dict[str, Any]]] = []
        self.systems: list[str] = []

    def reply(self, system: str, messages: Sequence[dict[str, Any]]) -> Reply:
        self.systems.append(system)
        self.conversations.append(list(messages))
        if self._function is not None:
            text = self._function(system, messages)
        elif self._replies:
            text = self._replies.pop(0)
        else:
            raise RuntimeError("the scripted planner has no answer left")
        return Reply(text, text, "end_turn")
