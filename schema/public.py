"""Immutable pilot-compatible wire DTOs; no target authority or private policy fields."""

from datetime import date, datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, HttpUrl, field_serializer, model_validator

from schema.dates import DateBounds, UncertainDate
from schema.memberships import BASES, ROLES
from schema.models import (
    ID,
    PRIVACY_CLEARED,
    Edition,
    Hash,
    Jurisdiction,
    LanguageRule,
    Nonempty,
    RecordDetails,
    RightsRecord,
    RightsStatus,
    Source,
    SourceVersion,
    StructureNode,
)
from schema.record import EXPRESSION_AUTHORITY, LEGAL_EFFECTS

OMIT = {"default": None, "exclude_if": lambda value: value is None}


class WireModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# What a language edition is worth as law, as its record states it (API-02, DAT-07); ``unknown`` when
# the record states nothing. Never inferred from a preferred or selected text.
ExpressionAuthority = Literal[*EXPRESSION_AUTHORITY, "unknown"]


class AuthorityEvidence(WireModel):
    """Where an edition's authority or a language rule is stated, or a treaty's party list is shown
    complete: a page and the words of the document (``document``), the address of another instrument
    (``external``), or the reviewer who recorded it."""

    source: Literal["document", "reviewer", "registry", "manifest", "external"]
    page: int | None = Field(ge=1, **OMIT)
    quote: str | None = Field(**OMIT)
    url: str | None = Field(**OMIT)


# Design: LNG-03; DAT-07.
class LanguageRuleView(WireModel):
    """The instrument's own rule for divergence between its language versions, as its record states it:
    ``stated``, with the rule, the language whose version prevails when it names one, where it is stated and
    the evidence; ``not_stated``, the reviewed copy states none; ``not_applicable``; or ``unknown``, nothing
    is recorded."""

    status: Literal["stated", "not_stated", "not_applicable", "unknown"]
    rule: str | None = Field(**OMIT)
    prevails: ID | None = Field(**OMIT)
    provision: str | None = Field(**OMIT)
    evidence: AuthorityEvidence | None = Field(**OMIT)


class StatedDateView(WireModel):
    """A reviewed date as its record gives it: the date, how precise it is, and as printed when the record
    keeps that. A date with no normalised value is never compared with another."""

    value: date | None = Field(**OMIT)
    precision: Literal["day", "month", "year"] = "day"
    printed: str | None = Field(**OMIT)


# Design: JUR-04; DAT-03.
class RegionalView(WireModel):
    """A regional instrument's legal effect, as its reviewed record states it."""

    organ: str
    legal_effect: Literal[*LEGAL_EFFECTS]
    member_states: tuple[ID, ...] = ()  # none listed: every member
    transposition_deadline: date | None = Field(**OMIT)


# Design: EDT-01.
class LinkedAct(WireModel):
    """A public record a checked link names, such as a national act that domesticates a treaty or transposes a
    directive."""

    source_id: ID
    jurisdiction_id: ID
    title: str
    citation: str
    effective_date: date | None = Field(**OMIT)


# Design: COR-01.
class TreatyPartyView(WireModel):
    """One party to a treaty as its reviewed record lists it, with the acts of that state that a checked link
    records as domesticating the treaty. Signature alone never binds."""

    party: str
    place: ID | None = Field(**OMIT)
    signed: StatedDateView | None = Field(**OMIT)
    ratified: StatedDateView | None = Field(**OMIT)
    acceded: StatedDateView | None = Field(**OMIT)
    denounced: StatedDateView | None = Field(**OMIT)
    reservations: str | None = Field(**OMIT)
    domesticated_by: tuple[LinkedAct, ...] = ()


# Design: JUR-04; DAT-03.
class TreatyView(WireModel):
    """A treaty's status, as its reviewed record states it. ``parties`` is on the record and its anchors,
    never on an evidence unit; an empty list means none is recorded, never none exists. Beside it, the date
    the list is complete as of and where that is shown, when recorded: without it, a state missing from the
    list is unknown, never not a party."""

    adopted_by: str | None = Field(**OMIT)
    depositary: str | None = Field(**OMIT)
    entered_into_force: StatedDateView | None = Field(**OMIT)
    authentic_languages: tuple[ID, ...] = ()
    parties: tuple[TreatyPartyView, ...] | None = Field(**OMIT)
    parties_complete_as_of: date | None = Field(**OMIT)
    parties_complete_evidence: AuthorityEvidence | None = Field(**OMIT)


# Design: legal-status plan, Phase 2B.
class ChangesSummary(WireModel):
    """What later laws did to a record's words, before any part is read: how many reviewed changes, the parts
    they touch, and how many no public text includes."""

    total: int = Field(ge=1)
    affected: tuple[str, ...]
    affected_more: int = Field(ge=0)
    not_in_text: int = Field(ge=0)


# Every kind of series the register keeps. Gazettes and official journals are shown in this version;
# law reports and court records wait (owner, D7, 2026-12-25).
SeriesKind = Literal["gazette", "gazette_supplement", "journal_officiel", "law_report", "court_record"]


# Design: M11b-02.
class SeriesRef(WireModel):
    """The series a publication belongs to: a gazette or journal as a publication with an identity of its own,
    under the name it goes by now."""

    id: ID
    name: str
    kind: SeriesKind


class PublicationView(WireModel):
    """One appearance of a record in a series, as a reviewer checked it against the printed issue. Every
    printed fact is as printed; one that is absent was not recorded, never not printed."""

    series: SeriesRef
    name: str | None = Field(**OMIT)
    number: str | None = Field(**OMIT)
    second_number: str | None = Field(**OMIT)
    volume: str | None = Field(**OMIT)
    part: str | None = Field(**OMIT)
    issue: Literal["ordinary", "extraordinary", "special", "supplement"] | None = Field(**OMIT)
    # To the precision printed: 2019, 2019-04 or 2019-04-30.
    date: str | None = Field(pattern=r"^[0-9]{4}(-[0-9]{2}(-[0-9]{2})?)?$", **OMIT)
    pages: str | None = Field(**OMIT)
    notice: str | None = Field(**OMIT)
    # The language edition it printed, where it printed one only.
    language: ID | None = Field(**OMIT)
    # Where a republication can be read, as a reviewer checked it. Never a retrieval mirror's address.
    url: HttpUrl | None = Field(**OMIT)


class SeriesName(WireModel):
    name: str
    language: ID
    role: Literal["current", "former"]
    used_from: str | None = Field(**OMIT)
    used_to: str | None = Field(**OMIT)


class SeriesRelation(WireModel):
    kind: Literal["succeeded_by", "split_into", "merged_into"]
    series: SeriesRef
    effective: str | None = Field(**OMIT)


# Design: M11b-02.
class SeriesView(WireModel):
    """A series OpenAlvary has checked and holds at least one public record of. It says what the series is,
    never how much of it is held: there is no count of records and no list of issues."""

    id: ID
    name: str
    kind: SeriesKind
    jurisdiction_id: ID
    lifecycle: Literal["active", "ended"]
    publisher: str | None = Field(**OMIT)
    languages: tuple[ID, ...]
    names: tuple[SeriesName, ...]
    relations: tuple[SeriesRelation, ...] = ()


class SeriesList(WireModel):
    items: tuple[SeriesView, ...]


class SourceView(Source):
    model_config = ConfigDict(extra="forbid", frozen=True)
    access_mode: Literal["open_full_text", "metadata_link_only"]
    rights_status: RightsStatus
    has_full_text: bool
    # Answered on the record's editions and texts instead (API-02), so the record's answer is unchanged.
    editions: list[Edition] = Field(default_factory=list, exclude=True)
    language_rule: LanguageRule | None = Field(default=None, exclude=True)
    # Answered on the record's own page only (SourceDetail).
    details: RecordDetails | None = Field(default=None, exclude=True)
    # Absent from every record that is neither a regional instrument nor a treaty.
    regional: RegionalView | None = Field(**OMIT)
    treaty: TreatyView | None = Field(**OMIT)
    changes_summary: ChangesSummary | None = Field(**OMIT)


