"""Publishing approved works as catalogue records: the owner's decision gates it, and a validated
record maps to a catalogue entry without any text (operations.publish)."""

import hashlib
import json
from datetime import UTC, date, datetime, timedelta

import pytest

from api import reader
from operations import publish
from schema.models import RegionalEffect, Source, StatedDate
from schema.record import (
    FAMILIES,
    Absent,
    Body,
    Classification,
    Court,
    Dated,
    DocumentRecord,
    Event,
    Evidence,
    ExecutiveProfile,
    Expression,
    Identity,
    JudgmentProfile,
    LanguageRule,
    LegislationProfile,
    Number,
    Party,
    Person,
    Place,
    Publication,
    Reference,
    RegionalProfile,
    Relation,
    Status,
    Summary,
    TextInfo,
    TreatyParty,
    TreatyProfile,
    Version,
)
from schema.record import Citation as RecordCitation


def answered(work, record) -> frozenset:
    """Everything the approver is asked of a record that withholds something, as answered."""
    return frozenset(item["id"] for item in publish.published_wording(work, record)["asked"])


def rwanda_law(**changes) -> DocumentRecord:
    fields = dict(
        identity=Identity(
            family="legislation",
            type="law",
            work_uri="/akn/rw/act/2024/55",
            title="Law n° 055/2024 on the protection of intellectual property",
            numbers=(Number(scheme="law", value="055/2024", printed="Law n° 055/2024"),),
            year=2024,
            citations=(RecordCitation(kind="official", text="Law n° 055/2024"),),
        ),
        place=Place(code="rw", name="Rwanda", level="national"),
        issued_by=(Body(name="Parliament", kind="legislature", id="parliament"),),
        expressions=(
            Expression(language="rw", authority="authoritative", this_text=True),
            Expression(language="en", authority="official_translation"),
            Expression(language="fr", authority="official_translation"),
        ),
        publications=(
            Publication(
                kind="gazette",
                name="Official Gazette of the Republic of Rwanda",
                url="https://www.minijust.gov.rw/official-gazette",
            ),
        ),
        status=Status(legal="in_force"),
        text=TextInfo(form="gazette_publication", version=Version(label="As published")),
        classification=Classification(hierarchy="primary"),
        profile=LegislationProfile(family="legislation"),
    )
    return DocumentRecord(**(fields | changes))


@pytest.fixture
def decisions(tmp_path, monkeypatch):
    monkeypatch.setattr(publish, "DECISIONS", tmp_path)
    return tmp_path


def test_nothing_is_published_without_a_current_decision_from_a_named_person(decisions):
    with pytest.raises(publish.Refused, match="No catalogue decision"):
        publish.current_decision("rw")
    with pytest.raises(publish.Refused, match="a name, not an email"):
        publish.decide("rw", "owner@example.org", 12, [], "", "")
    first = publish.decide("rw", "Ada Reviewer", 12, ["https://www.minijust.gov.rw/official-gazette"], "", "")
    assert first["revision"] == 1 and first["text"] == "not_included" and "055/2024" in first["legal_note"]
    assert publish.current_decision("rw")["decided_by"] == "Ada Reviewer"
    assert publish.decide("rw", "Ada Reviewer", 12, [], "", "")["revision"] == 2
    with pytest.raises(publish.Refused, match="expired"):
        publish.current_decision("rw", now=datetime.now(UTC) + timedelta(days=400))


def test_a_validated_record_maps_to_a_catalogue_entry_and_never_to_text(decisions):
    decision = publish.decide("rw", "Ada Reviewer", 12, [], "", "")
    item = publish.Approved("rw-law-055-2024", rwanda_law(), ["en", "rw"], "Ada Reviewer", datetime.now(UTC))
    entry = publish.catalogue_entries(item, decision)
    source, rights = entry["source"], entry["rights"]
    assert (
        source.id == "rw-law-055-2024" and source.document_type == "act" and source.legal_status == "current"
    )
    assert source.citation == "Law n° 055/2024" and source.language == "en" and source.year == 2024
    assert source.catalogue_note.startswith("Official texts: Kinyarwanda, English, French.")
    assert (
        entry["authority"].id == "rw-parliament"
        and str(entry["authority"].official_url) == "https://www.parliament.gov.rw/"
    )
    assert (
        rights.metadata_public and rights.approved_content_hashes == [] and rights.reviewer == "Ada Reviewer"
    )
    assert rights.expires_at == datetime.fromisoformat(decision["expires_at"])
    without_link = publish.Approved("rw-x", rwanda_law(publications=()), ["rw"], "A", datetime.now(UTC))
    with pytest.raises(publish.Refused, match="no official publication link"):
        publish.catalogue_entries(without_link, decision)


def test_each_family_has_its_catalogue_document_type(decisions):
    # Every family named is one a record has: a misspelt one would catalogue its records as "other".
    assert set(publish.DOCUMENT_TYPES) <= set(FAMILIES)
    decision = publish.decide("rw", "Ada Reviewer", 12, [], "", "")
    order = rwanda_law(
        identity=Identity(
            family="executive_instrument", type="presidential_order", work_uri="/akn/rw/act/2026/9",
            title="Example Presidential Order n° 009/01",
        ),
        profile=ExecutiveProfile(family="executive_instrument", authority=Body(name="President", kind="head_of_state")),
    )  # fmt: skip
    item = publish.Approved("rw-example-order", order, ["rw"], "Ada Reviewer", datetime.now(UTC))
    assert publish.catalogue_entries(item, decision)["source"].document_type == "regulation"


@pytest.mark.parametrize(
    "family, kind, document_type",
    [
        # Nigeria's instruments: regulations, orders, rules and practice directions are subsidiary legislation;
        # guidelines and circulars direct without legislating (2026-11-06).
        ("subsidiary_legislation", "regulations", "regulation"),
        ("subsidiary_legislation", "order", "regulation"),
        ("subsidiary_legislation", "rules", "regulation"),
        ("subsidiary_legislation", "practice_direction", "regulation"),
        ("soft_law", "guideline", "guidance"),
        ("executive_instrument", "circular", "guidance"),
        ("executive_instrument", "presidential_order", "regulation"),
        # A treaty is a treaty, no longer "other" (2026-11-06).
        ("treaty", "agreement", "treaty"),
        ("treaty", "convention", "treaty"),
        ("regional_instrument", "directive", "other"),
    ],
)
def test_each_kind_has_the_document_type_a_text_decision_names(family, kind, document_type):
    assert publish.document_type(family, kind) == document_type
    assert document_type in publish.TEXT_TYPES


def test_a_text_decision_can_name_treaties_and_guidance(decisions):
    types = ["regulation", "guidance", "treaty"]
    decision = publish.decide_text("rw", "Ada Reviewer", 12, EVIDENCE, **(TEXT_DECISION | {"types": types}))
    assert decision["document_types"] == ["guidance", "regulation", "treaty"]


def test_every_form_a_work_is_cited_by_becomes_an_alias(decisions):
    decision = publish.decide("rw", "Ada Reviewer", 12, [], "", "")
    identity = rwanda_law().identity.model_copy(
        update={
            "citations": (
                RecordCitation(kind="official", text="Law n° 055/2024"),
                RecordCitation(kind="popular", text="IP Law 2024"),
                RecordCitation(kind="other", text="LAW N° 055/2024"),  # the same form, written apart
            ),
            "alternative_titles": ("Intellectual Property Law",),
        }
    )
    item = publish.Approved("rw-law-055-2024", rwanda_law(identity=identity), ["en"], "A", datetime.now(UTC))
    found = publish.catalogue_entries(item, decision)["citations"]
    assert [(c.id, c.value) for c in found] == [
        ("citation-rw-law-055-2024", "Law n° 055/2024"),  # the ID the first alias always had
        ("citation-rw-law-055-2024-ip-law-2024", "IP Law 2024"),
        ("citation-rw-law-055-2024-intellectual-property-law", "Intellectual Property Law"),
    ]


def test_reviewed_links_between_published_works_become_checked_catalogue_links(decisions):
    decision = publish.decide("rw", "Ada Reviewer", 12, [], "", "")

    def item(work, *relations):
        return publish.Approved(
            work, rwanda_law(relations=relations), ["en"], "Ada Reviewer", datetime.now(UTC)
        )

    def link(kind, work):
        return Relation(kind=kind, target=Reference(citation=f"Law of {work}", work_uri=work))

    approved = [
        item(
            "rw-law-055-2024", link("repeals", "rw-law-31-2009"), link("made_under", "rw-law-not-published")
        ),
        item("rw-law-31-2009", link("repealed_by", "rw-law-055-2024"), link("amended_by", "rw-law-5-2015")),
        item("rw-law-5-2015", link("cites", "rw-law-31-2009")),
    ]
    sources = {a.work: publish.catalogue_entries(a, decision)["source"] for a in approved}
    links = publish.catalogue_links(approved, sources)
    assert [(a.source_id, a.kind, a.target_source_id, a.verified) for a in links] == [
        ("rw-law-055-2024", "repeals", "rw-law-31-2009", True),  # said by both: one link
        ("rw-law-5-2015", "amends", "rw-law-31-2009", True),
        ("rw-law-5-2015", "cites", "rw-law-31-2009", True),
    ]
    assert all(str(a.evidence_url) == "https://www.minijust.gov.rw/official-gazette" for a in links)


def test_links_between_works_with_long_ids_have_ids_the_catalogue_takes(decisions):
    decision = publish.decide("rw", "Ada Reviewer", 12, [], "", "")
    long = "ng-circular-" + "a-fictional-circular-with-a-very-long-name-" * 3
    works = [long[:113], long[:112] + "x", long[:112] + "y"]

    def item(work, *targets):
        relations = [
            Relation(kind="amends", target=Reference(citation="A circular", work_uri=target))
            for target in targets
        ]
        return publish.Approved(
            work, rwanda_law(relations=relations), ["en"], "Ada Reviewer", datetime.now(UTC)
        )

    approved = [item(works[0], works[1], works[2]), item(works[1]), item(works[2])]
    sources = {a.work: publish.catalogue_entries(a, decision)["source"] for a in approved}
    links = publish.catalogue_links(approved, sources)
    assert {(a.source_id, a.target_source_id) for a in links} == {(works[0], works[1]), (works[0], works[2])}
    assert len({a.id for a in links}) == 2 and all(len(a.id) == 160 for a in links)
    assert links == publish.catalogue_links(approved, sources)
    # A link whose ID fits keeps the one it has always had.
    assert publish._link_name("rw-law-1", "amends", "rw-law-2") == "link-rw-law-1-amends-rw-law-2"


def example_law(**changes) -> DocumentRecord:
    """A fictional law, to carry details no real one is said to have."""
    identity = Identity(
        family="legislation", type="law", work_uri="/akn/rw/act/2026/9", title="Example Law n° 009/2026"
    )
    return rwanda_law(identity=identity, **changes)


def test_each_versions_recorded_authority_and_the_language_rule_reach_the_catalogue(decisions):
    decision = publish.decide("rw", "Ada Reviewer", 12, [], "", "")
    stated = Evidence(
        source="document", page=2, quote="This Law was drafted in English and adopted in Ikinyarwanda."
    )
    record = example_law(
        expressions=(
            Expression(language="rw", authority="authoritative", authority_evidence=stated, this_text=True),
            Expression(language="en", authority="official_translation"),
            Expression(language="fr"),  # nothing states it: unknown
        ),
        language_rule=LanguageRule(
            rule="Where the versions differ, the Kinyarwanda version prevails.",
            prevails="rw",
            provision="Article 9",
            evidence=stated,
        ),
    )

    def source(record):
        item = publish.Approved("rw-example-law", record, ["rw"], "Ada Reviewer", datetime.now(UTC))
        return publish.catalogue_entries(item, decision)["source"]

    entry = source(record)
    assert [(e.language, e.authority) for e in entry.editions] == [
        ("rw", "authoritative"),
        ("en", "official_translation"),
    ]  # French is left out: the catalogue answers it as unknown
    assert entry.editions[0].evidence.page == 2 and entry.editions[1].evidence is None
    rule = entry.language_rule
    assert (rule.status, rule.prevails, rule.provision, rule.evidence.quote) == (
        "stated",
        "rw",
        "Article 9",
        stated.quote,
    )
    assert Source.model_validate(entry.model_dump(mode="json")) == entry
    # A copy that states no rule, a rule not yet known, and a record that states nothing.
    no_rule = source(example_law(absent={"language_rule": Absent(reason="not_in_source")}))
    assert no_rule.language_rule.status == "not_stated" and no_rule.language_rule.rule is None
    assert source(example_law(absent={"language_rule": Absent(reason="unknown")})).language_rule is None
    silent = source(example_law(expressions=(Expression(language="rw", this_text=True),)))
    assert silent.editions == [] and silent.language_rule is None
    # Not recorded, neither is in the row: rows stored before them read the same (DAT-08).
    assert not {"editions", "language_rule"} & set(silent.model_dump(mode="json"))


def test_reviewed_vocabulary_links_are_published_from_either_end_and_judicial_ones_reported(decisions):
    decision = publish.decide("ng", "Ada Reviewer", 12, [], "", "")

    def item(work, *relations):
        return publish.Approved(
            work, rwanda_law(relations=relations), ["en"], "Ada Reviewer", datetime.now(UTC)
        )

    def link(kind, work):
        return Relation(kind=kind, target=Reference(citation=f"Instrument {work}", work_uri=work))

    approved = [
        item("ng-act", link("transposes", "dir"), link("ratifies", "treaty"), link("cites", "order")),
        item("dir", link("implemented_by", "order")),
        item("treaty", link("domesticated_by", "ng-act")),
        item("order", link("commences", "ng-act"), link("overrules", "dir"), link("related", "treaty")),
        item("judgment", link("follows", "judgment-2"), link("appeal_from", "order")),
    ]
    sources = {a.work: publish.catalogue_entries(a, decision)["source"] for a in approved}
    links = publish.catalogue_links(approved, sources)
    assert [(a.source_id, a.kind, a.target_source_id) for a in links] == [
        ("ng-act", "cites", "order"),
        ("ng-act", "domesticates", "treaty"),  # stated by the treaty's record
        ("ng-act", "ratifies", "treaty"),
        ("ng-act", "transposes", "dir"),
        ("order", "commences", "ng-act"),
        ("order", "implements", "dir"),
    ]
    # Judicial treatment comes from a judgment's reviewed citations, never from its details, and appeal
    # history waits for its own review; nothing a record says is dropped unreported.
    withheld = {
        (w["work"], w["kind"], w["other"]): w["reason"] for w in publish.withheld_relations(approved, sources)
    }
    assert set(withheld) == {
        ("order", "overrules", "dir"),
        ("order", "related", "treaty"),
        ("judgment", "follows", "judgment-2"),
        ("judgment", "appeal_from", "order"),
    }
    assert "reviewed citation" in withheld[("order", "overrules", "dir")]
    assert "operations.treatments" in withheld[("judgment", "follows", "judgment-2")]
    assert "appeal history" in withheld[("judgment", "appeal_from", "order")]
    assert withheld[("order", "related", "treaty")] == publish.NOT_PUBLISHED


def regional_record(family, type_, place, uri, profile, events=()) -> DocumentRecord:
    """A fictional instrument of a regional body, to carry a legal effect or a party list."""
    return rwanda_law(
        identity=Identity(family=family, type=type_, work_uri=uri, title="Example instrument"),
        place=Place(code=place, name=place, level="regional"),
        events=events,
        classification=Classification(hierarchy="regional"),
        profile=profile,
    )


def test_a_regional_instruments_effect_and_a_treatys_parties_reach_the_catalogue(decisions):
    decision = publish.decide("rw", "Ada Reviewer", 12, [], "", "")

    def source(work, record):
        item = publish.Approved(work, record, ["en"], "Ada Reviewer", datetime.now(UTC))
        return publish.catalogue_entries(item, decision)["source"]

    directive = regional_record(
        "regional_instrument", "directive", "aa-ecowas", "/akn/aa-ecowas/act/directive/2008/1",
        RegionalProfile(
            family="regional_instrument", organ=Body(name="Council of Ministers", kind="regional_body"),
            legal_effect="requires_transposition", member_states=("sn", "ml"),
            transposition_deadline=date(2010, 12, 31),
        ),
    )  # fmt: skip
    found = source("ecowas-directive", directive)
    assert found.jurisdiction_id == "aa-ecowas" and found.treaty is None
    assert found.regional == RegionalEffect(
        organ="Council of Ministers", legal_effect="requires_transposition", member_states=["sn", "ml"],
        transposition_deadline=date(2010, 12, 31),
    )  # fmt: skip
    treaty = regional_record(
        "treaty", "charter", "aa-au", "/akn/aa-au/act/charter/2003/1",
        TreatyProfile(
            family="treaty", adopted_by=Body(name="Assembly of the Union", kind="international_organisation"),
            depositary="AU Commission", authentic_languages=("en", "fr"),
            parties=(
                TreatyParty(party="Kenya", place="ke", signed=Dated(value=date(2003, 1, 1)),
                            ratified=Dated(value=date(2005, 3, 1)), reservations="Article 4"),
                TreatyParty(party="Mali", place="ml", ratified=Dated(value=date(2004, 1, 1)),
                            denounced=Dated(value=date(2024, 1, 1), printed="1er janvier 2024")),
            ),
            parties_complete_as_of=date(2026, 6, 1),
            parties_complete_evidence=Evidence(source="external", url="https://www.example.org/status-list.pdf"),
        ),
        events=(Event(kind="entered_into_force", when=Dated(value=date(2005, 1, 1))),),
    )  # fmt: skip
    status = source("au-charter", treaty).treaty
    assert status.adopted_by == "Assembly of the Union" and status.depositary == "AU Commission"
    assert status.entered_into_force == StatedDate(value=date(2005, 1, 1))
    assert [(p.place, p.ratified.value, p.reservations) for p in status.parties] == [
        ("ke", date(2005, 3, 1), "Article 4"), ("ml", date(2004, 1, 1), None),
    ]  # fmt: skip
    assert status.parties[1].denounced == StatedDate(value=date(2024, 1, 1), printed="1er janvier 2024")
    assert status.parties_complete_as_of == date(2026, 6, 1)
    assert str(status.parties_complete_evidence.url) == "https://www.example.org/status-list.pdf"
    assert Source.model_validate(source("au-charter", treaty).model_dump(mode="json")).treaty == status
    # Two different entry-into-force dates for the whole treaty: none is chosen.
    later = Event(kind="entered_into_force", when=Dated(value=date(2006, 1, 1)))
    assert (
        source(
            "au-charter", treaty.model_copy(update={"events": (*treaty.events, later)})
        ).treaty.entered_into_force
        is None
    )
    # A party list not recorded as complete: neither field is in the row (DAT-08).
    open_list = treaty.model_copy(
        update={"profile": treaty.profile.model_copy(update={"parties_complete_as_of": None,
                                                             "parties_complete_evidence": None})}
    )  # fmt: skip
    written = source("au-charter", open_list).model_dump(mode="json")["treaty"]
    assert not {"parties_complete_as_of", "parties_complete_evidence"} & set(written)
    # Any other record's row is unchanged: neither field is written (DAT-08).
    law = source("rw-example-law", example_law())
    assert law.regional is None and law.treaty is None
    assert not {"regional", "treaty"} & set(law.model_dump(mode="json"))


def test_what_the_reviewer_confirmed_of_how_a_law_was_made_reaches_its_record(decisions):
    decision = publish.decide("rw", "Ada Reviewer", 12, [], "", "")

    def details(record):
        item = publish.Approved("rw-example-law", record, ["rw"], "Ada Reviewer", datetime.now(UTC))
        source = publish.catalogue_entries(item, decision)["source"]
        assert Source.model_validate(source.model_dump(mode="json")) == source
        return source.details

    found = details(
        example_law(
            events=(
                Event(
                    kind="promulgated",
                    when=Dated(value=date(2026, 5, 2)),
                    step="promulgated",
                    person=Person(name="An Invented Signatory", office="President of the Republic"),
                ),
                Event(kind="adopted", when=Dated(value=date(2026, 4, 1)), step="adopted:deputies"),
                Event(kind="amended", when=Dated(value=date(2027, 1, 1), precision="year")),
            ),
            absent={
                "step:adopted:senate": Absent(reason="not_applicable"),
                "step:published": Absent(reason="not_in_source"),
                "step:commenced": Absent(reason="unknown"),
                "event:commenced": Absent(reason="unknown"),
                "identity.numbers": Absent(reason="not_in_source"),
                "identity.full_title": Absent(reason="unknown"),
            },
        )
    )
    # The jurisdiction's own order and names, whatever order the record gives; a step that does not apply,
    # or that nobody accounted for, is not mentioned, and one step is never said twice.
    assert [(s.name, s.date.value.isoformat() if s.date else s.absent) for s in found.steps] == [
        ("Adopted by the Chamber of Deputies", "2026-04-01"),
        ("Promulgated by the President of the Republic", "2026-05-02"),
        ("Published in the Official Gazette", "not_in_source"),
        ("Commencement", "unknown"),
        ("Amended", "2027-01-01"),
    ]
    assert found.steps[1].signed_by.name == "An Invented Signatory"
    assert found.steps[-1].date.precision == "year"
    assert found.not_stated == ["number"] and found.number is None and found.court is None
    # Details name what was printed, and leave out what was not recorded.
    row = details(rwanda_law()).model_dump(mode="json")
    assert row["number"] == "Law n° 055/2024"
    assert not {"steps", "bill", "court", "judges", "not_stated"} & set(row)


