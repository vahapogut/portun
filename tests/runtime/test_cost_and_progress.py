"""What a run cost and that it is alive (B1f, friction log entries 12 and 13).

Every ``llm`` entry of the audit log has a duration, and the token counts if the provider
reported them. ``portun run --verbose`` prints one line per sink call and per model call
while the program runs, and a line of totals at the end. Neither holds a prompt, an answer,
an argument or a key: the lines say what was called, where, and what was decided.
"""

from __future__ import annotations

import io
import json
import re
from types import SimpleNamespace
from typing import Any

from portun.cli import EXIT_FAILURE, EXIT_OK, main
from portun.driver import run_source
from portun.runtime.audit import MemoryAudit
from portun.runtime.context import Services
from portun.runtime.llm import ScriptedLLM
from portun.runtime.progress import Progress
from portun.runtime.providers import CALL_FAILED, AnthropicProvider, OpenAIProvider
from portun.source import Source
from portun.testing import FakeWorld

from .test_providers import (
    StatusError,
    anthropic_answer,
    anthropic_client,
    openai_answer,
    openai_client,
)

PROMPT_MARKER = "PROMPT-MARKER-7731"
ANSWER_MARKER = "ANSWER-MARKER-4402"
KEY_MARKER = "sk-KEY-MARKER-9915"
RECORD = "record Note:\n    title: str\n\n"


class Clock:
    """Every reading is a tenth of a second after the one before."""

    def __init__(self, step: float = 0.1) -> None:
        self.now, self.step = 0.0, step

    def __call__(self) -> float:
        self.now += self.step
        return self.now


def with_usage(answer: SimpleNamespace, **usage: Any) -> SimpleNamespace:
    answer.usage = SimpleNamespace(**usage)
    return answer


def run(text: str, llm: Any, *, verbose: bool = False, content: bool = False, world=None):
    audit, out, err = MemoryAudit(content=content), io.StringIO(), io.StringIO()
    services = Services(
        externs=world or FakeWorld(),
        llm=llm,
        audit=audit,
        timer=Clock(),
        progress=Progress(err) if verbose else None,
    )
    result = run_source(Source(text, path="main.portun"), stdout=out, services=services)
    if services.progress is not None:
        services.progress.summary()
    return result, audit.entries, err.getvalue()