# Design: M11b-02.
class SourceDetail(SourceView):
    """One record, as its own answer gives it: a record in a list, a search or a citation's matches is a
    SourceView, and never says where it was published."""

    # Absent says nothing about whether the record was published anywhere: only that no appearance in a
    # series is checked and shown.
    publications: tuple[PublicationView, ...] | None = Field(**OMIT)
    # Absent when none is published: not every record's details are reviewed, and a case in which a name is
    # withheld has none.
    details: RecordDetails | None = Field(**OMIT)
    # How many later changes there are to words this record put into another law: its own text stands.
    changes_to_words_put_in: int | None = Field(**OMIT)


class RightsViewRecord(RightsRecord):
    model_config = ConfigDict(extra="forbid", frozen=True)
    evidence: tuple[HttpUrl, ...] = ()
    conditions: tuple[Nonempty, ...] = ()
    approved_content_hashes: tuple[Hash, ...] = ()
    # Read to take the decision, never served: a text withdrawn for privacy names nothing, so where a
    # record's privacy review stands is told to no one (rights.policy.told_rights).
    privacy_status: Literal["pending", "cleared", "redacted", "blocked"] = Field(
        default="pending", exclude=True
    )
    # Read to take the decision, never served (S1 Slice 2, Phase A): which versions a record grants is
    # private until its public form is decided.
    approved_versions: tuple[ID, ...] = Field(default=(), exclude=True)

    def told(self) -> "RightsViewRecord":
        """This record as anyone is told it: the texts it covers only while its privacy review clears them,
        or a text withdrawn for privacy could be told from any other that is not served."""
        if self.privacy_status in PRIVACY_CLEARED:
            return self
        return self.model_copy(update={"approved_content_hashes": ()})


class VersionViewRecord(SourceVersion):
    model_config = ConfigDict(extra="forbid", frozen=True)
    # The language edition the text belongs to (API-02), `{source_id}:{language}`, what the edition is
    # worth as law as its record states it and where; the keyed API answers them, and they are absent
    # elsewhere, so the pilot's answer is unchanged.
    expression_id: ID | None = Field(default=None, exclude_if=lambda value: value is None)
    expression_authority: ExpressionAuthority | None = Field(**OMIT)
    expression_authority_evidence: AuthorityEvidence | None = Field(**OMIT)


class NodeViewRecord(StructureNode):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _with_bounds(data, names=("valid_from", "valid_to")):
    """An answer's dates of schema.dates with their bounds, ``{name}_bounds``, always from the date."""
    if isinstance(data, dict):
        data = data | {
            f"{name}_bounds": data.get(name) and UncertainDate.parse(data[name]).bounds() for name in names
        }
    return data


class ProvisionView(WireModel):
    """An article a suspension rests on, as cited: the instrument, the article, why it is cited (the basis
    the decision itself cites, or the treaty's rule it applies), where it was read and the words read
    there when recorded."""

    instrument: Nonempty
    pinpoint: Nonempty
    role: Literal[*ROLES]
    evidence_url: Nonempty
    quote: str | None = Field(**OMIT)


class BasisView(WireModel):
    """Why a membership starts when it does, and the article that makes that its start."""

    instrument: Nonempty
    pinpoint: Nonempty
    evidence_url: Nonempty
    quote: str | None = Field(**OMIT)
    kind: Literal[*BASES]


class SuspensionView(WireModel):
    """A reviewed suspension of a member from participation in a body's activities: context for its
    membership, which it never ends. Its first and last day (inclusive; none: not lifted), each an EDTF
    date with its bounds, whether it was in effect on the date asked (``null``: the date falls inside an
    uncertain start or end), its legal basis (the article its decision cites and any treaty rule it
    applies), the decision that suspended it, the one that lifted it, and who reviewed it when."""

    id: ID
    kind: Literal["suspended_from_participation"] = "suspended_from_participation"
    valid_from: UncertainDate
    valid_from_bounds: DateBounds
    valid_to: UncertainDate | None = None
    valid_to_bounds: DateBounds | None = None
    in_effect: bool | None = None
    legal_basis: tuple[ProvisionView, ...]
    evidence_url: Nonempty
    lifted_evidence_url: str | None = None
    note: Nonempty
    reviewed_by: Nonempty
    reviewed_at: AwareDatetime

    @model_validator(mode="before")
    @classmethod
    def bounded(cls, data):
        return _with_bounds(data)


# Design: JUR-04.
class MembershipView(WireModel):
    """One reviewed membership of the African Union or a regional body: the member, the body, the first and
    last day it held (inclusive; no last day means it has not ended), each an EDTF date (a day, a month, a
    year or a window) with its bounds, why it starts then (``basis``), the evidence, who reviewed it when, and
    its suspensions from participation, as context. Membership alone never applies the body's treaties to the
    member; a suspension never ends it."""

    id: ID
    member_id: ID
    member_name: Nonempty
    body_id: ID
    body_name: Nonempty
    valid_from: UncertainDate
    valid_from_bounds: DateBounds
    valid_to: UncertainDate | None = None
    valid_to_bounds: DateBounds | None = None
    basis: BasisView
    evidence_url: Nonempty
    note: Nonempty
    reviewed_by: Nonempty
    reviewed_at: AwareDatetime
    suspensions: tuple[SuspensionView, ...] = ()

    @model_validator(mode="before")
    @classmethod
    def bounded(cls, data):
        return _with_bounds(data)


class MembershipList(WireModel):
    """Memberships in one direction on one date: the bodies a jurisdiction belongs to, or a body's members.
    ``items`` held on the date; ``uncertain`` may or may not have held (the date falls inside an uncertain
    start or end); ``ended`` had ended by then. ``unknown`` when no membership in this direction is
    reviewed: never an empty list read as "none"."""

    status: Literal["reviewed", "unknown"]
    items: tuple[MembershipView, ...] = ()
    uncertain: tuple[MembershipView, ...] = ()
    ended: tuple[MembershipView, ...] = ()
    notice: str


class JurisdictionView(Jurisdiction):
    model_config = ConfigDict(extra="forbid", frozen=True)
    legal_systems: tuple[str, ...] = ()
    languages: tuple[str, ...] = ()
    # The bodies it belongs to, where the keyed API answers them; absent elsewhere, so the pilot's answer
    # is unchanged.
    member_of: MembershipList | None = Field(default=None, exclude_if=lambda value: value is None)


class JurisdictionDetail(JurisdictionView):
    """One jurisdiction on a date (API /jurisdictions/{id}): a country's bodies, or a body's members."""

    level: Literal["continental", "regional", "national", "subnational", "local"] | None = None
    as_of: date
    members: MembershipList | None = Field(default=None, exclude_if=lambda value: value is None)


class MembershipBasis(WireModel):
    """A reviewed membership an applicable-law answer rests on: its ID, the body, and whether the
    jurisdiction was a member of that body on the date asked about: ``held``, ``not_held``, or ``unknown``
    when the date falls in an uncertain window of the membership's dates. /jurisdictions/{id} gives its
    dates, evidence and review."""

    id: ID
    body_id: ID
    held: Literal["held", "not_held", "unknown"]


# A record's relation to the law of the jurisdiction asked about, on a date (api.applicable).
APPLICABILITY = Literal[
    "national",
    "regional_direct",
    "regional_requires_transposition",
    "regional_binding_on_addressees",
    "treaty_in_force_for_state",
    "treaty_not_in_force_for_state",
    "non_binding",
    "comparative",
    "unknown",
]