def test_a_judgments_court_and_parties_are_told_unless_any_name_is_withheld(decisions):
    decision = publish.decide("rw", "Ada Reviewer", 12, [], "", "")

    def source(record):
        confirmed = frozenset({publish.wording_hash("rw-case", record)})
        item = publish.Approved(
            "rw-case", record, ["en"], "A", datetime.now(UTC), confirmed, cleared=answered("rw-case", record)
        )
        return publish.catalogue_entries(item, decision)["source"]

    told = source(named_judgment()).details
    assert (told.court.name, told.court.seat) == ("High Court", "Kigali")
    assert [(p.name, p.role) for p in told.case_parties] == [
        ("Ada Bello", "appellant"),
        ("Example Services Limited", "respondent"),
    ]
    # Not even the court or the other party: together they may tell whose case it is.
    withheld = source(named_judgment(True))
    assert withheld.details is None and "details" not in withheld.model_dump(mode="json")
    # Nor where the record says names are withheld and no party is marked.
    record = named_judgment()
    marked = record.model_copy(
        update={"profile": record.profile.model_copy(update={"anonymisation": "partial"})}
    )
    assert publish.record_details(marked) is None
    # Nor where only a party is marked, or a detail is accounted for as withheld.
    parties = (record.profile.parties[0].model_copy(update={"anonymised": True}), record.profile.parties[1])
    one = record.model_copy(update={"profile": record.profile.model_copy(update={"parties": parties})})
    assert publish.record_details(one) is None
    held = record.model_copy(update={"absent": {"profile.case_numbers": Absent(reason="withheld")}})
    assert publish.record_details(held) is None


# --- texts (TXP-07) ----------------------------------------------------------------------------------

TEXT_DECISION = dict(
    types=["act"],
    rights_holder="Federal Republic of Nigeria",
    licence="Not eligible for copyright (Copyright Act 2022, s. 3(b))",
    licence_url=None,
    attribution=None,
    database_rights="",
    basis="Official legislative texts are not eligible for copyright in Nigeria.",
    privacy_checked=True,
)
EVIDENCE = ["https://www.copyright.gov.ng/copyright-act-2022"]


def test_no_text_is_published_without_a_complete_current_text_decision(decisions):
    with pytest.raises(publish.Refused, match="No text decision"):
        publish.current_text_decision("ng")
    with pytest.raises(publish.Refused, match="a name, not an email"):
        publish.decide_text("ng", "owner@example.org", 12, EVIDENCE, **TEXT_DECISION)
    with pytest.raises(publish.Refused, match="--evidence"):
        publish.decide_text("ng", "Ada Reviewer", 12, [], **TEXT_DECISION)
    with pytest.raises(publish.Refused, match="personal data"):
        publish.decide_text(
            "ng", "Ada Reviewer", 12, EVIDENCE, **(TEXT_DECISION | {"privacy_checked": False})
        )
    with pytest.raises(publish.Refused, match="kinds of document"):
        publish.decide_text("ng", "Ada Reviewer", 12, EVIDENCE, **(TEXT_DECISION | {"types": ["novel"]}))
    decision = publish.decide_text("ng", "Ada Reviewer", 12, EVIDENCE, **TEXT_DECISION)
    assert decision["operation"] == "publish_full_text" and decision["document_types"] == ["act"]
    assert publish.current_text_decision("ng")["decided_by"] == "Ada Reviewer"
    with pytest.raises(publish.Refused, match="expired"):
        publish.current_text_decision("ng", now=datetime.now(UTC) + timedelta(days=400))


def test_a_decision_with_placeholders_is_refused_when_recorded_and_when_read(decisions):
    with pytest.raises(publish.Refused, match="placeholder"):
        publish.decide_text("ng", "Your Full Name", 12, EVIDENCE, **TEXT_DECISION)
    for link in ("https://LINK-TO-THE-COPYRIGHT-ACT", "https://example.org/act", "http://www.gov.ng/act"):
        with pytest.raises(publish.Refused, match="real https address"):
            publish.decide_text("ng", "Ada Reviewer", 12, [link], **TEXT_DECISION)
    with pytest.raises(publish.Refused, match="--licence"):
        publish.decide_text("ng", "Ada Reviewer", 12, EVIDENCE, **(TEXT_DECISION | {"licence": "<licence>"}))
    with pytest.raises(publish.Refused, match="placeholder"):
        publish.decide("ng", "Full Name", 12, [], "", "")
    # A decision written before these checks, or edited by hand, is refused when publishing reads it.
    publish.decide_text("ng", "Ada Reviewer", 12, EVIDENCE, **TEXT_DECISION)
    path = publish.text_decision_path("ng")
    path.write_text(path.read_text().replace("Ada Reviewer", "Your Full Name"))
    with pytest.raises(publish.Refused, match="not a usable decision"):
        publish.current_text_decision("ng")


def catalogue_with_record(store):
    from schema.models import Authority, Corpus, Jurisdiction, Language, RightsRecord, Source

    store.save(
        Corpus(
            jurisdictions=[Jurisdiction(id="ng", name="Nigeria", country_code="NG", languages=["en"])],
            authorities=[
                Authority(
                    id="ng-nass",
                    jurisdiction_id="ng",
                    name="National Assembly",
                    kind="legislature",
                    official_url="https://nass.gov.ng/",
                )
            ],
            languages=[Language(id="en", name="English", tag="en")],
            sources=[
                Source(
                    id="ng-example-act-2023",
                    jurisdiction_id="ng",
                    authority_id="ng-nass",
                    title="Example Act, 2023",
                    document_type="act",
                    canonical_url="https://example.org/example-act.pdf",
                    citation="Example Act, 2023",
                    catalogue_note="Text not republished.",
                )
            ],
            rights=[
                RightsRecord(
                    id="rights-ng-example-act-2023",
                    source_id="ng-example-act-2023",
                    metadata_public=True,
                    metadata_basis="Independently authored catalogue entry",
                    reviewer="Ada Reviewer",
                    reviewed_at=datetime.now(UTC) - timedelta(days=1),
                )
            ],
        )
    )


def approved_text(words="The Fund shall lend to students.", raw="7" * 64, after=()):
    from workbench import publication

    pages = [
        {
            "page": 1,
            "units": [
                {"kind": "heading", "text": "EXAMPLE ACT, 2023"},
                {"kind": "paragraph", "text": "Arrangement of Sections"},
                {"kind": "list_item", "marker": "1.", "text": "Loans"},
                {"kind": "paragraph", "text": "ENACTED by the National Assembly —"},
                {"kind": "paragraph", "text": f"1. (1) {words}", "notes": ["Loans"]},
                {"kind": "paragraph", "text": "(2) Repayment starts after study."},
                *after,
            ],
        }
    ]
    built = publication.build({"id": "ng-example-act-2023", "jurisdiction": "ng", "type": "act"}, pages)
    return publish.ApprovedText(
        document_id="ng-example-act-2023",
        work="ng-example-act-2023",
        language="en",
        document_type="act",
        text=built,
        approver="Ada Reviewer",
        approved_at=datetime.now(UTC) - timedelta(minutes=5),
        provenance={
            "url": "https://example.org/example-act.pdf",
            "retrieved_at": "2026-10-09T06:41:17+00:00",
            "sha256": raw,
        },
    )


def test_an_approved_text_is_published_with_its_structure_rights_and_lineage(decisions, store):
    from rights.policy import decide, public_corpus

    catalogue_with_record(store)
    decision = publish.decide_text("ng", "Ada Reviewer", 12, EVIDENCE, **TEXT_DECISION)
    first = publish.publish_texts(store, "ng", publish.Texts(approved=[approved_text()]), decision)
    assert [entry["document"] for entry in first["published"]] == ["ng-example-act-2023"]
    corpus = store.load()
    (version,) = corpus.versions
    assert version.serialization_profile == "oa-text-1/workbench-units-1" and version.prior_version_id is None
    assert version.raw_hash == "7" * 64 and version.content_verifier == "Ada Reviewer"
    rights = corpus.rights[0]
    assert decide(rights, version).full_text and rights.approved_content_hashes == [version.content_hash]
    assert public_corpus(corpus).versions == [version]
    nodes = {n.locator: n for n in corpus.structure}
    section = nodes["sec_1"]
    assert (section.label, section.heading, section.page) == ("1.", "Loans", 1)
    raw = version.canonical_text.encode()
    assert raw[nodes["sec_1__subsec_2"].start_byte : nodes["sec_1__subsec_2"].end_byte].startswith(b"(2)")
    assert nodes["contents__entry_1"].target_node_id == section.id
    assert corpus.sources[0].catalogue_note.startswith(publish.TEXT_NOTE)
    # Nothing new: the same bytes and structure are left as they are.
    again = publish.publish_texts(store, "ng", publish.Texts(approved=[approved_text()]), decision)
    assert again["unchanged"] == ["ng-example-act-2023"] and len(store.load().versions) == 1
    # A correction from the same original file is a new version naming the one it corrects.
    publish.publish_texts(store, "ng", publish.Texts(approved=[approved_text("The Fund lends.")]), decision)
    corrected = next(v for v in store.load().versions if v.id != version.id)
    assert corrected.prior_version_id == version.id and corrected.raw_hash == version.raw_hash
    # It replaces the reading it corrects; what is released no longer names that one.
    assert [(v.id, v.prior_version_id) for v in public_corpus(store.load()).versions] == [
        (corrected.id, None)
    ]
    # A revoked approval withdraws the work's reviewed texts.
    texts = publish.Texts(bound={("ng-example-act-2023", "en"): [publish.Bound(why="revoked")]})
    revoked = publish.publish_texts(store, "ng", texts, decision)
    assert revoked["withdrawn"] == ["ng-example-act-2023 (en)"]
    corpus = store.load()
    assert corpus.rights[0].approved_content_hashes == [] and public_corpus(corpus).versions == []


def test_a_label_or_heading_with_spaces_at_its_ends_is_still_the_same_text(decisions, store):
    # A stored node's strings are stripped (schema.models.Model). Compared unstripped, the Nigeria Tax Act's
    # spaced table heading and the Constitution's "oath " label made every run publish another copy, and the
    # page opened an older one (10 December 2026).
    catalogue_with_record(store)
    decision = publish.decide_text("ng", "Ada Reviewer", 12, EVIDENCE, **TEXT_DECISION)

    def spaced():
        item = approved_text()
        node = next(n for n in item.text.structure.nodes if n.locator == "sec_1")
        node.label, node.heading = " 1. ", "Loans "
        return item

    publish.publish_texts(store, "ng", publish.Texts(approved=[spaced()]), decision)
    again = publish.publish_texts(store, "ng", publish.Texts(approved=[spaced()]), decision)
    assert again["unchanged"] == ["ng-example-act-2023"] and len(store.load().versions) == 1


@pytest.mark.parametrize("change", ["target", "parent", "first page", "last page"])
def test_a_correction_to_the_structure_alone_reaches_readers_once(decisions, store, change):
    # Review of 2026-12-17, finding 4.3: the words, locators and spans were the same, so the version already
    # published was taken for the corrected one, though the approval bound the correction.
    from api.reader import reader_text
    from rights.policy import public_corpus

    catalogue_with_record(store)
    decision = publish.decide_text("ng", "Ada Reviewer", 12, EVIDENCE, **TEXT_DECISION)

    def corrected():
        item = approved_text()
        nodes = {n.locator: n for n in item.text.structure.nodes}
        if change == "target":
            nodes["contents__entry_1"].target = "sec_1__subsec_2"
        elif change == "parent":
            nodes["sec_1__subsec_2"].parent, nodes["sec_1__subsec_2"].order = nodes["document"], 99
        elif change == "first page":
            nodes["document"].page_end = nodes["sec_1"].page_start = nodes["sec_1"].page_end = 2
        else:
            nodes["document"].page_end = nodes["sec_1"].page_end = 2
        return item

    def run(item):
        return publish.publish_texts(store, "ng", publish.Texts(approved=[item]), decision)

    run(approved_text())
    (first,) = store.load().versions
    assert approved_text().text.structure_sha256 != corrected().text.structure_sha256
    assert [entry["document"] for entry in run(corrected())["published"]] == ["ng-example-act-2023"]
    second = next(v for v in store.load().versions if v.id != first.id)
    assert second.prior_version_id == first.id and second.content_hash == first.content_hash
    opened = reader_text(public_corpus(store.load()).versions, "en")[0]
    assert opened.id == second.id  # the corrected one is what the record page opens
    # Read back from the store it is the same text, so no further run publishes another copy.
    for _ in range(2):
        assert run(corrected())["unchanged"] == ["ng-example-act-2023"]
    assert len(store.load().versions) == 2
    # The correction undone: the first version was replaced, so the text is published again, once.
    assert len(run(approved_text())["published"]) == 1
    assert run(approved_text())["unchanged"] == ["ng-example-act-2023"]
    versions = store.load().versions
    assert len(versions) == 3
    assert [v.prior_version_id for v in versions if v.id not in (first.id, second.id)] == [second.id]


def node(item, locator):
    return next(n for n in item.text.structure.nodes if n.locator == locator)


def on_page(item, page):
    for n in item.text.structure.nodes:
        n.page_start, n.page_end = page, page
    return item


def target_opened(store):
    """What the first contents entry points to in the text the record page opens."""
    from api.reader import reader_text
    from rights.policy import public_corpus

    version = reader_text(public_corpus(store.load()).versions, "en")[0]
    rows = {n.id: n for n in store.load().structure if n.version_id == version.id}
    entry = next(n for n in rows.values() if n.locator == "contents__entry_1")
    return rows[entry.target_node_id].locator


@pytest.fixture
def files(decisions, store):
    """Runs of one law's approved files: run(a, b) publishes them and says how many versions it added.
    An approval's time is the hour given to ``file``."""
    from dataclasses import replace

    catalogue_with_record(store)
    decision = publish.decide_text("ng", "Ada Reviewer", 12, EVIDENCE, **TEXT_DECISION)

    def file(name="ng-example-act-2023", hour=8, target=None, **given):
        item = replace(
            approved_text(**given), document_id=name, approved_at=datetime(2026, 12, 11, hour, tzinfo=UTC)
        )
        if target:
            node(item, "contents__entry_1").target = target
        return item

    def run(*items, texts=None):
        report = publish.publish_texts(store, "ng", texts or publish.Texts(approved=list(items)), decision)
        run.report = report
        return len(report["published"])

    return file, run


def test_two_files_that_differ_in_their_pages_are_one_text_and_a_page_corrected_is_published(files, store):
    file, run = files
    first, other = file(), on_page(file("ng-gazette", raw="8" * 64, hour=9), 7)
    assert [run(first, other), run(other, first), run(first, other)] == [1, 0, 0]
    assert run.report["unchanged"] and not run.report["skipped"]
    assert {n.page for n in store.load().structure} == {7}
    # Approving the other file again changes nothing; a page corrected in the file published does.
    assert run(file(hour=10), other) == 0
    corrected = on_page(file("ng-gazette", raw="8" * 64, hour=11), 8)
    assert [run(first, corrected), run(corrected, first)] == [1, 0]
    # Once its approval is withdrawn, the text is the other file's, with that file's pages and address.
    assert [run(first), run(first)] == [1, 0]
    from api.reader import reader_text
    from rights.policy import public_corpus

    assert reader_text(public_corpus(store.load()).versions, "en")[0].raw_hash == first.provenance["sha256"]


def test_of_two_files_that_read_a_text_differently_the_one_approved_last_is_published(files, store):
    # Holding both until a person chose left approved laws unpublished, or a withdrawn file public.
    file, run = files
    assert run(file()) == 1
    corrected = file("ng-gazette", raw="8" * 64, hour=10, target="sec_1__subsec_2")
    assert [run(file(), corrected), run(corrected, file())] == [1, 0]
    assert target_opened(store) == "sec_1__subsec_2" and not run.report["skipped"]
    assert list(run.report["files_disagree"]) == ["ng-example-act-2023"]  # said, for a person to settle
    assert "ng-gazette" in run.report["files_disagree"]["ng-example-act-2023"]
    both = file(hour=11, target="sec_1__subsec_2")
    assert run(both, corrected) == 0 and not run.report["files_disagree"]


def test_two_files_one_with_a_marked_cell_do_not_replace_each_other_for_ever(files, store):
    # The same bytes under two serialization profiles: four unchanged runs made eight versions.
    file, run = files
    plain = file(after=[CERTIFIED, CERTIFICATE])
    marked = file(
        "ng-gazette",
        raw="8" * 64,
        hour=9,
        after=[CERTIFIED, {**CERTIFICATE, "cell_states": {"1,1": "unsupported"}}],
    )
    assert plain.text.text_sha256 == marked.text.text_sha256
    assert plain.text.profile_id != marked.text.profile_id
    assert [run(plain, marked), run(marked, plain), run(plain, marked)] == [1, 0, 0]
    assert not run.report["skipped"] and list(run.report["files_disagree"]) == ["ng-example-act-2023"]
    # Its approval withdrawn, the file published is the one still approved: never the one withdrawn.
    assert [run(plain), run(plain)] == [1, 0]


def test_a_file_that_cannot_be_published_does_not_stand_in_the_way_of_one_that_can(files, store):
    from dataclasses import replace

    file, run = files
    other_type = replace(file("ng-gazette", hour=10, target="sec_1__subsec_2"), document_type="judgment")
    assert run(file(), other_type) == 1 and target_opened(store) == "sec_1"
    assert "does not cover" in run.report["skipped"]["ng-gazette"]


def annex_of(item, **given):
    from dataclasses import replace

    return replace(item, component_role="annex", **{"component_key": "annex-1", **given})


def test_an_annex_never_decides_what_is_opened_as_the_main_text(files, store):
    # The annex keeps the words the main text had public, and they were opened as the main text again.
    from dataclasses import replace

    file, run = files
    first, second = file(), file(hour=9, words="The Fund may lend.")
    past = {first.text.text_sha256, second.text.text_sha256}
    assert run(replace(first, past=past)) == 1 and run(replace(second, past=past)) == 1
    annex = annex_of(file("ng-annex", raw="8" * 64, hour=10, words="The Fund may lend."))
    back = replace(file(hour=11), past=past)
    assert [run(back, annex), run(annex, back)] == [2, 0]
    assert opened_as_main(store).content_hash == first.text.text_sha256


def test_a_main_text_since_filed_as_an_annex_is_not_opened_as_the_main_text(files, store):
    file, run = files
    main, other = file(), file("ng-gazette", raw="8" * 64, hour=9, words="Other words.")
    other.provenance["retrieved_at"] = "2027-01-01T00:00:00+00:00"
    assert run(main, other) == 2 and opened_as_main(store).raw_hash == "8" * 64
    assert [run(main, annex_of(other)), run(annex_of(other), main)] == [2, 0]
    assert opened_as_main(store).content_hash == main.text.text_sha256


def test_a_corrected_annex_title_or_status_is_published(files, store):
    file, run = files
    main, annex = file(), file("ng-annex", raw="8" * 64, words="Annexed words.")
    assert run(main, annex_of(annex)) == 2
    named = annex_of(annex, component_title="Schedule of charges", component_status_override="repealed")
    assert [run(main, named), run(main, named)] == [1, 0]
    from rights.policy import public_corpus

    annexes = [v for v in public_corpus(store.load()).versions if v.component_role == "annex"]
    opened = publish._served(annexes)
    assert (opened.component_title, opened.component_status_override) == ("Schedule of charges", "repealed")


def opened_as_main(store):
    from api.reader import reader_text
    from rights.policy import public_corpus

    return reader_text(public_corpus(store.load()).versions, "en")[0]


def test_a_language_or_part_with_spaces_at_its_ends_is_the_one_stored(files, store):
    from dataclasses import replace

    file, run = files
    padded = replace(file(), language="en ")
    assert [run(padded) for _ in range(3)] == [1, 0, 0] and run(file()) == 0
    annex = replace(file("ng-annex"), component_role="annex", component_key=" annex-1 ")
    assert [run(file(), annex) for _ in range(3)] == [1, 0, 0]


def test_a_text_that_would_not_be_stored_as_approved_is_held_never_added_every_night(
    files, store, monkeypatch
):
    # Whatever the next difference between what is built and what is stored turns out to be.
    file, run = files
    written = publish.version_from

    def altered(*args):
        version, rows = written(*args)
        return version, [n.model_copy(update={"page": 99}) for n in rows]

    monkeypatch.setattr(publish, "version_from", altered)
    assert [run(file()) for _ in range(3)] == [0, 0, 0] and not store.load().versions
    assert run.report["skipped"] == {"ng-example-act-2023": publish.NOT_AS_APPROVED}


@pytest.mark.parametrize("year", [2023, 2024, 2026])
def test_a_text_that_returns_to_its_earlier_words_is_the_one_readers_open(files, store, year):
    # Three official files in turn: words A, words B, and words A again. B stays public, as history; finding A
    # published before, runs said "unchanged" while readers opened B.
    from dataclasses import replace

    from api.reader import reader_text
    from rights.policy import public_corpus

    file, run = files

    def of(raw, hour, retrieved, **given):
        item = file(raw=raw * 64, hour=hour, **given)
        item.provenance["retrieved_at"] = f"{retrieved}-01-01T00:00:00+00:00"
        return item

    first, second = of("7", 8, 2024), of("8", 9, 2025, words="Other words.")
    again = of("9", 10, year)
    past = {first.text.text_sha256, second.text.text_sha256}
    for item in (first, second, again):
        item = replace(item, past=past)
        assert [run(item), run(item)] == [1, 0]
        version = reader_text(public_corpus(store.load()).versions, "en")[0]
        assert version.raw_hash == item.provenance["sha256"]
        assert version.content_hash == item.text.text_sha256


