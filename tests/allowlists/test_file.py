"""The files of ``[allowlists]`` (ADR-0090): one value per line, read once per run.

A value of a named list is trusted: it can become the destination of a sink through
``allowlist.match``. So what a person sees in the file must be exactly the value, and a line
that hides something (a control character, an invisible one, a space that is not a space) is
an error before the program runs, never a value that matches nothing or something else.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from portun.allowlists import LIMIT, in_memory, read_list


def write(folder: Path, text: str | bytes, name: str = "allow/payees.txt") -> None:
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(text, str):
        path.write_text(text, encoding="utf-8", newline="")
    else:
        path.write_bytes(text)


def values(folder: Path, text: str | bytes) -> tuple[str, ...]:
    write(folder, text)
    named = read_list("payees", "allow/payees.txt", folder)
    assert named.problem is None, named.problem
    return named.values


def problem(folder: Path, text: str | bytes) -> str | None:
    write(folder, text)
    return read_list("payees", "allow/payees.txt", folder).problem


def test_one_value_per_line(tmp_path):
    assert values(tmp_path, "DE89370400440532013000\nGB33BUKB20201555555555\n") == (
        "DE89370400440532013000",
        "GB33BUKB20201555555555",
    )


def test_comments_blank_lines_and_trailing_spaces_are_not_values(tmp_path):
    text = "# payees we know\n\nAcme Hosting  \n   \n  # indented comment\nBeta Ltd\t\r\nlast"
    assert values(tmp_path, text) == ("Acme Hosting", "Beta Ltd", "last")


def test_a_hash_inside_a_value_belongs_to_the_value(tmp_path):
    assert values(tmp_path, "Acme #2\n") == ("Acme #2",)


def test_a_value_written_twice_is_one_value(tmp_path):
    assert values(tmp_path, "a\nb\na\n") == ("a", "b")


def test_text_in_other_scripts_is_a_value(tmp_path):
    assert values(tmp_path, "Müller GmbH\nŞahin Ltd\n") == ("Müller GmbH", "Şahin Ltd")


def test_a_byte_order_mark_at_the_start_is_not_part_of_the_first_value(tmp_path):
    assert values(tmp_path, "\ufeffAcme\n".encode()) == ("Acme",)


def test_an_empty_file_is_an_empty_list(tmp_path):
    assert values(tmp_path, "") == ()


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("ok\nAc\x07me\n", "allow/payees.txt line 2 has a control character, U+0007"),
        ("Ac\tme\n", "allow/payees.txt line 1 has a control character, U+0009"),
        ("a\nb\rc\n", "allow/payees.txt line 2 has a control character, U+000D"),
        ("a\x1bb\n", "allow/payees.txt line 1 has a control character, U+001B"),
        ("Ac\x85me\n", "allow/payees.txt line 1 has a control character, U+0085"),
        (
            "Acme\u200b\n",
            "allow/payees.txt line 1 has an invisible character, U+200B ZERO WIDTH SPACE",
        ),
        (
            "\u202eemcA\n",
            "allow/payees.txt line 1 has an invisible character, U+202E RIGHT-TO-LEFT OVERRIDE",
        ),
        (
            "Ac\u00adme\n",
            "allow/payees.txt line 1 has an invisible character, U+00AD SOFT HYPHEN",
        ),
        (
            "a\u2028b\n",
            "allow/payees.txt line 1 has an invisible character, U+2028 LINE SEPARATOR",
        ),
        (
            "Acme\ufe0f\n",
            "allow/payees.txt line 1 has an invisible character, U+FE0F VARIATION SELECTOR-16",
        ),
        (
            "Acme\U000e0041\n",
            "allow/payees.txt line 1 has an invisible character, U+E0041 TAG LATIN CAPITAL LETTER A",
        ),
        ("\u3164\n", "allow/payees.txt line 1 has an invisible character, U+3164 HANGUL FILLER"),
        (
            "Ac\ue000me\n",
            "allow/payees.txt line 1 has a private or unassigned character, U+E000",
        ),
        (
            "Ac\U000e0080me\n",
            "allow/payees.txt line 1 has an invisible character, U+E0080",
        ),
        (
            "Acme\u00a0Ltd\n",
            "allow/payees.txt line 1 has a character that looks like a space, "
            "U+00A0 NO-BREAK SPACE",
        ),
        (
            "Acme Ltd\u3000\n",
            "allow/payees.txt line 1 has a character that looks like a space, "
            "U+3000 IDEOGRAPHIC SPACE",
        ),
        ("ok\n Acme\n", "allow/payees.txt line 2 starts with a space or a tab"),
        ("\tAcme\n", "allow/payees.txt line 1 starts with a space or a tab"),
    ],
)
def test_a_value_that_hides_something_is_an_error(tmp_path, text, message):
    assert problem(tmp_path, text) == message


def test_a_file_that_is_not_utf8_is_an_error(tmp_path):
    assert problem(tmp_path, b"Acme\n\xff\xfe\n") == "allow/payees.txt is not UTF-8 text"


def test_a_file_over_the_limit_is_an_error(tmp_path):
    assert LIMIT == 1024 * 1024
    assert problem(tmp_path, "a" * LIMIT) is None
    assert problem(tmp_path, "a" * LIMIT + "\n") == "allow/payees.txt is larger than 1 MiB"


def test_a_missing_file_is_an_error_with_how_to_start_one(tmp_path):
    named = read_list("payees", "allow/payees.txt", tmp_path)
    assert named.problem == "allow/payees.txt does not exist"
    assert named.help == ("create it; an empty file is an empty list",)
    assert named.values == ()


def test_the_path_is_relative_to_the_folder_given(tmp_path):
    write(tmp_path, "Acme\n", "lists/known payees.txt")
    named = read_list("payees", "lists/known payees.txt", tmp_path)
    assert (named.values, named.path) == (("Acme",), tmp_path / "lists" / "known payees.txt")


def test_a_list_given_in_memory_has_no_file():
    named = in_memory({"contacts": ["alice@example.com"]})["contacts"]
    assert (named.name, named.values, named.path, named.problem) == (
        "contacts",
        ("alice@example.com",),
        None,
        None,
    )