# Design: JUR-03; JUR-04.
class Applicability(WireModel):
    """How a record relates to the law of a jurisdiction on a date, and what that rests on: the reviewed
    memberships, the instrument's legal effect and the state's entry in the treaty's party list. ``binds`` is
    ``bound``, ``not_bound`` or ``unknown``; whether the text is in force is ``currentness``, a separate
    question. Never a decision of anyone's governing law."""

    jurisdiction_id: ID
    as_of: date
    relation: APPLICABILITY
    binds: Literal["bound", "not_bound", "unknown"]
    memberships: tuple[MembershipBasis, ...] = ()
    regional: RegionalView | None = Field(**OMIT)
    party: TreatyPartyView | None = Field(**OMIT)
    entered_into_force: StatedDateView | None = Field(**OMIT)
    transposed_by: tuple[LinkedAct, ...] = ()
    reasons: tuple[str, ...] = ()


# Design: RSV-03.
class ApplicableScope(WireModel):
    """The applicable-law scope a request asked for (``scope=applicable``) and the widening it applied, so
    that nothing is widened silently: for a place within a country, the country (``within``) whose law it
    added whole and whose memberships and treaty consents it assessed; each body the country has a reviewed
    membership of, with whether it held on the date (only the law of bodies ``held`` was added), how many
    records of regional bodies and treaties were admitted, and how many were left out, by relation."""

    jurisdiction_id: ID
    within: ID | None = Field(**OMIT)
    as_of: date
    date_basis: Literal["as_of", "today"]
    membership: Literal["reviewed", "unknown"]
    bodies: tuple[MembershipBasis, ...] = ()
    admitted: int = Field(ge=0)
    left_out: dict[str, int] = Field(default_factory=dict)
    notices: tuple[str, ...] = ()


class DecisionView(WireModel):
    metadata: bool
    full_text: bool
    reasons: tuple[str, ...]


class SourcePage(WireModel):
    total: int = Field(ge=0)
    items: tuple[SourceView, ...]


class SearchPage(SourcePage):
    scope: Literal["Catalogue metadata and cleared full text only"] = (
        "Catalogue metadata and cleared full text only"
    )
    # Why published texts were not searched, or why nothing could be matched (API-04); absent when
    # there is nothing to say, so such an answer is unchanged.
    notices: tuple[str, ...] = Field(default=(), exclude_if=lambda value: not value)


# Design: API-02.
class ExpressionView(WireModel):
    """One language edition of a record: its public texts, the one to read when no date is given, and what the
    edition is worth as law as its record states it, with where; ``unknown`` when the record states nothing. A
    preferred text is a reading default, never a claim of authority."""

    expression_id: ID
    source_id: ID
    language: ID
    authority: ExpressionAuthority = "unknown"
    authority_evidence: AuthorityEvidence | None = Field(**OMIT)
    version_ids: tuple[ID, ...]
    preferred_version_id: ID | None = None
    preferred_reason: Literal["only_text", "in_force_today", "several_texts", "dates_unknown"]


class ExpressionPage(WireModel):
    source_id: ID
    language_rule: LanguageRuleView = LanguageRuleView(status="unknown")
    items: tuple[ExpressionView, ...]


# Design: API-02; OA-T3.
class VersionSelection(WireModel):
    """Which text a date and a language select: one, alternatives with the reason, or none. Never an arbitrary
    preference: a text with no effective date is never taken to be in force."""

    status: Literal["selected", "ambiguous", "none"]
    as_of: date | None = None
    language: str | None = None
    version_id: ID | None = None
    alternatives: tuple[ID, ...] = ()
    reason: (
        Literal[
            "several_languages",
            "several_texts",
            "effective_dates_unknown",
            "none_in_language",
            "none_in_force",
        ]
        | None
    ) = None


class VersionPage(WireModel):
    items: tuple[VersionViewRecord, ...]
    rights: RightsViewRecord
    structure: tuple[NodeViewRecord, ...]
    notice: str | None
    # Present only when a date or language was asked for, so the pilot's answer is unchanged.
    selection: VersionSelection | None = Field(default=None, exclude_if=lambda value: value is None)


class RightsView(WireModel):
    record: RightsViewRecord
    decision: DecisionView
    # The record's revision in the rights history, where one is kept; absent otherwise, so the pilot's
    # answer is unchanged.
    revision: int | None = Field(default=None, exclude_if=lambda value: value is None)


class RightsRevision(WireModel):
    revision: int = Field(ge=1)
    recorded_at: AwareDatetime
    publication_revision: int = Field(ge=0)
    record: RightsViewRecord


# Design: OA-R1.
class RightsHistory(WireModel):
    """Every revision of a record's rights record, newest first, never edited."""

    source_id: ID
    revisions: tuple[RightsRevision, ...]


# Design: API-04.
class ProvisionMatch(WireModel):
    """One part of a public text that a pinpoint names: its anchor, locator and exact span.
    /anchors/{anchor_id} gives its words."""

    anchor_id: ID
    source_id: ID
    version_id: ID
    language: ID
    kind: str
    locator: str
    label: str | None = None
    heading: str | None = None
    pinpoint: str
    citation: str
    start_byte: int = Field(ge=0)
    end_byte: int = Field(ge=0)
    offset_unit: Literal["utf-8-bytes"] = "utf-8-bytes"
    span_hash: Hash
    content_hash: Hash
    effective_from: date | None = None
    effective_until: date | None = None


class ProvisionLookup(WireModel):
    """What a citation's pinpoint names in the works it resolves to: one part, alternatives (never a
    guess) or none, with the reason, and when none, the nearest enclosing part that exists."""

    pinpoint: str
    status: Literal["resolved", "ambiguous", "unresolved"]
    reason: (
        Literal[
            "several_works",
            "several_texts",
            "repeated_number",
            "not_found",
            "no_public_text",
            "no_text_in_scope",
        ]
        | None
    ) = None
    candidates: tuple[ProvisionMatch, ...] = ()
    nearest: ProvisionMatch | None = None


class CitationView(WireModel):
    status: Literal["resolved", "ambiguous", "unresolved"]
    matches: tuple[SourceView, ...]
    # Present only when the citation names a part ("NDPA s. 23(1)(a)"), so the pilot's answer is unchanged.
    provision: ProvisionLookup | None = Field(default=None, exclude_if=lambda value: value is None)


class ScopeCount(WireModel):
    jurisdiction: str
    count: int = Field(ge=0)


class CoverageView(WireModel):
    catalogued_sources: int = Field(ge=0)
    open_full_text_sources: int = Field(ge=0)
    metadata_only_sources: int = Field(ge=0)
    published_versions: int = Field(ge=0)
    jurisdictions: tuple[ScopeCount, ...]
    notice: str

    @model_validator(mode="before")
    @classmethod
    def scope_counts(cls, value):
        if isinstance(value, dict) and isinstance(value.get("jurisdictions"), dict):
            value = {
                **value,
                "jurisdictions": tuple(
                    ScopeCount(jurisdiction=k, count=v) for k, v in value["jurisdictions"].items()
                ),
            }
        return value

    @field_serializer("jurisdictions", return_type=dict[str, int])
    def scopes_as_object(self, scopes):
        return {item.jurisdiction: item.count for item in scopes}


class VersionGate(WireModel):
    """Policy inputs without canonical bytes, fetched before any body lookup."""

    id: ID
    source_id: ID
    content_hash: Hash
    verification_status: Literal["pending", "verified", "rejected"]
    content_verifier: str | None
    content_verified_at: AwareDatetime | None


