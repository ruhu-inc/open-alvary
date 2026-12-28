"""Families of relationship (GRF-11): one table the publisher and the reader both follow, each family at a
revision; what may be joined; and no local term mapped that nobody reviewed."""

from datetime import UTC, datetime
from typing import get_args

import pytest
from test_publish import decisions as decisions
from test_publish import rwanda_law

from api.repositories import EDGE_KINDS, EDGE_ORDER
from operations import citations, publish, treatments
from schema.families import DOCUMENTS, FAMILIES, LAWS, OPINIONS, fingerprint, joins
from schema.models import Amendment, Source
from schema.record import RELATIONS, Reference, Relation

# A family that changed keeps its ID, and has the next revision and its new fingerprint.
HELD = {
    "repeals": (1, "0e6dd9dd311051b2"),
    "amends": (1, "ddc266722df5329f"),
    "supersedes": (1, "5e51e267575b7b17"),
    "commences": (1, "d7b3592f9676759d"),
    "made_under": (1, "3f0069093bc4513d"),
    "transposes": (1, "d282bd1a5f0b2a2d"),
    "domesticates": (1, "21b7c75b57ce481e"),
    "implements": (1, "5a05fa4dbb3226a1"),
    "ratifies": (1, "6499aca871f8d2a6"),
    "cites": (1, "7ec7bc44786943a7"),
    "cross_reference": (1, "c4915ae6d6a383eb"),
    "treatment": (1, "4ca1f66bfb5f6f59"),
    "procedure": (1, "086196efc3d93713"),
}


def test_a_family_changes_only_by_a_new_revision():
    assert {f.id: (f.revision, fingerprint(f)) for f in FAMILIES.values()} == HELD


def test_the_table_and_what_records_hold_agree():
    links = {f.id for f in FAMILIES.values() if f.scope == "record"}
    assert links == set(get_args(Amendment.model_fields["kind"].annotation))
    assert set(LAWS) < set(DOCUMENTS) == set(get_args(Source.model_fields["document_type"].annotation))
    # Told from both ends, each once, and every way of telling it has its place in the order.
    assert set(EDGE_KINDS.values()) == set(EDGE_ORDER) and len(EDGE_ORDER) == len(set(EDGE_ORDER))
    for word, kind in (publish.FORWARD | publish.BACKWARD).items():
        assert word in RELATIONS and FAMILIES[kind].scope == "record"
    assert {f.stated_as for f in FAMILIES.values() if f.stated_as} == set(publish.BACKWARD)
    # Findings: the same opinions, two judgments, a stated qualification.
    assert OPINIONS == get_args(citations.OPINIONS)
    families = get_args(treatments.AssertionIn.model_fields["family"].annotation)
    assert set(families) == {f.id for f in FAMILIES.values() if f.scope == "passage"}
    assert all(FAMILIES[f].asserting == FAMILIES[f].concerned == ("judgment",) for f in families)
    assert all("qualification" in FAMILIES[f].review for f in families)


def test_every_family_says_how_it_is_dated_reviewed_and_corrected_and_no_local_term_is_mapped_yet():
    for family in FAMILIES.values():
        assert family.dated and family.review and family.correction and family.editor
        assert family.jurisdictions == {}  # reviewers' work: nothing is mapped by code alone


@pytest.mark.parametrize("stated_by", ["judgment", "act"])
def test_a_judgment_neither_amends_nor_is_repealed_and_the_reason_is_told(decisions, stated_by):
    decision = publish.decide("rw", "Ada Reviewer", 12, [], "", "")

    def item(work, *relations):
        return publish.Approved(work, rwanda_law(relations=relations), ["en"], "Ada", datetime.now(UTC))

    def link(kind, work):
        return Relation(kind=kind, target=Reference(citation=f"Made-up {work}", work_uri=work))

    said = {"judgment": ("judgment", "repeals", "act"), "act": ("act", "repealed_by", "judgment")}[stated_by]
    approved = [
        item(w, *([link(said[1], said[2])] if w == said[0] else [])) for w in ("act", "judgment", "other")
    ]
    approved[2] = item("other", link("cites", "judgment"), link("amends", "act"))
    sources = {a.work: publish.catalogue_entries(a, decision)["source"] for a in approved}
    sources["judgment"] = sources["judgment"].model_copy(update={"document_type": "judgment"})
    links = {(a.source_id, a.kind, a.target_source_id) for a in publish.catalogue_links(approved, sources)}
    assert links == {("other", "cites", "judgment"), ("other", "amends", "act")}
    [withheld] = publish.withheld_relations(approved, sources)
    assert (withheld["work"], withheld["kind"], withheld["other"]) == said
    assert "class judgment" in withheld["reason"]
    # The publishing plan reads the same rule from the inventory, so it never waits for a refused link.
    classes = {work: source.document_type for work, source in sources.items()}
    assert {row for row in publish._stated_links(approved, classes).values()} == {
        (newer, older, kind) for newer, kind, older in links
    }
    assert joins("supersedes", "judgment", "judgment") and not joins("supersedes", "judgment", "act")
    assert joins("treatment", "judgment", "judgment") and not joins("treatment", "act", "judgment")