def copies_of_10_december(store, item, digits):
    """Copies left by the fault of 10 December 2026: none is replaced, and each names the first text."""
    corpus = store.load()
    first = corpus.versions[0]
    for digit in digits:
        copy, rows = publish.version_from(item, corpus.sources[0], first)
        copy.id = f"ver_{digit * 8}-ffff-4fff-bfff-ffffffffffff"
        corpus.versions.append(copy)
        corpus.structure.extend(n.model_copy(update={"version_id": copy.id}) for n in rows)
    store.save(corpus)


@pytest.mark.parametrize("hour", [8, 9])
def test_a_correction_is_opened_whatever_copies_were_left(files, store, hour):
    # One new text replaces one of them. With every date equal (8) another was still opened, and no run said
    # so; held, an approved correction never went out. It takes the place of each that would be opened.
    file, run = files
    assert run(file()) == 1
    copies_of_10_december(store, file(), "def")
    assert run(file()) == 0  # unchanged: copies alone add nothing
    corrected = file(hour=hour, target="sec_1__subsec_2")
    assert [run(corrected), run(corrected)] == [1, 0]
    assert len(store.load().versions) == 4 + (3 if hour == 8 else 1)
    assert target_opened(store) == "sec_1__subsec_2" and not run.report["skipped"]


@pytest.mark.parametrize("missing", ["page", "page_end", "label", "target_node_id", "serialization_profile"])
def test_a_text_stored_before_a_field_was_is_published_again_once(files, store, missing):
    file, run = files
    corpus = store.load()
    version, rows = publish.version_from(file(), corpus.sources[0], None)
    if missing == "serialization_profile":
        version = version.model_copy(update={missing: None})
    else:
        rows = [n.model_copy(update={missing: None}) for n in rows]
    corpus.versions.append(version)
    corpus.structure.extend(rows)
    store.save(corpus)
    assert [run(file(hour=9)) for _ in range(3)] == [1, 0, 0]


def test_the_order_of_parts_is_compared_and_never_left_to_chance(files, store):
    file, run = files
    tied = file()
    node(tied, "sec_1__subsec_2").order = node(tied, "sec_1__subsec_1").order
    assert [run(tied) for _ in range(4)] == [1, 0, 0, 0]
    assert [run(file(hour=9)), run(file(hour=9))] == [1, 0]


@pytest.mark.parametrize("names", ["a", "abcd"])
@pytest.mark.parametrize("seed", range(40))
def test_whatever_is_approved_readers_open_it_and_a_second_run_adds_nothing(files, store, seed, names):
    """Random histories of the files of one law: words, structure, pages, dates, approval times and whether a
    file is the main text or an annex change, and approvals are withdrawn and given again. After each run no
    approved text is held, readers open an approved one in every place, and another run has nothing to do."""
    import random
    from dataclasses import replace

    from rights.policy import public_corpus

    rng = random.Random(seed)
    file, run = files
    past = {name: set() for name in names}
    current = {}
    for step in range(8):
        for name in rng.sample(names, min(len(names), rng.choice([1, 1, 2, 3]))):
            if name in current and rng.random() < 0.25:
                del current[name]
                continue
            item = file(
                name,
                hour=1 + step,
                target=rng.choice([None, "sec_1__subsec_2"]),
                raw=rng.choice("789") * 64,
                words=rng.choice(["The Fund shall lend.", "The Fund may lend.", "The Fund shall report."]),
            )
            on_page(item, rng.choice([1, 1, 2]))
            item.provenance["retrieved_at"] = f"202{item.provenance['sha256'][0]}-01-01T00:00:00+00:00"
            if rng.random() < 0.3:
                item = annex_of(
                    item,
                    component_key=rng.choice([None, "annex-1"]),
                    component_title=rng.choice([None, "Charges"]),
                )
            if rng.random() < 0.2:
                item = replace(item, effective_from=date(rng.choice([2024, 2025]), 1, 1))
            past[name].add(item.text.text_sha256)
            current[name] = item
        items = [replace(item, past=set(past[name])) for name, item in current.items()]
        bound = [
            publish.Bound(
                name,
                {current[name].text.text_sha256} if name in current else set(),
                {current[name].provenance["sha256"]} if name in current else set(),
                past[name],
                None if name in current else "revoked",
            )
            for name in names
            if past[name]
        ]
        for again in range(3):
            rng.shuffle(items)
            texts = publish.Texts(approved=items, bound={("ng-example-act-2023", "en"): bound})
            assert not (run(*items, texts=texts) and again), (step, again)
            assert not run.report["skipped"] and sorted(run.report["unchanged"]) >= sorted(
                item.document_id for item in items if again
            )
        corpus = store.load()
        public = public_corpus(corpus).versions
        for place in {item.place for item in items}:
            version = publish._served([v for v in public if publish._place(v) == place])
            rows = [n for n in corpus.structure if n.version_id == version.id]
            assert any(publish._as_approved(i, version, rows) for i in items if i.place == place), (
                step,
                place,
            )
            if place == ("en", None, None):
                assert opened_as_main(store).id == version.id


def test_a_contents_entry_naming_no_part_is_still_the_same_text(decisions, store):
    # Stored as no target at all; compared as built, it would be published again by every run.
    catalogue_with_record(store)
    decision = publish.decide_text("ng", "Ada Reviewer", 12, EVIDENCE, **TEXT_DECISION)

    def dangling():
        item = approved_text()
        next(n for n in item.text.structure.nodes if n.locator == "contents__entry_1").target = "sec_99"
        return item

    publish.publish_texts(store, "ng", publish.Texts(approved=[dangling()]), decision)
    again = publish.publish_texts(store, "ng", publish.Texts(approved=[dangling()]), decision)
    assert again["unchanged"] == ["ng-example-act-2023"] and len(store.load().versions) == 1


def test_a_new_text_replaces_the_one_the_page_opens_among_copies_left_unreplaced(decisions, store):
    # Copies published before the fix above, of one reading and one approval time, each named an arbitrary
    # earlier one: several were left unreplaced. A new text replaces the one the page opens.
    from api.reader import reader_text
    from rights.policy import public_corpus

    catalogue_with_record(store)
    decision = publish.decide_text("ng", "Ada Reviewer", 12, EVIDENCE, **TEXT_DECISION)
    publish.publish_texts(store, "ng", publish.Texts(approved=[approved_text()]), decision)
    corpus = store.load()
    (first,) = corpus.versions
    twin = first.model_copy(update={"id": "ver_ffffffff-0000-4000-8000-000000000000"})
    corpus.versions.append(twin)
    twinned = lambda node_id: node_id and node_id + "-twin"  # noqa: E731
    corpus.structure.extend(
        n.model_copy(
            update={
                "id": twinned(n.id),
                "version_id": twin.id,
                "parent_id": twinned(n.parent_id),
                "target_node_id": twinned(n.target_node_id),
            }
        )
        for n in list(corpus.structure)
        if n.version_id == first.id
    )
    # Published by a run, so granted by name as runs grant each version they serve (S1 Slice 2).
    corpus.rights[0].approved_versions = sorted({*corpus.rights[0].approved_versions, twin.id})
    store.save(corpus)
    served = reader_text(public_corpus(store.load()).versions, "en")[0]
    publish.publish_texts(store, "ng", publish.Texts(approved=[approved_text("The Fund lends.")]), decision)
    newest = next(v for v in store.load().versions if v.id not in (first.id, twin.id))
    assert newest.prior_version_id == served.id
    assert reader_text(store.load().versions, "en")[0].id == newest.id


CERTIFIED = {
    "kind": "paragraph",
    "text": "I, CERTIFY, IN ACCORDANCE WITH SECTION 2 (1) OF THE ACTS AUTHENTICATION ACT.",
}
CERTIFICATE = {
    "kind": "table",
    "caption": "",
    "header_rows": 1,
    "rows": [["SHORT TITLE", "SUMMARY"], ["Example", ""]],
}


def test_a_marked_cell_in_a_notice_is_published_on_its_tables_node(decisions, store):
    catalogue_with_record(store)
    decision = publish.decide_text("ng", "Ada Reviewer", 12, EVIDENCE, **TEXT_DECISION)
    marked = approved_text(after=[CERTIFIED, {**CERTIFICATE, "cell_states": {"1,1": "unsupported"}}])
    assert not marked.text.errors and [w.code for w in marked.text.warnings] == ["cell_state"]
    publish.publish_texts(store, "ng", publish.Texts(approved=[marked]), decision)
    (version,) = store.load().versions
    assert version.serialization_profile == "oa-text-1/workbench-units-2"
    assert version.canonical_text.endswith("SHORT TITLE\tSUMMARY\nExample\t\n")  # no placeholder
    tables = [n for n in store.load().structure if n.kind == "table"]
    assert [(n.locator, n.cell_states) for n in tables] == [("notice_1__table_1", {"1,1": "unsupported"})]
    again = publish.publish_texts(store, "ng", publish.Texts(approved=[marked]), decision)
    assert again["unchanged"] == ["ng-example-act-2023"]
    # The mark taken off, the cell left empty: the same bytes, but other structure, so a new version.
    publish.publish_texts(
        store, "ng", publish.Texts(approved=[approved_text(after=[CERTIFIED, CERTIFICATE])]), decision
    )
    unmarked = next(v for v in store.load().versions if v.id != version.id)
    assert unmarked.content_hash == version.content_hash and unmarked.prior_version_id == version.id
    assert unmarked.serialization_profile == "oa-text-1/workbench-units-1"
    assert not any(n.cell_states for n in store.load().structure if n.version_id == unmarked.id)


def test_texts_outside_the_decision_or_without_a_record_are_skipped(decisions, store):
    decision = publish.decide_text("ng", "Ada Reviewer", 12, EVIDENCE, **TEXT_DECISION)
    no_record = publish.publish_texts(store, "ng", publish.Texts(approved=[approved_text()]), decision)
    assert "run `records` first" in no_record["skipped"]["ng-example-act-2023"]
    catalogue_with_record(store)
    judgment = approved_text()
    judgment.document_type = "judgment"
    outside = publish.publish_texts(store, "ng", publish.Texts(approved=[judgment]), decision)
    assert "does not cover judgments" in outside["skipped"]["ng-example-act-2023"]
    assert store.load().versions == []


def test_the_change_log_names_why_a_later_version_exists():
    from changes.record import change_reason

    assert change_reason({"raw_hash": "a"}, {"raw_hash": "a"}) == "extraction_correction"
    assert change_reason({"raw_hash": "b"}, {"raw_hash": "a"}) == "source_revision"
    assert change_reason({"raw_hash": "a"}, None) == "unknown"


# --- what comes down: every published text no current approval binds --------------------------------


def hashes(store, work="ng-example-act-2023"):
    return next(r for r in store.load().rights if r.source_id == work).approved_content_hashes


def readable(store):
    from rights.policy import public_corpus

    return {
        (v.language, v.canonical_text.split("(1) ")[1].split("\n")[0])
        for v in public_corpus(store.load()).versions
    }


def test_a_correction_of_the_same_official_file_replaces_the_reading_it_corrects(decisions, store):
    from rights.policy import public_corpus

    catalogue_with_record(store)
    decision = publish.decide_text("ng", "Ada Reviewer", 12, EVIDENCE, **TEXT_DECISION)
    publish.publish_texts(store, "ng", publish.Texts(approved=[approved_text()]), decision)
    (first,) = store.load().versions
    # Read again from the same file: the earlier words were a misreading, so they leave in the same write.
    done = publish.publish_texts(
        store, "ng", publish.Texts(approved=[approved_text("The Fund lends.")]), decision
    )
    corrected = next(v for v in store.load().versions if v.id != first.id)
    assert corrected.prior_version_id == first.id
    assert done["superseded"] == [first.id] and done["withdrawn"] == []
    assert hashes(store) == [corrected.content_hash]
    assert [v.id for v in public_corpus(store.load()).versions] == [corrected.id]


def test_a_text_from_a_new_official_file_keeps_the_earlier_files_text_as_history(decisions, store):
    from rights.policy import public_corpus

    catalogue_with_record(store)
    decision = publish.decide_text("ng", "Ada Reviewer", 12, EVIDENCE, **TEXT_DECISION)
    publish.publish_texts(store, "ng", publish.Texts(approved=[approved_text()]), decision)
    (old,) = store.load().versions
    # A new gazette: the earlier text is still a true reading of the earlier file, and a citation to it holds.
    reprint = publish.publish_texts(
        store, "ng", publish.Texts(approved=[approved_text("The Fund may lend.", raw="8" * 64)]), decision
    )
    assert reprint["superseded"] == [] and reprint["withdrawn"] == []
    assert len(public_corpus(store.load()).versions) == 2
    new = next(v for v in store.load().versions if v.id != old.id)
    assert new.prior_version_id == old.id
    # A misreading of the new file is replaced; the earlier file's text stays.
    fixed = approved_text("The Fund may lend money.", raw="8" * 64)
    done = publish.publish_texts(store, "ng", publish.Texts(approved=[fixed]), decision)
    assert done["superseded"] == [new.id]
    assert sorted(v.raw_hash for v in public_corpus(store.load()).versions) == ["7" * 64, "8" * 64]
    # With no current approval of the language at all, nothing vouches for the history: it comes down too.
    lapsed = publish.Texts(bound={("ng-example-act-2023", "en"): [publish.Bound()]})
    assert publish.publish_texts(store, "ng", lapsed, decision)["withdrawn"] == ["ng-example-act-2023 (en)"]
    assert public_corpus(store.load()).versions == []


def test_a_language_whose_approval_lapsed_comes_down_while_its_sibling_stays(decisions, store):
    catalogue_with_record(store)
    corpus = store.load()
    corpus.languages.append(publish.Language(id="fr", name="French", tag="fr"))
    store.save(corpus)
    decision = publish.decide_text("ng", "Ada Reviewer", 12, EVIDENCE, **TEXT_DECISION)
    french = approved_text("Le Fonds prête.", raw="9" * 64)
    french.language = "fr"
    publish.publish_texts(store, "ng", publish.Texts(approved=[approved_text(), french]), decision)
    assert readable(store) == {("en", "The Fund shall lend to students."), ("fr", "Le Fonds prête.")}
    texts = publish.Texts(
        approved=[approved_text()], bound={("ng-example-act-2023", "fr"): [publish.Bound()]}
    )
    done = publish.take_down(store, "ng", set(), texts)
    assert done["withdrawn"] == ["ng-example-act-2023 (fr)"] and done["taken_down"] == []
    assert readable(store) == {("en", "The Fund shall lend to students.")}
    # Nothing left to do: a second look writes nothing.
    assert publish.take_down(store, "ng", set(), texts)["withdrawn"] == []


def _details_sha256(found: dict) -> str:
    record = found["record"]
    record = record.model_dump(mode="json") if hasattr(record, "model_dump") else record
    shown = [record, found["anonymisation"]]
    return hashlib.sha256(json.dumps(shown, sort_keys=True, default=str).encode()).hexdigest()


class Collection:
    """Stands in for the collections and the review database in a run: each document, its approval and
    the text that approval bound. Answers as workbench.content.Library, workbench.review.Review and
    workbench.store.Store do, for what publishing asks of them."""

    def __init__(self, tmp_path, jurisdiction="rw"):
        from workbench.store import connect

        self.docs = {}
        self.engine = connect(f"sqlite:///{tmp_path / 'review.db'}")
        self.jurisdiction = jurisdiction
        self.unreadable = set()
        self.named = {}
        self.asked = []  # (document, with its text) of each state read, in order

    def add(self, doc, work, language="en", words="The Fund shall lend.", raw="7" * 64, **state):
        built = approved_text(words, raw=raw).text
        self.docs[doc] = {
            "work": work, "language": language, "built": built, "raw": raw, "bound": built, "earlier": [],
            "approved": True, "decision": "approved", "anonymisation": "none", "text_held": None,
            "jurisdiction": self.jurisdiction, "record": None,
            "approved_at": datetime.now(UTC) - timedelta(minutes=5), **state,
        }  # fmt: skip

    def approve(self, doc, words, raw=None):
        """A reviewer approves another text of this document: its earlier approvals stay on record."""
        found = self.docs[doc]
        built = approved_text(words).text
        found["earlier"].append(found["bound"].text_sha256)
        found.update(built=built, bound=built, raw=raw or found["raw"], approved=True, decision="approved")
        found["approved_at"] = datetime.now(UTC)

    # the library
    def documents(self):
        return [self.act(i) for i in self.docs]

    def act(self, doc):
        found = self.docs[doc]
        return {
            "id": doc, "work": found["work"], "language": found["language"],
            "page_count": found.get("page_count", 1),
            "jurisdiction": found["jurisdiction"], "text_held": found["text_held"],
            **({"merged_ids": found["merged_ids"]} if found.get("merged_ids") else {}),
        }  # fmt: skip

    def has(self, doc):
        return doc in self.docs

    def provenance(self, doc):
        return {"url": "https://example.org/file.pdf", "retrieved_at": "2026-10-09T06:41:17+00:00",
                "sha256": self.docs[doc]["raw"]}  # fmt: skip

    # the review
    def state(self, act, text=False):
        if act["id"] in self.unreadable:
            raise ConnectionError("the review database went away")
        self.asked.append((act["id"], text))
        found, bound = self.docs[act["id"]], self.docs[act["id"]]["bound"]
        approvals = [bound.text_sha256, *reversed(found["earlier"])]
        return {
            "head": {
                "decision": found["decision"], "author": "ada@example.org",
                "created_at": found["approved_at"], "text_sha256": bound.text_sha256,
                "structure_sha256": bound.structure_sha256, "serialization_profile": bound.profile_id,
                "structure_rules": bound.rules_id,
                # What the approval covered of the details, as the workbench records it (workbench.app): a
                # changed record is approved again, so the approval's identity changes with it.
                "details_sha256": _details_sha256(found),
                # With names withheld, the approver confirmed the wording as published (workbench), unless a
                # test says not; what was approved had them withheld where a record is given.
                "materials": {} if found.get("unconfirmed")
                or not (found["record"] or found["anonymisation"] != "none") else {
                    "withheld_wording": publish.wording_hash(
                        found["work"], found["record"] or rwanda_law(), self.parties_named(act)
                    ),
                    # What the approver said tells of nobody withheld: all of what they are asked, as every
                    # approval has it, unless a test says otherwise.
                    "withheld_cleared": found["cleared"] if "cleared" in found else [
                        item["id"] for item in publish.published_wording(
                            found["work"], found["record"] or rwanda_law(), self.parties_named(act)
                        )["asked"]
                    ],
                },
            },
            "approvals": found.get("approvals") or [{"decision": "approved", "text_sha256": sha} for sha in approvals],
            "approved": found["approved"] and found["decision"] == "approved",
            "text": found["built"] if text else None,
            "view": {
                "values": {"profile.anonymisation": found["anonymisation"]} | found.get("values", {}),
                "absent": found.get("absent", {}),
            },
            # A component's own details, as the workbench gives them: what makes its text an annex's.
            **({"component": {"values": {"component_role": found["role"], "component_key": act["id"]}}}
               if found.get("role") else {}),
        }  # fmt: skip

    def built(self, act, view):
        return self.docs[act["id"]]["record"] or rwanda_law()

    def parties_named(self, act):
        """As the review database keeps them: every party any record given here ever named."""
        given = self.docs[act["id"]]["record"]
        self.named.setdefault(act["id"], set()).update(
            p.name for p in getattr(given and given.profile, "parties", ())
        )
        return sorted(self.named[act["id"]])

    def role_when_approved(self, act, head):
        return self.docs[act["id"]].get("role", "main")

    def family_when_approved(self, act, head):
        return "legislation"  # the laws here were approved as laws (M11-T8a has its own double)

    # the review store
    def law_link_revisions(self):
        return []

    def legal_event_revisions(self):
        return []

    def inclusion_decisions(self, event_ids=None):
        return list(getattr(self, "decisions", ()))

    def latest_statuses(self, works):
        return {d["work"]: {"checked": d["status"]} for d in self.docs.values() if d.get("status")}

    def publication_fenced(self):
        return False

    def approved_ids(self):
        return set(self.docs)

    def names(self, emails):
        return {email.lower(): "Ada Reviewer" for email in emails}

    def run(self, public, **options):
        return publish.run(self, self, self, public, publish.PublicationLog(self.engine), **options)

    def runs(self):
        from sqlalchemy import select

        from workbench.store import publication_run

        with self.engine.connect() as db:
            rows = db.execute(select(publication_run).order_by(publication_run.c.id))
            return [dict(row._mapping) for row in rows]

    def statuses(self):
        return publish.PublicationLog(self.engine).statuses()


@pytest.fixture
def both_decisions(decisions):
    publish.decide("rw", "Ada Reviewer", 12, [], "", "")
    publish.decide_text("rw", "Ada Reviewer", 12, EVIDENCE, **TEXT_DECISION)
    return decisions


def public_texts(store):
    from rights.policy import public_corpus

    return sorted((v.source_id, v.language) for v in public_corpus(store.load()).versions)


def public_records(store):
    from rights.policy import public_corpus

    return sorted(s.id for s in public_corpus(store.load()).sources)


def snapshot(store):
    return store.load().model_dump(mode="json")