class TextDetails(VersionGate):
    """A text's policy inputs and what tells it from its record's other texts, without its words: what the
    website's reader chooses a text by (PRD-03)."""

    language: ID
    effective_from: date | None = None
    retrieved_at: AwareDatetime
    prior_version_id: ID | None = None
    component_role: Literal["main", "annex", "opinion"] | None = None
    component_key: str | None = None
    component_order: int | None = None
    component_title: str | None = None
    component_pages: str | None = None
    component_status_override: str | None = None
    component_status_note: str | None = None
    document_id: str | None = None


LEGAL_STATUS = Literal["unknown", "current", "historical", "repealed", "superseded"]
# How another source relates to this one, from this one's side: it "repeals" an earlier law, it is
# "repealed_by" a later one, it is "made_under" its parent law, which "enables" it; a national law
# "transposes" a directive, which is "transposed_by" it. How one judgment treats another is not a
# kind of link between two records: it is a scoped finding on a citation (SourceFindings).
RelationKind = Literal[
    "repeals",
    "repealed_by",
    "amends",
    "amended_by",
    "supersedes",
    "superseded_by",
    "made_under",
    "enables",
    "cross_reference",
    "commences",
    "commenced_by",
    "transposes",
    "transposed_by",
    "domesticates",
    "domesticated_by",
    "implements",
    "implemented_by",
    "ratifies",
    "ratified_by",
    "cites",
    "cited_by",
]


# Design: EDT-01.
class AssertionReview(WireModel):
    """Who confirmed a judgment's citation, in what role and when: a structural review (the paragraph cites
    that record or part), which anyone can check against the text."""

    level: Literal["structural"]
    reviewed_by: Nonempty
    reviewer_role: Nonempty
    reviewed_at: AwareDatetime


class RelatedSource(WireModel):
    kind: RelationKind
    source_id: ID
    title: Nonempty
    citation: Nonempty
    legal_status: LEGAL_STATUS
    year: int | None = None
    effective_date: date | None = None
    evidence_url: HttpUrl
    verified: bool
    # A judgment's reviewed citation (EDT-01, DAT-06), absent on a link between records: the
    # assertion; the citing paragraph and the part cited (none: the work as a whole); the citation as the
    # paragraph writes it and the paragraph's words, only while the citing judgment's text is public;
    # and the review.
    assertion_id: str | None = Field(**OMIT)
    citing_locator: str | None = Field(**OMIT)
    citing_pinpoint: str | None = Field(**OMIT)
    cited_locator: str | None = Field(**OMIT)
    cited_pinpoint: str | None = Field(**OMIT)
    printed: str | None = Field(**OMIT)
    quote: str | None = Field(**OMIT)
    review: AssertionReview | None = Field(**OMIT)


class CurrentSource(WireModel):
    source_id: ID
    title: Nonempty
    citation: Nonempty


class SourceRelationships(WireModel):
    source_id: ID
    legal_status: LEGAL_STATUS
    current: CurrentSource | None = None
    total: int = Field(ge=0)
    items: tuple[RelatedSource, ...]
    next_cursor: str | None = None


OPINION = Literal["majority", "concurrence", "dissent", "plurality", "order", "unknown"]
COURT_BEARINGS = ("binding", "prevails_on_matter", "binding_in_referred_case", "persuasive", "not_applicable")


class Finding(WireModel):
    """One reviewed finding on a citation between two judgments (EDT-07), approved by a second account:
    which opinion of the citing judgment, in which paragraph, on which issue, limited to which forum or
    matter if any, and as assessed on which day."""

    id: str
    revision: int = Field(ge=1)
    opinion: OPINION
    issue: Nonempty
    citing_locator: Nonempty
    forum: str | None = None
    forum_jurisdiction: str | None = None
    matter: str | None = None
    assessed_on: date


class TreatmentFinding(Finding):
    """How that opinion treats one passage of the cited judgment. Not a statement about the whole case."""

    cited_locator: Nonempty
    treatment: Literal["follows", "applies", "distinguishes", "doubts", "overrules"]
    direction: Literal["positive", "negative", "neutral"]


class ProcedureFinding(Finding):
    """What a later court did to the order, and to how much of it. Not a view of the law."""

    outcome: Literal["affirmed", "reversed", "varied", "remitted", "dismissed"]
    order_scope: Nonempty


class UnresolvedFinding(Finding):
    """A finding without its conclusion: reviewers disagree (contested), or what it rested on changed
    and it has not been assessed again (unassessed)."""

    family: Literal["treatment", "procedure"]
    state: Literal["contested", "unassessed"]
    cited_locator: str | None = None


class CitationFindings(WireModel):
    """One reviewed citation between this judgment and another public one, and the findings on it. The
    three groups are separate facts and are never merged into one verdict; empty groups mean nothing is
    recorded, never that the cited judgment is good law."""

    citation_id: str
    kind: Literal["cites", "cited_by"]
    source_id: ID
    title: Nonempty
    citation: Nonempty
    treatments: tuple[TreatmentFinding, ...]
    procedure: tuple[ProcedureFinding, ...]
    unresolved: tuple[UnresolvedFinding, ...]


# Design: EDT-06.
class PropositionDecided(WireModel):
    """What one opinion of a judgment decided in one passage: a reviewed proposition, approved by a second
    account. The passage is the judgment's own words; the reviewers' summary of it is not published."""

    proposition_id: str
    state: Literal["reviewed", "unassessed"]
    revision: int | None = Field(**OMIT)
    locator: str | None = Field(**OMIT)
    pinpoint: str | None = Field(**OMIT)
    quote: str | None = Field(**OMIT)
    language: str | None = Field(**OMIT)
    opinion: OPINION | None = Field(**OMIT)
    role: Literal["holding", "obiter", "other"] | None = Field(**OMIT)
    issue: str | None = Field(**OMIT)


class SourcePropositions(WireModel):
    source_id: ID
    items: tuple[PropositionDecided, ...]


class CourtBearing(WireModel):
    """How the court that decided it bears on the court asked about, from the court register alone."""

    state: Literal[*COURT_BEARINGS, "unknown", "no_forum"]
    deciding_court: Nonempty
    forum: str | None = None
    forum_jurisdiction: str | None = None
    matter: str | None = None
    on: date
    precedent_binds: bool | None = None


class AppliesHere(WireModel):
    """Whether this proposition carries that authority in the court asked about: its own reviewed
    assessment, or nothing."""

    state: Literal["binding", "persuasive", "not_binding", "unresolved", "unassessed"]
    revision: int | None = Field(**OMIT)


class PropositionAuthority(WireModel):
    """Three separate answers about one proposition. None is inferred from another."""

    source_id: ID
    decided: PropositionDecided
    court_relation: CourtBearing
    applies_here: AppliesHere


class SourceFindings(WireModel):
    source_id: ID
    items: tuple[CitationFindings, ...]
    next_cursor: str | None = None


# Design: API-02.
class StructurePage(WireModel):
    """A page of one text version's structure in document order."""

    version_id: ID
    content_hash: Hash
    total: int = Field(ge=0)
    items: tuple[NodeViewRecord, ...]
    next_cursor: str | None = None


