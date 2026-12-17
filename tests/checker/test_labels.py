"""The label lattice of SPEC §5: integrity, confidentiality, choice level and provenance."""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from portun.labels import (
    BOTTOM,
    TOP,
    Choice,
    Confidentiality,
    Integrity,
    Label,
    SourceRef,
    combine,
    join_all,
)

INBOX = SourceRef("read_inbox()", "main.portun", 22)
CONTACTS = SourceRef("my_contacts()", "main.portun", 21)

labels = st.builds(
    Label,
    st.sampled_from(list(Integrity)),
    st.sampled_from(list(Confidentiality)),
    st.frozensets(st.sampled_from([INBOX, CONTACTS]), max_size=2),
    st.sampled_from(list(Choice)),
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


# --------------------------------------------------------------------------- choice level
#
# ADR-0067: how many results of ``allowlist.match`` a value may be made of.

NONE, PICKED, DERIVED, ASSEMBLED = Choice.NONE, Choice.PICKED, Choice.DERIVED, Choice.ASSEMBLED


def level(choice: Choice) -> Label:
    return Label(choice=choice)


def test_the_choice_levels_are_ordered_and_join_is_the_maximum():
    assert NONE < PICKED < DERIVED < ASSEMBLED
    assert (level(PICKED) | level(DERIVED)).choice is DERIVED
    assert (level(PICKED) | level(PICKED)).choice is PICKED
    assert not BOTTOM.influenced
    assert level(PICKED).influenced
    assert level(ASSEMBLED).assembled
    assert not level(DERIVED).assembled


def test_the_top_label_is_assembled():
    """What the checker cannot follow fails closed for ``S016`` as well."""
    assert TOP.assembled


def test_a_level_alone_does_not_flow_down():
    assert BOTTOM.flows_to(level(PICKED))
    assert not level(DERIVED).flows_to(level(PICKED))


def test_combining_counts_the_operands_that_depend_on_a_pick():
    assert combine([]) == BOTTOM
    assert combine([BOTTOM, BOTTOM]).choice is NONE
    assert combine([level(PICKED)]).choice is DERIVED
    assert combine([level(PICKED), BOTTOM]).choice is DERIVED
    assert combine([level(DERIVED), BOTTOM]).choice is DERIVED
    assert combine([level(PICKED), level(PICKED)]).choice is ASSEMBLED
    assert combine([level(ASSEMBLED), BOTTOM]).choice is ASSEMBLED


def test_storing_under_a_pick_selects_a_whole_value_or_assembles_a_computed_one():
    pc = level(PICKED)
    assert BOTTOM.stored(pc).choice is PICKED
    assert level(PICKED).stored(pc).choice is PICKED
    assert level(DERIVED).stored(pc).choice is ASSEMBLED
    assert level(ASSEMBLED).stored(pc).choice is ASSEMBLED
    for choice in Choice:  # a pc without a pick changes nothing
        assert level(choice).stored(BOTTOM).choice is choice
        assert level(choice).stored(Label(Integrity.UNTRUSTED)).choice is choice


def test_revealing_only_marks_a_value_that_had_no_level():
    pc = level(DERIVED)
    assert BOTTOM.revealed(pc).choice is PICKED
    assert level(PICKED).revealed(pc).choice is PICKED
    assert level(DERIVED).revealed(pc).choice is DERIVED
    assert level(DERIVED).revealed(BOTTOM).choice is DERIVED
    assert BOTTOM.revealed(BOTTOM) == BOTTOM


def test_pooling_treats_every_pick_as_one_of_several():
    assert BOTTOM.pooled() == BOTTOM
    assert level(PICKED).pooled().choice is ASSEMBLED
    assert level(DERIVED).pooled().choice is ASSEMBLED


def test_the_level_can_be_set_and_removed():
    assert TOP.without_choice().choice is NONE
    assert TOP.without_choice().untrusted
    assert BOTTOM.with_choice(DERIVED).choice is DERIVED
    assert level(DERIVED).without_provenance().choice is DERIVED


@given(labels, labels)
def test_the_three_operations_keep_integrity_confidentiality_and_provenance(a: Label, pc: Label):
    """They are the join for the other parts: the level is all they add."""
    joined = (a | pc).without_choice()
    assert a.stored(pc).without_choice() == joined
    assert a.revealed(pc).without_choice() == joined
    assert combine([a, pc]).without_choice() == joined
    assert a.pooled().without_choice() == a.without_choice()


@given(labels, labels)
def test_revealing_never_gives_more_than_storing(a: Label, pc: Label):
    """The runtime may reveal where the checker stores, never the other way round."""
    assert a.choice <= a.revealed(pc).choice <= a.stored(pc).choice


@given(labels, labels, labels)
def test_the_operations_are_monotone(a: Label, b: Label, pc: Label):
    """A higher input never gives a lower result: what makes a fixed point of the checker an
    upper bound of every run (I8)."""
    higher = a | b
    assert a.stored(pc).flows_to(higher.stored(pc))
    assert pc.flows_to(BOTTOM) or a.stored(pc).flows_to(a.stored(pc | b))
    assert a.revealed(pc).flows_to(higher.revealed(pc))
    assert a.pooled().flows_to(higher.pooled())
    assert combine([a, pc]).flows_to(combine([higher, pc]))


@given(st.lists(labels, max_size=4), labels)
def test_one_more_operand_never_lowers_a_combination(operands: list[Label], extra: Label):
    assert combine(operands).flows_to(combine([*operands, extra]))


@given(st.lists(labels, max_size=3), st.lists(labels, max_size=3))
def test_a_nested_combination_is_never_below_the_flat_one(inner: list[Label], outer: list[Label]):
    """``(a + b) + c`` is at least what ``a``, ``b`` and ``c`` give in one step."""
    assert combine([*inner, *outer]).flows_to(combine([combine(inner), *outer]))


# --------------------------------------------------------------------------- several picks
#
# ADR-0079: the list of ``allowlist.filter`` is several picks as a whole and one per item.

SEVERAL = Choice.SEVERAL


def test_several_is_between_derived_and_assembled_and_is_refused_like_assembled():
    assert DERIVED < SEVERAL < ASSEMBLED
    assert level(SEVERAL).assembled
    assert level(SEVERAL).influenced
    assert (level(SEVERAL) | level(DERIVED)).choice is SEVERAL
    assert (level(SEVERAL) | level(ASSEMBLED)).choice is ASSEMBLED


def test_one_item_of_a_several_list_is_one_pick_and_nothing_else_is_lowered():
    assert level(SEVERAL).one().choice is DERIVED
    assert combine([level(SEVERAL).one()]).choice is DERIVED
    for choice in (NONE, PICKED, DERIVED, ASSEMBLED):
        assert level(choice).one().choice is choice
    private = Label(Integrity.UNTRUSTED, Confidentiality.PRIVATE, choice=SEVERAL).one()
    assert (private.untrusted, private.private) == (True, True)


def test_every_other_operation_on_a_several_list_is_assembled():
    assert combine([level(SEVERAL)]).choice is ASSEMBLED
    assert combine([level(SEVERAL), BOTTOM]).choice is ASSEMBLED
    assert combine([level(SEVERAL).one(), level(PICKED)]).choice is ASSEMBLED
    assert level(SEVERAL).stored(level(PICKED)).choice is ASSEMBLED
    assert level(SEVERAL).stored(BOTTOM).choice is SEVERAL
    assert level(SEVERAL).revealed(level(PICKED)).choice is SEVERAL
    assert level(SEVERAL).pooled().choice is ASSEMBLED
    assert BOTTOM.stored(level(SEVERAL)).choice is PICKED
    assert level(DERIVED).stored(level(SEVERAL)).choice is ASSEMBLED


def test_the_operations_never_give_less_for_a_higher_level():
    """The checker's label is at or above the runtime's, so every operation must keep the
    order: a higher input never gives a lower result (I8)."""
    levels = list(Choice)
    for low in levels:
        for high in levels:
            if low > high:
                continue
            assert level(low).one().choice <= level(high).one().choice
            assert combine([level(low)]).choice <= combine([level(high)]).choice
            for other in levels:
                pc = level(other)
                assert level(low).stored(pc).choice <= level(high).stored(pc).choice
                assert pc.stored(level(low)).choice <= pc.stored(level(high)).choice
                assert level(low).revealed(pc).choice <= level(high).revealed(pc).choice
                assert combine([level(low), pc]).choice <= combine([level(high), pc]).choice