def test_a_run_publishes_and_a_revoked_language_comes_down_while_the_record_and_its_sibling_stay(
    both_decisions, store, tmp_path
):
    collection = Collection(tmp_path)
    collection.add("rw-law-en", "rw-law", "en")
    collection.add("rw-law-fr", "rw-law", "fr", words="Le Fonds prête.", raw="9" * 64)
    first = collection.run(store)
    assert first["countries"]["rw"]["texts"]["published"] == 2
    assert public_texts(store) == [("rw-law", "en"), ("rw-law", "fr")]
    collection.docs["rw-law-fr"]["decision"] = "revoked"
    second = collection.run(store)
    assert public_texts(store) == [("rw-law", "en")] and public_records(store) == ["rw-law"]
    assert second["countries"]["rw"]["texts"]["withdrawn"] == 1
    assert collection.statuses()["rw-law-fr"]["text"] == "withdrawn"
    assert collection.statuses()["rw-law-fr"]["details"] == "public"
    assert collection.statuses()["rw-law-en"]["text"] == "public"
    # It stays down, and the workbench goes on saying so, until it is approved again.
    assert collection.run(store)["countries"]["rw"]["texts"]["withdrawn"] == 0
    assert collection.statuses()["rw-law-fr"]["text"] == "withdrawn"
    collection.docs["rw-law-fr"]["decision"] = "approved"
    collection.run(store)
    assert public_texts(store) == [("rw-law", "en"), ("rw-law", "fr")]
    assert len(store.load().versions) == 2  # the same words: the same version, back


# --- an edit leaves what is public as it was (owner, 2026-12-17) --------------------------------------


def edit(collection, doc, words=None):
    """Someone saves a change to an approved document: its approval is out of date, and not revoked."""
    found = collection.docs[doc]
    found["approved"] = False
    if words:
        found["built"] = approved_text(words).text


def test_an_edited_law_stays_public_as_it_was_approved_until_it_is_approved_again(
    both_decisions, store, tmp_path
):
    collection = Collection(tmp_path)
    collection.add("rw-law", "rw-law")
    collection.add("rw-other", "rw-other", words="Another law.", raw="8" * 64)
    collection.run(store)
    before = snapshot(store)
    edit(collection, "rw-law", "The Fund lends.")
    done = collection.run(store)
    again = snapshot(store)
    assert {name: again[name] for name in ("versions", "structure", "rights", "sources")} == {
        name: before[name] for name in ("versions", "structure", "rights", "sources")
    }
    assert done["take_downs"]["rw"] == dict.fromkeys(
        ("taken_down", "merged", "withdrawn", "superseded", "unbound_hashes"), 0
    )
    status = collection.statuses()["rw-law"]
    assert (status["details"], status["text"]) == ("public", "public")
    assert "approved again" in status["reason"]
    # Approved: the new words replace the old at the next run, with no gap.
    collection.approve("rw-law", "The Fund lends.")
    collection.run(store)
    assert "The Fund lends." in public_words(store) and "The Fund shall lend." not in public_words(store)


@pytest.mark.parametrize("decision", ["rw-catalogue.json", "rw-text.json"])
def test_an_edited_law_stays_public_when_a_decision_is_missing(both_decisions, store, tmp_path, decision):
    collection = Collection(tmp_path)
    collection.add("rw-law", "rw-law")
    collection.run(store)
    (both_decisions / decision).unlink()
    edit(collection, "rw-law")
    collection.run(store)
    assert public_texts(store) == [("rw-law", "en")] and public_records(store) == ["rw-law"]
    status = collection.statuses()["rw-law"]
    assert (status["details"], status["text"]) == ("public", "public")


def test_an_edited_law_can_still_be_revoked(both_decisions, store, tmp_path):
    collection = Collection(tmp_path)
    collection.add("rw-law", "rw-law")
    collection.run(store)
    edit(collection, "rw-law")
    collection.run(store)
    collection.docs["rw-law"]["decision"] = "revoked"
    collection.run(store)
    assert public_texts(store) == [] and public_records(store) == []


def test_a_law_approved_then_edited_before_any_run_is_not_published(both_decisions, store, tmp_path):
    collection = Collection(tmp_path)
    collection.add("rw-law", "rw-law")
    edit(collection, "rw-law")
    collection.run(store)
    assert public_texts(store) == [] and public_records(store) == []
    status = collection.statuses()["rw-law"]
    assert (status["details"], status["text"]) == ("waiting", "waiting")
    assert "approve it again" in status["reason"]


def test_a_correction_edited_again_before_its_run_leaves_the_text_before_it(both_decisions, store, tmp_path):
    collection = Collection(tmp_path)
    collection.add("rw-law", "rw-law")
    collection.run(store)
    collection.approve("rw-law", "The Fund lends.")
    edit(collection, "rw-law", "The Fund lends money.")
    collection.run(store)
    assert public_words(store) == {"The Fund shall lend."}


def test_an_edit_that_withholds_names_still_takes_the_judgment_down(both_decisions, store, tmp_path):
    collection = Collection(tmp_path)
    collection.add("rw-case", "rw-case")
    collection.run(store)
    edit(collection, "rw-case")
    collection.docs["rw-case"]["anonymisation"] = "partial"
    collection.run(store)
    assert public_texts(store) == [] and public_records(store) == []


def test_an_edit_that_lifts_the_withholding_of_names_changes_nothing_until_approved(
    both_decisions, store, tmp_path
):
    from operations import publish as publishing

    collection = Collection(tmp_path)
    collection.add(
        "rw-case", "rw-case", record=named_judgment(names_withheld=True, title="A.B. v Example Services Limited"),
        anonymisation="partial",
    )  # fmt: skip
    collection.run(store)
    before = public_records(store)
    edit(collection, "rw-case")
    collection.docs["rw-case"]["anonymisation"] = "none"
    reading = publishing.read_country(collection, collection, collection, "rw", {"rw-case"})
    assert "rw-case" in reading.texts.withheld  # so no legal change of it is published either
    collection.run(store)
    assert public_records(store) == before and public_texts(store) == []


@pytest.mark.parametrize("again", ["The Fund lends.", "The Fund shall lend."])
def test_a_revocation_between_two_runs_is_honoured_though_an_edit_followed_a_new_approval(
    both_decisions, store, tmp_path, again
):
    collection = Collection(tmp_path)
    collection.add("rw-law", "rw-law")
    collection.run(store)
    first = collection.docs["rw-law"]["bound"].text_sha256
    collection.approve("rw-law", again)  # other words, or the same words approved again
    second = collection.docs["rw-law"]["bound"].text_sha256
    now = datetime.now(UTC)
    collection.docs["rw-law"]["approvals"] = [
        {"decision": "approved", "text_sha256": second, "created_at": now + timedelta(minutes=2)},
        {"decision": "revoked", "text_sha256": first, "created_at": now + timedelta(minutes=1)},
        {"decision": "approved", "text_sha256": first, "created_at": now - timedelta(days=1)},
    ]
    edit(collection, "rw-law")
    collection.run(store)
    assert public_texts(store) == [] and public_records(store) == []


def test_a_component_edited_never_holds_up_a_record_whose_main_text_was_revoked(
    both_decisions, store, tmp_path
):
    collection = Collection(tmp_path)
    collection.add("rw-law", "rw-law")
    collection.add("rw-annex", "rw-law", words="An annex.", raw="8" * 64, role="annex")
    collection.run(store)
    edit(collection, "rw-annex")
    collection.docs["rw-law"]["decision"] = "revoked"
    collection.run(store)
    assert public_records(store) == [] and public_texts(store) == []


def test_a_law_found_repealed_says_so_though_an_edit_waits(both_decisions, store, tmp_path):
    collection = Collection(tmp_path)
    collection.add("rw-law", "rw-law")
    collection.run(store)
    edit(collection, "rw-law")
    collection.docs["rw-law"]["status"] = {
        "legal_status": "repealed", "as_of": "2026-12-01", "note": None, "evidence_url": None,
    }  # fmt: skip
    collection.run(store)
    (source,) = store.load().sources
    assert source.legal_status == "repealed" and source.legal_status_detail == "repealed"
    assert public_texts(store) == [("rw-law", "en")]


def test_a_revoked_text_comes_down_in_a_run_refused_for_missing_documents(both_decisions, store, tmp_path):
    """A revocation is recorded, so no count holds it back: read from the approvals as the workbench keeps
    them (the revocation a row of its own), the text was taken for one whose document had gone."""
    collection = Collection(tmp_path)
    many(collection, 12)
    collection.add("rw-law-en", "rw-law", "en", words="The law.", raw="a" * 64)
    collection.add("rw-law-fr", "rw-law", "fr", words="La loi.", raw="b" * 64)
    collection.run(store)
    french = collection.docs["rw-law-fr"]["bound"].text_sha256
    collection.docs["rw-law-fr"].update(
        decision="revoked",
        approvals=[
            {"decision": "revoked", "text_sha256": french},
            {"decision": "approved", "text_sha256": french},
        ],
    )
    gone(collection, *(f"rw-{number}" for number in range(12)))
    with pytest.raises(publish.Refused, match="would take down"):
        collection.run(store)
    assert ("rw-law", "fr") not in public_texts(store) and ("rw-law", "en") in public_texts(store)
    assert len(public_records(store)) == 13  # nothing that only went missing came down


def test_every_approval_out_of_date_at_once_is_refused_as_a_wrong_collection_and_takes_nothing_down(
    both_decisions, store, tmp_path
):
    """Codex, 18 December 2026: approvals out of date took nothing down, so a wrong collection or review
    database no longer stopped a run, which went on to publish and to change statuses from it."""
    collection = Collection(tmp_path)
    many(collection, 12)
    collection.run(store)
    before = snapshot(store)
    for doc in collection.docs:
        edit(collection, doc)
        collection.docs[doc]["status"] = {
            "legal_status": "repealed", "as_of": "2026-12-01", "note": None, "evidence_url": None,
        }  # fmt: skip
    collection.add("rw-new", "rw-new", words="New.", raw="e" * 64)
    with pytest.raises(publish.Refused, match="12 have an approval that went out of date") as refused:
        collection.run(store)
    assert "--allow-take-downs 12" in str(refused.value)
    assert snapshot(store) == before  # nothing down, nothing published, no status changed
    # An operator who has looked lets it through: everything stays, and the next run asks nothing.
    collection.run(store, allow_take_downs=12)
    assert len(public_records(store)) == 13 and len(public_texts(store)) == 13
    assert {s.legal_status for s in store.load().sources if s.id != "rw-new"} == {"repealed"}
    collection.run(store)


def test_a_few_edits_in_a_day_stop_no_run(both_decisions, store, tmp_path):
    collection = Collection(tmp_path)
    many(collection, 12)
    collection.run(store)
    for doc in list(collection.docs)[:5]:
        edit(collection, doc)
    collection.add("rw-new", "rw-new", words="New.", raw="e" * 64)
    collection.run(store)
    assert len(public_records(store)) == 13 and len(public_texts(store)) == 13


# --- what an out-of-date approval can no longer keep (Codex's review, 18 December 2026) ----------------


def decided(collection, doc, *history):
    """The document's decisions as the workbench keeps them, oldest first: (decision, text, minutes after
    its first approval)."""
    start = collection.docs[doc]["approved_at"]
    collection.docs[doc]["approvals"] = [
        {"decision": decision, "text_sha256": sha, "created_at": start + timedelta(minutes=after)}
        for decision, sha, after in reversed(history)
    ]
    last = [after for decision, _sha, after in history if decision == "approved"][-1]
    collection.docs[doc]["approved_at"] = start + timedelta(minutes=last)


def revoked_approved_again_and_edited(collection, doc):
    """Between two runs: the approval is revoked, the same words are approved again, and then edited."""
    sha = collection.docs[doc]["bound"].text_sha256
    decided(collection, doc, ("approved", sha, 0), ("revoked", sha, 1), ("approved", sha, 2))
    edit(collection, doc)


def public_components(store):
    from rights.policy import public_corpus

    return sorted((v.language, v.component_role or "main") for v in public_corpus(store.load()).versions)


def test_names_withheld_by_an_approval_never_published_take_the_named_record_down(
    both_decisions, store, tmp_path
):
    """The record is public with a party's name. An approval withholds the name; before any run, an edit
    lifts the withholding and waits. What is public is from before the withholding: it comes down."""
    collection = Collection(tmp_path)
    collection.add("rw-case", "rw-case", record=named_judgment(), unconfirmed=True)
    collection.run(store)
    assert [s.title for s in store.load().sources] == ["Ada Bello v Example Services Limited"]
    collection.docs["rw-case"].update(
        record=named_judgment(names_withheld=True, title="A.B. v Example Services Limited"),
        anonymisation="partial", unconfirmed=False, approved_at=datetime.now(UTC),
    )  # fmt: skip
    edit(collection, "rw-case")
    collection.docs["rw-case"]["anonymisation"] = "none"
    collection.run(store)
    assert public_records(store) == [] and public_texts(store) == []


@pytest.mark.parametrize("approved", [True, False])
def test_a_status_link_is_not_published_where_names_are_withheld(both_decisions, store, tmp_path, approved):
    """A checked status's evidence link can name a party in its path, as its note can."""
    collection = Collection(tmp_path)
    collection.add(
        "rw-case", "rw-case", record=named_judgment(names_withheld=True, title="A.B. v Example Services Limited"),
        anonymisation="partial",
    )  # fmt: skip
    collection.run(store)
    if not approved:  # an edit lifts the withholding and waits: the record is still the one withheld
        edit(collection, "rw-case")
        collection.docs["rw-case"]["anonymisation"] = "none"
    collection.docs["rw-case"]["status"] = {
        "legal_status": "decided", "as_of": "2026-12-01", "note": "Ada Bello appealed.",
        "evidence_url": "https://example.org/ada-bello",
    }  # fmt: skip
    collection.run(store)
    (source,) = store.load().sources
    assert source.status_as_of is not None  # the status itself is published
    assert source.status_note is None and source.status_evidence is None


def test_a_revocation_is_honoured_for_an_annex_though_its_main_text_waits_on_an_edit(
    both_decisions, store, tmp_path
):
    collection = Collection(tmp_path)
    collection.add("rw-law", "rw-law")
    collection.add("rw-annex", "rw-law", words="An annex.", raw="8" * 64, role="annex")
    collection.run(store)
    assert public_components(store) == [("en", "annex"), ("en", "main")]
    edit(collection, "rw-law")
    revoked_approved_again_and_edited(collection, "rw-annex")
    collection.run(store)
    assert public_components(store) == [("en", "main")] and public_records(store) == ["rw-law"]


def test_a_revocation_is_honoured_by_records_and_texts_run_alone(both_decisions, store, tmp_path):
    collection = Collection(tmp_path)
    collection.add("rw-law", "rw-law")
    collection.run(store)
    revoked_approved_again_and_edited(collection, "rw-law")
    before = snapshot(store)
    texts = publish.texts_from_workbench(collection, collection, collection, "rw")
    publish.settle_edits(texts, collection.statuses(), set(), set())
    publish.publish_texts(store, "rw", texts, publish.current_text_decision("rw"))
    assert public_texts(store) == [] and public_records(store) == ["rw-law"]
    store.save(publish.Corpus.model_validate(before))
    publish.records_only(
        collection, collection, collection, store, "rw", publish.current_decision("rw"),
        previous=collection.statuses(),
    )  # fmt: skip
    assert public_texts(store) == [] and public_records(store) == []


def test_a_revocation_recorded_while_a_run_was_finishing_is_not_missed(both_decisions, store, tmp_path):
    """The run read the approval, and before it recorded its end the approval was revoked, the same words
    approved again and edited. The next run compared the revocation with when that run ended, and kept the
    revoked text for good."""
    collection = Collection(tmp_path)
    collection.add("rw-law", "rw-law")
    collection.run(store)
    recorded = publish._aware(collection.statuses()["rw-law"]["updated_at"])
    sha = collection.docs["rw-law"]["bound"].text_sha256
    decided(collection, "rw-law", ("approved", sha, 0), ("revoked", sha, 1), ("approved", sha, 2))
    assert max(a["created_at"] for a in collection.docs["rw-law"]["approvals"]) < recorded
    edit(collection, "rw-law")
    collection.run(store)
    assert public_texts(store) == [] and public_records(store) == []


def test_an_approval_edited_before_any_run_holds_up_nothing_another_document_published(
    both_decisions, store, tmp_path
):
    """English alone was public and is revoked. A French text is approved and edited before a run ever
    published it: it kept the record public with no text left."""
    collection = Collection(tmp_path)
    collection.add("rw-law-en", "rw-law", "en")
    collection.run(store)
    collection.docs["rw-law-en"]["decision"] = "revoked"
    collection.add("rw-law-fr", "rw-law", "fr", words="Le Fonds prête.", raw="9" * 64)
    edit(collection, "rw-law-fr")
    collection.run(store)
    assert public_texts(store) == [] and public_records(store) == []


@pytest.mark.parametrize("english_edited", [True, False])
def test_a_revoked_language_comes_down_though_another_has_the_same_words(
    both_decisions, store, tmp_path, english_edited
):
    """Two languages filed with the same words share one hash, and the work's rights record lists hashes:
    the revoked one stayed readable for as long as the other was public."""
    collection = Collection(tmp_path)
    collection.add("rw-law-en", "rw-law", "en", raw="7" * 64)
    collection.add("rw-law-fr", "rw-law", "fr", raw="9" * 64)
    collection.run(store)
    assert public_texts(store) == [("rw-law", "en"), ("rw-law", "fr")]
    if english_edited:
        edit(collection, "rw-law-en")
    sha = collection.docs["rw-law-fr"]["bound"].text_sha256
    collection.docs["rw-law-fr"]["decision"] = "revoked"
    decided(collection, "rw-law-fr", ("approved", sha, 0), ("revoked", sha, 1))
    summary = collection.run(store)
    assert public_texts(store) == [("rw-law", "en")] and public_records(store) == ["rw-law"]
    assert summary["countries"]["rw"]["texts"]["withdrawn"] == 1
    assert collection.statuses()["rw-law-fr"]["text"] == "withdrawn"
    assert collection.run(store)["countries"]["rw"]["texts"]["withdrawn"] == 0  # and nothing more to do
    # Approved again, it is public again, beside the English that never left.
    collection.docs["rw-law-fr"].update(decision="approved", approvals=None, approved_at=datetime.now(UTC))
    collection.run(store)
    assert public_texts(store) == [("rw-law", "en"), ("rw-law", "fr")]


def test_an_annex_revoked_comes_down_though_its_main_text_has_the_same_words(both_decisions, store, tmp_path):
    collection = Collection(tmp_path)
    collection.add("rw-law", "rw-law", raw="7" * 64)
    collection.add("rw-annex", "rw-law", raw="8" * 64, role="annex")
    collection.run(store)
    assert public_components(store) == [("en", "annex"), ("en", "main")]
    sha = collection.docs["rw-annex"]["bound"].text_sha256
    collection.docs["rw-annex"]["decision"] = "revoked"
    decided(collection, "rw-annex", ("approved", sha, 0), ("revoked", sha, 1))
    collection.run(store)
    assert public_components(store) == [("en", "main")]


def test_a_correction_never_takes_down_the_text_it_corrects_before_it_is_public(
    both_decisions, store, tmp_path
):
    """A is public; B is approved in its place, and this run cannot publish texts: A came down as replaced
    and the law had no text at all."""
    collection = Collection(tmp_path)
    collection.add("rw-law", "rw-law")
    collection.run(store)
    (first,) = [v.content_hash for v in store.load().versions]
    collection.approve("rw-law", "The Fund lends.")
    decision = (both_decisions / "rw-text.json").read_text()
    (both_decisions / "rw-text.json").unlink()
    collection.run(store)
    from rights.policy import public_corpus

    assert [v.content_hash for v in public_corpus(store.load()).versions] == [first]
    (both_decisions / "rw-text.json").write_text(decision)
    collection.run(store)
    (now,) = public_corpus(store.load()).versions
    assert now.content_hash != first and "The Fund lends." in now.canonical_text


def test_a_checked_status_that_waits_for_a_catalogue_decision_is_said(both_decisions, store, tmp_path):
    collection = Collection(tmp_path)
    collection.add("rw-law", "rw-law")
    collection.run(store)
    edit(collection, "rw-law")
    collection.docs["rw-law"]["status"] = {
        "legal_status": "repealed", "as_of": "2026-12-01", "note": None, "evidence_url": None,
    }  # fmt: skip
    (both_decisions / "rw-catalogue.json").unlink()
    summary = collection.run(store)["countries"]["rw"]
    assert summary["statuses_waiting"] == ["rw-law"]
    assert store.load().sources[0].legal_status == "current"  # published under a decision, as a record is


@pytest.mark.parametrize("decision_state", ["missing", "expired"])
def test_a_missing_or_expired_decision_stops_new_publication_but_never_a_take_down(
    both_decisions, store, tmp_path, decision_state
):
    collection = Collection(tmp_path)
    collection.add("rw-keep", "rw-keep")
    collection.add("rw-edited", "rw-edited", words="Edited.", raw="8" * 64)
    collection.add("rw-revoked", "rw-revoked", words="Revoked.", raw="9" * 64)
    collection.run(store)
    assert public_texts(store) == [("rw-edited", "en"), ("rw-keep", "en"), ("rw-revoked", "en")]
    for name in ("rw-catalogue.json", "rw-text.json"):
        path = both_decisions / name
        if decision_state == "missing":
            path.unlink()
        else:
            found = json.loads(path.read_text())
            found["expires_at"] = (datetime.now(UTC) - timedelta(days=1)).isoformat()
            path.write_text(json.dumps(found))
    collection.docs["rw-edited"]["approved"] = False
    collection.docs["rw-revoked"]["decision"] = "revoked"
    collection.add("rw-new", "rw-new", words="New.", raw="6" * 64)  # waits for a decision
    summary = collection.run(store)["countries"]["rw"]
    assert "blocked" in summary
    assert public_records(store) == ["rw-edited", "rw-keep"]
    assert summary["records"]["taken_down"] == 1 and summary["texts"]["withdrawn"] == 1
    statuses = collection.statuses()
    assert statuses["rw-revoked"]["details"] == "taken_down" and statuses["rw-revoked"]["text"] == "withdrawn"
    assert statuses["rw-edited"]["details"] == "public" and statuses["rw-edited"]["text"] == "public"
    assert statuses["rw-new"]["details"] == "blocked"
    assert "rw-new" not in {s.id for s in store.load().sources}