# Design: legal-status plan, Phase 2B.
class UnappliedChange(WireModel):
    """A reviewed change by a later law that reaches the part read and that the text served may not include:
    it may affect the part, a part inside it, its numbering or a part next to it. A repealed part may no
    longer be in force, and the words of any other changed part may not be current. Read the amending words
    (``amending_anchor_id``) or every change (get_legal_changes) before relying on the part, and tell the
    user."""

    event_id: ID
    effect: Literal["substituted", "inserted", "repealed", "words_amended", "renumbered"]
    affected: str  # the parts changed as cited ("s. 5(2)"), or "whole"
    affected_locators: tuple[str, ...] = ()
    inserted: tuple[str, ...] | None = Field(**OMIT)  # an insertion's new parts, "s. 41A"
    insert_after: str | None = Field(**OMIT)  # and the locator of the part they follow
    amending_citation: str | None = None
    amending_provision: str | None = None
    amending_work_id: ID | None = None  # where the amending law is public here
    amending_anchor_id: ID | None = None  # its amending provision, where public here
    effective_from: date | None = None
    precision: Literal["day", "month", "year", "unknown"]
    timing: Literal["in_effect", "prospective", "uncertain"]  # relative to the date asked (today without one)
    in_this_text: Literal[
        "no", "partly", "unknown", "yes"
    ]  # "yes" only where it takes effect after the date asked
    evidence_url: str | None = None
    statement: str  # one plain sentence saying all of the above


class ChangeInText(WireModel):
    """Whether one published text of a record includes a change."""

    version_id: ID
    language: ID
    content_hash: Hash
    in_this_text: Literal["yes", "no", "partly", "unknown"]


# Design: legal-status plan, Phase 2B.
class LegalChangeView(WireModel):
    """One reviewed change by a later law to a record's words, with whether each of its published texts
    includes it. ``on_words_put_in``: the later law changed another law, in words this record had put there;
    this record's own text did not change."""

    event_id: ID
    relation: Literal["direct", "on_words_put_in"] = "direct"
    effect: Literal["substituted", "inserted", "repealed", "words_amended", "renumbered"]
    affected: str
    affected_locators: tuple[str, ...] = ()
    inserted: tuple[str, ...] | None = Field(**OMIT)
    insert_after: str | None = Field(**OMIT)
    amending_citation: str | None = None
    amending_provision: str | None = None
    amending_work_id: ID | None = None
    amending_anchor_id: ID | None = None
    effective_from: date | None = None
    effective_until: date | None = None
    precision: Literal["day", "month", "year", "unknown"]
    conditions: str | None = None
    texts: tuple[ChangeInText, ...] = ()
    evidence_url: str | None = None
    note: str | None = None
    # The amending law's own words, as a reviewer took them from its text; absent when not recorded, or when
    # no text of the record is published.
    amending_words: str | None = Field(**OMIT)
    # For ``on_words_put_in``: the law whose words changed, and its record where the public may see it.
    amended_law: str | None = Field(**OMIT)
    amended_work_id: ID | None = Field(**OMIT)
    # The earlier law that put the changed words in, where its record is public, and its provision.
    put_in_by_work_id: ID | None = Field(**OMIT)
    put_in_by_provision: str | None = Field(**OMIT)
    put_in_by_locator: str | None = Field(**OMIT)
    supersedes: ID | None = None
    superseded_by: ID | None = None


class LegalChangePage(WireModel):
    source_id: ID
    total: int = Field(ge=0)
    # Counted apart, where there are any to words the record put into another law.
    total_direct: int | None = Field(**OMIT)
    total_on_words_put_in: int | None = Field(**OMIT)
    items: tuple[LegalChangeView, ...]
    next_cursor: str | None = None


# Design: API-02; DAT-06.
class AnchorView(WireModel):
    """One part of a text exactly: its span, locator, hashes, offset unit, citation and attribution, and the
    words of the span themselves."""

    anchor_id: ID
    source_id: ID
    version_id: ID
    kind: str
    locator: str
    label: str | None = None
    heading: str | None = None
    start_byte: int = Field(ge=0)
    end_byte: int = Field(ge=0)
    offset_unit: Literal["utf-8-bytes"] = "utf-8-bytes"
    span_hash: Hash
    content_hash: Hash
    serialization_profile: str | None = None
    page: int | None = None
    page_end: int | None = None
    citation: str
    official_url: str
    licence: str | None = None
    attribution_required: bool | None = None
    attribution_text: str | None = None
    # The record's legal effect (a regional instrument) or status and parties (a treaty), from its record.
    regional: RegionalView | None = Field(**OMIT)
    treaty: TreatyView | None = Field(**OMIT)
    text: str
    # Later changes to these words the text may not include (Phase 2B), newest first, at most five.
    unapplied_changes: tuple[UnappliedChange, ...] | None = Field(**OMIT)
    unapplied_changes_total: int | None = Field(**OMIT)
    warnings: tuple[str, ...] | None = Field(**OMIT)


# Design: OA-S1; RET-03.
class TextHit(WireModel):
    """One passage of a published text that matches a search: the part it is in, a snippet of exact canonical
    bytes with its terms marked, and what quoting it asks for."""

    anchor_id: ID
    source_id: ID
    version_id: ID
    title: str
    citation: str
    pinpoint: str | None = None
    kind: str
    locator: str
    heading: str | None = None
    language: ID
    jurisdiction_id: ID
    document_type: str
    legal_status: LEGAL_STATUS
    year: int | None = None
    effective_from: date | None = None
    effective_until: date | None = None
    start_byte: int = Field(ge=0)
    end_byte: int = Field(ge=0)
    snippet: str
    snippet_start_byte: int = Field(ge=0)
    snippet_end_byte: int = Field(ge=0)
    highlights: tuple[tuple[int, int], ...] = ()
    offset_unit: Literal["utf-8-bytes"] = "utf-8-bytes"
    content_hash: Hash
    matched_by: Literal["citation", "text"]
    score: float | None = None
    official_url: str
    licence: str | None = None
    attribution_required: bool | None = None
    attribution_text: str | None = None
    # In an applicable-law search (scope=applicable): the record's relation to the jurisdiction asked about.
    applicability: Applicability | None = Field(**OMIT)
    # How many later changes to this part's words its text may not include (Phase 2B); read the part
    # (get_anchor) for what they are.
    unapplied_changes_total: int | None = Field(**OMIT)


class SearchCoverage(WireModel):
    """What a text search covered: only published texts are searched, never a record's metadata alone."""

    records_in_scope: int = Field(ge=0)
    records_with_text: int = Field(ge=0)
    texts_searched: int = Field(ge=0)
    notice: str


# Design: OA-S1.
class TextSearchPage(WireModel):
    """A page of a search over published texts' provisions. ``status`` tells no result apart from a scope with
    no published text and from a search that could not run."""

    status: Literal["results", "no_result", "unsupported_scope", "degraded"]
    query: str
    total: int = Field(ge=0)
    total_exact: bool
    items: tuple[TextHit, ...]
    next_cursor: str | None = None
    citation: CitationView | None = None
    coverage: SearchCoverage
    analysis: dict[str, str] = Field(default_factory=dict)
    analyzer: str
    ranking: str
    index_built_at: AwareDatetime | None = None
    notices: tuple[str, ...] = ()
    applicability: ApplicableScope | None = Field(**OMIT)


CURRENTNESS = Literal["in_force", "not_in_force", "partly_in_force", "unknown", "contested"]


# Design: RSV-08; IDT-03.
class Currentness(WireModel):
    """Whether a part was in force at a date. ``basis`` says what the state rests on: reviewed events covering
    this provision (``provision``), only the record's status for its whole text (``record``), or nothing
    (``none``). A record-level state is never a claim about one provision."""

    state: CURRENTNESS
    basis: Literal["provision", "record", "none"]
    assessed_at: date
    algorithm: str
    profile: str | None = Field(**OMIT)
    evidence: tuple[ID, ...] = ()
    reasons: tuple[str, ...] = ()


# Design: RSV-05.
class RankingSignal(WireModel):
    """One documented signal that moved a unit, with its value and effect."""

    name: Literal[
        "legal_status",
        "replaced",
        "route_match",
        "instrument_match",
        "instrument_authority",
        "court_authority",
    ]
    value: str
    effect: str


