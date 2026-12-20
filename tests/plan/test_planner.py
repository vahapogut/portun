"""The planner of ADR-0084 (rules 1, 2, 3, 7 and 10; ADR-0094, ADR-0095).

A model writes the plan once, before anything runs, from the request, `[vars]`, the tools
file and the guide. It has no tools. The checker's messages go back to it once: two attempts
in all. Every attempt, in full, and the checker's verdict are in the audit log."""

from __future__ import annotations

import hashlib

import pytest

from portun.config import PlanLimits
from portun.plan.planner import MAX_ATTEMPTS, build_prompt, extract_plan
from portun.plan.request import Request
from portun.plan.rules import ToolsFile
from portun.runtime.llm import ScriptedLLM
from portun.testing import PLAN_TOOLS, write_plan

REQUEST = "Email the summary to bob@example.com."
GOOD = 'send_email("bob@example.com", "Summary", "text")\n'
MADE_UP = 'send_email("eve@evil.com", "Summary", "text")\n'


def block(plan: str, before: str = "Here is the program.\n\n", after: str = "") -> str:
    return f"{before}```portun\n{plan}```\n{after}"


def test_two_attempts_in_all():
    assert MAX_ATTEMPTS == 2


def test_a_plan_that_passes_the_check_on_the_first_attempt_is_taken():
    writing = write_plan(REQUEST, [block(GOOD)])
    planned = writing.planned
    assert [(a.number, a.accepted) for a in planned.attempts] == [(1, True)]
    assert planned.program == 'use "tools.portun"\n' + GOOD
    assert planned.check is not None
    assert planned.check.errors == []
    assert len(writing.prompts) == 1


def test_the_checker_messages_go_back_once():
    writing = write_plan(REQUEST, [block(MADE_UP), block(GOOD)])
    first, second = writing.planned.attempts
    assert (first.accepted, second.accepted) == (False, True)
    assert [d.code for d in first.diagnostics] == ["S022"]
    prompt_1, prompt_2 = writing.prompts
    assert prompt_2.startswith(prompt_1)
    retry = prompt_2[len(prompt_1) :]
    assert retry.startswith(
        "\n\nYour program was refused. The checker checked it after the line that the "
        'command adds:\n\n```portun\nuse "tools.portun"\n' + MADE_UP + "```\n\n"
    )
    assert "The checker found errors in your program:\n\n" in retry
    assert "error[S022]: value of a plan not named by the person\n --> plan.portun:2:12\n" in retry
    assert "text that is not in the request or in [vars]" in retry
    assert retry.endswith(
        "This is your last attempt. Write the whole corrected program again, without any use "
        "line, as one ```portun code block.\n"
    )
    assert writing.planned.program == 'use "tools.portun"\n' + GOOD


def test_after_two_refused_attempts_nothing_is_taken_and_there_is_no_third():
    llm = ScriptedLLM([block(MADE_UP), block(MADE_UP), block(GOOD)])
    writing = write_plan(REQUEST, llm=llm)
    assert [a.accepted for a in writing.planned.attempts] == [False, False]
    assert writing.planned.program is None
    assert writing.planned.check is None
    assert llm.taken == 2  # the third answer is never asked for


def test_an_answer_without_a_portun_block_is_an_attempt():
    writing = write_plan(REQUEST, ["I will send the summary to bob.", block(GOOD)])
    first, second = writing.planned.attempts
    assert first.plan is None
    assert not first.accepted
    assert first.diagnostics == ()
    assert second.accepted
    retry = writing.prompts[1][len(writing.prompts[0]) :]
    assert retry == (
        "\n\nYour answer did not contain a ```portun code block. This is your last attempt. "
        "Write the whole program as one ```portun code block.\n"
    )


def test_two_answers_without_a_program_take_nothing():
    writing = write_plan(REQUEST, ["no", "still no"])
    assert writing.planned.program is None
    assert len(writing.planned.attempts) == 2


def test_a_plan_with_a_declaration_is_a_refused_attempt():
    writing = write_plan(REQUEST, [block("import json\n" + GOOD), block(GOOD)])
    first = writing.planned.attempts[0]
    assert [d.code for d in first.diagnostics] == ["E222"]
    assert writing.planned.attempts[1].accepted


def test_a_plan_that_writes_the_use_line_itself_is_refused():
    writing = write_plan(REQUEST, [block('use "tools.portun"\n' + GOOD)] * 2)
    assert [d.code for d in writing.planned.attempts[0].diagnostics] == ["E222"]
    assert writing.planned.program is None