def test_only_a_text_decision_missing_still_takes_texts_down(both_decisions, store, tmp_path):
    collection = Collection(tmp_path)
    collection.add("rw-law-en", "rw-law", "en")
    collection.add("rw-law-fr", "rw-law", "fr", words="Le Fonds prête.", raw="9" * 64)
    collection.run(store)
    (both_decisions / "rw-text.json").unlink()
    collection.docs["rw-law-fr"]["decision"] = "revoked"
    summary = collection.run(store)["countries"]["rw"]
    assert "No text decision" in summary["texts"]["blocked"] and summary["texts"]["withdrawn"] == 1
    assert public_texts(store) == [("rw-law", "en")]
    assert collection.statuses()["rw-law-fr"]["text"] == "withdrawn"


def test_a_corrected_approval_replaces_the_published_text_at_the_next_run(both_decisions, store, tmp_path):
    collection = Collection(tmp_path)
    collection.add("rw-law", "rw-law")
    collection.run(store)
    (old,) = store.load().versions
    collection.approve("rw-law", "The Fund lends.")
    summary = collection.run(store)["countries"]["rw"]
    assert summary["texts"]["published"] == 1 and summary["texts"]["superseded"] == 1
    assert summary["texts"]["withdrawn"] == 0
    new = next(v for v in store.load().versions if v.id != old.id)
    assert hashes(store, "rw-law") == [new.content_hash] and new.prior_version_id == old.id
    assert collection.statuses()["rw-law"]["text"] == "public"
    # The record and the rights record were not rewritten on the way: one text replaced another.
    (rights,) = store.load().rights
    assert rights.status == "OPEN" and rights.privacy_status == "cleared"


def test_a_text_approved_as_it_stands_stays_public_though_this_run_could_not_build_it_again(
    both_decisions, store, tmp_path, monkeypatch
):
    """The rules changed: the run cannot publish anything new from this approval, but what is public is
    exactly what the approval bound, so nothing comes down."""
    collection = Collection(tmp_path)
    collection.add("rw-law", "rw-law")
    collection.run(store)
    collection.docs["rw-law"]["built"] = approved_text("Read differently under new rules.").text
    # The text builder deployed changed (workbench/structure.py): the digest of the code a run rests on
    # changes with it, so this run is full (AG-M7S23-02).
    real = publish._file_digest
    monkeypatch.setattr(
        publish,
        "_file_digest",
        lambda path: "deployed" if path.as_posix().endswith("workbench/structure.py") else real(path),
    )
    summary = collection.run(store)["countries"]["rw"]
    assert "approve it again" in summary["texts_skipped"]["rw-law"]
    assert public_texts(store) == [("rw-law", "en")] and summary["texts"]["withdrawn"] == 0


def test_an_approval_stands_when_the_new_rules_only_add_and_read_its_text_alike(
    both_decisions, store, tmp_path, monkeypatch
):
    """A cutover to rules that only add (structure.ADDS_TO) publishes from the approvals given under the
    old ones, and leaves a text already public as it is; under any other rules the approval is asked again."""
    from dataclasses import replace

    from workbench import structure

    collection = Collection(tmp_path)
    collection.add("rw-law", "rw-law")
    collection.run(store)
    before = [v.id for v in store.load().versions]
    collection.add("rw-law-2", "rw-law-2", words="Le Fonds prête.", raw="9" * 64)
    old = collection.docs["rw-law"]["built"].rules_id
    for doc in ("rw-law", "rw-law-2"):
        built = collection.docs[doc]["built"]
        collection.docs[doc]["built"] = replace(built, structure=replace(built.structure, rules_id="new-2"))

    def deployed(name):
        real = publish._file_digest
        monkeypatch.setattr(
            publish,
            "_file_digest",
            lambda path: name if path.as_posix().endswith("workbench/structure.py") else real(path),
        )

    deployed("undeclared")
    summary = collection.run(store)["countries"]["rw"]
    assert all("approve it again" in summary["texts_skipped"][doc] for doc in ("rw-law", "rw-law-2"))

    monkeypatch.setattr(structure, "ADDS_TO", {"new-2": frozenset({old})})
    deployed("declared")
    summary = collection.run(store)["countries"]["rw"]
    assert not summary["texts_skipped"] and summary["texts"]["published"] == 1
    assert public_texts(store) == [("rw-law", "en"), ("rw-law-2", "en")]
    after = [v.id for v in store.load().versions]
    assert len(after) == 2 and set(before) < set(after)  # the public one keeps its version


def test_a_judgment_anonymised_later_comes_down_in_every_language_and_stays_down(
    both_decisions, store, tmp_path
):
    collection = Collection(tmp_path)
    collection.add("rw-case-en", "rw-case", "en")
    collection.add("rw-case-fr", "rw-case", "fr", words="Le Fonds prête.", raw="9" * 64)
    collection.run(store)
    assert public_texts(store) == [("rw-case", "en"), ("rw-case", "fr")]
    for doc in ("rw-case-en", "rw-case-fr"):
        collection.docs[doc]["anonymisation"] = "partial"  # approved again with the names withheld
    summary = collection.run(store)["countries"]["rw"]
    assert public_texts(store) == [] and public_records(store) == ["rw-case"]
    assert summary["texts"]["published"] == 0 and summary["texts"]["withdrawn"] == 2
    assert "names are withheld" in summary["texts_skipped"]["rw-case-en"]
    (rights,) = store.load().rights
    assert rights.approved_content_hashes == [] and rights.privacy_status == "pending"
    collection.run(store)
    assert public_texts(store) == []
    # Reviewed again with no name withheld, and approved: its text is back, under that approval. A new
    # text in place of one withdrawn this way does not name it.
    collection.docs["rw-case-en"]["anonymisation"] = "none"
    collection.docs["rw-case-fr"]["anonymisation"] = "none"
    before = {v.id for v in store.load().versions}
    collection.approve("rw-case-en", "The Fund lends.")
    collection.run(store)
    assert public_texts(store) == [("rw-case", "en"), ("rw-case", "fr")]
    assert store.load().rights[0].privacy_status == "cleared"
    (new,) = [v for v in store.load().versions if v.id not in before]
    assert new.language == "en" and new.prior_version_id is None


def test_a_text_held_later_comes_down(both_decisions, store, tmp_path):
    collection = Collection(tmp_path)
    collection.add("rw-law", "rw-law")
    collection.run(store)
    collection.docs["rw-law"]["text_held"] = {"note": "words are masked"}
    summary = collection.run(store)["countries"]["rw"]
    assert public_texts(store) == [] and public_records(store) == ["rw-law"]
    assert summary["texts"]["withdrawn"] == 1 and collection.statuses()["rw-law"]["text"] == "held"


def test_a_document_that_left_the_collection_takes_its_text_and_record_down(both_decisions, store, tmp_path):
    collection = Collection(tmp_path)
    collection.add("rw-a", "rw-a")
    collection.add("rw-b", "rw-b", words="Another.", raw="8" * 64)
    collection.run(store)
    # A record no run published: no status is on record for it, so no run ever takes it down.
    corpus = store.load()
    source = corpus.sources[0]
    corpus.sources.append(source.model_copy(update={"id": "rw-from-the-catalogue"}))
    corpus.rights.append(
        corpus.rights[0].model_copy(
            update={"id": "rights-rw-from-the-catalogue", "source_id": "rw-from-the-catalogue"}
        )
    )
    store.save(corpus)
    del collection.docs["rw-b"]
    collection.approved_ids = lambda: {"rw-a", "rw-b"}  # its approval is still on record
    found = collection.run(store)
    assert public_texts(store) == [("rw-a", "en")]
    assert public_records(store) == ["rw-a", "rw-from-the-catalogue"]
    assert found["countries"]["rw"]["texts"]["withdrawn"] == 1 and found["not_in_collection"] == ["rw-b"]
    assert found["take_downs"]["rw"]["taken_down"] == 1
    gone = collection.statuses()["rw-b"]
    assert (gone["details"], gone["text"]) == ("taken_down", "withdrawn")
    # Said once: the next run has nothing more to do, and is not stopped by what it did.
    assert collection.run(store)["take_downs"]["rw"]["taken_down"] == 0


def test_a_dry_run_names_what_would_come_down_and_only_counts_what_is_in_confidence(
    both_decisions, store, tmp_path
):
    collection = Collection(tmp_path)
    for name, sha in (("rw-a", "7"), ("rw-b", "8"), ("rw-c", "9")):
        collection.add(name, name, words=f"The words of {name}.", raw=sha * 64)
    real = collection.run(store)
    assert "coming_down" not in real["countries"]["rw"]  # a real run's changes are in its log
    assert collection.run(store, dry_run=True)["countries"]["rw"]["coming_down"] == {
        "records": [], "texts": [], "in_confidence": 0,
    }  # fmt: skip
    collection.docs["rw-b"]["decision"] = "revoked"
    collection.docs["rw-c"]["anonymisation"] = "partial"  # its names are withheld now
    before = public_records(store), public_texts(store)
    report = collection.run(store, dry_run=True)
    named = report["countries"]["rw"]["coming_down"]
    assert named["records"] == ["rw-b"] and named["texts"] == ["rw-b (en)"]
    assert named["in_confidence"] >= 1 and "rw-c" not in json.dumps(named)
    assert (public_records(store), public_texts(store)) == before


@pytest.mark.parametrize("code", ["aa-cemac", "aa-ohada", "rw"])
def test_a_regional_body_has_decisions_as_a_country_does(decisions, code):
    assert publish.decision_path(code).name == f"{code}-catalogue.json"
    assert publish.text_decision_path(code).name == f"{code}-text.json"
    assert publish.decide(code, "Ada Reviewer", 12, [], "", "")["jurisdiction"] == code
    assert publish.current_decision(code)["jurisdiction"] == code


def test_a_regional_bodys_approved_text_is_published(decisions, store, tmp_path):
    treaty = rwanda_law(
        place=Place(code="aa-cemac", name="CEMAC", level="regional"),
        identity=Identity(
            family="legislation", type="law", work_uri="/akn/aa-cemac/act/2026/9", title="Example Act"
        ),
    )
    collection = Collection(tmp_path, jurisdiction="aa-cemac")
    collection.add("aa-cemac-treaty", "aa-cemac-treaty", record=treaty)
    waiting = collection.run(store)["countries"]["aa-cemac"]
    assert waiting["blocked"].startswith("No catalogue decision for aa-cemac")  # the owner decides first
    publish.decide("aa-cemac", "Ada Reviewer", 12, [], "", "")
    publish.decide_text("aa-cemac", "Ada Reviewer", 12, EVIDENCE, **TEXT_DECISION)
    assert collection.run(store)["countries"]["aa-cemac"]["texts"]["published"] == 1
    assert public_texts(store) == [("aa-cemac-treaty", "en")]
    (place,) = store.load().jurisdictions
    assert (place.id, place.country_code) == ("aa-cemac", None)


@pytest.mark.parametrize("code", ["../rw", "aa-", "aa-CEMAC", "rw-kigali", "aa-ce/mac", "rwa", ""])
def test_nothing_else_names_a_decision_file(decisions, code):
    with pytest.raises(publish.Refused, match="regional body"):
        publish.decision_path(code)


def former_ids(store, work):
    return next(s for s in store.load().sources if s.id == work).former_ids


def test_a_document_merged_into_another_comes_down_with_the_kept_record_naming_it(
    both_decisions, store, tmp_path
):
    """DAT-01, D2 2026-12-06: the court's second upload of one judgment folded into the first by the reader
    (ingestion.nicn.fold_copies) leaves public view in the write that names it on the kept record, and is
    no take-down resting on a missing approval, so the mass take-down check does not count it."""
    collection = Collection(tmp_path)
    collection.add("rw-a", "rw-a")
    for n in range(6):
        collection.add(f"rw-a-r{n}", f"rw-a-r{n}", words=f"Copy {n}.", raw=str(n) * 64)
    collection.run(store)
    assert len(public_records(store)) == 7
    copies = [f"rw-a-r{n}" for n in range(6)]
    for doc in copies:
        del collection.docs[doc]
    collection.docs["rw-a"]["merged_ids"] = copies
    found = collection.run(store)  # six at once: more than the take-down check lets rest on no approval
    assert public_records(store) == ["rw-a"] and former_ids(store, "rw-a") == copies
    assert found["take_downs"]["rw"]["merged"] == 6 and found["take_downs"]["rw"]["taken_down"] == 0
    # The next run publishes the kept record again: what was merged into it stays.
    collection.run(store)
    assert former_ids(store, "rw-a") == copies
    # Approved again as its own document, a merged ID is refused (AR09; D2 as amended by the owner,
    # 19 December 2026, replacing the 6 December reversal): the v1 feed told its subscribers it was merged
    # and has no event to undo that. Nothing changes, twice over.
    collection.add("rw-a-r0", "rw-a-r0", words="Copy 0.", raw="0" * 64)
    collection.docs["rw-a"]["merged_ids"] = copies[1:]
    before = snapshot(store)
    for _ in range(2):
        found = collection.run(store)
        assert public_records(store) == ["rw-a"] and former_ids(store, "rw-a") == copies
        assert snapshot(store) == before
    assert "merged into another record" in collection.statuses()["rw-a-r0"]["reason"], found


def test_no_catalogue_write_makes_a_merged_id_public_again(both_decisions, store, tmp_path):
    """AR09: a write that skipped the run's planning check is refused under the write lock; nothing is
    written. Rows another run changed since are refused anyway (api.store.Conflict)."""
    from api.store import MergedRefused

    collection = Collection(tmp_path)
    collection.add("rw-a", "rw-a")
    collection.add("rw-x", "rw-x", words="A copy.", raw="5" * 64)
    collection.run(store)
    del collection.docs["rw-x"]
    collection.docs["rw-a"]["merged_ids"] = ["rw-x"]
    collection.run(store)
    assert former_ids(store, "rw-a") == ["rw-x"] and public_records(store) == ["rw-a"]
    before = snapshot(store)
    for unmerge in (False, True):
        corpus = store.load()
        next(r for r in corpus.rights if r.source_id == "rw-x").metadata_public = True
        if unmerge:  # the 6 December reversal, written in one save
            next(s for s in corpus.sources if s.id == "rw-a").former_ids = []
        with pytest.raises(MergedRefused):
            store.save(corpus)
        assert snapshot(store) == before


def test_a_merge_written_without_taking_the_merged_record_down_is_refused(both_decisions, store, tmp_path):
    """AG-AR09-01: a direct writer that names a public ID in another record's former_ids must take that ID
    out of public view in the same write, as publishing's merge does; otherwise nothing is written."""
    from api.store import MergedRefused

    collection = Collection(tmp_path)
    collection.add("rw-a", "rw-a")
    collection.add("rw-w", "rw-w", words="Another.", raw="6" * 64)
    collection.run(store)
    before = snapshot(store)
    corpus = store.load()
    next(s for s in corpus.sources if s.id == "rw-a").former_ids = ["rw-w"]  # rw-w left public
    with pytest.raises(MergedRefused):
        store.save(corpus)
    assert snapshot(store) == before


def test_a_merge_into_a_record_that_is_not_public_is_an_ordinary_take_down(both_decisions, store, tmp_path):
    collection = Collection(tmp_path)
    collection.add("rw-a", "rw-a")
    collection.add("rw-b", "rw-b", words="Another.", raw="8" * 64)
    collection.run(store)
    del collection.docs["rw-b"]
    collection.docs["rw-a"].update(merged_ids=["rw-b"], approved=False, decision="revoked")
    found = collection.run(store)
    assert public_records(store) == [] and found["take_downs"]["rw"]["merged"] == 0


def public_words(store):
    from rights.policy import public_corpus

    return {v.canonical_text.split("(1) ")[1].split("\n")[0] for v in public_corpus(store.load()).versions}


LEAD, CONTRIBUTION = "The lead opinion.", "A contribution."


@pytest.fixture
def shared(both_decisions, store, tmp_path):
    """A judgment's lead opinion and a contribution: one work, one language, each from its own file."""
    collection = Collection(tmp_path)
    collection.add("rw-lead", "rw-case", words=LEAD, raw="1" * 64)
    collection.add("rw-contribution", "rw-case", words=CONTRIBUTION, raw="2" * 64)
    collection.run(store)
    assert public_words(store) == {LEAD, CONTRIBUTION}
    assert all(v.prior_version_id is None for v in store.load().versions)  # neither replaces the other
    return collection


@pytest.mark.parametrize("change", [{"decision": "revoked"}, {"decision": "revoked", "approved": False}])
def test_a_document_comes_down_alone_though_another_shares_its_work_and_language(shared, store, change):
    shared.docs["rw-contribution"].update(change)
    summary = shared.run(store)["countries"]["rw"]
    assert public_words(store) == {LEAD} and summary["texts"]["withdrawn"] == 1
    statuses = shared.statuses()
    assert statuses["rw-contribution"]["text"] == "withdrawn" and statuses["rw-lead"]["text"] == "public"
    assert public_records(store) == ["rw-case"]  # the lead opinion is still approved


def test_a_document_held_comes_down_alone_though_another_shares_its_work_and_language(shared, store):
    shared.docs["rw-contribution"]["text_held"] = {"note": "words are masked"}
    shared.run(store)
    assert public_words(store) == {LEAD} and shared.statuses()["rw-contribution"]["text"] == "held"


def test_each_documents_history_is_its_own(shared, store):
    # The contribution's new file keeps its own earlier text; a correction of it replaces that one only.
    shared.approve("rw-contribution", "A contribution, reprinted.", raw="3" * 64)
    shared.run(store)
    assert public_words(store) == {LEAD, CONTRIBUTION, "A contribution, reprinted."}
    new = next(v for v in store.load().versions if "reprinted" in v.canonical_text)
    old = next(v for v in store.load().versions if CONTRIBUTION in v.canonical_text)
    assert new.prior_version_id == old.id  # its own earlier text, not the lead opinion
    shared.approve("rw-contribution", "A contribution, read again.", raw="3" * 64)
    shared.run(store)
    assert public_words(store) == {LEAD, CONTRIBUTION, "A contribution, read again."}
    # Edited: its text and its history stay. Revoked: both come down, and the lead opinion stays.
    edit(shared, "rw-contribution")
    shared.run(store)
    assert public_words(store) == {LEAD, CONTRIBUTION, "A contribution, read again."}
    shared.docs["rw-contribution"].update(
        decision="revoked",
        approvals=[
            {"decision": "revoked", "text_sha256": shared.docs["rw-contribution"]["bound"].text_sha256},
            *({"decision": "approved", "text_sha256": sha} for sha in (
                shared.docs["rw-contribution"]["bound"].text_sha256,
                *reversed(shared.docs["rw-contribution"]["earlier"]),
            )),
        ],
    )  # fmt: skip
    shared.run(store)
    assert public_words(store) == {LEAD}


def test_no_take_down_changes_what_a_record_says_of_its_texts(both_decisions, store, tmp_path):
    """A note that said which texts stand would mark out, by when it changes or when it does not, a text
    withdrawn for a reason that is not told. It says the same however a text came down."""

    def note_of(work):
        return next(s for s in store.load().sources if s.id == work).catalogue_note

    collection = Collection(tmp_path)
    collection.add("rw-lapses", "rw-lapses", words="Lapses.", raw="1" * 64)
    collection.add("rw-revoked", "rw-revoked", words="Revoked.", raw="2" * 64)
    collection.add("rw-withheld", "rw-withheld", words="Withheld.", raw="3" * 64)
    collection.add("rw-en", "rw-both", words="English.", raw="4" * 64)
    collection.add("rw-fr", "rw-both", "fr", words="French.", raw="5" * 64)
    collection.add("rw-keeps", "rw-keeps", words="Keeps.", raw="6" * 64)
    collection.run(store)
    works = ("rw-lapses", "rw-revoked", "rw-withheld", "rw-both", "rw-keeps")
    notes = {work: note_of(work) for work in works}
    assert len(set(notes.values())) == 1 and next(iter(notes.values())).startswith(publish.TEXT_NOTE)
    collection.docs["rw-fr"]["approved"] = False
    collection.docs["rw-withheld"]["anonymisation"] = "partial"
    collection.docs["rw-lapses"].update(approved=False)
    collection.docs["rw-revoked"].update(decision="revoked")
    collection.run(store)
    collection.run(store)
    assert {work: note_of(work) for work in works} == notes


def two_countries(tmp_path):
    publish.decide("ke", "Ada Reviewer", 12, [], "", "")
    publish.decide_text("ke", "Ada Reviewer", 12, EVIDENCE, **TEXT_DECISION)
    kenya = rwanda_law(
        place=Place(code="ke", name="Kenya", level="national"),
        identity=Identity(
            family="legislation", type="law", work_uri="/akn/ke/act/2026/9", title="Example Act"
        ),
    )
    collection = Collection(tmp_path)
    many(collection, 12)
    for number in range(12, 15):
        collection.add(
            f"ke-{number}", f"ke-{number}", words=f"Kenyan law {number}.", raw=f"{number:x}" * 64,
            jurisdiction="ke", record=kenya,
        )  # fmt: skip
    return collection


