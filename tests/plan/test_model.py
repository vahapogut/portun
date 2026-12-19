"""Rule 6 of ADR-0084 (S023, ADR-0095): the model of a call in a generated plan is the
configured one. `model=` with any other value is refused by the checker."""

from __future__ import annotations

from portun.diagnostics import render_all
from portun.testing import check_plan

REQUEST = "Summarize my inbox."


def rendered(plan: str, model: str | None) -> str:
    result = check_plan(plan, REQUEST, model=model)
    return render_all(result.diagnostics, result.source)


def test_another_model_is_refused():
    assert rendered('print(llm.ask("Hi", model="other-model"))\n', "main-model") == (
        "error[S023]: model of a plan is not the configured one\n"
        " --> plan.portun:2:27\n"
        "  |\n"
        '2 | print(llm.ask("Hi", model="other-model"))\n'
        "  |                           ^^^^^^^^^^^^^ the model of [llm] is 'main-model'\n"
        "  |\n"
        '  = help: leave out model=, or write model="main-model"\n'
    )


def test_without_a_configured_model_a_plan_cannot_choose_one():
    assert rendered('print(llm.ask("Hi", model="main-model"))\n', None) == (
        "error[S023]: model of a plan is not the configured one\n"
        " --> plan.portun:2:27\n"
        "  |\n"
        '2 | print(llm.ask("Hi", model="main-model"))\n'
        "  |                           ^^^^^^^^^^^^ [llm] names no model, so a plan cannot "
        "choose one\n"
        "  |\n"
        "  = help: leave out model=\n"
    )


def test_the_configured_model_written_as_text_is_accepted():
    result = check_plan('print(llm.ask("Hi", model="main-model"))\n', REQUEST, model="main-model")
    assert result.errors == []


def test_leaving_out_the_model_is_accepted():
    assert check_plan('print(llm.ask("Hi"))\n', REQUEST, model=None).errors == []


def test_the_model_must_be_written_not_computed():
    plan = 'm = "main"\nprint(llm.ask("Hi", model=m + "-model"))\n'
    codes = [d.code for d in check_plan(plan, REQUEST, model="main-model").diagnostics]
    assert codes == ["S023"]


def test_a_model_from_vars_is_refused_too():
    plan = 'print(llm.ask("Hi", model=vars.get("model")))\n'
    result = check_plan(plan, REQUEST, model="main-model", variables={"model": "main-model"})
    assert [d.code for d in result.diagnostics] == ["S023"]


def test_llm_extract_is_checked_too():
    plan = (
        "record Note:\n"
        "    text: str\n"
        "\n"
        'note = llm.extract("Hi", Note, instructions="Read it.", model="other-model")\n'
        "print(note.text)\n"
    )
    assert [d.code for d in check_plan(plan, REQUEST, model="main-model").diagnostics] == ["S023"]
