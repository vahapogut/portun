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