# Design: RSV-05.
class RankingExplanation(WireModel):
    """Why a unit is where it is: the route, each arm's rank, the fused score, the band, the signals applied
    and any diversification. Mechanical, never a legal justification."""

    position: int = Field(ge=1)
    router: str
    routes: tuple[str, ...]
    profile: str
    arms: dict[str, int]
    fused_score: float
    rerank_score: float | None = Field(**OMIT)
    features: dict[str, dict[str, float]] | None = Field(**OMIT)
    band: int = Field(ge=0)
    signals: tuple[RankingSignal, ...] = ()
    diversification: tuple[str, ...] = ()


# Design: RSV-06.
class EvidenceDefinition(WireModel):
    """A definition in force for a term the unit uses (derived): its exact words and span."""

    term: str
    anchor_id: ID
    locator: str
    text: str
    start_byte: int = Field(ge=0)
    end_byte: int = Field(ge=0)
    span_hash: Hash


# Design: RSV-06.
class EvidenceReference(WireModel):
    """A provision of the same text that the unit refers to by number (derived)."""

    pinpoint: str
    anchor_id: ID
    locator: str


class EvidenceQualification(WireModel):
    """A reviewed link that qualifies the unit's work: it was amended, repealed or superseded."""

    kind: Literal["amended_by", "repealed_by", "superseded_by"]
    source_id: ID
    title: str
    citation: str
    effective_date: date | None = Field(**OMIT)
    scope: Literal["work"] = "work"


class EvidenceContext(WireModel):
    """What travels with a unit and is never part of its quotable words."""

    heading_path: tuple[str, ...] = ()
    definitions: tuple[EvidenceDefinition, ...] = ()
    references: tuple[EvidenceReference, ...] = ()
    qualifications: tuple[EvidenceQualification, ...] = ()
    also_in: tuple[ID, ...] = ()
    expanded_from: ID | None = Field(**OMIT)


# How one court's decisions bear on another (CPR-04), in its source's own terms: precedent binds; a rule of
# precedence on a subject matter, not stare decisis; the ruling binds the court that referred a question, in
# that case only; persuasive; not applicable. ``unknown`` is an answer, never a recorded relation.
COURT_ANSWER = Literal[*COURT_BEARINGS, "unknown"]


class CourtQuote(WireModel):
    """The words a court relation rests on, verbatim from its source, with the provision they are in."""

    quote: str
    provision: str
    title: str
    url: str


class EvidenceBearing(WireModel):
    """How the decision's court bears on another court, as a reviewed relation of its court register records
    it: on ``court``, on the jurisdiction's courts generally (null), or with ``members`` on the courts of
    each member state of a regional body; only on ``matter`` where one is given."""

    id: str
    court: str | None
    members: bool | None = Field(**OMIT)
    matter: str | None = Field(**OMIT)
    relation: Literal[*COURT_BEARINGS]
    valid_from: date | None = Field(**OMIT)
    valid_until: date | None = Field(**OMIT)
    evidence: tuple[str, ...]
    rests_on: tuple[CourtQuote, ...] = ()


# Design: CPR-04.
class EvidenceCourt(WireModel):
    """For a decision: its court in the court register that answers for the jurisdiction asked about, with the
    court's own review, and how its decisions bear on other courts on the date assessed. ``bears_on`` lists
    only reviewed relations: nothing is guessed."""

    id: str
    name: str
    jurisdiction: str  # the register's
    review_state: Literal["unreviewed", "reviewed"]
    reviewed_on: date | None = Field(**OMIT)
    bears_on: tuple[EvidenceBearing, ...] = ()


# Design: RSV-05.
class EvidenceAuthority(WireModel):
    """The inputs to the authority signals: the instrument's place in its jurisdiction's hierarchy (0 is
    highest), and for decisions the court's relation to the queried jurisdiction's courts generally (on the
    question's matter, where it is known), with the court and its bearing on other courts as its register
    records them."""

    document_type: str
    instrument_rank: int | None = Field(**OMIT)
    court_relation: COURT_ANSWER = "not_applicable"
    court: EvidenceCourt | None = Field(**OMIT)


class EvidenceLinks(WireModel):
    """Where to read a unit: ``web``, the record on the website, at the unit when the website shows this
    text; ``api``, this exact part of this exact text; ``text``, the whole text it is in."""

    web: str
    api: str
    text: str


# Design: RSV-07.
class EvidenceUnit(WireModel):
    """One unit of legal evidence: which part of which published text, its exact words (or an excerpt within
    the byte budget), the hashes to check them, where it is in the original file and where to read it, what
    quoting asks for, whether it was in force, and why it ranks where it does."""

    anchor_id: ID
    source_id: ID
    version_id: ID
    expression_id: str
    # What the edition is worth as law, as its record states it (API-02, DAT-07), and where.
    expression_authority: ExpressionAuthority = "unknown"
    expression_authority_evidence: AuthorityEvidence | None = Field(**OMIT)
    unit: Literal["provision", "container_run", "document"]
    kind: str
    locator: str
    pinpoint: str | None = Field(**OMIT)
    heading: str | None = Field(**OMIT)
    citation: str
    title: str
    language: ID
    jurisdiction_id: ID
    document_type: str
    official_url: str
    retrieved_at: datetime  # when the original file was fetched from the official address
    original_sha256: Hash  # the original file's SHA-256, to check a copy of it
    # The pages of the original file the unit is on (1 is the file's first page, not a printed number);
    # absent when the text was not read from a file with pages.
    page_start: int | None = Field(**OMIT)
    page_end: int | None = Field(**OMIT)
    links: EvidenceLinks
    text: str
    text_start_byte: int = Field(ge=0)
    text_end_byte: int = Field(ge=0)
    complete: bool
    start_byte: int = Field(ge=0)
    end_byte: int = Field(ge=0)
    offset_unit: Literal["utf-8-bytes"] = "utf-8-bytes"
    span_hash: Hash
    content_hash: Hash
    licence: str | None = Field(**OMIT)
    attribution_required: bool | None = Field(**OMIT)
    attribution_text: str | None = Field(**OMIT)
    currentness: Currentness
    authority: EvidenceAuthority
    # A regional instrument's legal effect, or a treaty's status (its parties are on the record), from its
    # record (JUR-04); and in an applicable-law answer, the unit's relation to the jurisdiction asked about.
    regional: RegionalView | None = Field(**OMIT)
    treaty: TreatyView | None = Field(**OMIT)
    applicability: Applicability | None = Field(**OMIT)
    ranking: RankingExplanation | None = Field(**OMIT)
    context: EvidenceContext | None = Field(**OMIT)
    warnings: tuple[str, ...] = ()
    # Later changes to these words the text may not include (Phase 2B), newest first, at most five.
    unapplied_changes: tuple[UnappliedChange, ...] | None = Field(**OMIT)
    unapplied_changes_total: int | None = Field(**OMIT)


class EvidenceQuery(WireModel):
    text: str
    routes: tuple[str, ...]
    filters: dict[str, object]
    as_of: date | None = Field(**OMIT)


class EvidenceRevisions(WireModel):
    """Everything the pack depends on: the same request and revisions give the same pack."""

    dataset: str
    router: str
    ranking: str
    analyzer: str
    engine: str | None = Field(**OMIT)
    vector: str | None = Field(**OMIT)
    reranker: str | None = Field(**OMIT)


class EvidenceCoverage(WireModel):
    records_in_scope: int = Field(ge=0)
    records_with_text: int = Field(ge=0)
    texts_searched: int = Field(ge=0)
    dense_coverage: float | None = Field(**OMIT)
    degraded: tuple[str, ...] = ()
    unsupported: tuple[str, ...] = ()
    incomplete_evidence: bool = False
    omitted_units: int = Field(0, ge=0)
    notices: tuple[str, ...] = ()