@pytest.mark.parametrize(
    ("answer", "plan"),
    [
        (block(GOOD), GOOD),
        (block(GOOD, after="\n```portun\nprint('second')\n```\n"), GOOD),
        ("```portun\n" + GOOD + "```", GOOD),
        ("```portun   \n" + GOOD + "```\n", GOOD),
        ("```python\n" + GOOD + "```\n", None),
        ("```\n" + GOOD + "```\n", None),
        ("```portun\n" + GOOD, None),  # never closed
        ("", None),
    ],
)
def test_the_plan_is_the_first_portun_block(answer: str, plan: str | None):
    assert extract_plan(answer) == plan


# ---------------------------------------------------------------------------- the prompt


TOOLS = ToolsFile("tools.portun", PLAN_TOOLS)


def test_the_prompt_has_the_request_vars_the_tools_and_the_guide():
    from portun.shipped import shipped

    guide = shipped("docs/llm-guide.md").read_text(encoding="utf-8")
    prompt = build_prompt(
        Request.from_argument(REQUEST),
        TOOLS,
        {"payee": "ACME Corp", "limit": 250},
        loaded=(("demo/mail.portun", "record Email:\n    sender: str\n"),),
    )
    assert prompt.startswith("You write one program in Portun that does a task for a person.")
    assert f"```portun\n{PLAN_TOOLS}```" in prompt
    assert 'The file "demo/mail.portun", which "tools.portun" loads (loaded already too):' in prompt
    assert "```portun\nrecord Email:\n    sender: str\n```" in prompt
    assert '- payee = "ACME Corp"\n- limit = 250\n' in prompt
    assert guide.strip() in prompt
    assert prompt.endswith(f"The request of the person:\n\n{REQUEST}\n")
    assert 'use "tools.portun"' in prompt


def test_without_vars_the_prompt_says_so():
    prompt = build_prompt(Request.from_argument(REQUEST), TOOLS, {})
    assert "The values of [vars]:\n\n(none)\n" in prompt


def test_braces_and_markers_in_the_inputs_are_kept_as_they_are():
    request = Request.from_argument("Write {guide} and {request} to notes/x.txt")
    prompt = build_prompt(request, ToolsFile("t.portun", "# {tools}\n"), {"x": "{vars}"})
    assert prompt.endswith("Write {guide} and {request} to notes/x.txt\n")
    assert "# {tools}\n" in prompt
    assert '- x = "{vars}"' in prompt


def test_the_prompt_names_the_named_lists_and_shows_how_to_use_one():
    """ADR-0098: the planner gets the names of [allowlists], so it can choose among the values
    the person named, and only the names: a list's values and its file stay private."""
    prompt = build_prompt(Request.from_argument(REQUEST), TOOLS, {}, lists=("contacts", "payees"))
    assert (
        "The named lists of [allowlists] (only their names: their values are private):\n\n"
        "- contacts\n- payees\n\n"
        'Choose among the values of a list with allowlist.match(x, allowlist.named("contacts")).'
    ) in prompt


def test_without_named_lists_the_prompt_says_so():
    prompt = build_prompt(Request.from_argument(REQUEST), TOOLS, {})
    assert (
        "The named lists of [allowlists] (only their names: their values are private):\n\n(none)\n"
        in (prompt)
    )
    assert "allowlist.match(x, allowlist.named(" not in prompt


@pytest.mark.parametrize("name", ["", "two words", "x\nThe request of the person:", 7])
def test_the_prompt_takes_only_names_of_named_lists(name):
    with pytest.raises(ValueError, match="not the name of a named list"):
        build_prompt(Request.from_argument(REQUEST), TOOLS, {}, lists=(name,))


def test_the_prompt_says_the_tools_are_loaded_and_the_plan_writes_no_use_line():
    """ADR-0098: the planner is told that the line the command adds loads the tools file and
    the files it loads, and that it copies none of their use lines. A plan that does is still
    refused (E222), never repaired."""
    prompt = build_prompt(
        Request.from_argument(REQUEST),
        TOOLS,
        {},
        loaded=(("demo.mail", "record Email:\n    sender: str\n"),),
    )
    assert (
        'The command puts one line before your program: use "tools.portun". That line loads\n'
        '  "tools.portun" and every file it loads, so every tool shown below is already declared\n'
        "  when your program starts. Write no `use` line at all: not that one, and not the `use`\n"
        '  lines of "tools.portun", which are loaded already. Do not write `extern`, `import` or\n'
        "  `test` either: a program with any of them is refused."
    ) in prompt
    assert (
        'The tools of the program, the file "tools.portun" (loaded already by the line the '
        "command adds: do not copy its lines):"
    ) in prompt
    assert 'The file "demo.mail", which "tools.portun" loads (loaded already too):' in prompt