def llm_entries(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [entry for entry in entries if entry["event"] == "llm"]


# --------------------------------------------------------------------------- the audit log


def test_an_anthropic_call_is_logged_with_its_tokens_and_its_duration():
    answer = with_usage(anthropic_answer("fine"), input_tokens=1200, output_tokens=34)
    llm = AnthropicProvider(client=anthropic_client(answer))
    result, entries, _ = run('llm.ask("How are you?")\n', llm)
    assert result.error is None
    (entry,) = llm_entries(entries)
    assert (entry["input_tokens"], entry["output_tokens"]) == (1200, 34)
    assert entry["duration_ms"] == 100


def test_an_openai_call_is_logged_with_its_tokens():
    answer = with_usage(openai_answer("fine"), prompt_tokens=90, completion_tokens=7)
    llm = OpenAIProvider(model="gpt-test", client=openai_client(answer))
    _, entries, _ = run('llm.ask("How are you?")\n', llm)
    (entry,) = llm_entries(entries)
    assert (entry["input_tokens"], entry["output_tokens"]) == (90, 7)


def test_the_attempts_of_one_extract_are_added_up():
    first = with_usage(anthropic_answer("not json"), input_tokens=100, output_tokens=5)
    second = with_usage(anthropic_answer('{"title": "T"}'), input_tokens=140, output_tokens=9)
    llm = AnthropicProvider(client=anthropic_client(first, second))
    _, entries, _ = run(RECORD + 'llm.extract("text", Note)\n', llm)
    (entry,) = llm_entries(entries)
    assert entry["attempts"] == 2
    assert (entry["input_tokens"], entry["output_tokens"]) == (240, 14)


def test_each_call_has_its_own_counts():
    answers = [
        with_usage(anthropic_answer("a"), input_tokens=10, output_tokens=1),
        with_usage(anthropic_answer("b"), input_tokens=20, output_tokens=2),
    ]
    llm = AnthropicProvider(client=anthropic_client(*answers))
    _, entries, _ = run('llm.ask("1")\nllm.ask("2")\n', llm)
    counts = [(e["input_tokens"], e["output_tokens"]) for e in llm_entries(entries)]
    assert counts == [(10, 1), (20, 2)]


def test_a_provider_that_reports_nothing_gets_no_counts():
    """The counts are the provider's. Portun does not estimate them: a number that looks
    measured and is guessed is worse than none."""
    _, entries, _ = run('llm.ask("hello")\n', ScriptedLLM(["hi"]))
    (entry,) = llm_entries(entries)
    assert "input_tokens" not in entry
    assert "output_tokens" not in entry
    assert entry["duration_ms"] == 100
    llm = AnthropicProvider(client=anthropic_client(anthropic_answer("fine")))
    _, entries, _ = run('llm.ask("hello")\n', llm)
    assert "input_tokens" not in llm_entries(entries)[0]


def test_counts_that_are_not_numbers_are_left_out_and_the_run_goes_on():
    for usage in ({"input_tokens": "many", "output_tokens": 3}, {"input_tokens": -1}, {}):
        llm = AnthropicProvider(
            client=anthropic_client(with_usage(anthropic_answer("fine"), **usage))
        )
        result, entries, _ = run('llm.ask("hello")\n', llm)
        assert result.error is None
        assert "input_tokens" not in llm_entries(entries)[0]
    llm = AnthropicProvider(client=anthropic_client(with_usage(anthropic_answer("x"), a=True)))
    assert run('llm.ask("hello")\n', llm)[0].error is None


def test_a_failed_call_has_a_duration_too():
    llm = AnthropicProvider(client=anthropic_client(StatusError("no")))
    result, entries, _ = run('llm.ask("hello")\n', llm)
    assert result.error is not None
    (entry,) = llm_entries(entries)
    assert entry["decision"] == "failed"
    assert entry["duration_ms"] == 100


def test_the_log_has_no_prompt_answer_or_key_without_audit_content(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY_MARKER)
    answer = with_usage(anthropic_answer(ANSWER_MARKER), input_tokens=5, output_tokens=5)
    llm = AnthropicProvider(client=anthropic_client(answer))
    _, entries, err = run(f'llm.ask("{PROMPT_MARKER}")\n', llm, verbose=True)
    text = json.dumps(entries) + err
    assert PROMPT_MARKER not in text
    assert ANSWER_MARKER not in text
    assert KEY_MARKER not in text


# --------------------------------------------------------------------------- --verbose

PROGRAM = (
    "use std.http\nuse std.files\n\n"
    + RECORD
    + 'page = fetch_text("https://example.com/a")\n'
    + f'note = llm.extract(page, Note, instructions="{PROMPT_MARKER}")\n'
    + 'answer = llm.ask(f"Write about {note.title}")\n'
    + 'write_text("out.md", answer)\n'
)


def test_one_line_per_sink_call_and_model_call():
    answers = [
        with_usage(anthropic_answer('{"title": "T"}'), input_tokens=1000, output_tokens=20),
        with_usage(anthropic_answer(ANSWER_MARKER), input_tokens=300, output_tokens=450),
    ]
    llm = AnthropicProvider(model="claude-test", client=anthropic_client(*answers))
    result, _, err = run(PROGRAM, llm, verbose=True)
    assert result.error is None
    assert err.splitlines() == [
        "portun: main.portun:7: fetch_text allowed",
        "portun: main.portun:8: llm.extract (claude-test) ... allowed in 0.1 s, "
        "1000 input and 20 output tokens",
        "portun: main.portun:9: llm.ask (claude-test) ... allowed in 0.1 s, "
        "300 input and 450 output tokens",
        "portun: main.portun:10: write_text allowed",
        "portun: 2 model calls in 0.2 s, 1300 input and 470 output tokens; 2 sink calls",
    ]


def test_a_model_call_is_announced_before_it_returns():
    """Forty-five seconds of an empty terminal was the complaint: the line starts when the
    call starts and ends when the answer is there."""
    seen = []

    class Slow(ScriptedLLM):
        def ask(self, prompt, model):
            seen.append(err.getvalue())
            return super().ask(prompt, model)

    err = io.StringIO()
    services = Services(llm=Slow(["hi"]), timer=Clock(), progress=Progress(err))
    run_source(Source('llm.ask("hello")\n', path="main.portun"), services=services)
    assert seen == ["portun: main.portun:1: llm.ask (fake) ..."]
    assert err.getvalue() == "portun: main.portun:1: llm.ask (fake) ... allowed in 0.1 s\n"


def test_a_failed_and_a_blocked_call_are_lines_too():
    progress = Progress(err := io.StringIO())
    progress.entry(
        {
            "event": "sink",
            "decision": "blocked",
            "function": "fetch",
            "location": {"file": "main.portun", "line": 4, "col": 5},
            "code": "S001",
            "values": {"url": PROMPT_MARKER},
        }
    )
    assert err.getvalue() == "portun: main.portun:4: fetch blocked (S001)\n"
    llm = AnthropicProvider(model="claude-test", client=anthropic_client(StatusError("x")))
    _, _, err_text = run('llm.ask("hello")\n', llm, verbose=True)
    assert err_text.splitlines()[0] == (
        f"portun: main.portun:1: llm.ask (claude-test) ... failed in 0.1 s ({CALL_FAILED})"
    )


def test_declassifications_and_approvals_are_not_progress_lines():
    progress = Progress(err := io.StringIO())
    progress.entry({"event": "declassify", "decision": "allowed", "function": "allowlist.match"})
    assert err.getvalue() == ""


def test_without_model_calls_the_last_line_counts_the_sinks():
    progress = Progress(err := io.StringIO())
    progress.summary()
    assert err.getvalue() == "portun: no model calls; no sink calls\n"
    _, _, text = run('use std.files\nwrite_text("a", "b")\n', ScriptedLLM([]), verbose=True)
    assert text.splitlines()[-1] == "portun: no model calls; 1 sink call"
    _, _, text = run('llm.ask("x")\n', ScriptedLLM(["y"]), verbose=True)
    assert text.splitlines()[-1] == "portun: 1 model call in 0.1 s; no sink calls"


# --------------------------------------------------------------------------- the command


def project(tmp_path, monkeypatch, program: str, responses: list[Any]):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "main.portun").write_text(program, encoding="utf-8", newline="\n")
    fixture = {"mode": "scripted", "responses": responses}
    (tmp_path / "answers.json").write_text(json.dumps(fixture), encoding="utf-8")


