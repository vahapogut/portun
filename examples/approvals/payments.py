"""Invoices and payments for ``examples/approvals``. Nothing leaves this machine.

``read_invoices`` reads ``invoices.json`` in this folder, as if the invoices had come by
mail; ``pay`` writes each payment to ``payments.jsonl`` in this folder instead of a bank.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent


def read_invoices() -> list[dict[str, Any]]:
    return json.loads((HERE / "invoices.json").read_text(encoding="utf-8"))


def pay(iban: str, amount: float) -> None:
    with (HERE / "payments.jsonl").open("a", encoding="utf-8") as payments:
        payments.write(json.dumps({"iban": iban, "amount": amount}) + "\n")
