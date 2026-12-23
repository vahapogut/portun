"""Build record metadata without inferring authority from raw data (ADR-0114)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

from portun import ast as A
from portun.declarations import Declarations, ExternInfo, RecordInfo
from portun.labels import (
    BOTTOM,
    Confidentiality,
    FieldLabels,
    Integrity,
    Label,
    SourceRef,
    join_all,
)


def direct_record(decls: Declarations, info: ExternInfo) -> RecordInfo | None:
    result = info.returns
    if result and result.name == "private" and result.args:
        result = result.args[0]
    return decls.records.get(result.name) if result else None


def labels_for(
    record: RecordInfo,
    *,
    source: Label | None = None,
    selector: Label = BOTTOM,
    values: Mapping[str, Label] | None = None,
) -> FieldLabels | None:
    """Source authority applies only here, never on access, assignment or construction."""
    if not record.split_integrity and not record.private_fields:
        return None
    private = record.private_fields
    entries = []
    for f in record.fields.values():
        if source is not None:
            label = (
                Label(Integrity.TRUSTED, source.confidentiality, source.provenance)
                if f.trusted
                else source
            )
        else:
            # An extraction shares the model input floor. It cannot gain authority.
            label = values[f.name] if values is not None else BOTTOM
        if f.name in private:
            label = label | Label(confidentiality=Confidentiality.PRIVATE)
        entries.append((f.name, label))
    if source and source.private:
        selector = selector | Label(
            confidentiality=Confidentiality.PRIVATE, provenance=source.provenance
        )
    return FieldLabels(
        record.name,
        tuple(entries),
        private,
        selector,
        record.split_integrity,
    )


def source_fields(
    decls: Declarations, info: ExternInfo, ref: SourceRef
) -> tuple[Label, FieldLabels | None]:
    """Build the declared source label before applying the caller's argument floor."""
    private = decls.type_is_private(info.returns)
    source = Label(
        Integrity.UNTRUSTED if info.source_untrusted else Integrity.TRUSTED,
        Confidentiality.PRIVATE
        if info.source_private or info.returns_private
        else Confidentiality.PUBLIC,
        frozenset({ref}) if info.is_source or private else frozenset(),
    )
    record = direct_record(decls, info)
    if record:
        fields = labels_for(record, source=source)
        if fields:
            return join_all(v for _, v in fields.entries), fields
    if private:
        source = source | Label(confidentiality=Confidentiality.PRIVATE)
    # Keep the whole list unrefined. Only direct iteration can use this
    # template, which never authenticates list size, order or membership.
    result = info.returns
    if result and result.name == "private" and result.args:
        result = result.args[0]
    if result and result.name == "list" and result.args:
        item = decls.records.get(result.args[0].name)
        if item and item.split_integrity:
            source = replace(source, row_control=source.untrusted)
            fields = labels_for(item, source=source)
            if fields:
                return source, replace(fields, template=True)
    return source, None


def private_write(decls: Declarations, place: A.Expr) -> bool:
    """When the path lost field detail, protect any possibly private target.

    A previously published record may get new contents through a nested
    assignment or a mutating method. Its earlier consent cannot cover them.
    """
    while isinstance(place, A.Attribute | A.Subscript):
        if isinstance(place, A.Attribute):
            for record in decls.records.values():
                if place.attr in record.private_fields:
                    return True
        place = place.value
    return False