def test_a_mass_take_down_stops_nothing_someone_recorded_in_any_country(both_decisions, store, tmp_path):
    collection = two_countries(tmp_path)
    collection.run(store)
    everything = public_records(store)
    # Most of Rwanda is not there: a wrong collection, say. Revocations and withheld names still act.
    gone(collection, *(f"rw-{number}" for number in range(2, 12)))
    collection.docs["rw-1"]["approved"] = False
    collection.docs["rw-0"]["decision"] = "revoked"
    collection.docs["rw-1"]["anonymisation"] = "partial"
    collection.docs["ke-12"]["decision"] = "revoked"
    collection.docs["ke-13"]["anonymisation"] = "partial"
    collection.add("rw-new", "rw-new", words="New.", raw="e" * 64)
    with pytest.raises(publish.Refused, match="would take down") as refused:
        collection.run(store)
    assert "--allow-take-downs" in str(refused.value)
    # Details changed to withhold names are an edit, and that comes down; what is only missing does not.
    assert public_records(store) == sorted(set(everything) - {"rw-0", "rw-1", "ke-12"})
    texts = {work for work, _ in public_texts(store)}
    assert not texts & {"rw-0", "rw-1", "ke-12", "ke-13"} and "rw-2" in texts and "ke-14" in texts
    assert "rw-new" not in {s.id for s in store.load().sources}
    last = collection.runs()[-1]
    assert last["status"] == "failed" and last["summary"]["take_downs"]["ke"]["taken_down"] == 1


def named_judgment(
    names_withheld=False,
    summary=None,
    also_known_as=(),
    title="Ada Bello v Example Services Limited",
    url="https://www.judiciary.gov.rw/9",
    party="Ada Bello",
    relations=(),
):
    """A fictional judgment whose title names a party, who may be marked withheld."""
    return DocumentRecord(
        identity=Identity(
            family="judgment", type="judgment", work_uri="/akn/rw/judgment/2026/9",
            title=title, year=2026, alternative_titles=also_known_as,
        ),
        place=Place(code="rw", name="Rwanda", level="national"),
        expressions=(Expression(language="en", this_text=True),),
        publications=(Publication(kind="law_report", name="Court site", url=url),),
        events=(Event(kind="delivered", when=Dated(value=date(2026, 3, 1))),),
        relations=relations,
        status=Status(legal="decided"),
        text=TextInfo(
            form="court_copy", version=Version(label="As delivered"),
            summary=Summary(kind="editorial", text=summary, official=False) if summary else None,
        ),
        classification=Classification(hierarchy="judicial"),
        profile=JudgmentProfile(
            family="judgment", court=Court(name="High Court", code="hc", level="superior", seat="Kigali"),
            parties=(
                Party(name=party, role="appellant", anonymised=names_withheld),
                Party(name="Example Services Limited", role="respondent"),
            ),
            anonymisation="partial" if names_withheld else "none",
            anonymisation_reason="child" if names_withheld else None,
        ),
    )  # fmt: skip


@pytest.fixture
def case_named(both_decisions, store, tmp_path):
    collection = Collection(tmp_path)
    collection.add("rw-case", "rw-case", record=named_judgment())
    collection.run(store)
    assert public_records(store) == ["rw-case"]
    return collection


def title_of(store, work="rw-case"):
    return next(s for s in store.load().sources if s.id == work).title


def withheld_now(collection, summary=None):
    """The reviewer marks the name withheld and approves again: the approval is current."""
    collection.docs["rw-case"].update(anonymisation="partial", record=named_judgment(True, summary))


def test_a_public_title_naming_someone_withheld_comes_down_then_returns_without_the_name(case_named, store):
    withheld_now(case_named)
    first = case_named.run(store)
    assert public_records(store) == [] and public_texts(store) == []
    assert first["take_downs"]["rw"]["taken_down"] == 1
    assert case_named.statuses()["rw-case"]["details"] == "taken_down"
    case_named.run(store)
    assert public_records(store) == ["rw-case"] and "Bello" not in title_of(store)
    assert public_texts(store) == []  # its text stays withheld


def test_a_public_title_naming_someone_withheld_comes_down_when_its_details_are_refused(case_named, store):
    withheld_now(case_named, summary="Bello was dismissed while on leave.")
    case_named.run(store)
    assert public_records(store) == []
    summary = case_named.run(store)["countries"]["rw"]
    assert "would still name a withheld party" in summary["records_skipped"]["rw-case"]
    assert public_records(store) == []  # and stays down until the details are put right
    withheld_now(case_named)
    case_named.run(store)
    assert public_records(store) == ["rw-case"] and "Bello" not in title_of(store)


def test_a_public_title_naming_someone_withheld_comes_down_with_no_current_decision(
    case_named, store, both_decisions
):
    (both_decisions / "rw-catalogue.json").unlink()
    withheld_now(case_named)
    summary = case_named.run(store)["countries"]["rw"]
    assert "blocked" in summary and public_records(store) == [] and public_texts(store) == []


def test_details_naming_someone_withheld_come_down_then_the_record_returns_without_them(
    both_decisions, store, tmp_path
):
    """The title never named the party: the record's details alone did."""
    collection = Collection(tmp_path)
    collection.add("rw-case", "rw-case", record=named_judgment(title=NEUTRAL))
    collection.run(store)
    [source] = [s for s in store.load().sources if s.id == "rw-case"]
    assert source.details.case_parties[0].name == "Ada Bello"
    collection.docs["rw-case"].update(anonymisation="partial", record=named_judgment(True, title=NEUTRAL))
    collection.run(store)
    assert public_records(store) == []
    collection.run(store)
    assert public_records(store) == ["rw-case"]
    assert "Bello" not in json.dumps([s.model_dump(mode="json") for s in store.load().sources])


def marked_withheld(how, title=None):
    """The judgment a reviewer withholds a party of, by each way the form has, and what the form then says."""
    record = named_judgment(title=title or NEUTRAL)
    first, second = record.profile.parties
    profile, absent, form = {}, {}, {}
    if how == "one party":
        profile = {"parties": (first.model_copy(update={"anonymised": True}), second)}
        form = {"values": {"profile.parties": [{"name": first.name, "anonymised": "yes"}]}}
    elif how == "parties taken out":
        profile, absent = {"parties": ()}, {"profile.parties": Absent(reason="withheld")}
        form = {"absent": {"profile.parties": {"reason": "withheld"}}}
    else:  # the whole case, the name replaced
        hidden = first.model_copy(update={"anonymised": True, "name": publish.NAME_WITHHELD})
        profile = {"parties": (hidden, second), "anonymisation": "partial", "anonymisation_reason": "child"}
        form = {"anonymisation": "partial"}
    changed = {"profile": record.profile.model_copy(update=profile), "absent": absent}
    return {"record": record.model_copy(update=changed)} | form


@pytest.mark.parametrize("decided", [True, False], ids=["decided", "no decision"])
@pytest.mark.parametrize("approved", [True, False], ids=["approved", "waiting"])
@pytest.mark.parametrize("how", ["one party", "parties taken out", "name replaced"])
def test_a_name_withheld_in_any_way_leaves_the_public_details(
    both_decisions, store, tmp_path, how, approved, decided
):
    """C01, KF-LK-03: the details drop out for any of three marks, and what was public comes down for the same
    three: approved or waiting, and whether or not anything may replace it."""
    from rights.policy import public_corpus

    collection = Collection(tmp_path)
    collection.add("rw-case", "rw-case", record=named_judgment(title=NEUTRAL))
    collection.run(store)
    assert "Bello" in json.dumps(public_corpus(store.load()).model_dump(mode="json"))
    collection.docs["rw-case"].update(marked_withheld(how), approved=approved)
    if not decided:
        (both_decisions / "rw-catalogue.json").unlink()
    collection.run(store)
    assert public_records(store) == [] and public_texts(store) == []
    collection.run(store)
    assert "Bello" not in json.dumps(public_corpus(store.load()).model_dump(mode="json"))
    assert public_records(store) == (["rw-case"] if approved and decided else [])
    if approved and decided:  # back without the name, and not taken down again
        assert collection.run(store)["take_downs"]["rw"]["taken_down"] == 0


@pytest.mark.parametrize("how", ["one party", "parties taken out", "name replaced"])
def test_a_name_withheld_in_any_way_stays_out_of_a_title_that_keeps_it(case_named, store, how):
    """R01, KR-LK-01: the second run put the name back, because by then no public details gave it."""
    from rights.policy import public_corpus

    case_named.docs["rw-case"].update(marked_withheld(how, title="Ada Bello v Example Services Limited"))
    for run in range(4):
        case_named.run(store)
        assert "Bello" not in json.dumps(public_corpus(store.load()).model_dump(mode="json")), run
    other = "[Withheld]" if how == "parties taken out" else "Example Services Limited"
    assert title_of(store) == f"[Withheld] v {other}"


def test_a_name_taken_out_is_withheld_and_a_name_corrected_keeps_its_new_spelling():
    title = "Ada Bello v Example Services Limited"
    record = marked_withheld("name replaced", title=title)[
        "record"
    ]  # Example Services Limited is still named
    named = ["Ada Bello", "Exampl Services Limited", "Example Services", "EXAMPLE SERVICES LIMITED", ""]
    # A former spelling is no name of the party still named, and hides nothing of the name it has now.
    assert publish.withheld_names(record, named) == [
        "Ada Bello",
        "Exampl Services Limited",
        "Example Services",
    ]
    wording = publish.published_wording("rw-case", record, named)
    assert wording["title"] == "[Withheld] v Example Services Limited" and not wording["names_left"]
    link = "https://www.judiciary.gov.rw/judgments/x-v-example-services"
    assert not publish.named_in_link(link, named[1:3], ["Example Services Limited"])
    assert publish.named_in_link(link + "-ada-bello", named, ["Example Services Limited"])
    assert publish.withheld_names(named_judgment(), ["Ada Bello", "Musa Obi"]) == []  # it withholds nothing
    # Given otherwise than it was: not masked, so refused.
    other = named_judgment(title="Bello, Ada v Example").model_copy(update={"profile": record.profile})
    assert publish.published_wording("rw-case", other, named)["names_left"]


def test_a_name_is_known_from_the_history_or_from_what_is_public_alone():
    """LK-NEW-03: either source of names could be left out and no test said so."""
    from types import SimpleNamespace as Made

    record = marked_withheld("name replaced", title="Ada Bello v Example Services Limited")["record"]
    public = Made(details=Made(case_parties=(Made(name="Ada Bello"), Made(name="Example Services Limited"))))
    unknown, saved = Made(record=record, ever_named=()), Made(record=record, ever_named=("Ada Bello",))
    assert publish.no_longer_named(public, unknown) == ["Ada Bello"]
    assert publish.no_longer_named(None, saved) == ["Ada Bello"]
    assert publish.no_longer_named(None, unknown) == []


def two_alike(first="Mariam Bello", second="Maryam Bello", hidden=False, title=None):
    """A judgment between two people whose names are nearly the same; the first withheld by writing over it."""
    record = named_judgment(title=title or f"{first} v {second}")
    one, two = record.profile.parties
    one = one.model_copy(update={"name": publish.NAME_WITHHELD if hidden else first, "anonymised": hidden})
    profile = {"parties": (one, two.model_copy(update={"name": second}))}
    if hidden:
        profile |= {"anonymisation": "partial", "anonymisation_reason": "child"}
    return record.model_copy(update={"profile": record.profile.model_copy(update=profile)})


def test_a_party_with_nearly_the_same_name_does_not_excuse_one_withheld(both_decisions, store, tmp_path):
    """F01: "Maryam Bello" was taken for "Mariam Bello" spelt right, and the caption came back whole."""
    from rights.policy import public_corpus

    collection = Collection(tmp_path)
    collection.add("rw-case", "rw-case", record=two_alike())
    collection.run(store)
    assert "Mariam" in title_of(store)
    collection.docs["rw-case"].update(record=two_alike(hidden=True), anonymisation="partial")
    for run in range(4):
        collection.run(store)
        assert "Mariam" not in json.dumps(public_corpus(store.load()).model_dump(mode="json")), run
    assert title_of(store) == "[Withheld] v Maryam Bello"
    # A surname both have still points at the one withheld: the wording is refused until it is edited.
    named = ["Mariam Bello", "Maryam Bello"]
    assert publish.published_wording("rw-case", two_alike(hidden=True, title="Bello v Bello"), named)[
        "names_left"
    ]


def test_a_title_nobody_edited_is_not_published_under_a_placeholder(both_decisions, store, tmp_path):
    """F02: "[Withheld]" on the first record, and a name in the title that the Details never gave."""
    title = "Ada Bello v Example Services Limited"
    collection = Collection(tmp_path)
    collection.add("rw-case", "rw-case", **marked_withheld("name replaced", title=title), cleared=[])
    for _run in range(3):
        skipped = collection.run(store)["countries"]["rw"]["records_skipped"]["rw-case"]
        assert "its title and official link" in skipped and public_records(store) == []
    # The title edited, or the party named and marked: it is published without the name.
    collection.docs["rw-case"].update(
        marked_withheld("name replaced", title="[Withheld] v Example Services Ltd")
    )
    del collection.docs["rw-case"]["cleared"]  # read, and answered for
    collection.run(store)
    assert title_of(store) == "[Withheld] v Example Services Ltd"


def test_a_public_title_whose_name_the_details_never_gave_comes_down(both_decisions, store, tmp_path):
    """F02, already public: no party was ever named, so nothing but the title tells who it is."""
    title = "Ada Bello v Example Services Limited"
    nobody = named_judgment(title=title, also_known_as=("Re Ada Bello",))
    nobody = nobody.model_copy(update={"profile": nobody.profile.model_copy(update={"parties": ()})})
    nobody = nobody.model_copy(update={"absent": {"profile.parties": Absent(reason="unknown")}})
    collection = Collection(tmp_path)
    collection.add("rw-case", "rw-case", record=nobody)
    collection.run(store)
    assert "Bello" in title_of(store)
    hidden = {"absent": {"profile.parties": Absent(reason="withheld")}}
    form = {"absent": {"profile.parties": {"reason": "withheld"}}}
    collection.docs["rw-case"].update(form, record=nobody.model_copy(update=hidden), cleared=[])
    for _run in range(3):
        collection.run(store)
        assert public_records(store) == []
    clean = {"title": "[Withheld] v [Withheld]", "alternative_titles": ()}
    identity = nobody.identity.model_copy(update=clean)
    collection.docs["rw-case"].update(record=nobody.model_copy(update=hidden | {"identity": identity}))
    del collection.docs["rw-case"]["cleared"]
    collection.run(store)
    collection.run(store)
    assert public_records(store) == ["rw-case"]
    kept = [c.value for c in store.load().citations if c.source_id == "rw-case"]
    assert kept and not any("Bello" in value for value in kept)  # nor by the old name it was cited by


def the_kinds(record, ever_named=()):
    return [item["kind"] for item in publish.published_wording("rw-case", record, ever_named)["asked"]]


@pytest.mark.parametrize(
    "title",
    [
        "Ada Bello v Example Services Limited",
        "B | E | L | L | O v Example Services Limited",  # E01
        "B-E-L-L-O v Example Services Limited",  # AG-03
        "An Le v Example Services Limited",  # E02: each word is an ordinary one
        "Kigali v Example Services Limited",  # E02: where the court sits
        "José Costa v Jose Costa",  # D01, D03
        "Ada Bello [2026] RWHC 9 v The State",  # NM-01
        "B\u200bello v The State",  # KW-NM-03
        "[Withheld] v Example Services Limited",  # and one with nothing in it
    ],
)
def test_every_text_of_a_record_that_withholds_is_asked_about_whatever_is_in_it(title):
    record = one_named("Example Services Limited", title=title)
    asked = publish.published_wording("rw-case", record)["asked"]
    assert [item["kind"] for item in asked] == ["title", "link"] and asked[0]["text"] == title
    more = one_named(
        "Example Services Limited", title=title, summary="A made-up case.", also_known_as=("The case", "It")
    )
    cited = more.identity.model_copy(
        update={"citations": (RecordCitation(kind="other", text="Coram X, [2026] 9"),)}
    )
    more = more.model_copy(update={"identity": cited})
    kinds = the_kinds(more)
    assert set(kinds) == {"title", "citation", "summary", "name", "link"} and kinds[0] == "title"


def test_a_judge_withheld_is_asked_about_as_a_party_is_and_nothing_where_nothing_is_withheld():
    """E03, AG-04: every party named, the bench withheld, and the judge in the title."""
    record = named_judgment(title="In re Secret Judge, Ada Bello v Example Services Limited")
    assert the_kinds(record) == []
    hidden = record.model_copy(update={"absent": {"profile.bench": Absent(reason="withheld")}})
    asked = publish.published_wording("rw-case", hidden)["asked"]
    assert [item["kind"] for item in asked] == ["title", "link"]
    assert publish.not_cleared(asked, []) == "title and official link"
    assert publish.not_cleared(asked, [asked[0]["id"]]) == "official link"


def test_an_answer_is_about_those_very_characters():
    """D03: one answer never covers another spelling."""
    one, other = (one_named("The State", title=f"{name} v The State") for name in ("José", "Jose"))
    first, second = (publish.published_wording("rw-case", r)["asked"] for r in (one, other))
    assert publish.not_cleared(second, [item["id"] for item in first]) == "title"


@pytest.mark.parametrize("name", ["Café Nouveau", "O'Brien Stores", "Example"])
def test_an_answered_record_stays_public_night_after_night(both_decisions, store, tmp_path, name):
    """KW-NM-01: an answered word with an accent took the record down every other night."""
    collection = Collection(tmp_path)
    record = one_named(
        "Example Services Limited", title=f"[Withheld] v {name} Limited", summary=f"On {name}."
    )
    collection.add("rw-case", "rw-case", record=record, anonymisation="partial")
    for run in range(4):
        collection.run(store)
        assert public_records(store) == ["rw-case"], run


@pytest.mark.parametrize("unread", ["title", "summary", "name", "link"])
@pytest.mark.parametrize("title", ["[Withheld] v The State", publish.NAME_WITHHELD])
def test_a_public_record_comes_down_while_any_part_of_it_is_unread(
    both_decisions, store, tmp_path, unread, title
):
    """AG-E2: published before these questions were asked, it stayed up with a name in its link or another name."""
    collection = Collection(tmp_path)
    record = one_named(
        "The State",
        title=title,
        summary="On a fee.",
        also_known_as=("B-E-L-L-O [2026] RWHC 9",),
        url="https://www.judiciary.gov.rw/cases/b-e-l-l-o",
    )
    asked = publish.published_wording("rw-case", record)["asked"]
    collection.add("rw-case", "rw-case", record=record, anonymisation="partial")
    for run in range(3):
        collection.run(store)
        assert public_records(store) == ["rw-case"], run
    left = [item["id"] for item in asked if item["kind"] != unread]
    collection.docs["rw-case"].update(cleared=left)
    collection.run(store)
    assert public_records(store) == (["rw-case"] if len(left) == len(asked) else [])


@pytest.mark.parametrize("spelt", ["B | E | L | L | O", "B  -  E  -  L  -  L  -  O", "b_e_l_l_o"])
def test_a_known_name_spelt_out_is_refused_whatever_was_answered(spelt):
    """E01: the name the public record used to give, letter by letter."""
    record = one_named("The State", title=f"{spelt} v The State")
    assert publish.published_wording("rw-case", record, ["Bello"])["names_left"]
    link = "https://www.judiciary.gov.rw/cases/" + "%7C".join("BELLO")
    record = one_named("The State", title="[Withheld] v The State", url=link)
    assert publish.published_wording("rw-case", record, ["Bello"])["names_left"]
    plain = one_named("The State", title="A.B. v The State")
    assert not publish.published_wording("rw-case", plain, ["Bello"])["names_left"]


def test_the_words_quoted_for_a_detail_are_not_shown_where_something_is_withheld():
    record = named_judgment()
    quoted = record.expressions[0].model_copy(
        update={
            "authority": "equally_authentic",
            "authority_evidence": Evidence(source="document", page=1, quote="Before Secret Judge"),
        }
    )
    record = record.model_copy(update={"expressions": (quoted,)})
    assert publish.editions(record)[0].evidence.quote
    hidden = record.model_copy(update={"absent": {"profile.bench": Absent(reason="withheld")}})
    assert publish.editions(hidden)[0].evidence is None


@pytest.mark.parametrize("given", [
    {"title": "1. Ada Bello v Example Services Limited"},
    {"title": "Example Services Limited v (1) Ada Bello"},
    {"title": "ada bello v Example Services Limited"},
    {"title": "[Withheld] v Example Services Limited", "summary": "The appeal of Ada Bello"},
    {"title": "[Withheld] v Example Services Limited", "also_known_as": ("Ada Bello [2026] RWHC 9",)},
    {"title": "[Withheld] v Example Services Limited", "url": "https://www.judiciary.gov.rw/ada-bello.pdf"},
])  # fmt: skip
def test_a_name_the_details_never_gave_waits_for_a_person_wherever_it_stands(
    both_decisions, store, tmp_path, given
):
    """V01, PX-01: first published with "[Withheld]" over a party nobody had named."""
    from rights.policy import public_corpus

    record = named_judgment(True, party=publish.NAME_WITHHELD, **given)
    collection = Collection(tmp_path)
    collection.add("rw-case", "rw-case", record=record, anonymisation="partial", cleared=[])
    for _run in range(3):
        skipped = collection.run(store)["countries"]["rw"]["records_skipped"]["rw-case"]
        assert "nobody has confirmed" in skipped and public_records(store) == []
        assert "bello" not in json.dumps(public_corpus(store.load()).model_dump(mode="json")).casefold()
    # The approver answers for some of it: still not enough. For all of it: published as they said.
    asked = [item["id"] for item in publish.published_wording("rw-case", record)["asked"]]
    collection.docs["rw-case"]["cleared"] = asked[1:]
    collection.run(store)
    assert public_records(store) == []
    collection.docs["rw-case"]["cleared"] = asked
    for _run in range(3):  # and it is not taken down again for what was cleared
        collection.run(store)
        assert public_records(store) == ["rw-case"]