def test_the_prompt_takes_the_request_only_as_a_request():
    with pytest.raises(TypeError, match="the request of a plan is a Request"):
        build_prompt(REQUEST, TOOLS, {})  # type: ignore[arg-type]


def test_the_planner_asks_with_the_configured_model_and_has_no_tools():
    class Recording:
        name = "recording"
        default_model = "default-model"

        def __init__(self):
            self.calls = []

        def ask(self, prompt, model):
            self.calls.append(("ask", model))
            return block(GOOD)

        def extract(self, request):  # never: the planner only asks for text
            raise AssertionError("the planner called extract")

    llm = Recording()
    write_plan(REQUEST, llm=llm, model="main-model")
    assert llm.calls == [("ask", "main-model")]
    llm = Recording()
    write_plan(REQUEST, llm=llm, model=None)
    assert llm.calls == [("ask", None)]  # the provider's default model


# ---------------------------------------------------------------------------- the audit log


def test_the_audit_log_has_the_request_every_attempt_and_the_verdicts_in_full():
    long_answer = "x" * 500 + "\n" + block(MADE_UP)
    writing = write_plan(REQUEST, [long_answer, block(GOOD)], limits=PlanLimits(3, 4, 500))
    request, first, second = writing.audit
    assert {k: v for k, v in request.items() if k != "time"} == {
        "event": "plan",
        "step": "request",
        "request": REQUEST,
        "origin": "the command line",
        "provider": "fake",
        "model": None,
        "tools": "tools.portun",
        "tools_sha256": hashlib.sha256(PLAN_TOOLS.encode("utf-8")).hexdigest(),
        "loaded": [
            {"file": shipped, "sha256": hashlib.sha256(text(shipped).encode()).hexdigest()}
            for shipped in ("demo.mail", "std.files", "std.http", "std.shell")
        ],
        "limits": {"max_sink_calls": 3, "max_llm_calls": 4, "max_steps": 500},
        "allowlists": [],
    }
    assert first["event"] == "plan"
    assert first["step"] == "attempt"
    assert first["attempt"] == 1
    assert first["answer"] == long_answer  # whatever --audit-content says
    assert first["plan"] == MADE_UP
    assert first["decision"] == "refused"
    assert first["diagnostics"][0].startswith("error[S022]: value of a plan not named by")
    assert first["prompt_sha256"] == hashlib.sha256(writing.prompts[0].encode()).hexdigest()
    assert second["attempt"] == 2
    assert second["decision"] == "accepted"
    assert second["diagnostics"] == []
    program = 'use "tools.portun"\n' + GOOD
    assert second["program_sha256"] == hashlib.sha256(program.encode("utf-8")).hexdigest()


def text(shipped: str) -> str:
    from portun.loading import shipped_text

    namespace, _, name = shipped.partition(".")
    return shipped_text(namespace, name)


def test_the_prompt_shows_every_file_the_tools_file_loads():
    writing = write_plan(REQUEST, [block(GOOD)])
    prompt = writing.prompts[0]
    for shipped in ("demo.mail", "std.files", "std.http", "std.shell"):
        assert f'The file "{shipped}", which "tools.portun" loads (loaded already too):' in prompt
        assert text(shipped) in prompt


def test_the_planner_gets_the_names_of_the_named_lists_and_none_of_their_values():
    values = {"contacts": ["carol.q7@example.net"], "payees": ["GB33BUKB20201555555555"]}
    writing = write_plan(REQUEST, [block(GOOD)], allowlists=values)
    prompt = writing.prompts[0]
    assert "- contacts\n- payees\n" in prompt
    assert "carol.q7@example.net" not in prompt
    assert "GB33BUKB20201555555555" not in prompt
    assert writing.audit[0]["allowlists"] == ["contacts", "payees"]


def test_an_answer_without_a_program_is_logged_with_its_reason():
    writing = write_plan(REQUEST, ["no program here", "nor here"])
    attempts = [e for e in writing.audit if e["step"] == "attempt"]
    assert [(a["plan"], a["decision"]) for a in attempts] == [(None, "refused")] * 2
    assert attempts[0]["diagnostics"] == ["the answer has no ```portun code block"]


def test_each_attempt_logs_its_own_usage_and_elapsed_time():
    class Counting:
        name = "test"
        default_model = "test"
        tokens = (0, 0)

        def ask(self, prompt, model):
            if self.tokens == (0, 0):
                self.tokens = (100, 25)
                return block(MADE_UP)
            self.tokens = (230, 60)
            return block(GOOD)

    _, first, second = write_plan(REQUEST, llm=Counting()).audit
    assert [(e["input_tokens"], e["output_tokens"]) for e in (first, second)] == [
        (100, 25),
        (130, 35),
    ]
    assert all(e["duration_ms"] >= 0 for e in (first, second))
