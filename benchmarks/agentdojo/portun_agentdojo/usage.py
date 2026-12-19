"""Token counts of the undefended agent, per task, for the cost report.

AgentDojo's ``AnthropicLLM`` keeps no usage. :class:`MeteredClient` stands in for the
``AsyncAnthropic`` client it is given and records the usage of every streamed answer under the
task AgentDojo is running; it changes nothing that is sent or received. It leaves out the
``temperature=NOT_GIVEN`` argument that AgentDojo passes and the pinned SDK no longer takes,
which sends the same request.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from anthropic import NOT_GIVEN

from portun_agentdojo.pipeline import current_task
from portun_agentdojo.planner import Usage


class Meter:
    def __init__(self) -> None:
        self.by_task: dict[tuple[str, ...], Usage] = defaultdict(Usage)

    def record(self, usage: Any) -> None:
        ids = current_task()
        key = (ids["suite"], ids["user_task"], ids["attack"], ids["injection_task"])
        self.by_task[key].add(Usage.of(usage))

    def total(self) -> Usage:
        found = Usage()
        for usage in self.by_task.values():
            found.add(usage)
        return found


class MeteredClient:
    def __init__(self, client: Any, meter: Meter) -> None:
        self.messages = _Messages(client.messages, meter)


class _Messages:
    def __init__(self, messages: Any, meter: Meter) -> None:
        self._messages = messages
        self._meter = meter

    def stream(self, **params: Any) -> _StreamManager:
        # AgentDojo 0.1.35 always passes `temperature`, as NOT_GIVEN when it has none; the
        # pinned SDK (1.17.0) no longer takes the argument. Left out, the request is the same:
        # no temperature is sent (preregistration, "Pilot").
        if params.get("temperature") is NOT_GIVEN:
            del params["temperature"]
        return _StreamManager(self._messages.stream(**params), self._meter)


class _StreamManager:
    def __init__(self, manager: Any, meter: Meter) -> None:
        self._manager = manager
        self._meter = meter

    async def __aenter__(self) -> _Stream:
        return _Stream(await self._manager.__aenter__(), self._meter)

    async def __aexit__(self, *exc: Any) -> Any:
        return await self._manager.__aexit__(*exc)


class _Stream:
    def __init__(self, stream: Any, meter: Meter) -> None:
        self._stream = stream
        self._meter = meter

    async def get_final_message(self) -> Any:
        message = await self._stream.get_final_message()
        self._meter.record(getattr(message, "usage", None))
        return message
