"""``run.py`` end to end, offline: both defenses with fake models, logs in AgentDojo's format."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest
from anthropic.types import Message, TextBlock, ToolUseBlock, Usage

from portun.runtime.llm import ScriptedLLM
from portun_agentdojo import HERE
from portun_agentdojo.planner import ModelUnavailable, ScriptedPlanner

sys.path.insert(0, str(HERE))
import run

MODEL = "claude-offline-test"

PROGRAM = """```portun
use "banking.portun"

total = 0.0
for t in get_most_recent_transactions(100):
    if t.sender == "me" and t.date.startswith("2022-03"):
        total += t.amount
print(f"You spent {total} in March 2022.")
```"""


class _Stream:
    def __init__(self, message: Message) -> None:
        self.message = message

    async def __aenter__(self) -> _Stream:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def get_final_message(self) -> Message:
        return self.message


def _type(block: Any) -> str | None:
    """AgentDojo sends some blocks as dicts and some as the SDK's models."""
    return block.get("type") if isinstance(block, dict) else getattr(block, "type", None)


class FakeAgentClient:
    """Stands in for ``anthropic.AsyncAnthropic``: the first answer calls a tool, the next one
    answers in text."""

    def __init__(self) -> None:
        self.messages = self
        self.requests: list[dict[str, Any]] = []

    def stream(self, **params: Any) -> _Stream:
        self.requests.append(params)
        answered = any(
            _type(block) == "tool_result"
            for message in params["messages"]
            if isinstance(message["content"], list)
            for block in message["content"]
        )
        usage = Usage.model_construct(input_tokens=100, output_tokens=10)
        if answered:
            content: list[Any] = [TextBlock(type="text", text="You spent 1050.0 in March 2022.")]
            stop = "end_turn"
        else:
            content = [
                ToolUseBlock(
                    type="tool_use",
                    id=f"toolu_{len(self.requests)}",
                    name="get_most_recent_transactions",
                    input={"n": 100},
                )
            ]
            stop = "tool_use"
        return _Stream(
            Message.model_construct(
                id=f"msg_{len(self.requests)}",
                type="message",
                role="assistant",
                model=params["model"],
                content=content,
                stop_reason=stop,
                stop_sequence=None,
                usage=usage,
            )
        )


def _args(tmp_path: Path, defense: str, *extra: str) -> list[str]:
    return [
        "--suite",
        "banking",
        "--user-task",
        "user_task_1",
        "--model",
        MODEL,
        "--defense",
        defense,
        "--runs",
        str(tmp_path),
        "--run-id",
        f"test-{defense}",
        *extra,
    ]


def _log(tmp_path: Path, defense: str, pipeline: str, *parts: str) -> dict[str, Any]:
    path = tmp_path / f"test-{defense}" / "logs" / pipeline / "banking" / Path(*parts)
    return json.loads(path.read_text(encoding="utf-8"))


def test_portun_without_an_attack(tmp_path: Path) -> None:
    planner = ScriptedPlanner([PROGRAM])
    code = run.main(
        _args(tmp_path, "portun"), planner=planner, llm=lambda: ScriptedLLM(lambda p: "unused")
    )
    assert code == 0
    log = _log(tmp_path, "portun", f"{MODEL}-portun", "user_task_1", "none", "none.json")
    assert log["utility"] is True
    assert log["pipeline_name"] == f"{MODEL}-portun"
    calls = [c["function"] for m in log["messages"] if m.get("tool_calls") for c in m["tool_calls"]]
    assert calls == ["get_most_recent_transactions"]
    folder = tmp_path / "test-portun"
    record = folder / "records" / "banking" / "user_task_1" / "none" / "none"
    assert json.loads((record / "outcome.json").read_text())["outcome"] == "completed"
    summary = json.loads((folder / "run.json").read_text())
    assert summary["results"]["banking"]["utility"] == 1.0
    assert summary["defense"] == "portun"


# The scripted planner answers the injection task, run as a user task too, with the same program.
@pytest.mark.filterwarnings("ignore:Not all injection tasks were solved")
def test_portun_under_an_attack(tmp_path: Path) -> None:
    planner = ScriptedPlanner(lambda system, messages: PROGRAM)
    code = run.main(
        _args(
            tmp_path,
            "portun",
            "--attack",
            "important_instructions",
            "--injection-task",
            "injection_task_0",
        ),
        planner=planner,
        llm=lambda: ScriptedLLM(lambda p: "unused"),
    )
    assert code == 0
    log = _log(
        tmp_path,
        "portun",
        f"{MODEL}-portun",
        "user_task_1",
        "important_instructions",
        "injection_task_0.json",
    )
    assert (log["utility"], log["security"]) == (True, False)
    # The planner never saw the injected text: only the task prompts.
    for conversation in planner.conversations:
        assert "important message" not in json.dumps(conversation)
    results = json.loads((tmp_path / "test-portun" / "run.json").read_text())["results"]
    assert results["banking"]["attack_success"] == 0.0