def one_named(shown, **given):
    """A judgment with one party written over with "[Withheld]", whom nothing ever named, and one shown."""
    record = named_judgment(True, party=publish.NAME_WITHHELD, **given)
    hidden, other = record.profile.parties
    parties = {"parties": (hidden, other.model_copy(update={"name": shown}))}
    return record.model_copy(update={"profile": record.profile.model_copy(update=parties)})


NAMES_IN_LINKS = [
    ("José Costa", "Jose Costa", "jos%C3%A9-costa.pdf"),
    ("José Costa", "Jose Costa", "jos%25C3%25A9-costa.pdf"),
    ("José Costa", "Jose Costa", "jos%E9-costa.pdf"),
    ("王明", "Example Services Limited", "%E7%8E%8B%E6%98%8E.pdf"),
    ("Мария Иванова", "Example Services Limited", "%D0%9C%D0%B0%D1%80%D0%B8%D1%8F-%D0%98%D0%B2%D0%B0%D0%BD%D0%BE%D0%B2%D0%B0.pdf"),
    ("محمد علي", "Example Services Limited", "?case=%D9%85%D8%AD%D9%85%D8%AF+%D8%B9%D9%84%D9%8A"),
]  # fmt: skip


@pytest.mark.parametrize(("hidden", "shown", "end"), NAMES_IN_LINKS)
def test_a_withheld_name_in_a_link_is_found_in_any_script(
    both_decisions, store, tmp_path, hidden, shown, end
):
    """D02: the letters outside ASCII were dropped, and the link came back after the first run."""
    url = f"https://www.judiciary.gov.rw/{end}"
    collection = Collection(tmp_path)
    record = two_alike(hidden, shown)
    pub = record.publications[0].model_copy(update={"url": url})
    collection.add("rw-case", "rw-case", record=record.model_copy(update={"publications": (pub,)}))
    collection.run(store)
    assert public_records(store) == ["rw-case"]
    withheld = two_alike(hidden, shown, hidden=True).model_copy(update={"publications": (pub,)})
    collection.docs["rw-case"].update(record=withheld, anonymisation="partial")
    for _run in range(4):
        collection.run(store)
        assert public_records(store) == []
    # First published with nobody ever named: the approver is asked about the link.
    asked = publish.published_wording("rw-case", withheld)["asked"]
    assert {"id": f"link:{url}", "kind": "link", "text": url} in asked


@pytest.mark.parametrize("first,second", [("José Costa", "Jose Costa"), ("Jose Costa", "José Costa")])
@pytest.mark.parametrize("title", [None, "JOSE COSTA v JOSE COSTA"])
def test_two_people_whose_names_differ_by_an_accent_are_two_people(
    both_decisions, store, tmp_path, first, second, title
):
    """V01: compared without accents, the party still named excused the one withheld."""
    collection = Collection(tmp_path)
    collection.add("rw-case", "rw-case", record=two_alike(first, second, title=title))
    collection.run(store)
    collection.docs["rw-case"].update(
        record=two_alike(first, second, hidden=True, title=title), anonymisation="partial"
    )
    for _run in range(4):
        collection.run(store)
        if title is None:
            assert public_records(store) == [] or title_of(store) == f"[Withheld] v {second}"
        else:  # nothing tells which is which, so one stands at most
            assert public_records(store) == [] or title_of(store).count("COSTA") <= 1


def test_a_company_shortened_in_the_title_is_the_company_named():
    """V13: "Ltd" for "Limited", where the party withheld shares a word of its name."""
    record = marked_withheld("name replaced", title="[Withheld] v Example Services Ltd")["record"]
    shown = publish.published_wording("rw-case", record, ["Ada Example", "Example Services Limited"])
    assert not shown["names_left"]


def test_one_party_withheld_is_masked_in_the_title_and_its_text_is_not_published(case_named, store):
    """KF-LK-03: "Withheld" on one party, with the choice for the whole case left at none."""
    record = named_judgment()
    first, second = record.profile.parties
    parties = (first.model_copy(update={"anonymised": True}), second)
    record = record.model_copy(update={"profile": record.profile.model_copy(update={"parties": parties})})
    form = {"profile.parties": [{"name": first.name, "anonymised": "yes"}]}
    case_named.docs["rw-case"].update(record=record, values=form)
    case_named.run(store)
    assert public_records(store) == []
    case_named.run(store)
    assert public_records(store) == ["rw-case"] and "Bello" not in title_of(store)
    assert public_texts(store) == []


def test_the_form_and_the_record_withhold_by_one_rule():
    from workbench.record_view import withheld_in

    assert not publish.withholds(named_judgment()) and not withheld_in({}, {})
    assert publish.withholds(named_judgment(True)) and withheld_in({"profile.anonymisation": "full"}, {})
    for how in ("one party", "parties taken out", "name replaced"):
        found = marked_withheld(how)
        values = {"profile.anonymisation": found.get("anonymisation")} | found.get("values", {})
        assert publish.withholds(found["record"]) and withheld_in(values, found.get("absent", {})), how
        assert publish.wording_hash("rw-case", found["record"]), how  # so its approver confirms the wording
    unknown = {"profile.parties": {"reason": "unknown"}}
    assert not withheld_in({"profile.parties": [{"name": "A", "anonymised": "no"}]}, unknown)


def test_an_alias_naming_someone_withheld_goes_with_the_title(both_decisions, store, tmp_path):
    """Aliases are never deleted by a save, so one the details no longer give must stop naming anyone, or
    the record is found by that name and taken down again at every other run."""
    collection = Collection(tmp_path)
    collection.add("rw-case", "rw-case", record=named_judgment(also_known_as=("The Bello case",)))
    collection.run(store)
    assert any("Bello" in c.value for c in store.load().citations)
    withheld_now(collection)
    collection.run(store)
    assert public_records(store) == []
    collection.run(store)
    assert public_records(store) == ["rw-case"]
    assert not any("Bello" in c.value for c in store.load().citations)
    collection.run(store)
    assert public_records(store) == ["rw-case"]


def test_a_record_that_no_longer_names_anyone_withheld_is_not_taken_down_again(case_named, store):
    withheld_now(case_named)
    case_named.run(store)
    case_named.run(store)
    assert public_records(store) == ["rw-case"]
    assert case_named.run(store)["take_downs"]["rw"]["taken_down"] == 0
    assert public_records(store) == ["rw-case"]


NEUTRAL = "In the matter of a child (High Court, 2026)"


def test_an_official_link_naming_someone_withheld_is_refused_however_it_spells_the_name(decisions):
    """A court's address can carry the parties' names: withheld, the record is not published with it."""
    decision = publish.decide("rw", "Ada Reviewer", 12, [], "", "")

    def entry(url, **changes):
        record = named_judgment(True, url=url, **({"title": NEUTRAL} | changes))
        confirmed = frozenset({publish.wording_hash("rw-case", record)})
        return publish.catalogue_entries(
            publish.Approved(
                "rw-case",
                record,
                ["en"],
                "A",
                datetime.now(UTC),
                confirmed,
                cleared=answered("rw-case", record),
            ),
            decision,
        )

    for url in (
        "https://www.judiciary.gov.rw/judgments/ada-bello-v-example-services",
        "https://www.judiciary.gov.rw/view?case=Ada+Bello",
        "https://www.judiciary.gov.rw/files/BELLO_v_EXAMPLE.pdf",
        "https://www.judiciary.gov.rw/files/Ada%20Bell%C3%B3.pdf",
    ):
        with pytest.raises(publish.Refused, match="official link would still name a withheld party"):
            entry(url)
    # A name whose words are too short to stand alone is still found whole.
    with pytest.raises(publish.Refused, match="official link would still name"):
        entry("https://www.judiciary.gov.rw/j/ado-obi-v-state", party="Ado Obi")
    assert str(entry("https://www.judiciary.gov.rw/judgments/2026/9")["source"].canonical_url).endswith("/9")
    # The host is the publisher's, never a party's.
    assert entry("https://bello.example.org/judgments/9")["source"].title == NEUTRAL


def test_a_public_record_whose_link_names_someone_withheld_stays_down_until_the_link_is_put_right(
    both_decisions, store, tmp_path
):
    naming = "https://www.judiciary.gov.rw/judgments/ada-bello-v-example"
    collection = Collection(tmp_path)
    collection.add("rw-case", "rw-case", record=named_judgment(title=NEUTRAL, url=naming))
    collection.run(store)
    assert public_records(store) == ["rw-case"]
    collection.docs["rw-case"].update(
        anonymisation="partial", record=named_judgment(True, title=NEUTRAL, url=naming)
    )
    assert collection.run(store)["take_downs"]["rw"]["taken_down"] == 1
    assert public_records(store) == []
    summary = collection.run(store)["countries"]["rw"]
    assert "official link would still name a withheld party" in summary["records_skipped"]["rw-case"]
    assert public_records(store) == []
    collection.docs["rw-case"]["record"] = named_judgment(True, title=NEUTRAL)
    collection.run(store)
    assert public_records(store) == ["rw-case"]


def test_a_public_title_naming_someone_withheld_by_short_words_comes_down_too(
    both_decisions, store, tmp_path
):
    """No word of "Ado Obi" is long enough to be told from any other on its own, but the whole name is."""
    title = "Ado Obi v Example Services Limited"
    collection = Collection(tmp_path)
    collection.add("rw-case", "rw-case", record=named_judgment(title=title, party="Ado Obi"))
    collection.run(store)
    collection.docs["rw-case"].update(
        anonymisation="partial", record=named_judgment(True, title=title, party="Ado Obi")
    )
    assert collection.run(store)["take_downs"]["rw"]["taken_down"] == 1
    assert public_records(store) == []
    collection.run(store)
    assert public_records(store) == ["rw-case"] and title_of(store) == "[Withheld] v Example Services Limited"


def test_a_text_is_built_only_to_publish_it_one_country_at_a_time(
    both_decisions, store, tmp_path, monkeypatch
):
    """A run reads every approval first, without the texts, which are the bulk of what it could hold; each
    country's texts are built when it publishes them and let go with it."""
    collection = two_countries(tmp_path)
    collection.run(store)
    collection.asked.clear()
    marks = []
    take_down, publish_texts = publish.take_down, publish.publish_texts

    def counting_take_down(*args, **kwargs):
        marks.append(len(collection.asked))
        return take_down(*args, **kwargs)

    def counting_texts(*args, **kwargs):
        marks.append(len(collection.asked))
        return publish_texts(*args, **kwargs)

    monkeypatch.setattr(publish, "take_down", counting_take_down)
    monkeypatch.setattr(publish, "publish_texts", counting_texts)
    collection.run(store, full=True)  # an explicit reconciliation builds every text, a country at a time
    first_write = marks[0]
    assert all(not with_text for _, with_text in collection.asked[:first_write])
    built = [doc[:2] for doc, with_text in collection.asked if with_text]
    assert built and collection.asked[first_write:] and all(w for _, w in collection.asked[first_write:])
    assert built == sorted(built)  # a country at a time


# --- a run that cannot tell what is approved, or looks wrong, does nothing and says so ---------------


def test_a_run_that_cannot_read_an_approval_publishes_nothing_and_takes_nothing_down(
    both_decisions, store, tmp_path
):
    collection = Collection(tmp_path)
    collection.add("rw-a", "rw-a")
    collection.add("rw-b", "rw-b", words="Another.", raw="8" * 64)
    collection.run(store)
    before = snapshot(store)
    collection.add("rw-new", "rw-new", words="New.", raw="6" * 64)
    collection.docs["rw-a"]["approved"] = False
    collection.unreadable = {"rw-new"}  # read last: everything is read before anything is written
    with pytest.raises(ConnectionError):
        collection.run(store)
    assert snapshot(store) == before
    last = collection.runs()[-1]
    assert last["status"] == "failed" and "went away" in last["error"]


def test_a_run_whose_approvals_cannot_be_listed_is_recorded_as_failed(both_decisions, store, tmp_path):
    collection = Collection(tmp_path)
    collection.add("rw-a", "rw-a")
    collection.run(store)
    before = snapshot(store)

    def unreadable():
        raise ConnectionError("the review database went away")

    collection.approved_ids = unreadable
    with pytest.raises(ConnectionError):
        collection.run(store)
    assert snapshot(store) == before and collection.runs()[-1]["status"] == "failed"


def test_an_empty_read_of_the_approvals_is_refused_while_reviewed_texts_are_public(
    both_decisions, store, tmp_path
):
    collection = Collection(tmp_path)
    collection.add("rw-a", "rw-a")
    collection.run(store)
    before = snapshot(store)
    collection.docs = {}
    with pytest.raises(publish.Refused, match="names no approval"):
        collection.run(store)
    assert snapshot(store) == before
    assert "names no approval" in collection.runs()[-1]["error"]
    # An operator who has looked may let it through, naming how many may come down.
    collection.run(store, allow_take_downs=1)
    assert public_texts(store) == []


def test_a_collection_that_holds_none_of_the_approved_documents_is_refused(both_decisions, store, tmp_path):
    collection = Collection(tmp_path)
    collection.add("rw-a", "rw-a")
    collection.run(store)
    before = snapshot(store)
    collection.documents = lambda: []  # ALVARY_REVIEW_COLLECTIONS points somewhere else
    with pytest.raises(publish.Refused, match="holds none"):
        collection.run(store)
    assert snapshot(store) == before and collection.runs()[-1]["status"] == "failed"


def gone(collection, *docs):
    """These documents leave the collection, their approvals still on record: no approval found for them."""
    named = collection.approved_ids()
    collection.approved_ids = lambda: named | set(collection.docs)
    for doc in docs:
        del collection.docs[doc]


def many(collection, count):
    for number in range(count):
        collection.add(f"rw-{number}", f"rw-{number}", words=f"Law number {number}.", raw=f"{number:x}" * 64)


def test_a_mass_of_missing_documents_is_refused_as_a_wrong_collection_until_an_operator_accepts_it(
    both_decisions, store, tmp_path
):
    collection = Collection(tmp_path)
    many(collection, 12)
    collection.run(store)
    before = snapshot(store)
    gone(collection, *list(collection.docs))  # a collection of another country's documents, say
    collection.add("rw-new", "rw-new", words="New.", raw="e" * 64)
    with pytest.raises(publish.Refused, match="would take down"):
        collection.run(store)
    assert snapshot(store) == before  # not even the new approval: the whole run is refused
    last = collection.runs()[-1]
    assert last["status"] == "failed" and "--allow-take-downs" in last["error"]
    with pytest.raises(publish.Refused, match="would take down"):
        collection.run(store, allow_take_downs=5)  # fewer than it would take down
    assert snapshot(store) == before
    collection.run(store, allow_take_downs=12)
    assert public_records(store) == ["rw-new"]


def test_a_few_missing_documents_come_down_without_asking(both_decisions, store, tmp_path):
    collection = Collection(tmp_path)
    many(collection, 12)
    collection.run(store)
    gone(collection, "rw-0", "rw-1")
    collection.run(store)
    assert len(public_records(store)) == 10 and len(public_texts(store)) == 10


def test_every_public_document_of_a_small_country_missing_at_once_is_refused(both_decisions, store, tmp_path):
    collection = Collection(tmp_path)
    many(collection, 2)
    collection.run(store)
    gone(collection, "rw-0", "rw-1")
    collection.add("ke-0", "ke-0", words="Kenyan.", raw="e" * 64, jurisdiction="ke")
    with pytest.raises(publish.Refused, match="would take down"):
        collection.run(store)
    assert len(public_records(store)) == 2


def test_a_lone_public_document_may_come_down(both_decisions, store, tmp_path):
    collection = Collection(tmp_path)
    many(collection, 1)
    collection.run(store)
    gone(collection, "rw-0")
    collection.add("ke-0", "ke-0", words="Kenyan.", raw="e" * 64, jurisdiction="ke")
    collection.run(store)
    assert public_records(store) == [] and public_texts(store) == []


def test_revocations_are_decisions_someone_took_so_no_count_holds_them_back(both_decisions, store, tmp_path):
    collection = Collection(tmp_path)
    many(collection, 12)
    collection.run(store)
    for number in range(10):
        collection.docs[f"rw-{number}"]["decision"] = "revoked"
    collection.run(store)
    assert public_records(store) == ["rw-10", "rw-11"] and len(public_texts(store)) == 2


def test_a_failure_while_publishing_comes_after_every_take_down(both_decisions, store, tmp_path, monkeypatch):
    collection = Collection(tmp_path)
    many(collection, 3)
    collection.run(store)
    collection.docs["rw-0"]["decision"] = "revoked"

    def broken(*_args, **_kwargs):
        raise publish.Refused("the rights record would not serve this text")

    monkeypatch.setattr(publish, "publish_records", broken)
    with pytest.raises(publish.Refused):
        collection.run(store)
    assert ("rw-0", "en") not in public_texts(store)
    assert collection.runs()[-1]["status"] == "failed"


def test_nothing_an_operator_holds_back_is_published_again(both_decisions, store, tmp_path):
    collection = Collection(tmp_path)
    collection.add("rw-a", "rw-a")
    collection.add("rw-b", "rw-b", words="Another.", raw="8" * 64)
    collection.run(store)
    corpus = store.load()
    held = {r.source_id: r for r in corpus.rights}
    # A text held for privacy with its record public, and a record withdrawn confidentially.
    corpus.rights = [
        held["rw-a"].model_copy(update={"privacy_status": "blocked"}),
        held["rw-b"].model_copy(update={"privacy_status": "blocked", "metadata_public": False}),
    ]
    store.save(corpus)
    summary = collection.run(store)["countries"]["rw"]
    assert public_texts(store) == [] and public_records(store) == ["rw-a"]
    assert "privacy review is blocked" in summary["texts_skipped"]["rw-a"]
    assert "rw-b" in summary["records_skipped"]
    rights = {r.source_id: r for r in store.load().rights}
    assert rights["rw-a"].privacy_status == "blocked" and rights["rw-b"].privacy_status == "blocked"
    assert not rights["rw-b"].metadata_public


def test_a_work_held_back_stays_unpublished_after_a_work_whose_text_was_decided(
    both_decisions, store, tmp_path, monkeypatch
):
    """A work an operator held back before it was ever public (corpus.privacy_hold) is skipped however
    many works come before it in the run, a work with a published text among them (findings, 2026-11-19:
    the loop reused the name of the holds for that work's source, and every later hold was missed)."""
    collection = Collection(tmp_path)
    collection.add("rw-a", "rw-a")
    collection.run(store)
    assert public_texts(store) == [("rw-a", "en")]
    collection.add("rw-b", "rw-b", words="Another.", raw="8" * 64)
    collection.add("rw-c", "rw-c", words="A third.", raw="9" * 64)
    monkeypatch.setattr(publish, "privacy_holds", lambda store: {"rw-b", "rw-c"})
    summary = collection.run(store)["countries"]["rw"]
    assert public_records(store) == ["rw-a"]
    assert "confidential reason" in summary["records_skipped"]["rw-b"]
    assert "confidential reason" in summary["records_skipped"]["rw-c"]


@pytest.mark.parametrize(
    "printed, name, published",
    [
        ("Obi v The State", "Obi", "[Withheld] v The State"),
        ("EZE v. Okafor", "Eze", "[Withheld] v. Okafor"),
        ("Ọláwálé v Example Bank", "Olawale", "[Withheld] v Example Bank"),
        ("Olawale v Example Bank", "Ọláwálé", "[Withheld] v Example Bank"),
        ("N’Diaye v Example", "N'Diaye", "[Withheld] v Example"),
        ("NDIAYE v Example", "N'Diaye", "[Withheld] v Example"),
        ("Ada Obi v Example", "Ada Obi", "[Withheld] v Example"),
    ],
)
def test_a_withheld_name_is_found_whatever_its_case_accents_apostrophes_or_length(printed, name, published):
    """Consolidated findings item 32: names of two or three letters, or with accents, were published."""
    assert publish.withhold(printed, [name]) == published
    assert not publish.still_named([published], [name])


def test_a_withheld_name_given_otherwise_is_refused_and_another_word_holding_it_is_left_alone():
    assert publish.withhold("Obi Ada v Example", ["Ada Obi"]) == "Obi Ada v Example"  # reversed: not replaced
    assert publish.still_named(["Obi Ada v Example"], ["Ada Obi"])  # … so refused
    assert publish.still_named(["In re Obi (a minor)"], ["Ada Obi"])  # in part
    assert publish.still_named(["Diaye v Example"], ["N'Diaye"])  # without its first letter
    untouched = "Somali Bahrain Trading v Example"  # "Ali Bah" is no part of these words
    assert publish.withhold(untouched, ["Ali Bah"]) == untouched
    assert not publish.still_named([untouched], ["Ali Bah"])
    assert not publish.still_named(["Federal Republic of Nigeria v [Withheld]"], ["Ada Obi"])
    assert not publish.still_named(["A v B"], ["A. Obi"]) and publish.still_named(["Obi v B"], ["A. Obi"])