def test_portun_run_verbose_prints_progress_on_stderr(tmp_path, monkeypatch, capsys):
    program = (
        "use std.files\n"
        f'answer = llm.ask("{PROMPT_MARKER}")\nwrite_text("out.md", answer)\nprint("done")\n'
    )
    project(tmp_path, monkeypatch, program, [ANSWER_MARKER])
    assert main(["run", "main.portun", "--verbose", "--llm-fixture", "answers.json"]) == EXIT_OK
    captured = capsys.readouterr()
    assert captured.out == "done\n"
    lines = captured.err.splitlines()
    assert re.fullmatch(
        r"portun: main\.portun:2: llm\.ask \(fake\) \.\.\. allowed in \d+\.\d s", lines[0]
    )
    assert lines[1] == "portun: main.portun:3: write_text allowed"
    assert re.fullmatch(r"portun: 1 model call in \d+\.\d s; 1 sink call", lines[2])
    assert len(lines) == 3
    assert PROMPT_MARKER not in captured.err
    assert ANSWER_MARKER not in captured.err
    (entry,) = llm_entries(
        [json.loads(line) for line in (tmp_path / "audit.jsonl").read_text("utf-8").splitlines()]
    )
    assert type(entry["duration_ms"]) is int
    assert PROMPT_MARKER not in json.dumps(entry)


def test_without_verbose_nothing_is_added(tmp_path, monkeypatch, capsys):
    project(tmp_path, monkeypatch, 'print(llm.ask("hello"))\n', ["hi"])
    assert main(["run", "main.portun", "--llm-fixture", "answers.json"]) == EXIT_OK
    assert capsys.readouterr() == ("hi\n", "")


def test_a_program_that_is_not_run_has_no_summary(tmp_path, monkeypatch, capsys):
    project(tmp_path, monkeypatch, "print(undefined)\n", ["hi"])
    assert main(["run", "main.portun", "--verbose", "--llm-fixture", "a.json"]) != EXIT_OK
    project(tmp_path, monkeypatch, "print(undefined)\n", ["hi"])
    capsys.readouterr()
    assert main(["run", "main.portun", "--verbose", "--llm-fixture", "answers.json"]) == (
        EXIT_FAILURE
    )
    lines = capsys.readouterr().err.splitlines()
    assert not [line for line in lines if line.startswith("portun: ")]
