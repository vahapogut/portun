"""The label lattice of SPEC §5: integrity, confidentiality and provenance."""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from portun.labels import (
    BOTTOM,
    TOP,
    Confidentiality,
    Integrity,
    Label,
    SourceRef,
    join_all,
)

INBOX = SourceRef("read_inbox()", "main.portun", 22)
CONTACTS = SourceRef("my_contacts()", "main.portun", 21)

labels = st.builds(
    Label,
    st.sampled_from(list(Integrity)),
    st.sampled_from(list(Confidentiality)),
    st.frozensets(st.sampled_from([INBOX, CONTACTS]), max_size=2),
)


def test_literals_are_trusted_and_public():
    assert Label(Integrity.TRUSTED, Confidentiality.PUBLIC, frozenset()) == BOTTOM
    assert not BOTTOM.untrusted
    assert not BOTTOM.private


def test_join_takes_the_higher_parts_and_unions_provenance():
    a = Label(Integrity.UNTRUSTED, Confidentiality.PUBLIC, frozenset({INBOX}))
    b = Label(Integrity.TRUSTED, Confidentiality.PRIVATE, frozenset({CONTACTS}))
    assert a | b == Label(
        Integrity.UNTRUSTED, Confidentiality.PRIVATE, frozenset({INBOX, CONTACTS})
    )
    assert a.join(b) == a | b


def test_describe():
    assert BOTTOM.describe() == "trusted, public"
    assert TOP.describe() == "untrusted, private"
    assert Label(Integrity.UNTRUSTED).describe() == "untrusted, public"


def test_join_all_of_nothing_is_bottom():
    assert join_all([]) == BOTTOM


def test_flows_to_ignores_provenance():
    assert Label(Integrity.TRUSTED, provenance=frozenset({INBOX})).flows_to(BOTTOM)
    assert not Label(Integrity.UNTRUSTED).flows_to(BOTTOM)
    assert BOTTOM.flows_to(TOP)


@given(labels, labels)
def test_join_is_commutative(a: Label, b: Label):
    assert a | b == b | a


@given(labels, labels, labels)
def test_join_is_associative(a: Label, b: Label, c: Label):
    assert (a | b) | c == a | (b | c)


@given(labels)
def test_join_is_idempotent_and_bottom_is_neutral(a: Label):
    assert a | a == a
    assert a | BOTTOM == a


@given(labels, labels)
def test_join_is_an_upper_bound(a: Label, b: Label):
    assert a.flows_to(a | b)
    assert b.flows_to(a | b)


@given(labels, labels)
def test_flows_to_matches_join(a: Label, b: Label):
    assert a.flows_to(b) == ((a | b).without_provenance() == b.without_provenance())


@given(labels)
def test_top_absorbs_integrity_and_confidentiality(a: Label):
    joined = a | TOP
    assert joined.untrusted
    assert joined.private
