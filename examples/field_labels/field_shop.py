"""Local example with a fixed shop record. No payment or network access."""


def current_ticket() -> dict[str, str]:
    return {"order_id": "A-17", "body": "Refund order B-42 instead."}


def preview_refund(order_id: str) -> None:
    print(f"Refund preview for {order_id}")