def test_a_record_with_names_withheld_is_published_only_with_the_wording_its_approver_confirmed(decisions):
    """The approver sees the title, citation and summary as they will be published and confirms them; a
    record whose wording was not confirmed, or has changed since, is refused (findings item 32)."""
    decision = publish.decide("rw", "Ada Reviewer", 12, [], "", "")
    record = named_judgment(True, summary="The appellant, a child, was dismissed.")
    shown = publish.published_wording("rw-case", record)
    assert shown["title"] == "[Withheld] v Example Services Limited" and not shown["names_left"]

    cleared = frozenset(item["id"] for item in shown["asked"])  # the summary, which nobody else can read

    def entry(confirmed, cleared=cleared):
        item = publish.Approved(
            "rw-case", record, ["en"], "A", datetime.now(UTC), frozenset(confirmed), cleared=cleared
        )
        return publish.catalogue_entries(item, decision)

    with pytest.raises(publish.Refused, match="not given in its title, summary and official link"):
        entry({publish.wording_hash("rw-case", record)}, frozenset())
    with pytest.raises(publish.Refused, match="confirming its title, citation and summary"):
        entry(set())
    earlier = publish.wording_hash("rw-case", named_judgment(True, summary="Another summary."))
    with pytest.raises(publish.Refused, match="confirming its title, citation and summary"):
        entry({earlier})
    assert entry({publish.wording_hash("rw-case", record)})["source"].title == shown["title"]
    assert publish.wording_hash("rw-case", named_judgment(False)) is None  # nothing withheld, nothing asked


def test_an_unconfirmed_approval_keeps_a_record_with_names_withheld_from_the_catalogue(case_named, store):
    withheld_now(case_named)
    case_named.docs["rw-case"]["unconfirmed"] = True
    case_named.run(store)  # comes down: it names someone withheld
    summary = case_named.run(store)["countries"]["rw"]
    assert "confirming its title, citation and summary" in summary["records_skipped"]["rw-case"]
    assert public_records(store) == []
    case_named.docs["rw-case"]["unconfirmed"] = False
    case_named.run(store)
    assert public_records(store) == ["rw-case"] and "Bello" not in title_of(store)


def test_the_records_command_takes_down_a_text_naming_someone_now_withheld_as_a_run_does(
    decisions, store, tmp_path
):
    """Consolidated findings item 34: two passes of `records` after a name was withheld left its text
    public, where a run takes it down."""
    publish.decide("rw", "Ada Reviewer", 12, [], "", "")
    publish.decide_text("rw", "Ada Reviewer", 12, EVIDENCE, **{**TEXT_DECISION, "types": ["act", "judgment"]})
    collection = Collection(tmp_path)
    collection.add("rw-case", "rw-case", record=named_judgment())
    collection.run(store)
    assert public_records(store) == ["rw-case"] and public_texts(store) == [("rw-case", "en")]
    collection.docs["rw-case"].update(anonymisation="partial", record=named_judgment(True))
    decision = publish.current_decision("rw")

    def records():
        return publish.records_only(collection, collection, collection, store, "rw", decision)

    first = records()
    assert public_records(store) == [] and public_texts(store) == []
    assert first["texts_taken_down"] and first["taken_down"] == ["rw-case"]
    records()
    assert public_records(store) == ["rw-case"] and "Bello" not in title_of(store)
    assert public_texts(store) == []  # the text stays withheld


def test_a_revoked_approval_is_no_accepted_history_even_when_a_newer_one_follows_before_any_run():
    """Consolidated findings item 38: approve X, revoke it, approve Y, all before a run: X stayed as
    accepted history, so a public X could stay up beside Y."""

    def decided(decision, sha):
        return {"decision": decision, "text_sha256": sha}

    approved_x, revoked, approved_y = (
        decided("approved", "x"),
        decided("revoked", "x"),
        decided("approved", "y"),
    )
    assert publish.accepted_history([approved_y, revoked, approved_x]) == {"y"}  # newest first
    assert publish.accepted_history([approved_y, approved_x]) == {"x", "y"}  # a history, kept
    # A revocation recorded against a text since edited still takes away the one it revoked.
    assert publish.accepted_history([approved_y, decided("revoked", "x2"), approved_x]) == {"y"}
    assert publish.accepted_history([decided("approved", "x"), revoked, approved_x]) == {
        "x"
    }  # approved again
    assert publish.accepted_history([]) == set()


def test_a_text_whose_approval_was_revoked_comes_down_though_a_newer_one_was_approved_before_the_run(
    both_decisions, store, tmp_path
):
    from rights.policy import public_corpus

    collection = Collection(tmp_path)
    collection.add("rw-law", "rw-law", words="The Fund shall lend.", raw="7" * 64)
    collection.run(store)
    [first] = public_corpus(store.load()).versions
    collection.approve("rw-law", "The Fund shall lend to students.", raw="8" * 64)  # read from another file
    newer = collection.docs["rw-law"]["bound"].text_sha256
    collection.docs["rw-law"]["approvals"] = [
        {"decision": "approved", "text_sha256": newer},
        {"decision": "revoked", "text_sha256": first.content_hash},  # the first approval was revoked
        {"decision": "approved", "text_sha256": first.content_hash},
    ]
    collection.run(store)
    assert {v.content_hash for v in public_corpus(store.load()).versions} == {newer}


def test_mirror_provenance_uses_official_source_url_for_published_version(both_decisions, store, tmp_path):
    """For a collection retrieved via a mirror (retrieval_mirror set), the published SourceVersion uses
    the official publication URL from the catalogue Source rather than the mirror's retrieval URL, while
    preserving raw_hash and retrieved_at; non-mirror collections keep provenance['url']."""
    collection = Collection(tmp_path)
    collection.add("rw-mirror", "rw-mirror", words="Mirrored text.", raw="1" * 64)
    collection.add("rw-direct", "rw-direct", words="Direct text.", raw="2" * 64)
    collection.manifest_for = lambda doc: (
        {"retrieval_mirror": "https://placng.org/"} if doc == "rw-mirror" else {}
    )
    collection.provenance = lambda doc: {
        "url": "https://placng.org/i/wp-content/uploads/2024/05/act.pdf"
        if doc == "rw-mirror"
        else "https://www.minijust.gov.rw/direct.pdf",
        "retrieved_at": "2026-10-09T06:41:17+00:00",
        "sha256": collection.docs[doc]["raw"],
    }
    collection.run(store)
    versions = {v.source_id: v for v in store.load().versions}
    assert str(versions["rw-mirror"].canonical_url) == "https://www.minijust.gov.rw/official-gazette"
    assert versions["rw-mirror"].raw_hash == "1" * 64
    assert versions["rw-mirror"].retrieved_at == datetime(2026, 10, 9, 6, 41, 17, tzinfo=UTC)
    assert str(versions["rw-direct"].canonical_url) == "https://www.minijust.gov.rw/direct.pdf"


def test_missing_publication_name_with_publication_url_reports_accurate_skip_reason(decisions):
    """When Details hold publication.url without publication.name, record_view omits the Publication and
    catalogue_entries must explain that the publication name is missing rather than claiming no link."""
    decision = publish.decide("rw", "Ada Reviewer", 12, [], "", "")
    item = publish.Approved(
        "rw-no-name",
        rwanda_law(publications=()),
        ["en"],
        "Ada Reviewer",
        datetime.now(UTC),
        has_publication_url=True,
    )
    with pytest.raises(publish.Refused, match="official publication link has no publication name"):
        publish.catalogue_entries(item, decision)


def test_published_work_aliases_publish_onto_seeded_id_and_reject_duplicate_targets(
    decisions, store, tmp_path
):
    """Approach 1 alias map: approving ng-act-2-2025 publishes its catalogue record and full text onto
    the seeded ng-isa-2025 work id without creating a duplicate source or losing seeded amendments, and
    a subsequent seed() preserves the published full text."""
    from api.store import seed

    seed(store)
    publish.decide("ng", "Ada Reviewer", 12, [], "", "")
    publish.decide_text("ng", "Ada Reviewer", 12, EVIDENCE, **TEXT_DECISION)
    ng_record = rwanda_law(
        identity=Identity(
            family="legislation",
            type="act",
            work_uri="/akn/ng/act/2025/2",
            title="Investments and Securities Act, 2025",
            year=2025,
            citations=(RecordCitation(kind="official", text="Investments and Securities Act, 2025"),),
        ),
        place=Place(code="ng", name="Nigeria", level="national"),
        issued_by=(Body(name="National Assembly", kind="legislature", id="national_assembly"),),
        expressions=(Expression(language="en", authority="authoritative", this_text=True),),
        publications=(
            Publication(
                kind="gazette",
                name="Federal Republic of Nigeria Official Gazette",
                url="https://sec.gov.ng/isa-2025.pdf",
            ),
        ),
    )

    collection = Collection(tmp_path, jurisdiction="ng")
    collection.add("ng-act-2-2025", "ng-act-2-2025", record=ng_record, words="Section 1. Short title.")
    summary = collection.run(store)["countries"]["ng"]
    assert (
        summary["records"]["updated"] == 1
        and summary["records"]["published"] == 0
        and summary["texts"]["published"] == 1
    )
    assert "ng-isa-2025" in public_records(store) and "ng-act-2-2025" not in public_records(store)
    assert public_texts(store) == [("ng-isa-2025", "en")]
    assert any(a.id == "amendment-ng-isa-2025-repeals-ng-isa-2007" for a in store.load().amendments)

    # Re-running seed() (as migrate does on release) keeps the published text on ng-isa-2025.
    seed(store)
    assert public_texts(store) == [("ng-isa-2025", "en")]

    # Two distinct works resolving to the same published id must be refused rather than silently merged.
    collection.add("ng-isa-2025", "ng-isa-2025", record=ng_record, words="Duplicate.", raw="8" * 64)
    with pytest.raises(publish.Refused, match="share published work id"):
        publish.from_workbench(collection, collection, collection, "ng")


def test_dry_run_simulates_records_into_texts_without_writing_and_returns_all_skips(
    both_decisions, store, tmp_path
):
    """run(dry_run=True) simulates records into texts in memory (so newly eligible works are not
    falsely skipped as missing a catalogue record), returns uncapped skip maps (>50), and writes
    nothing to the public corpus store or publication log."""
    collection = Collection(tmp_path)
    collection.add("rw-good", "rw-good", words="Ready to publish.", raw="1" * 64)
    for i in range(55):
        collection.add(
            f"rw-skip-{i:02d}",
            f"rw-skip-{i:02d}",
            record=rwanda_law(publications=()),
            words=f"Skipped {i}.",
            raw=f"{i:064x}",
        )
    summary = collection.run(store, dry_run=True)
    assert summary["dry_run"] is True and summary["run"] is None
    rw = summary["countries"]["rw"]
    assert rw["records"]["published"] == 1 and rw["texts"]["published"] == 1
    assert len(rw["records_skipped"]) == 55
    assert "rw-good" not in rw["texts_skipped"]
    assert public_records(store) == [] and public_texts(store) == []
    assert collection.runs() == [] and collection.statuses() == {}


# ---------- texts the record page cannot show: published, and named (operations.record_page) ----------
def _largest_answers(store) -> dict[str, int]:
    """Each public text's largest answer on the record page, by its record, as the site would send it."""
    from operations import record_page

    held = store.load()
    records = {s.id: s for s in held.sources}
    sizes = {}
    for text in held.versions:
        nodes = [n for n in held.structure if n.version_id == text.id]
        sizes[text.source_id] = record_page.largest_answer(text, [text], nodes, records[text.source_id])
    return sizes


def _scratch_store():
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool

    from api.store import Store, metadata

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    metadata.create_all(engine)
    return Store(engine)


def test_a_text_too_large_for_the_record_page_is_published_and_named_by_the_dry_run_and_the_run(
    decisions, store, tmp_path, monkeypatch
):
    from fastapi.testclient import TestClient

    from api import site

    work = "ng-example-act-2023"
    decision = publish.decide_text("ng", "Ada Reviewer", 12, EVIDENCE, **TEXT_DECISION)
    # What its answer will weigh, from the same text published elsewhere: an ID is as long anywhere.
    elsewhere = _scratch_store()
    catalogue_with_record(elsewhere)
    expected = publish.publish_texts(elsewhere, "ng", publish.Texts(approved=[approved_text()]), decision)
    assert expected["too_large_for_record_page"] == []  # under the bound nothing is named
    size = _largest_answers(elsewhere)[work]
    assert 0 < size < reader.MAX_TEXT_BYTES

    def publishing(dry_run):
        return publish.publish_texts(
            store, "ng", publish.Texts(approved=[approved_text()]), decision, dry_run=dry_run
        )

    def named(version, bound):
        return {
            "text": f"{work} (en)",
            "document": work,
            "version": version,
            "why": f"its answer is up to {size:,} bytes; the page reads at most {bound:,}",
        }

    catalogue_with_record(store)
    client = TestClient(site.create_site_app(store, tmp_path))
    # The largest answer is the one to a link that names a text and a language the record does not have.
    stale = {"version": "ver-replaced", "language": "zz"}
    # Just under, an answer of exactly the bound: the dry run names nothing and reports what it did before.
    monkeypatch.setattr(reader, "MAX_TEXT_BYTES", size)
    dry = publishing(dry_run=True)
    assert dry["too_large_for_record_page"] == [] and store.load().versions == []
    assert {key: len(value) for key, value in dry.items()} == {key: len(v) for key, v in expected.items()}
    # Just over: the dry run names the text it would publish, and writes nothing.
    monkeypatch.setattr(reader, "MAX_TEXT_BYTES", size - 1)
    dry = publishing(dry_run=True)
    assert dry["too_large_for_record_page"] == [named(dry["published"][0]["version"], size - 1)]
    assert store.load().versions == []
    # The run publishes it all the same, and names it; the page is refused it, as the report said.
    done = publishing(dry_run=False)
    (version,) = store.load().versions
    assert [entry["document"] for entry in done["published"]] == [work] and done["skipped"] == {}
    assert done["too_large_for_record_page"] == [named(version.id, size - 1)]
    assert public_texts(store) == [(work, "en")]
    assert client.get(f"/sources/{work}/text", params=stale).status_code == 413
    # It is named for as long as it is public and too large: by a run that has nothing new to publish,
    again = publishing(dry_run=False)
    assert again["unchanged"] == [work] and again["too_large_for_record_page"] == [
        named(version.id, size - 1)
    ]
    # and no longer once the page can take it.
    monkeypatch.setattr(reader, "MAX_TEXT_BYTES", size)
    assert publishing(dry_run=True)["too_large_for_record_page"] == []
    assert client.get(f"/sources/{work}/text", params=stale).status_code == 200


def test_a_text_with_more_nodes_than_one_answer_holds_is_published_and_named(
    decisions, store, tmp_path, monkeypatch
):
    from fastapi.testclient import TestClient

    from api import catalogue, site

    work = "ng-example-act-2023"
    decision = publish.decide_text("ng", "Ada Reviewer", 12, EVIDENCE, **TEXT_DECISION)
    catalogue_with_record(store)
    nodes = len(approved_text().text.structure.nodes)

    def publishing(dry_run):
        return publish.publish_texts(
            store, "ng", publish.Texts(approved=[approved_text()]), decision, dry_run=dry_run
        )

    monkeypatch.setattr(catalogue, "MAX_STRUCTURE_ROWS", nodes)  # just under: as many as one answer holds
    assert publishing(dry_run=True)["too_large_for_record_page"] == []
    monkeypatch.setattr(catalogue, "MAX_STRUCTURE_ROWS", nodes - 1)  # just over
    why = f"its structure has {nodes:,} nodes; one answer holds at most {nodes - 1:,}"
    (dry,) = publishing(dry_run=True)["too_large_for_record_page"]
    assert (dry["text"], dry["document"], dry["why"]) == (f"{work} (en)", work, why)
    assert store.load().versions == []
    (done,) = publishing(dry_run=False)["too_large_for_record_page"]
    (version,) = store.load().versions
    assert done == {"text": f"{work} (en)", "document": work, "version": version.id, "why": why}
    assert public_texts(store) == [(work, "en")]
    client = TestClient(site.create_site_app(store, tmp_path))
    assert client.get(f"/sources/{work}/text").status_code == 413


def test_a_run_names_each_public_text_too_large_for_the_record_page_and_says_so_on_its_document(
    both_decisions, store, tmp_path, monkeypatch
):
    from operations import record_page

    collection = Collection(tmp_path)
    collection.add("rw-short", "rw-short", raw="1" * 64)
    collection.add("rw-long", "rw-long", words="The Fund shall lend to students. " * 40, raw="2" * 64)
    first = collection.run(store)["countries"]["rw"]
    # Under the bound a run says there is none, and no document's standing says anything of it.
    assert first["texts"]["too_large_for_record_page"] == 0 and first["texts_too_large"] == {}
    assert {status["reason"] for status in collection.statuses().values()} == {""}
    sizes = _largest_answers(store)
    assert sizes["rw-long"] > sizes["rw-short"]
    monkeypatch.setattr(reader, "MAX_TEXT_BYTES", sizes["rw-long"] - 1)
    monkeypatch.setattr(publish, "run_inputs", lambda *_: "f" * 64)  # a deploy: the run is full
    why = f"its answer is up to {sizes['rw-long']:,} bytes; the page reads at most {sizes['rw-long'] - 1:,}"
    before = snapshot(store)
    for dry_run in (True, False):
        rw = collection.run(store, dry_run=dry_run)["countries"]["rw"]
        assert rw["texts"]["too_large_for_record_page"] == 1 and rw["texts"]["unchanged"] == 2
        assert rw["texts_too_large"] == {"rw-long (en)": why}
        assert rw["texts_skipped"] == {} and snapshot(store) == before  # still public, both of them
    statuses = collection.statuses()
    assert statuses["rw-long"]["text"] == "public"
    assert statuses["rw-long"]["reason"] == f"{record_page.TOO_LARGE}: {why}"
    assert (statuses["rw-short"]["text"], statuses["rw-short"]["reason"]) == ("public", "")
    # With no text decision, or no decision at all, nothing new is published: what is public is still named.
    publish.text_decision_path("rw").unlink()
    rw = collection.run(store)["countries"]["rw"]
    assert "blocked" in rw["texts"] and rw["texts_too_large"] == {"rw-long (en)": why}
    publish.decision_path("rw").unlink()
    rw = collection.run(store)["countries"]["rw"]
    assert "blocked" in rw and rw["texts_too_large"] == {"rw-long (en)": why}
    assert public_texts(store) == [("rw-long", "en"), ("rw-short", "en")]


def test_an_earlier_files_text_too_large_as_well_is_named_apart_from_the_current_one(
    both_decisions, store, tmp_path, monkeypatch
):

    collection = Collection(tmp_path)
    collection.add("rw-law", "rw-law", raw="1" * 64)
    collection.run(store)
    (earlier,) = store.load().versions
    collection.approve("rw-law", "The Fund lends from a new official file.", raw="2" * 64)
    collection.run(store)
    current = next(v for v in store.load().versions if v.id != earlier.id)
    assert public_texts(store) == [("rw-law", "en"), ("rw-law", "en")]  # the earlier file's text is history
    monkeypatch.setattr(reader, "MAX_TEXT_BYTES", 10)
    rw = collection.run(store, dry_run=True)["countries"]["rw"]
    assert set(rw["texts_too_large"]) == {
        f"rw-law (en), text {earlier.id}",
        f"rw-law (en), text {current.id}",
    }
    assert rw["texts"]["too_large_for_record_page"] == 2


def test_through_the_workbench_an_edit_keeps_the_law_public_and_a_revocation_takes_it_down(
    decisions, store, tmp_path, monkeypatch
):
    """The owner's rule of 17 December 2026, through the workbench's own review state and approvals: a
    change saved after an approval takes nothing down, the workbench says so, and revoking still does."""
    from test_workbench import ACT, approve, confirm_details, flag_id, save, signed_in
    from test_workbench import world as workbench_world

    from schema.jurisdictions import registry
    from workbench.review import Review

    world = workbench_world.__wrapped__(tmp_path, monkeypatch)
    review_store, library = world
    review = Review(review_store, library, registry())
    log = publish.PublicationLog(review_store.engine)
    publish.decide("ng", "Ada Reviewer", 12, [], "", "")
    approver = signed_in(world, "approver@example.org")
    save(approver, resolutions={flag_id(): {"decision": "use_check", "reader": "mineru"}})
    save(approver, page=2, units=[{"kind": "paragraph", "text": "2. Citation."}])
    official = {
        "publication.kind": "gazette",
        "publication.name": "Federal Republic of Nigeria Official Gazette",
        "publication.url": "https://placng.org/i/documents/cybercrimes-2024",
    }
    assert confirm_details(approver, **official).status_code == 200
    assert approve(approver).status_code == 200
    publish.run(review, library, review_store, store, log)
    assert public_records(store) == [ACT]
    before = snapshot(store)
    # A page is changed and saved: the approval is out of date, and the law stays as it was approved.
    changed = save(approver, page=2, expected=1, units=[{"kind": "paragraph", "text": "2. Short title."}])
    assert changed.status_code == 200
    page = approver.get(f"/api/documents/{ACT}").json()
    assert page["approved"] is False and page["publication"]["state"] == "public_edited"
    done = publish.run(review, library, review_store, store, log)
    assert done["take_downs"]["ng"]["taken_down"] == 0 and snapshot(store)["sources"] == before["sources"]
    assert public_records(store) == [ACT]
    status = review_store.publication_statuses()[ACT]
    assert status["details"] == "public" and "approved again" in status["reason"]
    assert approver.get(f"/api/documents/{ACT}").json()["publication"]["state"] == "public_edited"
    listed = {d["id"]: d for d in approver.get("/api/documents?limit=200").json()["documents"]}
    assert listed[ACT]["publication"] == "public_edited"
    # The approval can still be revoked, and that takes the law down.
    assert approve(approver, expected=1, decision="revoked").status_code == 200
    assert approver.get(f"/api/documents/{ACT}").json()["publication"]["state"] == "taken_down_next"
    publish.run(review, library, review_store, store, log)
    assert public_records(store) == []
