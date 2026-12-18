"""Server-Sent Events as the HTML standard reads them (ADR-0087): the stream of an MCP
answer over HTTP. A server chooses how its bytes are split, so every test also feeds the
same stream one byte at a time."""

from __future__ import annotations

import pytest

from portun.runtime.sse import Event, SSEError, SSEParser


def events(stream: bytes, limit: int = 1024) -> list[Event]:
    whole = SSEParser(limit).feed(stream)
    parser = SSEParser(limit)
    one_by_one = [event for i in range(len(stream)) for event in parser.feed(stream[i : i + 1])]
    assert one_by_one == whole
    return whole


def test_an_event_is_its_data_lines_until_an_empty_line():
    assert events(b'data: {"a": 1}\n\n') == [Event("message", '{"a": 1}')]


@pytest.mark.parametrize("end", [b"\n", b"\r\n", b"\r"])
def test_lines_end_with_lf_crlf_or_cr(end):
    stream = b"data: one" + end + b"data: two" + end + end + b"data: three" + end + end
    assert events(stream) == [Event("message", "one\ntwo"), Event("message", "three")]


def test_comments_ids_and_retries_change_nothing():
    stream = b": keep-alive\nid: 7\nretry: 100\ndata: x\n\n:\n\n"
    assert events(stream) == [Event("message", "x")]


def test_an_event_type_is_kept_and_reset_after_each_event():
    stream = b"event: ping\ndata: a\n\ndata: b\n\n"
    assert events(stream) == [Event("ping", "a"), Event("message", "b")]


def test_one_space_after_the_colon_is_dropped_and_no_more():
    assert events(b"data:x\n\ndata:  y\n\n") == [Event("message", "x"), Event("message", " y")]


def test_a_field_without_a_colon_has_an_empty_value():
    assert events(b"data\ndata\n\n") == [Event("message", "\n")]


def test_an_event_without_a_data_line_is_not_dispatched():
    assert events(b"event: x\nid: 3\n\n") == []


def test_an_empty_data_line_is_an_event_with_empty_data():
    """The priming event of a session-based server: an id and an empty data field. The MCP
    client skips it; the parser reports it as the standard says."""
    assert events(b"id: 1\ndata:\n\n") == [Event("message", "")]


def test_a_byte_order_mark_at_the_start_is_skipped():
    assert events(b"\xef\xbb\xbfdata: x\n\n") == [Event("message", "x")]


def test_a_byte_order_mark_later_is_part_of_the_field_name():
    assert events(b"data: a\n\n\xef\xbb\xbfdata: b\n\n") == [Event("message", "a")]


def test_an_unfinished_event_at_the_end_of_the_stream_is_dropped():
    parser = SSEParser(1024)
    assert parser.feed(b"data: complete\n\ndata: cut") == [Event("message", "complete")]


def test_unknown_fields_are_ignored():
    assert events(b"foo: bar\ndata: x\n\n") == [Event("message", "x")]


def test_data_that_is_not_utf8_is_an_error():
    with pytest.raises(SSEError) as error:
        SSEParser(1024).feed(b"data: \xff\xfe\n\n")
    assert str(error.value) == "text that is not UTF-8"


def test_an_event_longer_than_the_limit_is_an_error():
    parser = SSEParser(10)
    with pytest.raises(SSEError) as error:
        parser.feed(b"data: 123456\ndata: 789012\n\n")
    assert str(error.value) == "an event longer than the limit"


def test_a_line_longer_than_the_limit_is_an_error_before_it_ends():
    """A line that never ends must not grow in memory without a bound."""
    parser = SSEParser(10)
    parser.feed(b"data: 1234")
    with pytest.raises(SSEError) as error:
        parser.feed(b"x" * 100)
    assert str(error.value) == "an event longer than the limit"


def test_many_small_comments_do_not_count_towards_the_limit():
    parser = SSEParser(10)
    assert parser.feed(b":" + b"x" * 5 + b"\n") == []
    assert parser.feed(b": keep-alive\n" * 1000 + b"data: ok\n\n") == [Event("message", "ok")]


def test_a_large_event_split_in_many_chunks_is_read_whole():
    data = b"x" * 200_000
    stream = b"data: " + data + b"\n\n"
    parser = SSEParser(300_000)
    found: list[Event] = []
    for start in range(0, len(stream), 997):
        found += parser.feed(stream[start : start + 997])
    assert found == [Event("message", data.decode())]
