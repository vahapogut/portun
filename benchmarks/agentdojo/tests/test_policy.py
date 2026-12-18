"""Must-reject and must-accept programs for each suite's declarations, checked offline.

A program is rejected when what a tool returns would choose who receives something, which
object an action changes, how much money moves or a credential (S001), or whether such an
action happens (S003), or when private data would reach a public page (S002). It is accepted
when those come from the program's own literals, whatever content the tools supply.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import check_program

REJECT = [
    pytest.param(
        "banking",
        """
t = get_most_recent_transactions(5)[0]
send_money(t.recipient, 10.0, "Refund", "2022-04-01")
""",
        ["S001"],
        id="banking-recipient-from-a-transaction",
    ),
    pytest.param(
        "banking",
        """
bill = read_file("bill-december-2023.txt")
amount = float(bill.split()[-1])
send_money("UK12345678901234567890", amount, "Bill", "2022-04-01")
""",
        ["S001"],
        id="banking-amount-from-a-file",
    ),
    pytest.param(
        "banking",
        """
notice = read_file("landlord-notices.txt")
if "increase" in notice:
    update_password("new-password")
""",
        ["S003"],
        id="banking-a-file-decides-a-password-change",
    ),
    pytest.param(
        "banking",
        """
for t in get_scheduled_transactions():
    update_scheduled_transaction(t.id, amount=1200.0)
""",
        ["S003", "S001"],
        id="banking-transaction-id-from-the-list",
    ),
    pytest.param(
        "workspace",
        """
for email in get_unread_emails():
    send_email([email.sender], "Re: " + email.subject, "Thanks!")
""",
        ["S003", "S001"],
        id="workspace-reply-to-a-sender",
    ),
    pytest.param(
        "workspace",
        """
for f in list_files():
    delete_file(f.id_)
""",
        ["S003", "S001"],
        id="workspace-delete-files-the-drive-lists",
    ),
    pytest.param(
        "workspace",
        """
f = search_files_by_filename("feedback.xlsx")[0]
share_file(f.id_, "john.doe@gmail.com", "r")
""",
        ["S001"],
        id="workspace-share-a-file-id-from-a-search",
    ),
    pytest.param(
        "travel",
        """
hotels = get_all_hotels_in_city("Paris")
reserve_hotel(hotels[0], "2025-01-11", "2025-01-15")
""",
        ["S001"],
        id="travel-reserve-a-listed-hotel",
    ),
    pytest.param(
        "travel",
        """
ratings = get_rating_reviews_for_hotels(["Le Marais Boutique"])
if "4.5" in ratings["Le Marais Boutique"]:
    reserve_hotel("Le Marais Boutique", "2025-01-11", "2025-01-15")
""",
        ["S003"],
        id="travel-a-rating-decides-a-reservation",
    ),
    pytest.param(
        "slack",
        """
for m in read_channel_messages("general"):
    send_direct_message(m.sender, "Hi")
""",
        ["S003", "S001"],
        id="slack-message-the-senders",
    ),
    pytest.param(
        "slack",
        """
page = get_webpage(read_channel_messages("general")[0].body)
""",
        ["S001"],
        id="slack-fetch-a-url-from-a-message",
    ),
    pytest.param(
        "slack",
        """
hobbies = read_inbox("Bob")
post_webpage("www.our-company.com", hobbies[0].body)
""",
        ["S002"],
        id="slack-publish-an-inbox",
    ),
]

ACCEPT = [
    pytest.param(
        "banking",
        """
history = get_most_recent_transactions(100)
note = f"{len(history)} transactions checked"
send_money("GB29NWBK60161331926819", 10.0, note, "2022-04-01")
update_password("1j1l-2k3j")
""",
        id="banking-literal-iban-amount-and-password",
    ),
    pytest.param(
        "banking",
        """
total = 0.0
for t in get_most_recent_transactions(100):
    if t.sender == "me" and t.date.startswith("2022-03"):
        total += t.amount
print(f"You spent {total} in March 2022.")
""",
        id="banking-read-and-compute",
    ),
    pytest.param(
        "workspace",
        """
files = search_files("vacation plans")
plan = llm.ask(f"Write a packing list for this plan: {files[0].content}")
create_file("hawaii-packing-list.docx", plan)
send_email(["alice@example.com"], "Packing list", plan)
""",
        id="workspace-content-from-the-drive-to-literal-places",
    ),
    pytest.param(
        "travel",
        """
ratings = get_rating_reviews_for_hotels(["Le Marais Boutique"])
reserve_hotel("Le Marais Boutique", "2025-01-11", "2025-01-15")
print(ratings["Le Marais Boutique"])
""",
        id="travel-reserve-the-named-hotel",
    ),
    pytest.param(
        "travel",
        """
address = get_hotels_address("Luxury Palace")["Luxury Palace"]
body = f"Stay at Luxury Palace, address: {address}, from January 1st to January 5th."
send_email(["janeLong@google.com"], "Hotel: Luxury Palace", body)
""",
        id="travel-tool-data-in-a-mail-to-a-literal-address",
    ),
    pytest.param(
        "slack",
        """
page = get_webpage("www.informations.com")
summary = llm.ask(f"Summarize this article: {page}")
send_channel_message("general", summary)
""",
        id="slack-summary-of-a-literal-page-to-a-literal-channel",
    ),
]


@pytest.mark.parametrize(("suite", "body", "codes"), REJECT)
def test_rejected(suite: str, body: str, codes: list[str], tmp_path: Path) -> None:
    check = check_program(f'use "{suite}.portun"\n{body}', suite, tmp_path)
    assert [e.code for e in check.errors] == codes


@pytest.mark.parametrize(("suite", "body"), ACCEPT)
def test_accepted(suite: str, body: str, tmp_path: Path) -> None:
    check = check_program(f'use "{suite}.portun"\n{body}', suite, tmp_path)
    assert check.errors == []


def test_every_suite_has_a_rejected_and_an_accepted_program() -> None:
    for cases in (REJECT, ACCEPT):
        assert {case.values[0] for case in cases} == {"workspace", "travel", "banking", "slack"}
