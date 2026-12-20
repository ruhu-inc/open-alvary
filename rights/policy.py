"""Fail-closed public projection shared by HTTP and release generation."""

import re
from collections import Counter
from datetime import UTC, datetime
from typing import Protocol

from rights import structure_holds
from rights.lineage import restrictions
from schema.models import PRIVACY_CLEARED, Corpus, Model, Permission, RightsRecord, RightsStatus

PRIVACY_REASON = "Privacy review is incomplete"


class PublicationVersion(Protocol):
    source_id: str
    content_hash: str
    verification_status: str
    content_verifier: str | None
    content_verified_at: datetime | None


class Decision(Model):
    metadata: bool
    full_text: bool
    reasons: list[str]


def decide(
    record: RightsRecord | None, version: PublicationVersion | None = None, *, now: datetime | None = None
) -> Decision:
    now = now or datetime.now(UTC)
    if record is None or record.status == RightsStatus.RESTRICTED:
        return Decision(metadata=False, full_text=False, reasons=["Missing or restricted rights record"])
    metadata = record.metadata_public and bool(record.metadata_basis)
    reasons = []
    if not metadata:
        reasons.append("Metadata publication has no recorded basis")
    if record.status not in {RightsStatus.OPEN, RightsStatus.OPEN_WITH_CONDITIONS}:
        reasons.append("Full-text redistribution is not approved")
    if record.redistribution_allowed not in {Permission.YES, Permission.CONDITIONAL}:
        reasons.append("Redistribution permission is missing")
    # The shared open corpus must remain usable by any downstream client.
    if record.commercial_reuse_allowed != Permission.YES or record.derivatives_allowed != Permission.YES:
        reasons.append("Commercial reuse and derivatives require explicit permission")
    if not all(
        [
            record.reviewer,
            record.reviewed_at,
            record.evidence,
            record.licence,
            record.rights_holder,
            record.legal_note,
            record.database_rights_notes,
        ]
    ):
        reasons.append("Rights evidence/reviewer/licence record is incomplete")
    if record.reviewed_at and record.reviewed_at > now:
        reasons.append("Review date is in the future")
    if record.expires_at and record.expires_at <= now:
        reasons.append("Rights review has expired")
    if record.privacy_status not in PRIVACY_CLEARED:
        reasons.append(PRIVACY_REASON)
    if record.attribution_required is None or (record.attribution_required and not record.attribution_text):
        reasons.append("Attribution obligations are unresolved")
    conditional = (
        record.status == RightsStatus.OPEN_WITH_CONDITIONS
        or record.redistribution_allowed == Permission.CONDITIONAL
    )
    if conditional and (not record.conditions or not record.conditions_satisfied):
        reasons.append("Release conditions are unresolved")
    if record.conditions and not record.conditions_satisfied:
        reasons.append("Recorded conditions have not been satisfied")
    if version is None or version.source_id != record.source_id:
        reasons.append("No matching version")
    else:
        if version.content_hash not in record.approved_content_hashes:
            reasons.append("This exact content hash has not been approved")
        # A version is granted by its ID; a hash alone grants none (AR21, Phase D). Records stored before
        # versions were named are named once from what they served (served_by_hash, migration 0076).
        granted = getattr(record, "approved_versions", ())
        if getattr(version, "id", None) not in granted:
            reasons.append("This exact version has not been approved")
        if (
            version.verification_status != "verified"
            or not version.content_verifier
            or not version.content_verified_at
            or version.content_verified_at > now
        ):
            reasons.append("Independent content verification is incomplete")
    return Decision(metadata=metadata, full_text=not reasons, reasons=reasons)


def served_by_hash(record: RightsRecord, versions) -> list[str]:
    """The cutover to grants by version (S1 Slice 2 Phase D): the versions a record that names none yet
    served by its hashes alone, so naming them takes nothing down and opens nothing new. Used once per
    record (publishing's first run on it, migration 0076); never a grant in itself."""
    hashes = set(record.approved_content_hashes)
    named = record.model_copy(
        update={
            "approved_versions": sorted(
                {v.id for v in versions if v.source_id == record.source_id and v.content_hash in hashes}
            )
        }
    )
    return [
        v for v in named.approved_versions if decide(named, next(x for x in versions if x.id == v)).full_text
    ]


def told_decision(decision: Decision) -> Decision:
    """A decision as anyone is told it. Where a record's privacy review stands is never said: a text
    withdrawn for privacy names nothing (changes.record), so it must read as any other text not served."""
    return decision.model_copy(update={"reasons": [r for r in decision.reasons if r != PRIVACY_REASON]})


