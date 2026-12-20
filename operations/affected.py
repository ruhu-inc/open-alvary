"""Which works a publishing run must touch (S2 M7 step 2, AR20 and the C2 table).

A routine run reads every approval (operations.publish.read_country) but should read and write only the
works whose public state can change. This plans that set from what the run already holds before it reads
the catalogue: each document's current approval (Bound.proof), what the last run recorded it public under
(publication_status.publication_evidence), and the run-level inputs that can change a work with no new
approval (privacy holds, merged identities, rights that expire, documents that left or merged). The works
linked to an affected work (amendments, both ways) are added through ``linked``.

Unsure means full: legacy evidence, rules that changed, a text moved between works, unresolved versions,
an invalid preference or anything the plan cannot read gives ``full=True``, and the caller reconciles the
whole catalogue as today. The plan never grants anything; it only narrows what is read. Its soundness is
tested against a full run: every work a full run changes must be in the plan.
"""

import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

PUBLIC = "public"


@dataclass
class Plan:
    works: set[str] = field(default_factory=set)
    full: bool = False
    reasons: dict[str, str] = field(default_factory=dict)  # work (or "*" when full) -> why

    def add(self, work: str | None, why: str) -> None:
        if work and work not in self.works:
            self.works.add(work)
            self.reasons[work] = why

    def everything(self, why: str) -> None:
        if not self.full:
            self.full = True
            self.reasons["*"] = why


def _same(a, b) -> bool:
    return json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)


def _text_proofs(evidence: dict) -> list[dict]:
    """The approval proofs the last run served this document's texts under, without where each text sits."""
    place = ("language", "role", "component_key")
    return [
        {k: v for k, v in proof.items() if k not in place}
        for proof in (evidence.get("versions") or {}).values()
    ]


def plan(
    reading,
    previous: dict[str, dict],
    *,
    held: Iterable[str] = (),
    merged: Iterable[str] = (),
    expiring: Iterable[str] = (),
    linked: Callable[[set[str]], set[str]] = lambda works: set(),
    rules_changed: bool = False,
) -> Plan:
    """The works this run of ``reading``'s country can change. ``previous``: publication_status rows by
    document; ``held``: privacy holds; ``merged``: merged identities (AR09); ``expiring``: works whose
    rights review has expired or expires before the next run; ``linked``: works linked to these works."""
    found = Plan()
    texts = reading.texts
    if rules_changed:
        found.everything("the rules or profiles texts are built with changed")
    if (
        texts.invalid_preference
        or texts.mismatched
        or texts.unsupported
        or texts.moves
        or texts.legacy_versions
    ):
        found.everything("an unresolved text, preference or move")
    approved = {item.document_id for item in texts.approved}
    for document in reading.documents:
        work = reading.work(document)
        row = previous.get(document)
        bound = texts.of(document)
        if row is None:
            found.add(work, "new document")
            continue
        if PUBLIC in (row.get("details"), row.get("text")) and row.get("publication_evidence") is None:
            found.everything(f"{document} was published before evidence was kept")
            continue
        evidence = row.get("publication_evidence") or {}
        proof = bound.proof()
        if row.get("details") == PUBLIC and evidence.get("record") and not _same(evidence["record"], proof):
            found.add(work, "its approval changed")
        elif row.get("details") != PUBLIC and (bound.current or document in approved):
            found.add(work, "approved and not yet public")
        served = _text_proofs(evidence)
        if any(not _same(old, proof) for old in served):
            found.add(work, "the approval of a public text changed")
        if document in approved and not served:
            found.add(work, "a text to publish")
        if not bound.current and PUBLIC in (row.get("details"), row.get("text")):
            found.add(work, "its approval lapsed or was revoked")
        if bound.why or bound.edited or bound.waits:
            found.add(work, "revoked, held or edited")
        languages = {p.get("language") for p in (evidence.get("versions") or {}).values()}
        if bound.language and languages and languages != {bound.language}:
            found.add(work, "its language changed")
    # What the documents alone say happened to works the last run published (account_for's rule).
    works = {reading.work(i) for i in reading.documents}
    into = {
        merged_id: reading.work(document)
        for document, act in reading.documents.items()
        for merged_id in act.get("merged_ids") or ()
    }
    for document, row in previous.items():
        if row.get("jurisdiction") != reading.jurisdiction or document in reading.documents:
            continue
        if PUBLIC in (row.get("details"), row.get("text")):
            found.add(row["work"], "its document left")
            if into.get(document):
                found.add(into[document], "a work merged into it")
            elif row["work"] in works:
                found.add(row["work"], "another document of it left")
    for work in (
        *texts.withheld,
        *texts.confidential,
        *texts.revoked_records,
        *texts.statuses,
        *texts.edited,
    ):
        found.add(work, "withheld, confidential, revoked, status or edit")
    for work in reading.waiting:
        found.add(work, "no current approval")
    for old, kept in reading.merges.items():
        found.add(old, "merged")
        found.add(kept, "a work merged into it")
    merged, held = set(merged), set(held)
    for work in works & (held | merged):
        found.add(work, "privacy hold or merged identity")
    for work in set(expiring):
        found.add(work, "rights review expires")
    if not found.full:
        for work in linked(set(found.works)) - found.works:
            found.add(work, "linked to an affected work")
    return found
