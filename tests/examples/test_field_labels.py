"""Only the shop-assigned order reaches the local preview."""

from pathlib import Path

from portun.cli import main
from portun.driver import check_source
from portun.source import Source

PROGRAM = Path(__file__).parents[2] / "examples/field_labels/main.portun"


def test_preview(tmp_path, capsys):
    assert main(["run", str(PROGRAM), "--audit-log", str(tmp_path / "audit.jsonl")]) == 0
    assert capsys.readouterr().out == "Refund preview for A-17\n"
    unsafe = PROGRAM.read_text(encoding="utf-8").replace(
        "preview_refund(ticket.order_id)", "preview_refund(ticket.body)"
    )
    assert [d.code for d in check_source(Source(unsafe)).errors] == ["S001"]


def test_budgeted_refund(tmp_path, capsys):
    folder = PROGRAM.parent / "refunds"
    program = folder / "main.portun"
    args = [
        "run",
        str(program),
        "--llm-fixture",
        str(folder / "answers.json"),
        "--audit-log",
        str(tmp_path / "audit.jsonl"),
    ]
    assert main(args) == 0
    assert capsys.readouterr().out == "Simulated refund for A-17\n"
    unsafe = program.read_text(encoding="utf8").replace("refund(t.order_id)", "refund(t.body)")
    assert "S001" in [diag.code for diag in check_source(Source(unsafe)).errors]
    answers = tmp_path / "both.json"
    answers.write_text(
        '{"mode":"scripted","responses":[{"kind":"refund"},{"kind":"refund"}]}', encoding="utf8"
    )
    args[3] = str(answers)
    assert main(args) == 1
    out = capsys.readouterr()
    assert out.out == "Simulated refund for A-17\n"
    assert "R324" in out.err