class EvidenceBytes(WireModel):
    unique: int = Field(ge=0)
    transmitted: int = Field(ge=0)
    budget: int = Field(ge=0)


class NextStep(WireModel):
    kind: Literal["ambiguous_citation", "metadata_only", "narrow_query"]
    detail: str
    candidates: tuple[ID, ...] = ()


class CatalogueMatch(WireModel):
    """A record that matches but has no published text: identity only, never words."""

    source_id: ID
    title: str
    citation: str
    jurisdiction_id: ID
    document_type: str
    official_url: str


# Design: RSV-07.
class EvidencePack(WireModel):
    """The retrieval service's answer: ordered evidence a generator can cite, with everything needed to check
    it and the revisions it depends on. Never a generated answer."""

    schema_version: Literal["oa-evidence-1"] = "oa-evidence-1"
    status: Literal["results", "no_result", "unsupported_scope", "degraded"]
    query: EvidenceQuery
    revisions: EvidenceRevisions
    coverage: EvidenceCoverage
    evidence: tuple[EvidenceUnit, ...]
    catalogue: tuple[CatalogueMatch, ...] = ()
    next_steps: tuple[NextStep, ...] = ()
    bytes: EvidenceBytes
    applicability: ApplicableScope | None = Field(**OMIT)


# Design: RSV-08.
class CheckItem(WireModel):
    """A cited part to check: its anchor, or its text version and locator, with the span hash the client
    holds, the date to assess it at and, to ask whether it binds there, a jurisdiction."""

    anchor_id: ID | None = None
    version_id: ID | None = None
    locator: str | None = Field(None, min_length=1, max_length=1000)
    span_hash: Hash | None = None
    as_of: date | None = None
    jurisdiction: str | None = Field(
        None, min_length=2, max_length=40, pattern=r"^[a-z]{2}(?:-[a-z0-9]{1,12})?$"
    )

    @model_validator(mode="after")
    def one_reference(self):
        if (self.anchor_id is None) == (self.version_id is None and self.locator is None):
            raise ValueError("give anchor_id, or version_id with locator")
        if self.anchor_id is None and (self.version_id is None or self.locator is None):
            raise ValueError("give version_id with locator")
        return self


class CheckRequest(WireModel):
    items: tuple[CheckItem, ...] = Field(min_length=1, max_length=100)


# Design: owner decision, 2026-10-22; D2, 2026-12-06; api.applicable.
class CheckResult(WireModel):
    """What became of a cited part: ``unchanged``; ``newer_version`` (a later text of the same expression,
    with the same locator's anchor there and whether its words are identical); ``span_mismatch`` (the hash
    sent is not this part's); ``unavailable`` (not public now, or never: not told apart); or, only for a keyed
    caller, ``withdrawn`` (its text was public and was withdrawn for a reason that may be told), and for every
    caller ``withdrawn`` with ``reason_code`` ``merged`` and ``merged_into`` where its record was merged into
    another that is public. Asked with a jurisdiction, ``applicability`` says whether the record binds there
    on the date."""

    index: int = Field(ge=0)
    result: Literal["unchanged", "newer_version", "span_mismatch", "unavailable", "withdrawn"]
    anchor_id: ID | None = Field(**OMIT)
    version_id: ID | None = Field(**OMIT)
    locator: str | None = Field(**OMIT)
    newer_version_id: ID | None = Field(**OMIT)
    newer_anchor_id: ID | None = Field(**OMIT)
    # A part of a record merged into another that is public (DAT-01, D2 2026-12-06): told to every caller.
    reason_code: Literal["merged"] | None = Field(**OMIT)
    merged_into: ID | None = Field(**OMIT)
    same_words: bool | None = Field(**OMIT)
    currentness: Currentness | None = Field(**OMIT)
    applicability: Applicability | None = Field(**OMIT)
    # Later changes to the part's words its text may not include (Phase 2B), newest first, at most five.
    unapplied_changes: tuple[UnappliedChange, ...] | None = Field(**OMIT)
    unapplied_changes_total: int | None = Field(**OMIT)


class CheckPage(WireModel):
    schema_version: Literal["oa-check-1"] = "oa-check-1"
    dataset: str
    results: tuple[CheckResult, ...]


REVIEW_STATE = Literal["unreviewed", "reviewed"]


class CourtEvidence(WireModel):
    """A source a court register entry cites: a constitution, an Act, a treaty, a court's own record."""

    title: str
    url: str
    pinpoint: str | None = Field(**OMIT)


class CourtEntry(WireModel):
    """What every entry of a court register carries: its own review, at the level its kind needs
    (``structural`` for courts, matters, members, routes and declarations; ``doctrinal`` for relations
    and the precedent rule), the sources it rests on, and a note on what they say."""

    id: str
    review_state: REVIEW_STATE
    review_level: Literal["structural", "doctrinal"]
    reviewed_by: str | None = Field(**OMIT)
    reviewer_role: str | None = Field(**OMIT)
    reviewer_qualification: str | None = Field(**OMIT)
    reviewed_on: date | None = Field(**OMIT)
    evidence: tuple[CourtEvidence, ...]
    note: str | None = Field(**OMIT)


class CourtPrecedentView(CourtEntry):
    id: Literal["precedent"]
    binds: bool
    valid_from: date | None = Field(**OMIT)
    valid_until: date | None = Field(**OMIT)


class CourtLevelView(CourtEntry):
    name: str
    kind: Literal["court", "tribunal", "quasi_judicial"]
    level: str
    rank: int | None = Field(**OMIT)
    jurisdiction: str | None = Field(**OMIT)
    valid_from: date | None = Field(**OMIT)
    valid_until: date | None = Field(**OMIT)
    appeals_to: tuple[str, ...] = ()


class CourtRelationView(CourtEntry):
    court: str
    bound: str | None
    members: bool
    matter: str | None = Field(**OMIT)
    relation: COURT_ANSWER
    recorded: Literal[*COURT_BEARINGS]
    rests_on: tuple[CourtQuote, ...]
    valid_from: date | None = Field(**OMIT)
    valid_until: date | None = Field(**OMIT)


class CourtMatterView(CourtEntry):
    name: str


class CourtMemberView(CourtEntry):
    state: str
    court: str | None = Field(**OMIT)
    valid_from: date | None = Field(**OMIT)
    valid_until: date | None = Field(**OMIT)
    withdrawal_notified: date | None = Field(**OMIT)


class CourtRouteView(CourtEntry):
    court: str
    kind: Literal["cassation", "appeal", "reference"]
    matter: str | None = Field(**OMIT)
    valid_from: date | None = Field(**OMIT)
    valid_until: date | None = Field(**OMIT)


class CourtDeclarationView(CourtEntry):
    state: str
    court: str
    valid_from: date | None = Field(**OMIT)
    valid_until: date | None = Field(**OMIT)
    withdrawal_deposited: date | None = Field(**OMIT)


REGISTER_REVIEW_STATE = Literal["unreviewed", "partly_reviewed", "reviewed"]


# Design: CPR-04; JUR-03; JUR-04.
class CourtRegisterView(WireModel):
    """A jurisdiction's court register: its courts with their levels and appeal routes, how each court's
    decisions bear on the others, whether precedent binds there at all, and for a regional or continental body
    the states its courts reach. Every entry with its own review and its sources. A relation answers
    ``unknown`` until it has its own doctrinal review; ``recorded`` is what awaits review, and ``rests_on``
    the words it rests on."""

    jurisdiction: str
    review_state: REGISTER_REVIEW_STATE
    precedent: CourtPrecedentView | None
    courts: tuple[CourtLevelView, ...] = ()
    relations: tuple[CourtRelationView, ...] = ()
    matters: tuple[CourtMatterView, ...] = ()
    members: tuple[CourtMemberView, ...] = ()
    member_routes: tuple[CourtRouteView, ...] = ()
    declarations: tuple[CourtDeclarationView, ...] = ()


