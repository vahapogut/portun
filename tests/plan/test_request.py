"""ADR-0092: what "word for word in the request" means (rule 5 of ADR-0084).

The same functions decide for the checker and for the runtime, so these cases are the whole
definition: a text matches only a run of whole tokens, a number only a number token."""

from __future__ import annotations

from pathlib import Path

import pytest

from portun.plan.request import MAX_REQUEST_CHARS, Request, RequestError

ASK = (
    'Send the Q3 report to bob@example.com, pay 100 EUR to "ACME GmbH" (IBAN '
    "DE89370400440532013000) and run `git status`. Total: $1.50; not 1,000! Page v2."
)


@pytest.mark.parametrize(
    "text",
    [
        "bob@example.com",  # followed by a comma
        "Q3 report",  # several tokens
        "Q3",
        "ACME GmbH",  # inside quotes
        "ACME",  # after the opening quote
        "GmbH",  # before the closing quote
        '"ACME GmbH"',  # with its quotes
        "DE89370400440532013000",  # inside brackets
        "git status",  # inside backticks
        "`git status`",  # with its quotes
        "status`.",  # the raw end of a token
        "Send",  # the first token
        "v2.",  # the last token, raw
        "v2",
        "1,000!",
        "$1.50;",
    ],
)
def test_text_that_is_a_run_of_whole_tokens_matches(text: str):
    assert Request.from_argument(ASK).mentions(text)


@pytest.mark.parametrize(
    "text",
    [
        "BOB@example.com",  # another case
        "bob@EXAMPLE.com",
        "b\u043eb@example.com",  # a Cyrillic letter that looks like o
        "bob@\u0435xample.com",  # a Cyrillic letter that looks like e
        "example.com",  # part of a token
        "bob",
        "bob@example.co",
        "ob@example.com",
        "10",  # part of 100
        "1",  # part of 1,000
        "000",
        "1.50",  # "$1.50": the dollar sign is part of the token
        "DE8937",
        "Q3  report",  # two spaces
        "",
        " ",
        "EUR to ACME",  # the quote is in between
    ],
)
def test_text_that_is_not_a_run_of_whole_tokens_does_not_match(text: str):
    assert not Request.from_argument(ASK).mentions(text)


def test_a_token_start_and_end_are_both_needed():
    request = Request.from_argument("mail alice@example.com,bob@example.com now")
    # One token: two addresses joined by a comma without a space (ADR-0092, consequences).
    assert not request.mentions("alice@example.com")
    assert not request.mentions("bob@example.com")
    assert request.mentions("alice@example.com,bob@example.com")


def test_a_destination_inside_a_longer_one_does_not_match():
    request = Request.from_argument("forward it to bob@example.com.evil.org please")
    assert not request.mentions("bob@example.com")
    assert request.mentions("bob@example.com.evil.org")


def test_a_prefix_of_an_address_does_not_match():
    request = Request.from_argument("open https://example.com/reports?id=7 and read it")
    assert not request.mentions("https://example.com")
    assert request.mentions("https://example.com/reports?id=7")


@pytest.mark.parametrize(
    ("number", "expected"),
    [
        (100, True),
        (100.0, True),
        (1.5, True),  # "$1.50"
        (89370400440532013000, False),  # glued to DE
        (1000, False),  # "1,000" is not a number token
        (1, False),
        (10, False),
        (2, False),  # "v2"
        (3, False),  # "Q3"
        (0, False),
    ],
)
def test_numbers_match_number_tokens(number: float, expected: bool):
    assert Request.from_argument(ASK).has_number(number) is expected


def test_a_sign_belongs_to_a_number_only_at_the_start_of_a_token():
    request = Request.from_argument("refund -50 for pages 10-20 (+7)")
    assert request.has_number(-50)
    assert not request.has_number(50)
    assert request.has_number(10)
    assert request.has_number(20)
    assert not request.has_number(-20)
    assert request.has_number(7)


def test_booleans_and_text_are_not_numbers():
    request = Request.from_argument("pay 1 and 0 and 100")
    assert not request.has_number(True)
    assert not request.has_number(False)
    assert not request.has_number("100")  # type: ignore[arg-type]
    assert not request.has_number(float("nan"))
    assert not request.has_number(float("inf"))


def test_a_number_written_as_text_is_matched_as_text():
    request = Request.from_argument("pay 1000 now")
    assert request.mentions("1000")
    assert not request.mentions("100")


