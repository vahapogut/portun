"""Look-alike warnings in the request to the approval command (ADR-0091).

Under a shown value with characters outside ASCII, the terminal names each of them and
repeats the value in ASCII (ADR-0069). A command that puts the request in front of a person
somewhere else gets the same warning, made by the same function, in the ``warnings`` of each
shown value: the code point and Unicode name of every such character, and the value in ASCII.
"""

from __future__ import annotations

import io

import pytest

from portun.labels import Confidentiality, Integrity, Label
from portun.runtime.approval import ApprovalRequest, Interactive, Shown
from portun.runtime.approval_command import PROTOCOL_VERSION, request_json

from .conftest import REQUEST_ID, SHA, approver, received, request

MESSAGE = "characters outside ASCII, which can look like other letters"


def warnings_of(text: str) -> list[dict[str, object]]:
    message = request_json(request(text=text), REQUEST_ID, "main.portun", SHA)
    [shown] = message["shown"]
    return shown["warnings"]


def test_the_request_format_is_version_4():
    """Version 1 had no warnings, version 2 no plans (ADR-0096), version 3 no sentences of the
    request in the summary of a plan (ADR-0097): a command written for any of them would show
    a request without what it needs to be read safely."""
    assert PROTOCOL_VERSION == 4
    assert request_json(request(), REQUEST_ID, "main.portun", SHA)["version"] == 4


def test_a_value_in_ascii_has_no_warnings():
    assert warnings_of("'GB33BUKB20201555555555'") == []


def test_a_cyrillic_letter_is_named_and_the_value_repeated_in_ascii():
    # U+0412 looks like the Latin B of the account the person knows.
    assert warnings_of("'GB33\u0412UKB20201555555555'") == [
        {
            "kind": "outside_ascii",
            "message": MESSAGE,
            "characters": [{"code": "U+0412", "name": "CYRILLIC CAPITAL LETTER VE"}],
            "ascii": "'GB33\\u0412UKB20201555555555'",
        }
    ]


def test_a_greek_letter_is_named_and_the_value_repeated_in_ascii():
    assert warnings_of("'G\u039233BUKB20201555555555'") == [
        {
            "kind": "outside_ascii",
            "message": MESSAGE,
            "characters": [{"code": "U+0392", "name": "GREEK CAPITAL LETTER BETA"}],
            "ascii": "'G\\u039233BUKB20201555555555'",
        }
    ]


def test_mixed_scripts_name_each_character_once_in_the_order_it_appears():
    # Latin, two Cyrillic a and a Greek omicron: reads paypal.com.
    assert warnings_of("'p\u0430yp\u0430l.c\u03bfm'") == [
        {
            "kind": "outside_ascii",
            "message": MESSAGE,
            "characters": [
                {"code": "U+0430", "name": "CYRILLIC SMALL LETTER A"},
                {"code": "U+03BF", "name": "GREEK SMALL LETTER OMICRON"},
            ],
            "ascii": "'p\\u0430yp\\u0430l.c\\u03bfm'",
        }
    ]


def test_a_character_without_a_name_has_its_code_point_alone():
    [warning] = warnings_of("'a\ue000'")
    assert warning["characters"] == [{"code": "U+E000", "name": None}]
    assert warning["ascii"] == "'a\\ue000'"


def test_a_trusted_value_is_warned_about_too():
    """A contact list can hold a look-alike address as well as a mail can (ADR-0069)."""
    trusted = Label(Integrity.TRUSTED, Confidentiality.PUBLIC)
    asked = ApprovalRequest(
        "approve", "Send?", "main.portun:2", (Shown("value", "'\u0430'", trusted),)
    )
    [shown] = request_json(asked, REQUEST_ID, "main.portun", SHA)["shown"]
    assert shown["warnings"][0]["characters"] == [
        {"code": "U+0430", "name": "CYRILLIC SMALL LETTER A"}
    ]


@pytest.mark.parametrize(
    "text",
    [
        "'GB33\u0412UKB20201555555555'",
        "'G\u039233BUKB20201555555555'",
        "'p\u0430yp\u0430l.c\u03bfm'",
        "'a\ue000\x1b[2J'",
    ],
)
def test_the_terminal_and_the_command_get_the_same_warning(text):
    output = io.StringIO()
    Interactive(stdin=io.StringIO(""), output=output).answer(request(text=text))
    lines = output.getvalue().splitlines()
    start = lines.index(f"    warning: {MESSAGE}:")
    [warning] = warnings_of(text)
    expected = [f"    warning: {warning['message']}:"]
    for character in warning["characters"]:
        name = f" {character['name']}" if character["name"] else ""
        expected.append(f"      {character['code']}{name}")
    expected.append(f"    in ASCII: {warning['ascii']}")
    assert lines[start : start + len(expected)] == expected


def test_the_warnings_reach_the_command_in_ascii(tmp_path):
    approver(tmp_path, "yes").answer(request(text="'GB33\u0412UKB'"))
    [record] = received(tmp_path)
    assert record["raw"].isascii()
    [shown] = record["request"]["shown"]
    assert shown["warnings"] == [
        {
            "kind": "outside_ascii",
            "message": MESSAGE,
            "characters": [{"code": "U+0412", "name": "CYRILLIC CAPITAL LETTER VE"}],
            "ascii": "'GB33\\u0412UKB'",
        }
    ]
