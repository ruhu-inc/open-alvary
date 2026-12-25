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
    catalogue=None,
    also: Iterable[tuple[str, str]] = (),
) -> Plan:
    """The works this run of ``reading``'s country can change. ``previous``: publication_status rows by
    document; ``held``: privacy holds; ``merged``: merged identities (AR09); ``expiring``: works whose
    rights review has expired or expires before the next run; ``linked``: works linked to these works;
    ``catalogue``: what is public now (api.store.Inventory), so a work that waits, or is withheld or
    confidential, with nothing of it public and nothing to clear, is not planned again run after run.
    ``also``: (work, why) the caller found besides, such as a catalogue state the log does not explain.
    ``reading`` may be read as account_for leaves it (its log part), so what settle_edits found counts."""
    found = Plan()
    texts = reading.texts
    if rules_changed:
        found.everything("the rules or profiles texts are built with changed")
    if texts.invalid_preference or texts.mismatched or texts.moves or texts.legacy_versions:
        found.everything("an unresolved text, preference or move")
    approved = {item.document_id for item in texts.approved}
    from operations.publish import EDIT_WAITS, NOT_CURRENT

    waits = (EDIT_WAITS, NOT_CURRENT)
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
        # Its current approval binds a text the last run did not leave public (a revocation undone, a
        # text that waited on its record). Not one kept out by the text decision alone: a changed
        # decision makes the whole run full (operations.publish.run_inputs).
        if (
            bound.current
            and bound.hashes
            and row.get("text") not in (PUBLIC, "not_covered", "held", "no_decision")
            and work not in texts.withheld  # names withheld: no text of it is published (settle_edits)
        ):
            found.add(work, "an approved text not public")
        if not bound.current and PUBLIC in (row.get("details"), row.get("text")):
            found.add(work, "its approval lapsed or was revoked")
        shown = PUBLIC in (row.get("details"), row.get("text"))
        if (bound.why and shown) or bound.edited or bound.waits:
            # A revocation or hold with nothing of it public any more has nothing left to take down.
            found.add(work, "revoked, held or edited")
        elif row.get("reason") in waits:
            found.add(work, "an edit the last run recorded no longer waits")
        if row.get("details") == "taken_down":
            # Said in the run that took it down; the next run says where it stands now (publish_country).
            found.add(work, "taken down by the last run")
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
    # A text the last run served whose approval no longer supports it (settle_edits): its own work.
    owners = {
        vid: work
        for (work, _language), bounds in texts.bound.items()
        for b in bounds
        for vid in b.previous_versions
    }
    for vid in sorted(texts.unsupported):
        if vid in owners:
            found.add(owners[vid], "a text it served lost its support")
        else:
            found.everything("a text no document served lost its support")
    was_public = {
        row.get("work") for row in previous.values() if PUBLIC in (row.get("details"), row.get("text"))
    }
    shown = None if catalogue is None else catalogue.flagged | {work for work, _ in catalogue.reviewed}

    def public(work):
        return shown is None or work in shown or work in was_public

    for work in texts.withheld:
        # Names withheld: a text comes down and a cleared privacy review is reopened (take_down_texts).
        if catalogue is None or work in catalogue.cleared or any(w == work for w, _ in catalogue.reviewed):
            found.add(work, "withheld, with a text public or its privacy review cleared")
    for work in texts.confidential:
        if public(work):
            found.add(work, "confidential and public")
    for work in (*texts.revoked_records, *texts.statuses, *texts.edited):
        found.add(work, "revoked, status or edit")
    for work in reading.waiting:
        if public(work):
            found.add(work, "no current approval, and public")
    for old, kept in reading.merges.items():
        found.add(old, "merged")
        found.add(kept, "a work merged into it")
    merged, held = set(merged), set(held)
    for work in works & (held | merged):
        found.add(work, "privacy hold or merged identity")
    for work in set(expiring):
        found.add(work, "rights review expires")
    for work, why in also:
        found.add(work, why)
    if not found.full:
        for work in linked(set(found.works)) - found.works:
            found.add(work, "linked to an affected work")
    return found