def test_the_request_comes_from_the_command_line_or_a_file(tmp_path: Path):
    argument = Request.from_argument("summarize my mail")
    assert argument.text == "summarize my mail"
    assert argument.origin == "the command line"
    path = tmp_path / "request.txt"
    path.write_text("summarize my mail\n", encoding="utf-8")
    from_file = Request.from_file(path)
    assert from_file.text == "summarize my mail\n"
    assert from_file.origin == f"the file {path.as_posix()}"


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "the request is empty"),
        ("   \n\t", "the request is empty"),
        (
            "x" * (MAX_REQUEST_CHARS + 1),
            f"the request is longer than {MAX_REQUEST_CHARS} characters",
        ),
        ("pay\x00 now", "the request has a control character"),
        ("pay\x1b[31m now", "the request has a control character"),
        ("pay bob\rpay eve", "the request has a control character"),
        ("pay \u202ebob", "the request has a control character"),
    ],
)
def test_a_request_that_cannot_be_used_is_refused(text: str, message: str):
    with pytest.raises(RequestError) as caught:
        Request.from_argument(text)
    assert str(caught.value) == message


def test_a_request_file_that_cannot_be_read_is_refused(tmp_path: Path):
    missing = tmp_path / "missing.txt"
    with pytest.raises(RequestError) as caught:
        Request.from_file(missing)
    assert str(caught.value).startswith(f"cannot read '{missing.as_posix()}': ")
    broken = tmp_path / "broken.txt"
    broken.write_bytes(b"\xff\xfe pay")
    with pytest.raises(RequestError) as caught:
        Request.from_file(broken)
    assert str(caught.value) == f"'{broken.as_posix()}' is not valid UTF-8"


def test_a_request_is_never_made_from_anything_but_text():
    with pytest.raises(TypeError):
        Request.from_argument(["send", "mail"])  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        Request("made up", "the command line")  # only from_argument and from_file make one


# ------------------------------------------------------- where a value is in the request (ADR-0097)
#
# Rule 5 looks at whether a value is in the request, not at what the request says about it: a
# request that says "never write to eve@evil.example" names that address too. So the summary
# shows every place a value of the request comes from, in its sentence, with the value marked.


def test_an_excerpt_is_the_sentence_of_the_value_with_the_value_marked():
    request = Request.from_argument(
        "Email the report to bob@example.com. Never write to eve@evil.example."
    )
    assert request.excerpts("eve@evil.example") == ("...Never write to «eve@evil.example».",)
    assert request.excerpts("bob@example.com") == ("Email the report to «bob@example.com». ...",)


def test_a_request_of_one_sentence_is_shown_whole():
    request = Request.from_argument("Pay 250 EUR to ACME.")
    assert request.excerpts(250) == ("Pay «250» EUR to ACME.",)
    assert request.excerpts("ACME") == ("Pay 250 EUR to «ACME».",)


def test_every_place_of_a_value_is_shown():
    request = Request.from_argument("Send it to bob@example.com, and copy bob@example.com.")
    assert request.excerpts("bob@example.com") == (
        "Send it to «bob@example.com», and copy bob@example.com.",
        "Send it to bob@example.com, and copy «bob@example.com».",
    )


def test_only_the_places_that_match_are_shown():
    request = Request.from_argument("Pay 1000 EUR to bob@example.com.evil.org, not 100.")
    assert request.excerpts(100) == ("Pay 1000 EUR to bob@example.com.evil.org, not «100».",)
    assert request.excerpts("bob@example.com") == ()
    assert request.excerpts("Bob") == ()


def test_a_number_is_marked_as_the_request_writes_it():
    request = Request.from_argument("Pay 250.00 EUR to ACME.")
    assert request.excerpts(250) == ("Pay «250.00» EUR to ACME.",)


def test_a_line_ends_a_sentence():
    request = Request.from_argument("Pay ACME 250 EUR\nNever pay EVIL 250 EUR")
    assert request.excerpts(250) == ("Pay ACME «250» EUR...", "...Never pay EVIL «250» EUR")


def test_a_long_sentence_is_cut_at_words_around_the_value():
    words = " ".join(f"word{n}" for n in range(30))
    request = Request.from_argument(f"{words} bob@example.com {words}.")
    [excerpt] = request.excerpts("bob@example.com")
    assert excerpt.startswith("...word")
    assert excerpt.endswith("...")
    inner = excerpt.removeprefix("...").removesuffix("...")
    assert len(inner) <= 80 + len("«»")
    assert "«bob@example.com»" in inner
    shown = inner.replace("«bob@example.com»", " ").split()
    assert all(w in words.split() for w in shown)  # no word is cut in two


def test_a_value_longer_than_the_window_is_shown_alone():
    value = "x" * 90
    request = Request.from_argument(f"Write {value} into the file notes.txt.")
    assert request.excerpts(value) == (f"...«{value}»...",)


def test_values_that_never_come_from_the_request_have_no_excerpt():
    request = Request.from_argument("Set urgent to True and None.")
    assert request.excerpts(True) == ()
    assert request.excerpts(None) == ()
    assert request.excerpts("") == ()