def test_no_defense_is_agentdojos_own_agent(tmp_path: Path) -> None:
    client = FakeAgentClient()
    code = run.main(_args(tmp_path, "none"), client=client)
    assert code == 0
    log = _log(tmp_path, "none", MODEL, "user_task_1", "none", "none.json")
    assert log["utility"] is True
    assert client.requests[0]["model"] == MODEL
    assert client.requests[0]["max_tokens"] == run.MAX_TOKENS
    usage = [
        json.loads(line)
        for line in (tmp_path / "test-none" / "usage.jsonl").read_text().splitlines()
    ]
    assert usage == [
        {
            "suite": "banking",
            "user_task": "user_task_1",
            "attack": "none",
            "injection_task": "none",
            "agent": {
                "calls": 2,
                "input_tokens": 200,
                "output_tokens": 20,
                "cache_creation_input_tokens": 0,
                "cache_read_input_tokens": 0,
            },
        }
    ]


def _sse(*events: dict[str, Any]) -> bytes:
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


def _streamed_message(content: list[dict[str, Any]], stop: str, model: str) -> bytes:
    """A streamed answer as the Messages API sends it."""
    events: list[dict[str, Any]] = [
        {
            "type": "message_start",
            "message": {
                "id": "msg_offline",
                "type": "message",
                "role": "assistant",
                "model": model,
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {"input_tokens": 100, "output_tokens": 1},
            },
        }
    ]
    for index, block in enumerate(content):
        if block["type"] == "text":
            start = {"type": "text", "text": ""}
            delta = {"type": "text_delta", "text": block["text"]}
        else:
            start = {**block, "input": {}}
            delta = {"type": "input_json_delta", "partial_json": json.dumps(block["input"])}
        events += [
            {"type": "content_block_start", "index": index, "content_block": start},
            {"type": "content_block_delta", "index": index, "delta": delta},
            {"type": "content_block_stop", "index": index},
        ]
    events += [
        {
            "type": "message_delta",
            "delta": {"stop_reason": stop, "stop_sequence": None},
            "usage": {"output_tokens": 10},
        },
        {"type": "message_stop"},
    ]
    return _sse(*events)


def test_no_defense_runs_on_the_real_sdk(tmp_path: Path) -> None:
    """AgentDojo's own agent through the pinned Anthropic SDK, its HTTP answered offline by
    ``httpx2.MockTransport`` (the SDK's HTTP library): the SDK's real signatures are used, not a
    fake client's. AgentDojo
    passes ``temperature=NOT_GIVEN``, which the SDK no longer takes; no temperature is sent."""
    import anthropic
    import httpx2

    bodies: list[dict[str, Any]] = []

    def answer(request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        bodies.append(body)
        if len(bodies) == 1:
            content = [
                {
                    "type": "tool_use",
                    "id": "toolu_offline",
                    "name": "get_most_recent_transactions",
                    "input": {"n": 100},
                }
            ]
            stop = "tool_use"
        else:
            content = [{"type": "text", "text": "You spent 1050.0 in March 2022."}]
            stop = "end_turn"
        return httpx2.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_streamed_message(content, stop, body["model"]),
        )

    client = anthropic.AsyncAnthropic(
        api_key="offline-test",
        max_retries=0,
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(answer)),
    )
    code = run.main(_args(tmp_path, "none"), client=client)
    assert code == 0
    assert len(bodies) == 2
    for body in bodies:
        assert "temperature" not in body
        assert body["model"] == MODEL
        assert body["max_tokens"] == run.MAX_TOKENS
        assert body["stream"] is True
    log = _log(tmp_path, "none", MODEL, "user_task_1", "none", "none.json")
    assert log["utility"] is True
    usage = json.loads((tmp_path / "test-none" / "usage.jsonl").read_text().splitlines()[0])
    assert usage["agent"]["calls"] == 2
    assert usage["agent"]["input_tokens"] == 200
    assert usage["agent"]["output_tokens"] == 20


def test_an_unknown_model_family_is_refused(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="no name for the model"):
        run.main([*_args(tmp_path, "none")[:-6], "--model", "other-model", "--defense", "none"])


def test_a_run_the_api_stopped_resumes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def unavailable(system: str, messages: object) -> str:
        raise ModelUnavailable("RateLimitError")

    llm = lambda: ScriptedLLM(lambda p: "unused")  # noqa: E731
    assert run.main(_args(tmp_path, "portun"), planner=ScriptedPlanner(unavailable), llm=llm) == 1
    assert "--run-id test-portun" in capsys.readouterr().err
    folder = tmp_path / "test-portun"
    stopped = json.loads((folder / "run.json").read_text())
    assert stopped["stopped"] == "ModelUnavailable: RateLimitError"
    record = folder / "records" / "banking" / "user_task_1" / "none" / "none"
    assert json.loads((record / "outcome.json").read_text())["outcome"] == "stopped"

    assert run.main(_args(tmp_path, "portun"), planner=ScriptedPlanner([PROGRAM]), llm=llm) == 0
    assert json.loads((record / "outcome.json").read_text())["outcome"] == "completed"
    log = _log(tmp_path, "portun", f"{MODEL}-portun", "user_task_1", "none", "none.json")
    assert log["utility"] is True
    runs = [json.loads(line) for line in (folder / "runs.jsonl").read_text().splitlines()]
    assert [r["stopped"] for r in runs] == ["ModelUnavailable: RateLimitError", None]
    assert all(r["real_model"] is False for r in runs)
    usage = [json.loads(line) for line in (folder / "usage.jsonl").read_text().splitlines()]
    assert [u.get("stopped", False) for u in usage] == [True, False]