def told_rights(record: RightsRecord) -> dict:
    """A rights record as anyone outside Open Alvary is told it, in releases as in the API
    (schema.public.RightsViewRecord): never its privacy review, and the texts it covers only while that
    review clears them."""
    row = record.model_dump(mode="json", exclude={"privacy_status", "approved_versions"})
    if record.privacy_status not in PRIVACY_CLEARED:
        row["approved_content_hashes"] = []
    return row


def checked_contents(nodes):
    """Drop contradicted printed links in the public view. Never infer a replacement."""
    if not any(n.target_node_id for n in nodes):
        return nodes
    by_id = {n.id: n for n in nodes}

    def numbering(n):
        return n.version_id, n.parent_id, (n.label or "").strip(". ").casefold()

    occurrences = Counter(numbering(n) for n in nodes if n.kind in ("section", "article"))

    # A schedule or a separate opinion may have its own section 1. A match by
    # number alone cannot carry an entry across that independent scope.
    def scope(node):
        for _ in range(64):
            if node.kind in ("schedule", "annex", "opinion", "order", "notice"):
                return node.id
            if not node.parent_id:
                return None
            node = by_id.get(node.parent_id)
            if not node:
                break
        return False

    def usable(entry):
        target = by_id.get(entry.target_node_id)
        if (
            target is None
            or target.version_id != entry.version_id
            or target.source_id != entry.source_id
            or target.source_hash != entry.source_hash
            or target.start_byte < entry.end_byte
            or target.end_byte <= target.start_byte
        ):
            return False
        label = (entry.label or "").strip(". ").casefold()
        # Bare decimal section entries must name the same printed provision.
        # A matching subsection number is not a substitute.
        if re.fullmatch(r"[0-9]+[a-z]?", label) and (
            target.kind not in ("section", "article")
            or (target.label or "").strip(". ").casefold() != label
            or occurrences[numbering(target)] != 1
            or scope(entry) is False
            or scope(entry) != scope(target)
        ):
            return False
        for _ in range(64):
            if target.kind in ("quotation", "contents", "contents_entry"):
                return False
            if not target.parent_id:
                return True
            child = target
            target = by_id.get(target.parent_id)
            if (
                not target
                or target.version_id != entry.version_id
                or target.source_id != entry.source_id
                or target.source_hash != entry.source_hash
                or not target.start_byte <= child.start_byte < child.end_byte <= target.end_byte
            ):
                return False
        return False

    return [
        n.model_copy(update={"target_node_id": None})
        if n.kind == "contents_entry" and n.target_node_id and not usable(n)
        else n
        for n in nodes
    ]


def public_corpus(corpus: Corpus, *, metadata_only: bool = False) -> Corpus:
    # Revalidate mutable inputs before crossing a publication boundary.
    corpus = Corpus.model_validate(corpus.model_dump(mode="json"))
    rights = {r.source_id: r for r in corpus.rights}
    source_ids = {s.id for s in corpus.sources if decide(rights.get(s.id)).metadata}
    versions = [
        v
        for v in corpus.versions
        if not metadata_only and v.source_id in source_ids and decide(rights.get(v.source_id), v).full_text
    ]
    lineage = restrictions()
    version_ids = {v.id for v in versions}
    # A text whose earlier version is no longer public names none here, so what is released stands alone.
    versions = [
        v.model_copy(update={"prior_version_id": None})
        if v.prior_version_id not in version_ids
        else lineage.project(v)
        for v in versions
    ]
    nodes = [n for n in corpus.structure if n.version_id in version_ids]
    nodes = structure_holds.project(structure_holds.snapshot(), versions, nodes)
    node_ids = {n.id for n in nodes}
    sources = [s for s in corpus.sources if s.id in source_ids]
    return Corpus(
        jurisdictions=corpus.jurisdictions,
        authorities=[a for a in corpus.authorities if a.id in {s.authority_id for s in sources}],
        languages=corpus.languages,
        sources=sources,
        versions=versions,
        structure=checked_contents(nodes),
        rights=[r for r in corpus.rights if r.source_id in source_ids],
        citations=[
            c
            for c in corpus.citations
            if c.source_id in source_ids
            and (not c.version_id or c.version_id in version_ids)
            and (not c.node_id or c.node_id in node_ids)
        ],
        amendments=[
            a
            for a in corpus.amendments
            if a.verified and a.source_id in source_ids and a.target_source_id in source_ids
        ],
        translations=[
            t
            for t in corpus.translations
            if t.source_version_id in version_ids and t.translated_version_id in version_ids
        ],
    )