class CourtRegisterSummary(WireModel):
    jurisdiction: str
    review_state: REGISTER_REVIEW_STATE
    courts: int = Field(ge=0)
    relations: int = Field(ge=0)
    entries: int = Field(ge=0)
    reviewed_entries: int = Field(ge=0)


class CourtRegisters(WireModel):
    registers: tuple[CourtRegisterSummary, ...]


class EntitlementTier(WireModel):
    """The plan an organisation's access is on, as the credential check reads it: its ID, the classes of
    use it includes and its limits (the same fields as the plan catalogue's allowance)."""

    id: str
    includes: tuple[str, ...]
    allowance: dict[str, object]


class EntitlementScope(WireModel):
    """The countries an organisation's access covers at its plan's limits: every one (``all``), or those
    listed."""

    all: bool | None = Field(**OMIT)
    jurisdictions: tuple[str, ...] | None = Field(**OMIT)


class EntitlementView(WireModel):
    """The organisation's access in force for this request, as the credential gate admitted it."""

    tier: EntitlementTier
    scope: EntitlementScope
    ends_at: AwareDatetime | None


class KeyView(WireModel):
    """The credential that sent a request to REST v1 (GET /key): an API key, or a connected app's grant.
    Never its secret, its hash or any other credential's data."""

    id: str
    kind: Literal["personal", "service", "app"]
    name: str
    created_at: AwareDatetime
    expires_at: AwareDatetime | None
    replaced: bool
    organisation_id: str
    project_id: str
    project_name: str
    # A key's own restrictions (projects plan, phase 7); null for none, and for a connected app.
    classes: tuple[Literal["rest", "mcp"], ...] | None = None
    networks: tuple[str, ...] | None = None
    entitlement: EntitlementView


class PublicContracts(WireModel):
    schema_version: Literal["pilot-public-1"] = "pilot-public-1"
    sources: tuple[SourcePage, ...] = ()
    searches: tuple[SearchPage, ...] = ()
    versions: tuple[VersionPage, ...] = ()
    rights: tuple[RightsView, ...] = ()
    citations: tuple[CitationView, ...] = ()
    jurisdictions: tuple[JurisdictionView, ...] = ()
    jurisdiction_details: tuple[JurisdictionDetail, ...] = ()
    coverage: tuple[CoverageView, ...] = ()
    relationships: tuple[SourceRelationships, ...] = ()
    structures: tuple[StructurePage, ...] = ()
    anchors: tuple[AnchorView, ...] = ()
    rights_histories: tuple[RightsHistory, ...] = ()
    text_searches: tuple[TextSearchPage, ...] = ()


# --- Law check signed receipts (oa-receipt-1) ---------------------------------------------------------

RECEIPT_STATUS = Literal[
    "not_in_catalogue",
    "no_part_named",
    "text_not_available",
    "not_in_that_language",
    "ambiguous",
    "part_not_found",
    "not_in_force",
    "does_not_bind",
    "wording_differs",
    "located",
    "words_found_with_omissions",
    "matches",
    # oa-receipt-2 (legal-status plan, Phase 2B): the quoted words are in the part as published and the
    # part is in force, but a reviewed later change to its words may not be in this text.
    "matches_as_published",
    "words_found",
]

QUOTE_FINDING = Literal["exact", "normalised", "with_omissions", "absent", "not_given"]


class ReceiptKey(WireModel):
    """Signing algorithm and key identifier committed inside the signed receipt payload."""

    alg: Literal["ES256"] = "ES256"
    kid: Nonempty


class ReceiptMechanism(WireModel):
    """Deterministic verifier identity and version."""

    name: Literal["oa-verify"] = "oa-verify"
    version: Literal["1.0"] = "1.0"


class ReceiptClaim(WireModel):
    """Digest of caller-sent checked fields and the date/jurisdiction basis of the check."""

    digest: Hash
    assessed_at: date
    date_sent: bool
    jurisdiction: str | None = None


class ReceiptPart(WireModel):
    """Server-resolved part of a published text checked by Law check."""

    source_id: ID
    title: Nonempty
    version_id: ID
    anchor_id: ID
    pinpoint: str
    language: ID
    span_hash: Hash
    record_url: Nonempty
    official_url: Nonempty


class ReceiptNearest(WireModel):
    """Nearest enclosing part when a cited pinpoint was not found in the published text."""

    source_id: ID
    title: Nonempty
    anchor_id: ID
    pinpoint: str


class ReceiptAlternative(WireModel):
    """One candidate work or part when a citation is ambiguous."""

    source_id: ID
    title: Nonempty
    anchor_id: ID | None = None
    pinpoint: str | None = None
    reason: Nonempty


class ReceiptCurrentness(WireModel):
    """Currentness finding recorded on a receipt."""

    state: CURRENTNESS
    basis: Literal["provision", "record", "none"]
    assessed_at: date


class ReceiptApplicability(WireModel):
    """Applicability finding recorded on a receipt when a jurisdiction was asked."""

    binds: Literal["bound", "not_bound", "unknown"]
    relation: APPLICABILITY


class ReceiptQualification(WireModel):
    """A reviewed later change to the checked part's words that the text checked may not include
    (oa-receipt-2): the words found are the words as published, not necessarily the law's words now."""

    event_id: ID
    effect: Literal["substituted", "inserted", "repealed", "words_amended", "renumbered"]
    affected: str
    amending_citation: str | None = None
    amending_provision: str | None = None
    effective_from: date | None = None
    timing: Literal["in_effect", "prospective", "uncertain"]
    in_this_text: Literal["no", "partly", "unknown", "yes"]
    statement: Nonempty


class ReceiptFindings(WireModel):
    """Deterministic findings of a Law check: quote match, published words, currentness, applicability."""

    quote: QUOTE_FINDING | None = None
    matched_text: str | None = None
    opening_text: str | None = None
    context_before: str | None = None
    context_after: str | None = None
    omitted: tuple[tuple[int, int], ...] = ()
    currentness: ReceiptCurrentness | None = None
    applicability: ReceiptApplicability | None = None
    newer_text: dict[str, str | bool | None] | None = None
    # oa-receipt-2 only: later changes to the part's words the text may not include, newest first (at most
    # five), and how many there are.
    qualifications: tuple[ReceiptQualification, ...] | None = Field(**OMIT)
    qualifications_total: int | None = Field(**OMIT)


# Design: legal-status plan, Phase 2B; DAT-08.
class Receipt(WireModel):
    """Signed deterministic verification receipt: oa-receipt-1, or oa-receipt-2 when the part checked carries
    later changes its text may not include (a new major version, so a verifier of oa-receipt-1 never reads
    such a receipt as current wording)."""

    schema_version: Literal["oa-receipt-1", "oa-receipt-2"] = "oa-receipt-1"
    receipt_id: Nonempty
    issued_at: Nonempty
    key: ReceiptKey
    mechanism: ReceiptMechanism
    dataset: str
    claim: ReceiptClaim
    part: ReceiptPart | None = None
    nearest: ReceiptNearest | None = None
    alternatives: tuple[ReceiptAlternative, ...] = ()
    findings: ReceiptFindings
    status: RECEIPT_STATUS
    statement: Nonempty
    signature: Nonempty


class CheckClaimResponse(WireModel):
    """Output of the check_claim tool: signed receipt alongside the echoed caller claim."""

    receipt: Receipt
    claim: dict[str, object]
