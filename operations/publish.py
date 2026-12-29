"""Publish approved works from the review workbench to the public catalogue (LIF-01 approved →
published), catalogue records first (owner decision, 2026-10-16).

Only the record is published: title, number, year, citation, legal status, issuer, the official
publication link, what each language version is worth as law and the work's rule where they differ,
a regional instrument's legal effect and a treaty's parties and entry into force, from the work's
confirmed details. No text: republishing official texts waits for
the copyright check (Rwanda: Law N° 055/2024) and the public reader (MAC-01). A work is published
when the latest approval of at least one of its language versions still covers its current pages and
its confirmed details (the workbench's own test, workbench.review). Each change is recorded in the
change log (changes.record) by the same write.

Nothing is published without the owner's collection decision for the jurisdiction
(ingestion/decisions/<jurisdiction>-catalogue.json, REV-01: once per collection, with evidence and
an expiry). One person may record it and approve the works (single-reviewer rule, migration 0019).

Texts follow their records under a separate decision (ingestion/decisions/<jurisdiction>-text.json,
TXP-07): the reviewed text of each approved language version, its legal structure and its rights,
exactly as its approval bound them, or nothing.

What comes down. Each run works out, for each document, what its approval binds (Bound), and takes down
every reviewed text and every work that none stands for any more (take_down): revoked, held, or its
document gone. It does so before it looks at a decision: a missing or expired decision stops new
publication, never a take-down. An edit takes nothing down (owner, 2026-12-17): a document changed after
its approval keeps what was public of it, as it was, until it is approved again (edit_waits), and only its
checked legal status still follows.
A correction read from the same official file replaces the text it corrects. A text read from an earlier
official file stays as history for citations to it (TXP-04) while its document has a current approval.
Names withheld in a sensitive case take down every text of the work, for a reason that is not told, and
its record too while what is public still names someone withheld, its official link and what the change log
still tells of it included; what else changed waits for a later run.

What the record page cannot show. A text whose answer on the website's record page would be over that
page's bounds is published all the same (owner, 2026-11-25): the page links the official copy, and the
keyed API serves the words. Every run, and every dry run, names each such public text with its size
(too_large_texts, measured by the site's own code in operations.record_page).

When it holds back. A run reads every approval before it writes anything: if it cannot read them it
publishes nothing, takes nothing down and fails. It does the same on an empty read of the approvals beside
public records or texts, and on a collection holding none of the approved documents. More take-downs
resting only on not finding a current approval than refused_take_downs allows look like a wrong collection
or review database rather than a decision: those wait, nothing is published, and the run fails, until an
operator who has looked passes --allow-take-downs N. A revocation, withheld names, a held text and a
replaced text are each something someone recorded, so no count holds them back. A rights record whose
privacy review is blocked is an operator's hold: no run publishes over it.

  python -m operations.publish decide --jurisdiction rw --by "Full Name" [--months 12] [--evidence URL]...
  python -m operations.publish records --jurisdiction rw [--dry-run] [--allow-take-downs N]
  python -m operations.publish decide-text --jurisdiction ng --by "Full Name" --rights-holder … --licence …
      --basis … --evidence URL --privacy-checked [--types act constitution] [--attribution TEXT]
  python -m operations.publish texts --jurisdiction ng [--dry-run] [--allow-take-downs N]
  python -m operations.publish run [--allow-take-downs N]

`records` and `texts` read the review database (ALVARY_REVIEW_DATABASE_URL, read only), the
collections (ALVARY_REVIEW_COLLECTIONS) and write the public catalogue (DATABASE_URL).
"""

import argparse
import copy
import hashlib
import json
import logging
import os
import random
import re
import time
import unicodedata
import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field, fields, is_dataclass, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote_plus, urlsplit

from sqlalchemy import create_engine, insert, select, update
from sqlalchemy import text as sql_text

from api import reader
from api.catalogue import NAME_WITHHELD
from api.search import normalize_citation
from api.store import MERGED_REFUSED, STATUS_FIELDS, Conflict, Store, engine_for
from ingestion import settings
from operations import record_page
from rights.policy import PRIVACY_CLEARED, served_by_hash
from rights.policy import decide as rights_decision
from schema.families import FAMILIES, joins
from schema.jurisdictions import catalogue_entry, registry
from schema.models import (
    Amendment,
    Authority,
    CaseMember,
    Citation,
    Corpus,
    DetailCourt,
    DetailPerson,
    DetailStep,
    Edition,
    Language,
    LanguageRule,
    PartyStatus,
    Permission,
    RecordDetails,
    RegionalEffect,
    RightsRecord,
    RightsStatus,
    Source,
    SourceVersion,
    StatedDate,
    StatedEvidence,
    StructureNode,
    TreatyStatus,
)
from schema.record import EVENTS
from workbench import content
from workbench.content import Library
from workbench.record_view import label_of, steps_for
from workbench.review import Review
from workbench.store import (
    PUBLISH_TIME_LIMIT,
    STOPPED_RUN,
    appearance_outcome,
    publication_run,
    publication_status,
)
from workbench.store import Store as ReviewStore

DECISIONS = Path(__file__).resolve().parents[1] / "ingestion" / "decisions"
logger = logging.getLogger(__name__)


DEFAULT_BASIS = (
    "Independently authored bibliographic catalogue entry, from the reviewed details of the work, with "
    "a link to the official publication; no source text, headnotes or compilation copied."
)
DEFAULT_NOTE = {
    "rw": "Text not republished: whether Rwanda's official texts may be republished (Law N° 055/2024) "
    "is still being checked. Read the text in the Official Gazette.",
}
NAMES = {"rw": "Rwanda", "ng": "Nigeria"}
LANGUAGES = {"rw": "Kinyarwanda", "en": "English", "fr": "French"}
# Where a jurisdiction's issuing bodies are described, by kind of body; nothing is guessed per body.
OFFICIAL = {
    "rw": {"legislature": "https://www.parliament.gov.rw/", "*": "https://www.gov.rw/"},
}
LEGAL_STATUS = {
    "in_force": "current",
    "partly_in_force": "current",
    "repealed": "repealed",
    "superseded": "superseded",
    "historical": "historical",
    "expired": "historical",
    "lapsed": "historical",
    # No longer law: shown and ranked as not in force (before Phase 2A they read "unknown").
    "struck_down": "historical",
    "withdrawn": "historical",
}
AUTHORITY_KIND = {
    "legislature": "legislature",
    "chamber": "legislature",
    "constituent_assembly": "legislature",
    "court": "court",
    "tribunal": "court",
    "regulator": "regulator",
    "head_of_state": "government",
    "executive": "government",
    "minister": "government",
    "municipality": "government",
}


class Refused(RuntimeError):
    pass


class RunInProgress(Refused):
    """Another publishing run holds the turn (PublicationLog.start): one run at a time."""


# One publishing run at a time, on any instance (owner, 25 December 2026; D5-1): a session lock in the
# review database, held on a connection of its own for the run's length. A run that dies drops its
# connection, and the lock with it. How long a start waits for the turn, in seconds.
RUN_LOCK = "hashtextextended('open-alvary:publishing-run', 0)"
RUN_WAIT_SECONDS = 1800
RUN_POLL_SECONDS = 5


# Audited one-to-one mapping from a workbench work ID to a pre-existing seeded public Source.id
# (ingestion/catalogue/ng.json), so reviewed texts publish onto permanent public record IDs cited in
# docs without mutating workbench review tables or GCS manifests.
PUBLISHED_WORK_ALIASES: dict[str, str] = {
    "ng-act-2-2025": "ng-isa-2025",
    "ng-act-constitution": "ng-constitution-1999",
    "ng-act-freedom-of-information-act": "ng-foi-act-2011",
}


def published_work_id(act: dict, aliases: dict[str, str] | None = None) -> str:
    """The public catalogue Source.id for a workbench document: its audited alias when mapped to a
    pre-existing seeded record ID, else its own work/document ID."""
    mapping = PUBLISHED_WORK_ALIASES if aliases is None else aliases
    if len(set(mapping.values())) != len(mapping):
        raise Refused("Duplicate target in PUBLISHED_WORK_ALIASES")
    raw = act.get("work") or act["id"]
    return mapping.get(raw, raw)


# ---------- the owner's collection decision ----------
def decision_path(jurisdiction: str) -> Path:
    if not re.fullmatch(r"[a-z]{2}", jurisdiction):
        raise Refused("A jurisdiction is a two-letter country code.")
    return DECISIONS / f"{jurisdiction}-catalogue.json"


# Words that mark a value someone forgot to fill in ("Your Full Name", "https://LINK-TO-…").
PLACEHOLDER = re.compile(
    r"\b(?:your|full)[\s_-]+name\b|[<>…{}]|\bplaceholder\b|\btodo\b|\blink[\s_-]+to\b", re.I
)
RESERVED_HOSTS = re.compile(r"(?:^|\.)(?:example|test|invalid|localhost)(?:\.[a-z]+)?$")  # RFC 2606


def decider(by: str) -> str:
    """The person deciding: a name, not an email address or a placeholder."""
    name = (by or "").strip()
    if not name or "@" in name or PLACEHOLDER.search(name):
        raise Refused("Name the person deciding (a name, not an email address or a placeholder).")
    return name


def evidence_links(links: list[str]) -> list[str]:
    """Evidence is real web addresses: https, a public host name, no placeholder."""
    for link in links:
        parts = urlsplit(link or "")
        host = parts.hostname or ""
        if (
            parts.scheme != "https"
            or "." not in host
            or RESERVED_HOSTS.search(host)
            or PLACEHOLDER.search(link)
        ):
            raise Refused(f"Evidence must be a real https address, not {link!r}.")
    return list(links)


def check_decision(decision: dict, path: Path) -> None:
    """A recorded decision is real: named, with real evidence (a file edited by hand included)."""
    try:
        decider(decision.get("decided_by", ""))
        evidence_links(decision.get("evidence") or [])
    except Refused as error:
        raise Refused(f"{path.name} is not a usable decision: {error} The owner records it again.") from None


def decide(jurisdiction: str, by: str, months: int, evidence: list[str], basis: str, note: str) -> dict:
    """Record the owner's decision to publish this collection's catalogue records (not texts)."""
    by, evidence = decider(by), evidence_links(evidence)
    now = datetime.now(UTC).replace(microsecond=0)
    path = decision_path(jurisdiction)
    previous = json.loads(path.read_text()) if path.exists() else None
    decision = {
        "decision": "catalogue-records-1",
        "jurisdiction": jurisdiction,
        "operation": "publish_catalogue_records",
        "text": "not_included",
        "basis": basis.strip() or DEFAULT_BASIS,
        "legal_note": note.strip() or DEFAULT_NOTE.get(jurisdiction, "Text not republished."),
        "evidence": evidence,
        "decided_by": by.strip(),
        "decided_at": now.isoformat(),
        "expires_at": (now + timedelta(days=round(months * 30.44))).isoformat(),
        "revision": (previous or {}).get("revision", 0) + 1,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(decision, indent=2, ensure_ascii=False) + "\n")
    return decision


def current_decision(jurisdiction: str, now: datetime | None = None) -> dict:
    path = decision_path(jurisdiction)
    if not path.exists():
        raise Refused(
            f"No catalogue decision for {jurisdiction}: nothing is published. The owner records one with"
            f" `python -m operations.publish decide --jurisdiction {jurisdiction} --by` and their own name."
        )
    decision = json.loads(path.read_text())
    if (
        decision.get("operation") != "publish_catalogue_records"
        or decision.get("jurisdiction") != jurisdiction
    ):
        raise Refused(f"{path.name} is not a catalogue decision for {jurisdiction}.")
    check_decision(decision, path)
    if datetime.fromisoformat(decision["expires_at"]) <= (now or datetime.now(UTC)):
        raise Refused(f"The catalogue decision for {jurisdiction} expired: the owner records it again.")
    return decision


# ---------- what the workbench has approved ----------
@dataclass
class Approved:
    work: str
    record: object  # schema.record.DocumentRecord
    languages: list[str]
    approver: str
    approved_at: datetime
    # The wording as published (wording_hash) that an approver confirmed, for a record with names withheld.
    confirmed: frozenset = frozenset()
    # Whether saved Details held a publication.url (even if dropped when publication.name was empty).
    has_publication_url: bool = False
    # The work's latest checked legal status (workbench.status, Phase 1b), kept outside the approval: what
    # the record publishes as its status (Phase 2A). None where there is none, or the record could not be
    # read: then the approved Details' copy, as before.
    status: dict | None = None
    # Every party the machine or any saved Details ever named (Review.parties_named), for a record that
    # withholds: a name taken out of the Details is withheld too, and the Details no longer say it.
    ever_named: tuple[str, ...] = ()
    # What its approvers said tells of nobody withheld (asked_of), in the approvals that confirmed the wording.
    cleared: frozenset = frozenset()


def from_workbench(
    review, library, store, jurisdiction: str, only=None, into=None
) -> tuple[list[Approved], set[str]]:
    """Works with at least one approved language version (details confirmed and covered), and the
    works present in the collection that nothing approved stands for: those to take down. A work whose
    approval is only out of date is in neither, and what is public of it stays (`into.edited`,
    stays_public). Of the documents in `only` when given (a
    run looks only at documents an approval names: a work never approved was never published). What each
    document's approvals bind goes `into` the Texts given, without building a text."""
    works: dict[str, list[dict]] = {}
    raw_by_published: dict[str, set[str]] = {}
    for listed in library.documents():
        if listed.get("jurisdiction") != jurisdiction or listed.get("part"):
            continue  # annexes follow their work, later
        if only is not None and listed["id"] not in only:
            continue
        raw = listed.get("work") or listed["id"]
        pub = published_work_id(listed)
        raw_by_published.setdefault(pub, set()).add(raw)
        if len(raw_by_published[pub]) > 1:
            clash = ", ".join(sorted(raw_by_published[pub]))
            raise Refused(f"Distinct workbench works ({clash}) share published work id {pub!r}")
        works.setdefault(pub, []).append(listed)
    approved, waiting = [], set()
    # The checked statuses, read once. A failure (the table or its grant missing) publishes the approved
    # Details' copy, as before Phase 2A, and never an empty status: it is said, and the run goes on.
    try:
        statuses = store.latest_statuses({raw for raws in raw_by_published.values() for raw in raws})
    except Exception as error:  # noqa: BLE001 - publishing goes on with the Details' copies
        print(f"Legal statuses not read ({type(error).__name__}): the approved Details' copies are published")
        statuses = {}
    for work, documents in sorted(works.items()):
        found = None
        read = [
            (listed, act, review.state(act)) for listed in documents for act in [library.act(listed["id"])]
        ]
        whole = work_draft(review, [(act, now) for _, act, now in read])
        if whole and into is not None:
            into.drafts.add(work)
        for listed, act, now in read:
            draft = whole or draft_family(review, act, now)
            if into is not None:
                bound = read_approvals(into, act, now, library, review, draft=draft)
            if draft:
                continue  # never approved for publishing, never held public: what is public of it comes down
            if not now["approved"]:
                if into is not None and stays_public(bound, now):
                    into.edited.setdefault(work, set()).add(listed["id"])
                continue
            # Only a main document's approval makes the work public (owner, Option A): an approved opinion
            # or annex waits for its lead judgment or main law, and holds no record up when that is revoked.
            # Annexes never reach here (`part`, above); a judgment's opinions share its work and do.
            if ((now.get("component") or {}).get("values") or {}).get("component_role", "main") != "main":
                continue
            record = review.built(act, now["view"])
            if record is None:
                continue
            head = now["head"]
            if into is not None:
                into.bound[(work, language_of(act.get("language")))][-1].record_candidate = (
                    found is None or found["record"] == record
                )
            found = found or {
                "record": record,
                "languages": [],
                "head": head,
                "confirmed": set(),
                "has_publication_url": False,
                "ever_named": set(),
                "cleared": set(),
            }
            if withholds(record):
                found["ever_named"].update(review.parties_named(act))
            if ((now.get("view") or {}).get("values") or {}).get("publication.url"):
                found["has_publication_url"] = True
            confirmed = (head.get("materials") or {}).get("withheld_wording")
            if isinstance(confirmed, str):
                found["confirmed"].add(confirmed)
                found["cleared"].update((head.get("materials") or {}).get("withheld_cleared") or ())
            found["languages"].append(act.get("language") or record.expressions[0].language)
            if head["created_at"] > found["head"]["created_at"]:
                found["head"] = head
        checked = next(
            (
                (statuses.get(raw) or {}).get("checked")
                for raw in sorted(raw_by_published.get(work, ()))
                if (statuses.get(raw) or {}).get("checked")
            ),
            None,
        )
        if found is None:
            if into is None or work not in into.edited:
                waiting.add(work)
            elif checked:
                into.statuses[work] = checked
            continue
        author = found["head"]["author"]
        approver = store.names([author]).get(author.lower(), "Open Alvary reviewer")
        when = found["head"]["created_at"]
        approved.append(
            Approved(
                work,
                found["record"],
                sorted(found["languages"]),
                approver,
                when if isinstance(when, datetime) else datetime.fromisoformat(str(when)),
                frozenset(found["confirmed"]),
                found["has_publication_url"],
                checked,
                tuple(sorted(found["ever_named"])),
                frozenset(found["cleared"]),
            )
        )
    return approved, waiting


def edit_waits(now: dict) -> bool:
    """Whether a document's latest approval was not revoked and no longer covers it: its pages or details
    were changed, or read again, since. What was published under it stays until the document is approved
    again (owner, 2026-12-17); nothing new is published from it."""
    head = now["head"]
    return bool(head and head["decision"] == "approved" and not now["approved"])


def stays_public(bound: "Bound", now: dict) -> bool:
    """Whether a document whose approval is out of date keeps its work's record public as it stands. Never
    one whose details now withhold names: what is public may name someone. And only a main text does, as its
    approval found it: an annex edited does not hold up a record whose main text was revoked."""
    return bound.waits and not names_withheld(now) and bound.role == "main"


def published_status(record, checked: dict | None, withheld: bool) -> dict:
    """The record's legal status as published (Phase 2A): from the work's latest checked status where it
    has one, else from the approved Details. legal_status keeps its five values; legal_status_detail says
    what the reviewers said; the note and the evidence link are left out where names are withheld (either may
    name a party: a link's path can, as a court's page for "ada-bello" does)."""
    if checked:
        detail, as_of = checked["legal_status"], checked.get("as_of")
        note, evidence = checked.get("note"), checked.get("evidence_url")
    else:
        detail, as_of, note, evidence = record.status.legal, record.status.as_of, record.status.note, None
    out = {"legal_status": LEGAL_STATUS.get(detail, "unknown")}
    if detail and detail != "unknown":
        out["legal_status_detail"] = detail
    if as_of:
        out["status_as_of"] = as_of
    if note and not withheld:
        out["status_note"] = note[:4000]
    if evidence and not withheld:
        out["status_evidence"] = evidence
    return out


# ---------- into the public catalogue ----------
# The catalogue's document type of each record family (schema.record.FAMILIES); every other family is
# "other". Guidelines and the rest of soft law are guidance, as are circulars, the one kind of executive
# instrument that directs without legislating (KIND_TYPES).
DOCUMENT_TYPES = {
    "constitution": "constitution",
    "legislation": "act",
    "subsidiary_legislation": "regulation",
    "executive_instrument": "regulation",
    "judgment": "judgment",
    "gazette": "gazette",
    "soft_law": "guidance",
    "treaty": "treaty",
}
KIND_TYPES = {"circular": "guidance"}


# The families that are not enacted law: a bill, and the draft families that may follow it. Nothing of one
# is ever published, whatever its print form says: a certificate on a bill is not assent (M11 spec, section
# 0; M11-T8a). An Act printed as a certified bill is of the legislation family and is not touched.
DRAFT_FAMILIES = frozenset({"bill", "draft_rule", "consultation"})
DRAFT_REFUSED = "a bill or other draft is never published: only the enacted law is, under its own approval"


def draft_family(review, act: dict, now: dict) -> str | None:
    """The draft family the document's latest approval stands on, or None. A current approval stands on
    the Details as they are; one an edit waits on stands on the Details as they were when it was given, so
    a draft of an edit neither takes a valid Act down nor keeps a published bill up."""
    head = now.get("head")
    if not head or head.get("decision") != "approved":
        return None
    family = None if now.get("approved") else review.family_when_approved(act, head)
    if family is None:
        # A current approval; or one with no Details found at its time (clock skew, an import, a hand
        # edit): then the Details as they are decide, so a draft never stays for want of a row (KM11-02).
        record = review.built(act, now.get("view"))
        family = record.identity.family if record is not None else (now.get("view") or {}).get("family")
    return family if family in DRAFT_FAMILIES else None


def newest_approvals(kept: tuple | None, act: dict, now: dict) -> tuple | None:
    """(when, [(act, state), ...]) of the newest approvals seen of one work, with this document read in:
    several only where their timestamps are equal. Nothing older is held."""
    head = now.get("head")
    if not (head and head.get("decision") == "approved" and head.get("created_at")):
        return kept
    when = _aware(head["created_at"])
    if kept is None or when > kept[0]:
        return (when, [(act, now)])
    if when == kept[0]:
        kept[1].append((act, now))
    return kept


def work_draft(review, states: list[tuple[dict, dict]]) -> str | None:
    """The draft family of a whole work, or None: what its newest approval stands on. Its language versions
    share one Details record, so "this is a bill" is a fact of the work (owner, 24 December 2026, KM11-01):
    approved as a bill in one language, nothing of it stays public as an Act in the others. An older
    approval that stood on a bill does not hold down a work approved as an Act since. Approvals at the same
    instant: a draft among them wins, whatever order they are read in (KF-01)."""
    kept = None
    for act, now in states:
        kept = newest_approvals(kept, act, now)
    for act, now in kept[1] if kept else ():
        if draft := draft_family(review, act, now):
            return draft
    return None


def draft_works(review, library, jurisdiction: str, only=None) -> set[str]:
    """The works of a jurisdiction that are drafts as a whole (work_draft), read without building a text.
    Each state is read once and only a work's newest approval is held (KF-04)."""
    works: dict[str, tuple | None] = {}
    for listed in library.documents():
        if listed.get("jurisdiction") != jurisdiction or listed.get("part"):
            continue
        if only is not None and listed["id"] not in only:
            continue
        act = library.act(listed["id"])
        work = published_work_id(act)
        works[work] = newest_approvals(works.get(work), act, review.state(act))
    return {work for work, kept in works.items() if kept and work_draft(review, kept[1])}


def document_type(family: str | None, kind: str | None) -> str:
    """The catalogue's document type, which the text decision names, of a record of this family and kind."""
    return KIND_TYPES.get(kind or "") or DOCUMENT_TYPES.get(family or "", "other")


def _document_type(record) -> str:
    return document_type(record.identity.family, record.identity.type)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60] or "body"


# Names a reviewer withheld in a sensitive case (a child, a sexual offence: owner, 2026-10-27) are never
# published: each is given as NAME_WITHHELD, and a record whose details would still name one is refused.
# Scrubbing alone is not relied on: the approver confirms the wording as it will be published
# (wording_hash, workbench approval), and this check stays as the backstop (findings 2026-11-16, item 32).
# Names and texts are compared word by word, whole words only, without case, accents or apostrophes:
# "Ọláwálé" is "Olawale", "N'Diaye" is "NDiaye", and "Ali" is no part of "Somali".
NAME_TOKEN = re.compile(r"[^\W_]+(?:['’ʼ‘`´][^\W_]+)*")
APOSTROPHES = re.compile(r"['’ʼ‘`´]")
NOT_A_NAME = {
    "limited", "company", "nigeria", "federal", "republic", "state", "government", "attorney", "general",
    "bank", "council", "commission", "university", "others", "industrial", "court", "national", "ministry",
    "ltd", "plc", "inc", "llc", "llp", "co", "corporation", "federation", "ors", "anor", "another",
}  # fmt: skip
# Words that join or title a name and say nothing of whose it is.
PARTICLES = {
    "v", "vs", "and", "of", "the", "in", "re", "de", "da", "das", "do", "dos", "di", "del", "della", "du", "la",
    "le", "van", "von", "der", "den", "ten", "ter", "bin", "binti", "bint", "ibn", "al", "el", "ben", "mr",
    "mrs", "ms", "miss", "dr", "chief", "alhaji", "alhaja", "hon", "sir", "prof", "mallam", "madam", "otherwise",
}  # fmt: skip


# One word written two ways: a company named "Limited" in the details is "Ltd" in many a title.
SHORT_FOR = {"ltd": "limited", "corp": "corporation", "co": "company"}


def _fold(word: str) -> str:
    """A word as names are compared: no accents (ọ is o), no case, no apostrophes."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", word) if not unicodedata.combining(c))
    plain = APOSTROPHES.sub("", plain.casefold())
    return SHORT_FOR.get(plain, plain)


def _spelt_as(word: str) -> str:
    """One word as it is spelt, whatever its case: "José" is not "Jose", nor "Groß" "Gross"."""
    plain = APOSTROPHES.sub("'", unicodedata.normalize("NFC", word).lower())
    return SHORT_FOR.get(plain, plain)


def _spelling(text: str) -> tuple[str, ...]:
    """A name's words as they are spelt: what tells "José Costa" from "Jose Costa", who may be two people."""
    return tuple(map(_spelt_as, NAME_TOKEN.findall(unicodedata.normalize("NFC", text))))


def _tokens(text: str) -> list[tuple[int, int, str]]:
    """Each word of the text (in NFC, as stored) with where it is, folded."""
    return [(m.start(), m.end(), _fold(m.group())) for m in NAME_TOKEN.finditer(text)]


def _forms(word: str) -> set[str]:
    """A word as it may be found: whole ("ndiaye"), and its parts across an apostrophe ("diaye")."""
    found = {_fold(word)}
    found |= {_fold(part) for part in re.split(r"['’ʼ‘`´]", word) if len(_fold(part)) >= 3}
    return found


def name_words(names: list[str]) -> set[str]:
    """Every word of the withheld names that could tell who is meant: all of them, short ones included,
    but initials, particles and the words that name institutions."""
    words = set()
    for name in names:
        for match in NAME_TOKEN.finditer(unicodedata.normalize("NFC", name)):
            words |= _forms(match.group())
    return {w for w in words if len(w) >= 2 and not w.isdigit()} - PARTICLES - NOT_A_NAME


def withholds(record) -> bool:
    """Whether a reviewer withheld anything of a record, by any of the three marks the form has: the choice for
    the whole case, "Withheld" on one party, or "Withheld" as the reason a detail is not given. One rule for
    the details, the title, the text, the status note and what is already public: a record that withholds by
    any of them withholds in all of them (C01, KF-LK-03)."""
    profile = getattr(record, "profile", None)
    return (
        getattr(profile, "anonymisation", "none") != "none"
        or any(getattr(party, "anonymised", False) for party in getattr(profile, "parties", ()))
        or any(absent.reason == "withheld" for absent in record.absent.values())
    )


def withheld_names(record, ever_named=()) -> list[str]:
    """The party names a reviewer withheld: those marked Withheld, every party when all names are, and any
    name the Details once gave and no longer do (``ever_named``): taking a name out or writing "[Withheld]"
    over it withholds it as much as the mark does (R01, KR-LK-01). A former name that is nearly a named
    party's is withheld too, be it by an accent alone: whether it was that party misspelt or somebody else
    cannot be told from the letters ("Mariam Bello" and "Maryam Bello", "José Costa" and "Jose Costa"), and
    neither spelling is lost by it (F01, V01)."""
    if not withholds(record):
        return []
    named = parties_shown(record)
    parties = [p.name for p in getattr(getattr(record, "profile", None), "parties", ())]
    names = [name for name in parties if name not in named and name.strip() not in ("", NAME_WITHHELD)]
    still = {_spelling(name) for name in named}
    for name in ever_named:
        if name.strip() not in ("", NAME_WITHHELD, *names) and _spelling(name) not in still:
            names.append(name)
    return names


def parties_shown(record) -> list[str]:
    """The parties of a case whose names are given: no word of theirs tells of one withheld."""
    profile = getattr(record, "profile", None)
    if getattr(profile, "family", None) != "judgment":
        return []
    if getattr(profile, "anonymisation", "none") == "full":
        return []
    return [
        p.name
        for p in getattr(profile, "parties", ())
        if not getattr(p, "anonymised", False) and p.name.strip() not in ("", NAME_WITHHELD)
    ]


def _words_of(name: str) -> tuple[str, ...]:
    return tuple(t[2] for t in _tokens(unicodedata.normalize("NFC", name)))


def hides_a_party(record) -> bool:
    """Whether it is the name of a case's party that is withheld, rather than another detail."""
    if getattr(record.identity, "family", None) != "judgment":
        return False
    profile = getattr(record, "profile", None)
    left_out = record.absent.get("profile.parties")
    return (
        getattr(profile, "anonymisation", "none") != "none"
        or any(p.anonymised or p.name.strip() == NAME_WITHHELD for p in getattr(profile, "parties", ()))
        or getattr(left_out, "reason", None) == "withheld"
    )


# Words of a case's name that are nobody's: whose case it is, not who. Words that are also given names or
# surnames ("Ben", "Van", "April") are not here: they are asked about.
NOT_A_PARTY = {
    "a", "an", "child", "children", "minor", "minors", "infant", "infants", "estate", "deceased", "matter",
    "application", "petition", "appeal", "appellant", "respondent", "claimant", "defendant", "applicant",
    "petitioner", "person", "persons", "names", "name", "withheld", "case", "judgment", "ruling", "order",
    "decision", "between", "by", "for", "on", "to", "with", "concerning", "regarding", "un", "une", "enfant",
    "les", "des", "et", "ex", "parte", "affaire", "contre", "versus", "against", "his", "her", "their", "guardian",
    "next", "friend", "through", "suing", "no", "nos", "number", "unknown", "anonymous", "other", "one", "two",
    "three", "leave", "bail", "st", "nd", "rd", "th", "er", "ème", "eme", "ta", "registered", "trustees", "branch", "division", "local",
    "autre", "autres", "consorts", "monsieur", "madame", "mme", "mlle", "maitre", "maître", "sa", "sarl", "societe",
    "société", "procureur", "ministere", "ministère", "etat", "état", "public", "prosecutor", "prosecutions", "prosecution", "director", "inspector", "commissioner",
    "police", "high", "supreme",
}  # fmt: skip
JOINING = {"v", "vs", "and", "of", "the", "in", "re", "de", "du", "la", "le", "et", "al", "mr", "mrs", "ms",
           "miss", "dr", "hon", "sir", "prof", "otherwise"}  # fmt: skip
# The courts' own abbreviations, as neutral citations and reports give them.
REPORTS = {
    "nicn", "ngsc", "ngca", "nghc", "nwlr", "lpelr", "fwlr", "lfn", "ghasc", "ghaca", "ghahc", "scglr", "glr",
    "rwsc", "rwca", "rwhc", "rwcc", "zasca", "zacc", "zahc", "kesc", "keca", "kehc", "ugsc", "ugca", "tzca",
}  # fmt: skip
# What a court's registry writes in a case number. A number is typed by hand and may hold a name ("Ada Bello
# [2026] NICN 9"), so it explains none of its own words: a code that is not here is asked about (D01, NM-01).
REGISTRY = {
    "sc", "ca", "hc", "fhc", "fct", "cs", "cv", "cr", "lag", "abj", "ibd", "phc", "suit", "rs", "rc", "rp", "rad",
    "rcom", "rsoc", "rca", "rpa", "injust",
}  # fmt: skip
SPACED = re.compile(r"(?<![^\W_])(?:[^\W\d_][ \t]+){2,}[^\W\d_](?![^\W_])")
# The same with any marks between them ("B-E-L-L-O", "B. E. L. L. O."), and what parts two sides of a case.
MARKED = re.compile(r"(?<![^\W_])[^\W\d_](?:[^\w|]{1,3}[^\W\d_]|_{1,3}[^\W\d_])+(?![^\W_])")
SIDES = re.compile(r"(?:\s+|^)[vc][./]?(?=\s|$)\s*")


def _letters_apart(text: str) -> list[str]:
    """Letters of a text that may be a name spelt out. Two with points ("A.B.") are how a court hides one."""
    found = []
    for match in MARKED.finditer(text):
        sides = [
            run
            for run in SIDES.split(match.group())
            if len(re.findall(r"[^\W\d_]", run)) > 2 or re.fullmatch(r"[^\W\d_][ \t]+[^\W\d_]", run)
        ]
        found += sides or [spaced.group() for spaced in SPACED.finditer(match.group())]
    return found


def _explained(word: str, known: set[str]) -> bool:
    """Whether a word is one of ``known`` as it is spelt, or is made of such words ("l'affaire", "State's")."""
    spelt = _spelt_as(word)
    parts = spelt.split("'")
    return spelt in known or (len(parts) > 1 and all(part in known or part in ELIDED for part in parts))


ELIDED = {"l", "d", "s", "n", "j", "c", "qu"}


def _initial(word: str) -> bool:
    """One letter of an alphabet that has capitals. A single character of another script may be a whole name."""
    return len(word) == 1 and word.lower() != word.upper()


def unaccounted(record, *texts, shown=None) -> list[str]:
    """Words of a case's name, or of another name it is cited by, that nothing published explains, where a
    party's name is withheld: any of them may be the very name, which the Details never gave ("[Withheld]"
    written over a party the machine did not read, under a title nobody edited: F02, V01). Neither where a
    word stands nor how it is written excuses it: a number, a bracket or a small letter before a name does
    not make it less of one. A party still named explains its whole name, as it is spelt, once: a part of it,
    its words in another order or another spelling may be somebody else (D01). The approver says which of the
    words tell of nobody (asked_of)."""
    if not hides_a_party(record):
        return []
    shown = parties_shown(record) if shown is None else shown
    court = getattr(record.profile, "court", None)
    given = [getattr(court, part, None) for part in ("name", "code", "division", "seat")]
    known = {w for text in given if text for w in _spelling(text)}
    known |= JOINING | NOT_A_NAME | NOT_A_PARTY | REPORTS | REGISTRY
    found: list[str] = []
    for text in texts:
        left = _set_aside(unicodedata.normalize("NFC", text or "").replace(NAME_WITHHELD, " | "), shown)
        found += [run for run in _letters_apart(left) if _together(run) not in known]
        for match in NAME_TOKEN.finditer(left):
            word = re.sub(r"\d", "", match.group())
            if word and not _initial(word) and not _explained(word, known):
                found.append(word)
    once: dict[str, str] = {}
    for word in found:
        once.setdefault(_spelt_as(word), word)
    return list(once.values())


def _together(run: str) -> str:
    return re.sub(r"[\W_]+", "", run).lower()


# What may stand between two words of one name. Anything else ends it: "Ada v Bello" and "Ada, Bello" are two.
WITHIN = re.compile(r"[\s.&-]*")


def _set_aside(text: str, names) -> str:
    """The text without the names given, each taken out once, whole and as it is spelt."""
    tokens = [(m.start(), m.end(), _spelt_as(m.group())) for m in NAME_TOKEN.finditer(text)]
    runs, taken = [], set()
    for name in sorted(names, key=lambda name: len(_spelling(name)), reverse=True):
        name = unicodedata.normalize("NFC", name)
        words, own = _spelling(name), [(m.start(), m.end()) for m in NAME_TOKEN.finditer(name)]
        gaps = [name[one[1] : two[0]] for one, two in zip(own, own[1:], strict=False)]
        for at in range(len(tokens) - len(words) + 1 if words else 0):
            span = tokens[at : at + len(words)]
            between = [text[one[1] : two[0]] for one, two in zip(span, span[1:], strict=False)]
            if (
                taken.isdisjoint(range(at, at + len(words)))
                and tuple(token[2] for token in span) == words
                and all(gap == own or WITHIN.fullmatch(gap) for gap, own in zip(between, gaps, strict=True))
            ):
                taken.update(range(at, at + len(words)))
                runs.append((span[0][0], span[-1][1]))
                break
    for begin, end in sorted(runs, reverse=True):
        text = text[:begin] + " | " + text[end:]
    return text


def official_link(record) -> str | None:
    return next((str(p.url) for p in record.publications if p.url), None)


def asked_of(record, title, citation, summary, others) -> list[dict]:
    """What only a person can say of a record that withholds something: that each word nothing explains,
    the summary as a whole, and the official link's own words tell of nobody withheld. ``id`` is what an
    approval records of the answer; publishing refuses the record until every one is there. A word is answered for
    as it is spelt, so that one answer never covers another person's name (D03); and a link, where a name has
    lost its accents, for any name in it, a named party's too (D02). Where it is no party that is withheld but a
    judge, say, or a number, no rule tells which word of a link gives it: any link is asked about."""
    if not withholds(record) and not hides_a_party(record):
        return []
    asked = [
        {"id": f"word:{_spelt_as(word)}", "kind": "word", "text": word}
        for word in unaccounted(record, title, citation, *others)
    ]
    if summary:
        said = hashlib.sha256(summary.encode()).hexdigest()
        asked.append({"id": f"summary:{said}", "kind": "summary", "text": summary})
    link = official_link(record)
    if link:
        path = " | ".join(word for word in _link_words(link) if word not in LINK_WORDS)
        by_word = hides_a_party(record)
        if not by_word or unaccounted(record, path, shown=()) or _letters_apart(_link_text(link)):
            asked.append({"id": f"link:{link}", "kind": "link", "text": link})
    return list({item["id"]: item for item in asked}.values())


# What an address is made of, whoever the case is about.
LINK_WORDS = {
    "akn", "en", "fr", "rw", "ng", "gh", "za", "ke", "judgment", "judgments", "judgement", "judgements", "case",
    "cases", "decisions", "document", "documents", "download", "downloads", "file", "files", "pdf", "html", "htm",
    "php", "aspx", "asp", "index", "id", "wp", "content", "uploads", "view", "details", "media", "eng", "source",
}  # fmt: skip


def withhold(text, names: list[str], shown=()):
    """The text with each withheld name, as a run of whole words in the same order, given as NAME_WITHHELD
    (without regard to case, accents or apostrophes). A name given otherwise (reversed, or in part) is
    left for still_named to refuse. A longer name that is ``shown`` stands ("Bello" is withheld, and "Ada
    Bello" is not). Where one withheld and one shown differ by accents alone, only the shown one's own
    spelling stands, and no more often than parties have it (V01)."""
    if not text:
        return text
    text = unicodedata.normalize("NFC", text)
    hidden = {w for w in map(_words_of, names) if w}
    stands = Counter(_spelling(name) for name in shown)
    alike = {w for w in map(_words_of, shown) if w}
    wanted = sorted(hidden | alike, key=len, reverse=True)
    found = _tokens(text)
    runs, at = [], 0
    while at < len(found):
        run = next((w for w in wanted if tuple(t[2] for t in found[at : at + len(w)]) == w), None)
        if run in hidden:
            begin, end = found[at][0], found[at + len(run) - 1][1]
            written = _spelling(text[begin:end])
            if run in alike and stands[written]:
                stands[written] -= 1
            else:
                runs.append((begin, end))
        at += len(run) if run else 1
    for begin, end in reversed(runs):
        text = text[:begin] + NAME_WITHHELD + text[end:]
    return text


def still_named(texts, names: list[str], shown=()) -> bool:
    """Whether a word of a withheld name is left in what would be published (a name cited differently,
    reversed, in part, or in another spelling of the same letters). ``shown``: the parties still named, whose
    names are set aside first ("Ada Example" is withheld, "Example Services Limited" is not)."""
    words = name_words(names)
    for text in texts:
        for match in NAME_TOKEN.finditer(unicodedata.normalize("NFC", withhold(text, shown) or "")):
            if _forms(match.group()) & words:
                return True
    return False


def named_in_link(link: str | None, names: list[str], shown=()) -> bool:
    """Whether a link's path, query or fragment names a withheld party, however it spells the name there:
    a slug, an encoded space, another case, another script, no accents. Its host is the publisher's, never a
    party's. A link cannot be edited, so a word that a party still named has too ("example-services") is no proof
    of anybody else, unless it is spelt as only the withheld name is ("josé", beside "Jose"). The approver is
    asked about it all the same (asked_of)."""
    if not link or not names:
        return False
    words = _link_words(link)
    shown_as, hidden_as = ({w for name in some for w in _spelling(name)} for some in (shown, names))
    if any(word in hidden_as - shown_as and _fold(word) != word for word in words):
        return True
    joined = f" {' '.join(map(_fold, words))} "
    for spelt in filter(None, map(_slugged, shown)):  # a party still named, as in still_named
        joined = joined.replace(f" {' '.join(spelt)} ", " ")
    public = {w for name in shown for w in _slugged(name)}
    if any(
        set(spelt) - public and f" {' '.join(spelt)} " in joined
        for spelt in (_slugged(name) for name in names)
    ):
        return True
    words = name_words(names) - name_words(list(shown))
    return any(w in words for w in joined.split())


def _slugged(name: str) -> list[str]:
    """A name's words as an address has them: without accents or apostrophes, parted at every other mark."""
    return re.findall(r"[^\W_]+", _fold(name))


def _link_words(link: str) -> list[str]:
    """The words of an address after its host, as they are spelt there."""
    return re.findall(r"[^\W_]+", APOSTROPHES.sub("", _link_text(link)))


def _link_text(link: str) -> str:
    """An address after its host, decoded as often as it was encoded."""
    found = urlsplit(link)
    text = " ".join((found.path, found.query, found.fragment))
    for _ in range(5):
        try:
            plain = unquote_plus(text, errors="strict")
        except UnicodeDecodeError:
            plain = unquote_plus(text, encoding="latin-1")
        if plain == text:
            break
        text = plain
    return unicodedata.normalize("NFC", text).lower()


def published_wording(work: str, record, ever_named=()) -> dict:
    """What the catalogue will show of a record, with any withheld name given as NAME_WITHHELD: its title,
    citation, summary and other names (aliases); whether a word of a withheld name is still in them or in
    the official link; and what the approver is asked of them (``asked``: asked_of).
    The approver sees and confirms exactly this (workbench approval); publishing checks it is unchanged."""
    withheld = withheld_names(record, ever_named)
    citation = record.identity.citations[0].text if record.identity.citations else record.identity.title
    named = parties_shown(record)
    title = withhold(record.identity.title, withheld, named)
    citation = withhold(citation, withheld, named)
    summary = withhold(record.text.summary.text if record.text.summary else None, withheld, named)
    others = [
        c.value
        for c in aliases(work, citation, record.identity, withheld, named)
        if c.value not in (citation,)
    ]
    return {
        "title": title,
        "citation": citation,
        "summary": summary,
        "aliases": others,
        "asked": asked_of(record, title, citation, summary, others),
        "names_left": bool(withheld)
        and (
            still_named([title, citation, summary, *others], withheld, named)
            or named_in_link(official_link(record), withheld, named)
        ),
    }


def wording_hash(work: str, record, ever_named=()) -> str | None:
    """The hash of published_wording, which an approval of a record with names withheld records; None for
    a record that withholds nothing."""
    if not withholds(record):
        return None
    shown = published_wording(work, record, ever_named)
    words = [shown["title"], shown["citation"], shown["summary"] or "", *shown["aliases"]]
    return hashlib.sha256(json.dumps(words, ensure_ascii=False).encode()).hexdigest()


def not_cleared(asked: list[dict], cleared) -> str | None:
    """What of ``asked`` no approver answered, in words; None where all of it was."""
    left = [item for item in asked if item["id"] not in cleared]
    words = [item["text"] for item in left if item["kind"] == "word"]
    said = [f"words that are no party still named ({', '.join(words)})"] if words else []
    said += [
        {"summary": "a summary", "link": "an official link"}[item["kind"]]
        for item in left
        if item["kind"] != "word"
    ]
    return " and ".join(said) or None


def names_anyone(texts, names: list[str], links=(), shown=()) -> bool:
    """Whether what is public now names a withheld party: a whole name as it was withheld, a word of one
    (still_named), or either in a link."""
    texts = [unicodedata.normalize("NFC", text) for text in texts if text]
    return bool(names) and (
        any(withhold(text, names, shown) != text for text in texts)
        or still_named(texts, names, shown)
        or any(named_in_link(link, names, shown) for link in links)
    )


def catalogue_entries(item: Approved, decision: dict) -> dict:
    """The legacy catalogue rows for one approved work: its source, rights record, citation and
    issuing authority. Raises Refused when the record lacks what a catalogue entry needs."""
    record, place = item.record, item.record.place.code
    if record.identity.family in DRAFT_FAMILIES:
        raise Refused(f"{item.work}: {DRAFT_REFUSED}")
    url = next((str(p.url) for p in record.publications if p.url), None)
    if url is None:
        if item.has_publication_url:
            raise Refused(f"{item.work}: official publication link has no publication name in its details")
        raise Refused(f"{item.work}: no official publication link in its details")
    body = record.issued_by[0] if record.issued_by else None
    kind = AUTHORITY_KIND.get(body.kind, "other") if body else "government"
    official = OFFICIAL.get(place, {})
    authority = Authority(
        id=f"{place}-{body.id or _slug(body.name)}" if body else f"{place}-government",
        jurisdiction_id=place,
        name=body.name if body else f"Government of {NAMES.get(place, place.upper())}",
        kind=kind,
        official_url=official.get(kind, official.get("*", url)),
    )
    withheld = withheld_names(record, item.ever_named)
    shown = published_wording(item.work, record, item.ever_named)
    title, citation, summary = shown["title"], shown["citation"], shown["summary"]
    cited = aliases(item.work, citation, record.identity, withheld, parties_shown(record))
    if withheld and shown["names_left"]:
        raise Refused(
            f"{item.work}: names are withheld in this case, but its title, citations, summary or official link "
            "would still name a withheld party: edit them"
        )
    if withholds(record) and wording_hash(item.work, record, item.ever_named) not in item.confirmed:
        raise Refused(
            f"{item.work}: names are withheld in this case: approve it again, confirming its title, citation "
            "and summary as they will be published"
        )
    if left := not_cleared(shown["asked"], item.cleared):
        raise Refused(
            f"{item.work}: a party's name is withheld in this case, and it has {left}, which may tell who: name "
            "every party in the details, marking who is withheld, or edit the title; or approve it again, "
            "saying that they tell of nobody withheld"
        )
    languages = [e.language for e in record.expressions]
    names = ", ".join(LANGUAGES.get(code, code) for code in languages)
    source = Source(
        id=item.work,
        jurisdiction_id=place,
        authority_id=authority.id,
        title=title,
        document_type=_document_type(record),
        canonical_url=url,
        url_kind="document",
        citation=citation,
        language="en" if "en" in languages else languages[0],
        **published_status(record, item.status, withholds(record)),
        catalogue_note=f"Official texts: {names}. " + decision["legal_note"],
        summary=summary,
        year=record.identity.year,
        editions=editions(record),
        language_rule=language_rule(record),
        regional=regional_effect(record),
        treaty=treaty_status(record),
        details=record_details(record),
    )
    rights = RightsRecord(
        id=f"rights-{item.work}",
        source_id=item.work,
        metadata_public=True,
        metadata_basis=decision["basis"],
        legal_note=decision["legal_note"],
        reviewer=item.approver,
        reviewed_at=item.approved_at if item.approved_at.tzinfo else item.approved_at.replace(tzinfo=UTC),
        expires_at=datetime.fromisoformat(decision["expires_at"]),
        evidence=decision["evidence"],
    )
    return {
        "source": source,
        "rights": rights,
        "citations": cited,
        "authority": authority,
        "languages": languages,
    }


def editions(record) -> list[Edition]:
    """What each language version is worth as law, as the reviewed record states it, with where (API-02,
    DAT-07). A version the record states nothing of is left out: the catalogue answers it as unknown."""
    return [
        Edition(language=e.language, authority=e.authority, evidence=_stated(e.authority_evidence))
        for e in record.expressions
        if e.authority is not None
    ]


# Why a reviewer gave no language rule, as the catalogue says it; "not yet known" and the rest are unknown.
RULE_ABSENT = {"not_in_source": "not_stated", "not_applicable": "not_applicable"}


def language_rule(record) -> LanguageRule | None:
    """The work's own rule where its language versions differ (LNG-03), with where it is stated; or that
    the reviewed copy states none, or that none applies, as the reviewer said; None when not recorded."""
    rule = record.language_rule
    if rule is not None:
        return LanguageRule(
            status="stated",
            rule=rule.rule,
            prevails=rule.prevails,
            provision=rule.provision,
            evidence=_stated(rule.evidence),
        )
    absent = record.absent.get("language_rule")
    status = RULE_ABSENT.get(absent.reason) if absent else None
    return LanguageRule(status=status) if status else None


def _stated(evidence) -> StatedEvidence | None:
    return StatedEvidence.model_validate(evidence.model_dump(mode="json")) if evidence else None


def regional_effect(record) -> RegionalEffect | None:
    """A regional instrument's legal effect as its reviewed record states it (JUR-04): the adopting organ,
    the effect, the member states it binds (none listed: every member) and its transposition deadline."""
    profile = record.profile
    if profile.family != "regional_instrument":
        return None
    return RegionalEffect(
        organ=profile.organ.name,
        legal_effect=profile.legal_effect,
        member_states=list(profile.member_states),
        transposition_deadline=profile.transposition_deadline,
    )


def _date(dated) -> StatedDate | None:
    if dated is None:
        return None
    return StatedDate(value=dated.value, precision=dated.precision, printed=dated.printed)


def treaty_status(record) -> TreatyStatus | None:
    """A treaty's status as its reviewed record states it (JUR-04): each party's signature, ratification,
    accession and denunciation, dated, and its reservations; the date the party list is complete as of,
    with its evidence, when recorded; and when the treaty entered into force, from its one
    entry-into-force event for the whole treaty (none, or several dates: not recorded)."""
    profile = record.profile
    if profile.family != "treaty":
        return None
    entries = {
        (e.when.value, e.when.precision, e.when.printed)
        for e in record.events
        if e.kind == "entered_into_force" and e.scope is None
    }
    entered = next(iter(entries)) if len(entries) == 1 else None
    return TreatyStatus(
        adopted_by=profile.adopted_by.name if profile.adopted_by else None,
        depositary=profile.depositary,
        entered_into_force=StatedDate(value=entered[0], precision=entered[1], printed=entered[2])
        if entered
        else None,
        authentic_languages=list(profile.authentic_languages),
        parties=[
            PartyStatus(
                party=p.party,
                place=p.place,
                signed=_date(p.signed),
                ratified=_date(p.ratified),
                acceded=_date(p.acceded),
                denounced=_date(p.denounced),
                reservations=p.reservations,
            )
            for p in profile.parties
        ],
        parties_complete_as_of=profile.parties_complete_as_of,
        parties_complete_evidence=_stated(profile.parties_complete_evidence),
    )


# Where a record accounts for a detail it does not give, by the name the catalogue gives that detail.
ACCOUNTED = {
    "identity.full_title": "full_title",
    "identity.numbers": "number",
    "profile.bill": "bill",
    "profile.made_under": "made_under",
    "profile.maker": "maker",
    "profile.signed_by": "signed_by",
    "profile.case_numbers": "case_numbers",
    "profile.bench": "judges",
    "profile.parties": "case_parties",
}


def record_details(record) -> RecordDetails | None:
    """What the reviewed record states of the document beside its text (DETAILS-1). None where anything of
    it is withheld, however the reviewer marked it: a case number, a judge or a date may each tell whose
    case it is, and the approver confirms no such wording (published_wording)."""
    profile, identity = record.profile, record.identity
    if withholds(record):
        return None

    def person(given):
        return DetailPerson(name=given.name, office=given.office) if given else None

    def members(given):
        return [CaseMember(name=m.name, role=m.role) for m in given]

    number = identity.numbers[0] if identity.numbers else None
    bill = getattr(profile, "bill", None)
    maker = getattr(profile, "maker", None)
    judgment = profile.family == "judgment"
    not_stated = [
        name
        for path, name in ACCOUNTED.items()
        if path in record.absent
        and record.absent[path].reason == "not_in_source"
        and (judgment or name != "case_parties")  # a treaty's parties are on its own status
    ]
    return RecordDetails(
        full_title=identity.full_title,
        number=(number.printed or number.value) if number else None,
        form=record.text.form,
        version=record.text.version.label,
        steps=_making(record),
        bill=bill.citation if bill else None,
        made_under=[
            r.citation for r in (*getattr(profile, "made_under", ()), *getattr(profile, "basis", ()))
        ],
        maker=maker.name if maker else None,
        signed_by=person(getattr(profile, "signed_by", None)),
        court=DetailCourt(name=profile.court.name, division=profile.court.division, seat=profile.court.seat)
        if judgment
        else None,
        case_numbers=list(profile.case_numbers) if judgment else [],
        judges=members(profile.bench) if judgment else [],
        case_parties=members(profile.parties) if judgment else [],
        outcome=list(profile.outcome) if judgment else [],
        not_stated=not_stated,
    )


def _making(record) -> list[DetailStep]:
    """The steps by which the document was made, in its jurisdiction's order, then any other dated event.
    A step the reviewer accounted for as not stated or not yet known is said; one that does not apply, or
    that nobody accounted for, is left out."""
    given = {e.step: e for e in record.events if e.step}
    steps, said = [], set()

    def dated(event, name):
        return DetailStep(
            kind=event.kind,
            name=name,
            date=_date(event.when),
            by=event.by.name if event.by else None,
            signed_by=DetailPerson(name=event.person.name, office=event.person.office)
            if event.person
            else None,
        )

    def missing(kind, name, path):
        absent = record.absent.get(path)
        if absent and absent.reason in ("not_in_source", "unknown"):
            steps.append(DetailStep(kind=kind, name=name, absent=absent.reason))

    for step in steps_for(registry().get(record.place.code), record.identity.type):
        said.add(step.event)
        if step.id in given:
            steps.append(dated(given.pop(step.id), step.label))
        else:
            missing(step.event, step.label, f"step:{step.id}")
    left = {id(e) for e in given.values()}
    for event in record.events:
        if event.step is None or id(event) in left:
            said.add(event.kind)
            steps.append(dated(event, label_of(event.kind)))
    for path in record.absent:
        kind = path.removeprefix("event:")
        if kind != path and kind in EVENTS and kind not in said:
            missing(kind, label_of(kind), path)
    return steps


def details_words(details: RecordDetails | None) -> list[str]:
    """Every word the published details say, for the check that a withheld name is in none (still_naming)."""

    def words(value):
        if isinstance(value, str):
            yield value
        elif isinstance(value, dict):
            for inner in value.values():
                yield from words(inner)
        elif isinstance(value, list):
            for inner in value:
                yield from words(inner)

    return list(words(details.model_dump(mode="json"))) if details else []


def aliases(
    work: str, citation: str, identity, withheld: list[str] | None = None, shown=()
) -> list[Citation]:
    """Every form a work is cited by in its reviewed details, each a citation alias (API-04): the
    citation the record shows first (with the ID it always had), then every other citation, such as
    a popular one ("NDPA"), and every alternative title. One per form, compared as citations are; any
    name withheld given as NAME_WITHHELD."""
    forms = [citation, *(c.text for c in identity.citations), *identity.alternative_titles]
    forms = [withhold(form, withheld or [], shown) for form in forms]
    found, seen = [], set()
    for form in forms:
        key = normalize_citation(form)
        if not key or key in seen:
            continue
        seen.add(key)
        suffix = "" if not found else f"-{_slug(form)}"
        found.append(Citation(id=f"citation-{work}{suffix}"[:160], source_id=work, value=form))
    return found


# A reviewed link, as the catalogue keeps it: from the asserting (newer) instrument to the one it
# concerns (EDT-01), whichever of the two records states it.
# What each family may join is schema.families.
FORWARD = {f.id: f.id for f in FAMILIES.values() if f.scope == "record" and f.id != "cross_reference"}
BACKWARD = {f.stated_as: f.id for f in FAMILIES.values() if f.stated_as}
# Relations a record may state that the catalogue does not publish from it, and why: each is reported,
# never dropped silently. Judicial treatment is recorded as scoped findings on a reviewed citation
# instead, by two accounts (operations.treatments); appeal history is not published yet.
TREATMENT = ("overrules", "overruled_by", "follows", "distinguishes")
APPEAL = ("appeal_from", "appealed_to", "affirms", "reverses")
WITHHELD = {
    **{
        kind: "judicial treatment is recorded as scoped findings on a reviewed citation, by two accounts "
        "(operations.treatments), not from the judgment's details (EDT-07)"
        for kind in TREATMENT
    },
    **{
        kind: "appeal history waits for its own review of the case's identity and chain (EDT-01)"
        for kind in APPEAL
    },
}
NOT_JOINED = (
    "{0} is not a relation of a document of class {1} to one of class {2}: correct the details, or the "
    "document's type (schema.families)"
)
NOT_PUBLISHED = "not a relationship kind the catalogue publishes yet"


def _stated_links(
    approved: list[Approved], classes, refused: list | None = None
) -> dict[str, tuple[str, str, str]]:
    """Each link the approvals' reviewed relations state, by ID: (newer, older, kind). With ``classes`` (the
    class of document of each of the catalogue's sources), only between two of them that the link's family
    may join, as catalogue_links publishes them; what it may not join is added to ``refused``."""
    links: dict[str, tuple[str, str, str]] = {}
    for item in approved:
        for relation in item.record.relations:
            other = PUBLISHED_WORK_ALIASES.get(relation.target.work_uri, relation.target.work_uri)
            if not other or other == item.work:
                continue
            if classes is not None and (other not in classes or item.work not in classes):
                continue
            if relation.kind in FORWARD:
                newer, older, kind = item.work, other, FORWARD[relation.kind]
            elif relation.kind in BACKWARD:
                newer, older, kind = other, item.work, BACKWARD[relation.kind]
            else:
                continue
            if classes is not None and not joins(kind, classes[newer], classes[older]):
                if refused is not None:
                    refused.append((item, relation, NOT_JOINED.format(kind, classes[newer], classes[older])))
                continue
            links[f"link-{newer}-{kind}-{older}"] = (newer, older, kind)
    return links


def catalogue_links(approved: list[Approved], sources: dict[str, Source]) -> list[Amendment]:
    """The links between catalogued works from their reviewed details: what each repeals, amends,
    supersedes, commences, transposes, domesticates, implements, ratifies, cites or is made under, and
    the same links stated from the other end. Each is checked (a reviewer confirmed the details) and
    cites the asserting instrument's official link; a link to a work the catalogue does not hold is left
    out, and so are the relations withheld_relations reports."""
    classes = {work: source.document_type for work, source in sources.items()}
    links = [
        Amendment(
            id=link_id,
            source_id=newer,
            target_source_id=older,
            kind=kind,
            evidence_url=sources[newer].canonical_url,
            verified=True,
        )
        for link_id, (newer, older, kind) in _stated_links(approved, classes).items()
    ]
    return sorted(links, key=lambda link: link.id)


def withheld_relations(approved: list[Approved], sources: dict[str, Source]) -> list[dict]:
    """The relations in approved works' reviewed details that the catalogue does not publish, each with
    the work, the other work (or its citation) and why."""
    kept = [
        (item, relation, WITHHELD.get(relation.kind, NOT_PUBLISHED))
        for item in approved
        for relation in item.record.relations
        if relation.kind not in FORWARD and relation.kind not in BACKWARD
    ]
    _stated_links(approved, {work: source.document_type for work, source in sources.items()}, kept)
    return [
        {
            "work": item.work,
            "kind": relation.kind,
            "other": relation.target.work_uri or relation.target.citation,
            "reason": reason,
        }
        for item, relation, reason in kept
    ]


def privacy_holds(store) -> set[str]:
    """The works an operator held back for a confidential reason before they were ever public
    (corpus.privacy_hold, python -m changes.admin withdraw-confidentially); none where there is no table."""
    engine = store.engine
    if engine.dialect.name != "postgresql":
        return set()
    from changes.record import namespace

    with engine.connect() as conn:
        table = namespace(conn).qualified(conn, "corpus", "privacy_hold")
        if conn.scalar(sql_text("SELECT to_regclass(:t)"), {"t": table}) is None:
            return set()
        return set(conn.scalars(sql_text(f"SELECT work_id FROM {table}")))


def privacy_blocked(store) -> set[str]:
    """The records an operator withdrew for a reason that is not told after they were public (python -m
    changes.admin withdraw-confidentially): their rights record says blocked until the block is lifted.
    Nothing of the series they were published in is shown meanwhile (AG-WHOLE-06)."""
    engine = store.engine
    if engine.dialect.name != "postgresql":
        return set()
    from api.store import tables

    rights = tables["rights"]
    with engine.connect() as conn:
        return set(
            conn.scalars(
                sql_text(
                    f"SELECT source_id FROM {rights.name} WHERE CAST(payload AS jsonb) ->> 'privacy_status'"
                    " = 'blocked'"
                )
            )
        )


def merged_identities(store) -> set[str]:
    """Every ID merged into another record (api.store.merged_ids): none published again on its own."""
    from api.store import merged_ids

    with store.engine.connect() as conn:
        return merged_ids(conn)


def add_languages(corpus: Corpus, by_id: dict, codes) -> None:
    for code in codes:
        if code not in by_id["languages"]:
            language = Language(id=code, name=LANGUAGES.get(code, code), tag=code)
            corpus.languages.append(language)
            by_id["languages"][code] = language


def publish_records(
    store,
    jurisdiction: str,
    approved: list[Approved],
    waiting: set[str],
    decision: dict,
    dry_run=False,
    confidential=(),
) -> dict:
    """Merge approved works into the catalogue and take down those no longer approved, in one write
    (the change log records what changed; a work in `confidential` that comes down is not named).
    Returns what was done."""
    corpus = store.load()
    by_id = {name: {m.id: m for m in getattr(corpus, name)} for name in Corpus.model_fields}
    report = {"published": [], "updated": [], "taken_down": [], "skipped": {}}
    held: frozenset[str] = frozenset(privacy_holds(store))
    merged = merged_identities(store)
    if jurisdiction not in by_id["jurisdictions"]:
        # From the project's jurisdiction profile; a regional body carries no country code (DAT-02).
        languages = {code for item in approved for code in (e.language for e in item.record.expressions)}
        corpus.jurisdictions.append(
            catalogue_entry(jurisdiction, name=NAMES.get(jurisdiction), languages=languages)
        )
        spoken = corpus.jurisdictions[-1].model_dump().get("languages") or ()
        add_languages(corpus, by_id, sorted({*languages, *spoken}))  # a refused record adds none itself
    for item in approved:
        if item.work in held:
            report["skipped"][item.work] = (
                "an operator held it back for a confidential reason: only they lift it"
            )
            continue
        if item.work in merged:
            # Refused at planning, before any change; api.store refuses it again under the write lock.
            report["skipped"][item.work] = MERGED_REFUSED
            continue
        try:
            entry = catalogue_entries(item, decision)
        except (Refused, ValueError) as error:
            report["skipped"][item.work] = str(error)
            continue
        existing = by_id["rights"].get(entry["rights"].id)
        if existing is not None and existing.privacy_status == "blocked" and not existing.metadata_public:
            report["skipped"][item.work] = (
                "an operator withdrew it for a confidential reason: only they lift it"
            )
            continue
        add_languages(corpus, by_id, entry["languages"])
        if entry["authority"].id not in by_id["authorities"]:
            corpus.authorities.append(entry["authority"])
            by_id["authorities"][entry["authority"].id] = entry["authority"]
        for alias in entry["citations"]:
            _put(corpus, "citations", alias)
        hidden = no_longer_named(by_id["sources"].get(item.work), item)
        _mask_old_aliases(corpus, item, hidden, {c.id for c in entry["citations"]})
        if existing is not None and _owned_beyond_records(existing):
            # A later text decision or an operator's hold owns this rights record and the note on what
            # text there is, with or without a text public now; the records step never narrows either.
            entry["rights"] = existing.model_copy(update={"metadata_public": True})
            shown = by_id["sources"].get(item.work)
            if shown is not None:
                entry["source"] = entry["source"].model_copy(update={"catalogue_note": shown.catalogue_note})
        shown = by_id["sources"].get(item.work)
        if shown is not None and shown.former_ids:
            # The IDs merged into this work stay with it whatever its review changes (DAT-01).
            entry["source"] = entry["source"].model_copy(update={"former_ids": shown.former_ids})
        _put(corpus, "sources", entry["source"])
        _put(corpus, "rights", entry["rights"])
        report["updated" if item.work in by_id["sources"] else "published"].append(item.work)
    # The reviewed links of the works published now replace the links they had. A link between two of
    # them that neither states any more is withdrawn: kept unchecked, so it leaves public view and the
    # change log says so (a save never deletes a row). A link to a work outside this run is left as it is.
    works = {item.work for item in approved}
    links = catalogue_links(approved, {s.id: s for s in corpus.sources})
    stated, kept, withdrawn = {link.id for link in links}, [], []
    for link in corpus.amendments:
        if link.id in stated:
            continue
        if (
            link.id.startswith("link-")
            and link.verified
            and link.source_id in works
            and link.target_source_id in works
        ):
            link = link.model_copy(update={"verified": False})
            withdrawn.append(link.id)
        kept.append(link)
    corpus.amendments = kept + links
    report["links"] = len(links)
    report["links_withdrawn"] = withdrawn
    report["withheld"] = withheld_relations(approved, {s.id: s for s in corpus.sources})
    # A revoked record may be replaced in this very write. Withdraw it if the
    # replacement was skipped, without generating a false withdrawal on success.
    report["taken_down"] = _take_down_records(
        corpus, waiting - set(report["published"]) - set(report["updated"])
    )
    # A merge is not undone under the v1 change feed (AR09; D2 as amended, 19 December 2026): a merged ID
    # approved again was refused above, before anything changed, and the kept record's former_ids stay.
    if not dry_run:
        store.save(corpus, confidential=confidential)
    return report


def publish_statuses(store, texts: "Texts", dry_run=False, untouched=frozenset()) -> list[str]:
    """The checked legal status of each public work an edit waits on (Texts.statuses): a status is reviewed
    outside the approval, so a law found repealed says so at once. Nothing else of the record changes, and
    nothing at all of the works `untouched`."""
    if not texts.statuses:
        return []
    corpus = store.load()
    public = {r.source_id for r in corpus.rights if r.metadata_public} - privacy_holds(store) - untouched
    changed = []
    for source in list(corpus.sources):
        checked = texts.statuses.get(source.id)
        if not checked or source.id not in public:
            continue
        empty = dict.fromkeys(("legal_status_detail", "status_as_of", "status_note", "status_evidence"))
        status = empty | published_status(None, checked, source.id in texts.withheld)
        updated = Source.model_validate(source.model_dump() | status)
        if updated != source:
            _put(corpus, "sources", updated)
            changed.append(source.id)
    if changed and not dry_run:
        store.save(corpus, confidential=texts.withheld)
    return changed


def _mask_old_aliases(corpus: Corpus, item: Approved, names: list[str], current: set[str]) -> None:
    """An alias the details no longer give stays (a save never deletes a row): with names withheld, it stops
    naming anyone, so nobody finds the record by a name it no longer shows."""
    named = parties_shown(item.record)
    for alias in list(corpus.citations) if names or hides_a_party(item.record) else ():
        if alias.source_id == item.work and alias.id not in current:
            value = withhold(alias.value, names, named)
            if still_named([value], names, named) or _untold(item, value):
                value = NAME_WITHHELD
            if value != alias.value:
                _put(corpus, "citations", alias.model_copy(update={"value": value}))


def _untold(item: Approved, *texts) -> bool:
    """Whether a text has a word nothing explains and no approver has cleared."""
    return any(f"word:{_fold(word)}" not in item.cleared for word in unaccounted(item.record, *texts))


def _owned_beyond_records(rights: RightsRecord) -> bool:
    """Whether a text decision has spoken for this rights record, or an operator holds it."""
    return bool(
        rights.approved_content_hashes
        or rights.status in (RightsStatus.OPEN, RightsStatus.OPEN_WITH_CONDITIONS)
        or rights.privacy_status == "blocked"
    )


def _merge_records(corpus: Corpus, merges: dict[str, str], withheld) -> tuple[list[dict], set[str]]:
    """Merge each public work into the public work it proved to be (DAT-01, D2 2026-12-06): the kept work's
    former_ids gains it (and what was merged into it before, so a chain ends at the kept work), and it
    stops being public. Only into a work public now and staying so, and never one whose names are
    withheld (`withheld` holds both: works withheld or coming down): such a merge comes down as any other
    take-down would (returned apart), so it never names a work that is not public."""
    sources = {s.id: s for s in corpus.sources}
    rights = {r.source_id: r for r in corpus.rights}
    merged, apart = [], set()
    for old, kept in sorted(merges.items()):
        target, record = sources.get(kept), rights.get(kept)
        gone, gone_record = sources.get(old), rights.get(old)
        if (
            target is None
            or record is None
            or not record.metadata_public
            or gone is None
            or gone_record is None
            or not gone_record.metadata_public
            or old in withheld
            or kept in withheld
        ):
            apart.add(old)
            continue
        former = sorted((set(target.former_ids) | {old} | set(gone.former_ids)) - {kept})
        target = target.model_copy(update={"former_ids": former})
        _put(corpus, "sources", target)
        sources[kept] = target
        _put(corpus, "rights", gone_record.model_copy(update={"metadata_public": False}))
        merged.append({"merged": old, "into": kept})
    return merged, apart


def _take_down_records(corpus: Corpus, waiting: set[str]) -> list[str]:
    """Stop showing each public work in `waiting`: kept, so the change log says so (a save never deletes
    a row) and an approval given again brings it back. Returns the works taken down."""
    sources = {s.id for s in corpus.sources}
    rights = {r.id: r for r in corpus.rights}
    down = []
    for work in sorted(waiting):
        record = rights.get(f"rights-{work}")
        if work in sources and record is not None and record.metadata_public:
            _put(corpus, "rights", record.model_copy(update={"metadata_public": False}))
            down.append(work)
    return down


def withdraw_unreplaced(store, works):
    """An interrupted replacement cannot veto a recorded denial."""
    corpus = store.load()
    removed = _take_down_records(corpus, works)
    if removed:
        store.save(corpus)
    return removed


def _put(corpus, name, model):
    rows = getattr(corpus, name)
    for i, row in enumerate(rows):
        if row.id == model.id:
            rows[i] = model
            return
    rows.append(model)


# ---------- the owner's text decision (TXP-07) ----------
TEXT_TYPES = ("constitution", "act", "regulation", "judgment", "gazette", "guidance", "treaty", "other")


def text_decision_path(jurisdiction: str) -> Path:
    return decision_path(jurisdiction).with_name(f"{jurisdiction}-text.json")


def decide_text(
    jurisdiction: str,
    by: str,
    months: int,
    evidence: list[str],
    *,
    types: list[str],
    rights_holder: str,
    licence: str,
    licence_url: str | None,
    attribution: str | None,
    database_rights: str,
    basis: str,
    privacy_checked: bool,
) -> dict:
    """Record the owner's decision to publish this collection's reviewed texts: what the texts are,
    whose they are, under what terms, why they may be republished, and that the kind of document
    was screened for personal data. One decision for the collection (REV-01), with an expiry."""
    by, evidence = decider(by), evidence_links(evidence)
    if licence_url:
        evidence_links([licence_url])
    stated = (("--rights-holder", rights_holder), ("--licence", licence), ("--basis", basis))
    missing = [name for name, value in stated if not value.strip() or PLACEHOLDER.search(value)]
    if missing or not evidence:
        raise Refused(f"A text decision needs {', '.join(missing + ([] if evidence else ['--evidence']))}.")
    if not privacy_checked:
        raise Refused("Say that this kind of document was screened for personal data (--privacy-checked).")
    unknown = sorted(set(types) - set(TEXT_TYPES))
    if not types or unknown:
        raise Refused(f"Name the kinds of document the decision covers, among {', '.join(TEXT_TYPES)}.")
    now = datetime.now(UTC).replace(microsecond=0)
    path = text_decision_path(jurisdiction)
    previous = json.loads(path.read_text()) if path.exists() else None
    decision = {
        "decision": "full-text-1",
        "jurisdiction": jurisdiction,
        "operation": "publish_full_text",
        "document_types": sorted(set(types)),
        "rights_holder": rights_holder.strip(),
        "licence": licence.strip(),
        "licence_url": licence_url or None,
        "attribution_required": bool(attribution),
        "attribution_text": attribution or None,
        "database_rights_notes": database_rights.strip() or "No database right is claimed in the texts.",
        "privacy_status": "cleared",
        "basis": basis.strip(),
        "evidence": evidence,
        "decided_by": by,
        "decided_at": now.isoformat(),
        "expires_at": (now + timedelta(days=round(months * 30.44))).isoformat(),
        "revision": (previous or {}).get("revision", 0) + 1,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(decision, indent=2, ensure_ascii=False) + "\n")
    return decision


def current_text_decision(jurisdiction: str, now: datetime | None = None) -> dict:
    path = text_decision_path(jurisdiction)
    if not path.exists():
        raise Refused(
            f"No text decision for {jurisdiction}: no text is published. The owner records one with"
            f" `python -m operations.publish decide-text --jurisdiction {jurisdiction}` and their own name,"
            " evidence and terms."
        )
    decision = json.loads(path.read_text())
    if decision.get("operation") != "publish_full_text" or decision.get("jurisdiction") != jurisdiction:
        raise Refused(f"{path.name} is not a text decision for {jurisdiction}.")
    check_decision(decision, path)
    if datetime.fromisoformat(decision["expires_at"]) <= (now or datetime.now(UTC)):
        raise Refused(f"The text decision for {jurisdiction} expired: the owner records it again.")
    return decision


# ---------- approved texts, exactly as their approval bound them ----------
@dataclass
class ApprovedText:
    document_id: str
    work: str
    language: str
    document_type: str
    text: object  # workbench.publication.Text
    approver: str
    approved_at: datetime
    provenance: dict
    effective_from: date | None = None
    past: set[str] | None = None  # every text its document's approvals bound; None when they were not read
    from_mirror: bool = (
        False  # True when its collection declares retrieval_mirror (never published as official_url)
    )
    component_role: str | None = None
    component_key: str | None = None
    component_order: int | None = None
    component_title: str | None = None
    component_pages: str | None = None
    component_status_override: str | None = None
    component_status_note: str | None = None
    official_copy_url: str | None = None
    reading_rank: int = 0
    parent: dict | None = None

    def __post_init__(self):
        # As a stored version keeps them (schema.models.Model strips strings), so that it is found again.
        self.language = language_of(self.language)
        self.component_key = (self.component_key or "").strip() or None
        self.component_role = None if self.component_role == "main" else self.component_role

    @property
    def place(self) -> tuple:
        """Which of its law's texts it is: a language, and the main text or one annex or opinion."""
        return self.language, self.component_role, self.component_key


def language_of(tag: str | None) -> str:
    """A document's language as it is stored: "en " was published again every night, stored as "en"."""
    return (tag or "").strip() or "en"


@dataclass
class Bound:
    """What one document's approvals bind. Documents can share a work and a language (a judgment's
    contributions share its lead opinion's), so each answers only for its own texts."""

    document: str | None = None
    # What its current approval binds, nothing when none is current, whether or not this run could publish
    # from it: rules that changed stop a new text, never one public exactly as its approval bound it.
    hashes: set[str] = field(default_factory=set)
    files: set[str] = field(default_factory=set)  # the official file its current approval read
    # Every text any approval of it bound, which is how a published text is known to be its own. None where
    # the approvals were not read: it then answers for every text of its language.
    past: set[str] | None = None
    why: str | None = None  # what someone recorded when nothing is bound: "revoked", "held" or "draft"
    # Its approval is out of date and not revoked (edit_waits): `hashes` is then every text its approvals
    # accept, so whichever of them is public stays.
    edited: bool = False
    revoked: set[str] = field(default_factory=set)  # the texts it approved once and accepts no longer
    approved_at: datetime | None = (
        None  # when its latest approval was given, where that is its latest decision
    )
    current: bool = False  # that approval covers it as it stands
    waits: bool = False  # that approval is out of date (edit_waits), whether or not it binds a text
    revision: int | None = None
    mask: str | None = None
    decisions: list[dict] = field(default_factory=list)
    previous_versions: dict = field(default_factory=dict)
    record_candidate: bool = False
    role: str = "main"
    language: str | None = None
    component_key: str | None = None
    by_revision: dict[int, dict] = field(default_factory=dict)
    identity: str | None = None
    preference: dict | None = None

    def proof(self):
        return {
            "at": self.approved_at.isoformat() if self.approved_at else None,
            "revision": self.revision,
            "mask": self.mask,
            "identity": self.identity,
            **({"preference": self.preference} if self.preference else {}),
        }


@dataclass
class Texts:
    approved: list[ApprovedText] = field(default_factory=list)
    skipped: dict[str, str] = field(default_factory=dict)
    # Each language version looked at, (work, language), and its documents.
    bound: dict[tuple[str, str], list[Bound]] = field(default_factory=dict)
    withheld: set[str] = field(default_factory=set)  # works with names withheld: no text of them is public
    # Works whose record stays as it was published while an edit waits (stays_public), each with the documents
    # that hold it up; and the checked legal status of those nothing else publishes.
    edited: dict[str, set[str]] = field(default_factory=dict)
    confidential: set[str] = field(default_factory=set)
    inferred: set[str] = field(default_factory=set)
    moves: dict[str, Bound] = field(default_factory=dict)
    moved: set[str] = field(default_factory=set)
    unsupported: set[str] = field(default_factory=set)
    mismatched: set[str] = field(default_factory=set)
    revoked_records: set[str] = field(default_factory=set)
    verified: dict[str, set[str]] = field(default_factory=dict)  # exact versions per approval
    legacy_versions: dict[str, set[str]] = field(default_factory=dict)  # unresolved versions per document
    preserve: set[str] = field(default_factory=set)  # never infer withdrawal of unresolved versions
    statuses: dict[str, dict] = field(default_factory=dict)
    drafts: set[str] = field(default_factory=set)  # works that are drafts as a whole (work_draft)

    invalid_preference: bool = False

    def has_preferences(self):
        return any(
            d.get("reading_choice")
            for group in self.bound.values()
            for bound in group
            for d in bound.decisions
        )

    def binding(self) -> dict[tuple[str, str], list[Bound]]:
        """What is known of each language version, texts named to publish with no approvals read included."""
        found = {key: list(documents) for key, documents in self.bound.items()}
        for item in self.approved:
            if (item.work, item.language) not in self.bound:
                file = item.provenance.get("sha256")
                found.setdefault((item.work, item.language), []).append(
                    Bound(item.document_id, {item.text.text_sha256}, {file} if file else set())
                )
        return found

    def of(self, document: str) -> Bound:
        for documents in self.bound.values():
            for bound in documents:
                if bound.document == document:
                    return bound
        return Bound(document)


def read_approvals(found: Texts, act: dict, now: dict, library, review=None, *, draft=...) -> Bound:
    """Add to `found` what this document's approvals bind, from its review state (workbench.review)."""
    head, approvals = now["head"], now.get("approvals")
    work = published_work_id(act)
    bound = Bound(act["id"])
    component = (now.get("component") or {}).get("values") or {}
    bound.role = component.get("component_role") or "main"
    bound.language = language_of(act.get("language"))
    if bound.role != "main":
        bound.component_key = component.get("component_key") or None
    if head and head["decision"] == "approved":
        bound.approved_at = _aware(head["created_at"]) if head.get("created_at") else None
        bound.mask = (head.get("materials") or {}).get("withheld_wording")
        bound.identity = approval_identity(head)
        bound.revision = head.get("revision")
        bound.current, bound.waits = bool(now["approved"]), edit_waits(now)
        if bound.waits and review is not None:
            # A saved role is a draft. Both the record and text passes use the
            # role at approval until a replacement actually reaches readers.
            bound.role = review.role_when_approved(act, head)
    if approvals is not None:
        bound.decisions = approvals
        bound.by_revision = {a["revision"]: a for a in approvals if a.get("revision") is not None}
        bound.past = accepted_history(approvals)
        if bound.current and (head or {}).get("reading_choice"):
            from workbench.reading_choice import rank

            choice = head["reading_choice"]
            try:
                order = rank(approvals, choice["reading"])
                if not order:
                    raise ValueError("No matching approval")
                bound.preference = {"rank": order, "reading": choice["reading"]}
                if merged := choice.get("merged_from"):
                    ids = [p["version"] for p in merged]
                    if (
                        choice.get("independent")
                        or choice.get("parent")
                        or len(ids) < 2
                        or not all(isinstance(v, str) and v for v in ids)
                        or len(set(ids)) != len(ids)
                    ):
                        raise ValueError("Ambiguous replacement")
                    bound.preference["parents"] = sorted(ids)
            except (KeyError, TypeError, ValueError, AttributeError):
                # Do not let bad positive evidence veto a recorded withdrawal.
                found.invalid_preference = True
        once = {a.get("text_sha256") for a in approvals if a["decision"] == "approved"} - {None}
        bound.revoked = once - bound.past
    found.bound.setdefault((work, language_of(act.get("language"))), []).append(bound)
    if names_withheld(now):
        found.withheld.add(work)
        if edit_waits(now):
            found.confidential.add(work)
    if act.get("text_held"):  # approved on its details alone (owner, 2026-10-25)
        bound.why = "held"
    elif head and head["decision"] == "revoked":
        bound.why = "revoked"
    elif now["approved"]:
        if head.get("text_sha256"):
            bound.hashes.add(head["text_sha256"])
        file = library.provenance(act["id"]).get("sha256")
        if file:
            bound.files.add(file)
    elif edit_waits(now):
        bound.edited = True
        bound.hashes |= {head.get("text_sha256")} - {None} if bound.past is None else bound.past
        if (head.get("materials") or {}).get("withheld_wording"):
            found.withheld.add(work)  # withheld as approved: an edit that lifts it waits for approval too
    if draft is ...:
        draft = draft_family(review, act, now) if review is not None else None
    if draft:
        # Its approval binds nothing and holds nothing public: a recorded reason, as a revocation is.
        bound.why, bound.hashes, bound.files = "draft", set(), set()
        bound.current = bound.waits = bound.edited = False
    return bound


def _aware(when: datetime | str) -> datetime:
    when = when if isinstance(when, datetime) else datetime.fromisoformat(str(when))
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def accepted_history(approvals: list[dict]) -> set[str]:
    """The texts a document's approvals accept, replayed in order (``approvals`` come newest first): an
    approval adds its text, and a revocation takes away the text it revoked (the one approved before it,
    and the one it was recorded against), so a revoked text never stays as accepted history because a
    newer approval followed before any run (findings 2026-11-16, item 38)."""
    accepted: list[str] = []
    last = None
    for decided in reversed(approvals):
        sha = decided.get("text_sha256")
        if decided["decision"] == "approved" and sha:
            accepted.append(sha)
            last = sha
        elif decided["decision"] == "revoked":
            revoked = {last, sha} - {None}
            accepted = [kept for kept in accepted if kept not in revoked]
            last = None
    return set(accepted)


def names_withheld(now: dict) -> bool:
    """Whether a document's details, approved or not, withhold anything (withholds, read from the form; owner,
    2026-10-27); read from what was saved, since an approval lapses the moment they are changed."""
    from workbench.record_view import withheld_in

    view = now.get("view") or {}
    return withheld_in(view.get("values") or {}, view.get("absent") or {})


NAMES_WITHHELD = (
    "names are withheld in this case: its text is not published (names in a text are not yet masked)"
)
NOT_AS_APPROVED = (
    "its text would not be stored as it was approved: this is a fault in publishing, not in the document"
)
FILES_DISAGREE = (
    "its words are public with the structure of {chosen}, another file of this law approved later: "
    "the two read it differently"
)


def texts_from_workbench(
    review, library, store, jurisdiction: str, only=None, *, previous=None, drafts=None
) -> Texts:
    """Each language version whose latest approval covers its current pages, details and text, built
    again from those pages; refused when the text or structure differ from what the approval bound.
    With them, what each document's approvals bind, publishable or not. Of the documents in `only` when
    given."""
    found = Texts()
    # The works that are drafts as a whole: every text of one is refused, an annex's too. A run has read
    # them already (from_workbench); the texts command reads them here.
    found.drafts = set(draft_works(review, library, jurisdiction, only) if drafts is None else drafts)
    raw_by_published: dict[str, set[str]] = {}
    for listed in library.documents():
        if listed.get("jurisdiction") != jurisdiction:
            continue
        if only is not None and listed["id"] not in only:
            continue
        act = library.act(listed["id"])
        if previous and legacy_reassignment(act, previous, found, library, review):
            continue
        raw = act.get("work") or act["id"]
        work = published_work_id(act)
        raw_by_published.setdefault(work, set()).add(raw)
        if len(raw_by_published[work]) > 1:
            clash = ", ".join(sorted(raw_by_published[work]))
            raise Refused(f"Distinct workbench works ({clash}) share published work id {work!r}")
        now = review.state(act, text=True)
        head, built = now["head"], now["text"]
        language = language_of(act.get("language"))
        whole = DRAFT_REFUSED if work in found.drafts else ...
        approvals = read_approvals(found, act, now, library, review, draft=whole)
        if approvals.why == "draft":
            found.skipped[act["id"]] = DRAFT_REFUSED
            continue
        if not now["approved"]:
            continue
        if act.get("text_held"):
            found.skipped[act["id"]] = f"its text is held: {act['text_held'].get('note', 'not publishable')}"
            continue
        if work in found.withheld:
            found.skipped[act["id"]] = NAMES_WITHHELD
            continue
        provenance = library.provenance(act["id"])
        # Errors before the bound hashes, as approving again cannot cure them: a document approved
        # before its kind had to have structure rules says so, not "approve it again".
        if built.errors:
            found.skipped[act["id"]] = (
                f"{len(built.errors)} problem(s) in its text's structure, first: {built.errors[0].message}"
            )
            continue
        bound = (head.get("text_sha256"), head.get("structure_sha256"))
        made = (head.get("serialization_profile"), head.get("structure_rules"))
        if bound != (built.text_sha256, built.structure_sha256) or made != (built.profile_id, built.rules_id):
            found.skipped[act["id"]] = (
                "its approval does not cover this text and structure (approved before they were bound, "
                "or the rules changed): approve it again"
            )
            continue
        record = review.built(act, now["view"])
        if record is None or not provenance.get("sha256") or not provenance.get("retrieved_at"):
            found.skipped[act["id"]] = "no record of where and when its original file was retrieved"
            continue
        author = head["author"]
        when = head["created_at"]
        when = when if isinstance(when, datetime) else datetime.fromisoformat(str(when))
        manifest = library.manifest_for(act["id"]) if hasattr(library, "manifest_for") else {}
        from_mirror = bool(manifest.get("retrieval_mirror"))
        comp = (now.get("component") or {}).get("values") or {}
        comp_role = comp.get("component_role")
        is_non_main = comp_role in ("annex", "opinion")
        # What a reader is told of a component is what a reviewer gave, or what its own pages show: never
        # the collection's guesses (a title cut short at 200 characters; a case name shared by all its
        # opinions; "8–87" for an annex printed on pages 8, 9 and 87 of an issue).
        given = (now.get("component") or {}).get("overrides") or {}
        own_pages = content.page_ranges([page["page"] for page in now.get("final") or []])
        found.approved.append(
            ApprovedText(
                document_id=act["id"],
                work=work,
                language=language,
                document_type=_document_type(record),
                text=built,
                approver=store.names([author]).get(author.lower(), "Open Alvary reviewer"),
                approved_at=when if when.tzinfo else when.replace(tzinfo=UTC),
                provenance=provenance,
                past=approvals.past,
                reading_rank=(approvals.preference or {}).get("rank", 0),
                parent=(head.get("reading_choice") or {}).get("parent"),
                from_mirror=from_mirror,
                component_role=comp_role if is_non_main else None,
                component_key=comp.get("component_key") if is_non_main else None,
                component_order=comp.get("component_order") if is_non_main else None,
                component_title=given.get("component_title") if is_non_main else None,
                component_pages=(given.get("component_pages") or own_pages) if is_non_main else None,
                component_status_override=comp.get("component_status_override"),
                component_status_note=comp.get("component_status_note"),
                official_copy_url=comp.get("official_copy_url"),
            )
        )
    # Details are shared by a work's language versions, so one withheld is all of them; whichever order
    # they were read in, no text of the work goes out, and what they bound binds nothing.
    for item in found.approved:
        if item.work in found.withheld:
            found.skipped[item.document_id] = NAMES_WITHHELD
    found.approved = [item for item in found.approved if item.work not in found.withheld]
    # Preference belongs to a reading, even if a second file now supplies
    # the only live approval for that exact wording, structure and source.
    if any(item.reading_rank for item in found.approved):
        from workbench.reading_choice import rank

        items = {item.document_id: item for item in found.approved}
        for documents in found.bound.values():
            history = [row for doc in documents for row in doc.decisions]
            for doc in documents:
                if not doc.preference or doc.document not in items:
                    continue
                try:
                    order = rank(history, doc.preference["reading"])
                except (KeyError, ValueError, TypeError, AttributeError):
                    found.invalid_preference = True
                    continue
                doc.preference["rank"] = items[doc.document].reading_rank = order
    return found


def structure_rows(work: str, version_id: str, built) -> list[StructureNode]:
    """The nodes of a built text as the catalogue holds them, with IDs minted now (IDT-01)."""
    raw = built.serialized.text.encode()
    nodes = built.structure.nodes
    ids = {id(node): f"nod_{uuid.uuid4()}" for node in nodes}
    by_locator = {node.locator: ids[id(node)] for node in nodes}
    return [
        StructureNode(
            id=ids[id(node)],
            source_id=work,
            version_id=version_id,
            parent_id=ids[id(node.parent)] if node.parent else None,
            kind=node.kind,
            locator=node.locator,
            order=node.order,
            start_byte=node.start,
            end_byte=node.end,
            page=node.page_start,
            page_end=node.page_end,
            source_hash=built.text_sha256,
            label=node.label or None,
            heading=node.heading or None,
            span_hash=hashlib.sha256(raw[node.start : node.end]).hexdigest(),
            target_node_id=by_locator.get(node.target) if node.target else None,
            cell_states=node.cell_states or None,
        )
        for node in nodes
    ]


def version_from(item: ApprovedText, source: Source, prior: SourceVersion | None) -> tuple:
    """A new text version of the work and its structure nodes, with IDs minted now (IDT-01)."""
    text, built = item.text.serialized.text, item.text
    version = SourceVersion(
        id=f"ver_{uuid.uuid4()}",
        source_id=item.work,
        canonical_url=item.official_copy_url
        or (
            source.canonical_url if item.from_mirror else (item.provenance.get("url") or source.canonical_url)
        ),
        retrieved_at=datetime.fromisoformat(item.provenance["retrieved_at"]),
        raw_hash=item.provenance["sha256"],
        content_hash=built.text_sha256,
        canonical_text=text,
        parser=f"Open Alvary review workbench ({built.rules_id})",
        language=item.language,
        effective_from=item.effective_from,
        verification_status="verified",
        content_verifier=item.approver,
        content_verified_at=item.approved_at,
        serialization_profile=built.profile_id,
        prior_version_id=prior.id if prior else None,
        component_role=item.component_role,
        component_key=item.component_key,
        component_order=item.component_order,
        component_title=item.component_title,
        component_pages=item.component_pages,
        component_status_override=item.component_status_override,
        component_status_note=item.component_status_note,
        document_id=item.document_id if item.component_role in ("annex", "opinion") else None,
    )
    return version, structure_rows(item.work, version.id, built)


def text_rights(rights: RightsRecord, decision: dict, hashes: list[str]) -> RightsRecord:
    """The work's rights record under the text decision: open, for any reuse, these exact texts."""
    return RightsRecord.model_validate(  # validated: a malformed evidence link fails here, not later
        rights.model_dump()
        | {
            "status": RightsStatus.OPEN,
            "rights_holder": decision["rights_holder"],
            "licence": decision["licence"],
            "licence_url": decision["licence_url"],
            "redistribution_allowed": Permission.YES,
            "commercial_reuse_allowed": Permission.YES,
            "derivatives_allowed": Permission.YES,
            "attribution_required": decision["attribution_required"],
            "attribution_text": decision["attribution_text"],
            "database_rights_notes": decision["database_rights_notes"],
            "privacy_status": decision["privacy_status"],
            "reviewer": decision["decided_by"],
            "reviewed_at": datetime.fromisoformat(decision["decided_at"]),
            "expires_at": datetime.fromisoformat(decision["expires_at"]),
            "evidence": decision["evidence"],
            "legal_note": decision["basis"],
            "approved_content_hashes": sorted(set(hashes)),
        }
    )


TEXT_NOTE = "A text is published here only after review against the official file."


def _text_note(record: RightsRecord) -> str:
    """What a record whose texts a decision covers says of them, and why they may be republished. It says
    the same whichever are public: a note that followed them would mark out, by changing or by not changing,
    a text withdrawn for a reason that is not told. has_full_text and the record's editions say what is
    public now."""
    return f"{TEXT_NOTE} {record.legal_note}"


# Why a reviewed text comes down, where nothing but not finding a current approval says it should: what a
# wrong collection or review database would produce, so refused_take_downs counts them. Every other reason
# is something recorded: "revoked", "held", "withheld", "replaced".
INFERRED = ("lapsed", "absent")


@dataclass
class Unbound:
    version: str
    work: str
    language: str
    content_hash: str
    why: str
    # Its own document's approval was revoked, or its text held: it comes down though another text of the
    # work has the same words and stays (the same law filed in two languages, an annex that repeats a text).
    denied: bool = False


def _owners(version: SourceVersion, documents: list[Bound]) -> list[Bound]:
    """The documents a public text was read for: the one it names (an annex or an opinion), else the main
    texts of its language."""
    if version.document_id:
        return [d for d in documents if d.document == version.document_id]
    return [
        d
        for d in documents
        if d.role == "main"
        and (
            version.id in d.previous_versions
            or d.past is None
            or version.content_hash in d.past
            or version.content_hash in d.revoked
            or version.content_hash in d.hashes
        )
    ]


def _denied(version: SourceVersion, documents: list[Bound]) -> str | None:
    """Only the histories supporting this version count, even after a new approval."""
    own = _owners(version, documents)
    sha = version.content_hash
    if not own or any(sha in d.hashes and not d.why for d in own):
        return None
    reasons = [
        d.why if d.why in ("revoked", "held") else "revoked" if sha in d.revoked else None for d in own
    ]
    return reasons[0] if all(reasons) else None


def _why_unbound(
    version: SourceVersion, work: str, documents: list[Bound], corrected: set[str], texts: Texts
) -> str | None:
    """Why a public reviewed text must come down, or None when it stays: exactly what a current approval
    binds, or the history of the document it was read for (TXP-04), a text read from another official file
    that no later reading of that file corrected, still true of that file and still cited."""
    if work in texts.withheld:
        return "withheld"
    if denial := _denied(version, documents):
        return denial
    if version.id in texts.unsupported:
        return "revoked"
    if version.id in texts.moved:
        return "replaced"
    if version.id in texts.moves:
        return None
    documents = _owners(version, documents)
    if any(version.content_hash in document.hashes for document in documents):
        return None
    own = [d for d in documents if d.past is None or version.content_hash in d.past]
    if not own:
        # A text its document's approval was revoked for is something recorded, never a guess from absence.
        return "revoked" if any(version.content_hash in d.revoked for d in documents) else "absent"
    current = [d for d in own if d.hashes]
    if current:
        history = version.id not in corrected and all(
            d.files and version.raw_hash not in d.files for d in current
        )
        return None if history else "replaced"
    return next((d.why for d in own if d.why), "lapsed")


def _public_reviewed_texts(corpus: Corpus) -> list[SourceVersion]:
    """The texts published through review whose hash a rights record approves."""
    rights = {r.source_id: r for r in corpus.rights}
    return [
        v
        for v in corpus.versions
        if v.serialization_profile
        and v.verification_status == "verified"
        and v.source_id in rights
        and v.content_hash in rights[v.source_id].approved_content_hashes
    ]


def unbound_texts(corpus: Corpus, texts: Texts) -> list[Unbound]:
    """Every public reviewed text of the language versions in `texts` that must come down. A text not
    published through review has no approval to read and is left alone."""
    rights = {r.source_id: r for r in corpus.rights}
    known = texts.binding()
    reviewed: dict[tuple[str, str], list[SourceVersion]] = {}
    for version in corpus.versions:
        if version.serialization_profile:
            reviewed.setdefault((version.source_id, version.language), []).append(version)
    found = []
    for key, versions in sorted(reviewed.items()):
        record = rights.get(key[0])
        if record is None or (key not in known and key[0] not in texts.withheld):
            continue
        by_id = {v.id: v for v in versions}
        corrected = {
            v.prior_version_id
            for v in versions
            if v.prior_version_id in by_id and by_id[v.prior_version_id].raw_hash == v.raw_hash
        }
        documents = known.get(key, [])
        for version in versions:
            if version.content_hash not in record.approved_content_hashes:
                continue
            if version.verification_status != "verified":
                continue  # already kept from readers on its own (take_down_texts)
            why = _why_unbound(version, key[0], documents, corrected, texts)
            if version.id in texts.preserve and why in INFERRED:
                continue
            if (
                why == "replaced"
                and version.id not in texts.moved
                and not _replacement_public(version, documents, record, versions)
            ):
                continue  # the text approved in its place is not public yet: readers keep this one
            if why:
                denied = why in ("revoked", "held", "replaced")
                found.append(Unbound(version.id, key[0], key[1], version.content_hash, why, denied))
    return found


def _replacement_public(version, documents, record, versions):
    """A sibling language, component or unrelated file cannot stand in for a replacement."""
    target = {sha for d in _owners(version, documents) for sha in d.hashes}
    return any(
        v.id != version.id
        and _place(v) == _place(version)
        and v.content_hash in target
        and rights_decision(record, v).full_text
        and (v.raw_hash == version.raw_hash or v.prior_version_id == version.id)
        for v in versions
    )


def _granted_versions(record, granted_before, before, served: set[str]):
    """The record's grant by version (S1 Slice 2, AR21): the exact versions each approval served in this run
    (``served``, as Texts.verified credits them), beside those it granted already. A record that granted by
    hash alone until now first names the versions it served then, so naming them takes nothing down and
    opens nothing new."""
    listed = set(granted_before.approved_versions) or set(served_by_hash(granted_before, before))
    granted = sorted(listed | served)
    if granted == record.approved_versions:
        return record
    return record.model_copy(update={"approved_versions": granted})


def take_down_texts(corpus: Corpus, texts: Texts, recorded_only=False) -> dict:
    """Take every unbound text out of its rights record's approved hashes (Corpus edited, nothing written),
    or with `recorded_only` those someone recorded. Names withheld also leave the record's privacy review not
    cleared, so the change log does not tell why."""
    report = {"withdrawn": [], "superseded": [], "unbound_hashes": [], "in_confidence": [], "denied": []}
    rights = {r.source_id: r for r in corpus.rights}
    known = texts.binding()
    unbound = [item for item in unbound_texts(corpus, texts) if not (recorded_only and item.why in INFERRED)]
    leaving = {item.version for item in unbound}
    for work in sorted({key[0] for key in known} | {item.work for item in unbound} | texts.withheld):
        record = rights.get(work)
        if record is None:
            continue
        versions = [v for v in corpus.versions if v.source_id == work]
        kept = {v.content_hash for v in versions if v.id not in leaving}
        mine = [item for item in unbound if item.work == work]
        bound = {
            sha for key, documents in known.items() if key[0] == work for d in documents for sha in d.hashes
        }
        gone = {item.content_hash for item in mine} - kept
        all_hashes = {v.content_hash for v in versions}
        stray = (
            set()
            if recorded_only
            else {h for h in record.approved_content_hashes if h not in all_hashes and h not in bound}
        )
        hold = work in texts.withheld and record.privacy_status in PRIVACY_CLEARED
        named_leaving = set(record.approved_versions) & {item.version for item in mine}
        if (
            not gone
            and not stray
            and not hold
            and not any(item.denied for item in mine)
            and not named_leaving
        ):
            continue
        for item in mine:
            if item.denied and item.content_hash not in gone:
                # The same words stay public in another text of the work: this one alone stops being
                # served (rights.policy.decide reads a text's own verification beside the work's hashes).
                version = next(v for v in versions if v.id == item.version)
                if version.verification_status == "verified":
                    _put(corpus, "versions", version.model_copy(update={"verification_status": "rejected"}))
                    report["withdrawn"].append(f"{work} ({item.language})")
                    report["denied"].append(item.version)
                continue
            if item.content_hash not in gone and item.version not in named_leaving:
                continue  # the same bytes are public in another version of the work, granted by hash
            if item.why == "replaced":
                report["superseded"].append(item.version)
            elif f"{work} ({item.language})" not in report["withdrawn"]:
                report["withdrawn"].append(f"{work} ({item.language})")
        report["unbound_hashes"].extend(sorted(stray))
        if work in texts.withheld:
            report["in_confidence"].append(work)
        remaining = [h for h in record.approved_content_hashes if h not in gone | stray]
        # A version that stops being served leaves the grant by version too, each on its own (AR21).
        # Every text no current approval binds leaves it, a replaced one too, even where a twin keeps its
        # words public (AG-S1S2A-02): the twin's grant is its own.
        down = {item.version for item in mine}
        down |= {v.id for v in versions if v.content_hash in gone | stray}
        still = [v for v in record.approved_versions if v not in down]
        if record.approved_versions and not still:
            remaining = []  # it named its versions and none is left: no hash grants anything on its own
        update = {"approved_content_hashes": remaining, "approved_versions": still} | (
            {"privacy_status": "pending"} if hold else {}
        )
        _put(corpus, "rights", record.model_copy(update=update))
    return report


def note_absent(corpus: Corpus, jurisdiction: str, texts: Texts) -> None:
    """Add to `texts` each language with a public reviewed text in this jurisdiction that no document looked
    at accounts for: its document has left the collection, or no approval names it. No current approval can
    be shown to bind it, so it comes down, within what refused_take_downs allows."""
    places = {s.id for s in corpus.sources if s.jurisdiction_id == jurisdiction}
    known = texts.binding()
    for version in _public_reviewed_texts(corpus):
        key = (version.source_id, version.language)
        if version.source_id in places and key not in known:
            texts.bound[key] = []


def _recorded_works(texts: Texts) -> set[str]:
    """The works someone has recorded something of: names withheld, a revocation, a held text."""
    recorded = {key[0] for key, documents in texts.binding().items() if any(d.why for d in documents)}
    return recorded | texts.withheld | texts.revoked_records


def take_down(
    store,
    jurisdiction: str,
    waiting: set[str],
    texts: Texts,
    dry_run=False,
    recorded_only=False,
    merges: dict[str, str] | None = None,
) -> dict:
    """Take down every work with no current approval and every reviewed text no current approval binds, or
    with `recorded_only` those someone recorded, in one write that needs no decision (the change log records
    what changed; a work whose names are withheld is not named). Writes nothing when there is nothing to do.
    Returns what was done, with what stays public after it."""
    corpus = store.load()
    note_absent(corpus, jurisdiction, texts)
    # A merge is a decision someone recorded (merges.json, or the reader's copy rule): it comes down with
    # the work it went into naming it, in the same write, whatever the take-down gate says (D2, 2026-12-06).
    coming_down = (waiting & _recorded_works(texts) if recorded_only else waiting) | texts.confidential
    merged, unmerged = _merge_records(corpus, merges or {}, texts.withheld | waiting)
    down = _take_down_records(corpus, coming_down | unmerged)
    report = take_down_texts(corpus, texts, recorded_only=recorded_only)
    if not dry_run and (down or merged or any(report.values())):
        store.save(corpus, confidential=texts.withheld)
    rights = {r.source_id: r for r in corpus.rights}
    return report | {
        "taken_down": down,
        "merged": merged,
        "records_public": {r.source_id for r in corpus.rights if rights_decision(r).metadata},
        "texts_public": {
            (v.source_id, v.content_hash)
            for v in corpus.versions
            if rights_decision(rights.get(v.source_id), v).full_text
        },
    }


def planned_take_downs(
    corpus: Corpus, works: set[str], waiting: set[str], texts: Texts, merged: frozenset[str] = frozenset()
) -> tuple[int, int]:
    """Of the works a run looks at and those with a public reviewed text: how many it would take something
    down from on nothing but not finding a current approval, and how many are public. A work merged into
    another (`merged`) is a recorded decision, never counted (D2, 2026-12-06)."""
    rights = {r.source_id: r for r in corpus.rights}
    records = {w for w in works | waiting if w in rights and rights[w].metadata_public}
    readable = {v.source_id for v in _public_reviewed_texts(corpus)}
    places = {key[0] for key in texts.binding()}
    inferred = (waiting & records) - _recorded_works(texts)
    inferred |= {item.work for item in unbound_texts(corpus, texts) if item.why in INFERRED}
    texts.inferred = inferred - merged
    return len(texts.inferred), len(records | (readable & places))


# More than this share of a country's public works, or this many at least, is not a day's lapses.
MASS_TAKE_DOWN_SHARE = 0.10
MASS_TAKE_DOWN_FLOOR = 5
CHECK_FIRST = (
    "Check ALVARY_REVIEW_COLLECTIONS and the review database; if this is right, run "
    "`python -m operations.publish {command} --allow-take-downs {count}`."
)


def newly_out_of_date(texts: Texts, previous: dict[str, dict]) -> int:
    """How many works have a public document whose approval went out of date since the last run recorded
    it: nothing of them comes down, yet many at once is what a wrong collection or review database looks
    like, as many missing approvals are (refused_take_downs). One a run has already recorded is not counted
    again."""
    return len(
        {
            work
            for (work, _language), documents in texts.bound.items()
            for bound in documents
            if bound.waits
            and work not in texts.inferred
            and work not in texts.withheld  # names withheld is a recorded reason, and that comes down
            and (previous.get(bound.document) or {}).get("reason") not in (EDIT_WAITS, EVIDENCE_WAITS)
        }
    )


def history_mismatch(texts):
    return (
        "Publication history differs from the review database or collection for "
        + ", ".join(sorted(texts.mismatched)[:10])
        + ". Reconcile the inputs before publishing."
    )


def refused_take_downs(
    jurisdiction: str, inferred: int, public: int, allowed: int, command="run", stale: int = 0
) -> str | None:
    """Why not to go on, or None: what looks like a wrong collection or review database rather than
    decisions, being more works than a day's changes with no current approval found (they would come down)
    or with an approval newly out of date (`stale`: they would stay, and a checked status of theirs would
    still be published), or every public work of a country at once, unless an operator has allowed that
    many."""
    limit = max(MASS_TAKE_DOWN_FLOOR, int(public * MASS_TAKE_DOWN_SHARE))
    doubted = inferred + stale
    if doubted <= allowed or not (doubted > limit or (doubted >= public and public > 1)):
        return None
    if stale:
        return (
            f"In {jurisdiction}, of {public} public works, {stale} have an approval that went out of date since "
            f"the last run and {inferred} would come down because no current approval could be found for "
            "them, which looks like a wrong collection or review database. Only what someone recorded came "
            "down, and nothing was published. " + CHECK_FIRST.format(command=command, count=doubted)
        )
    return (
        f"This run would take down {inferred} of the {public} works public in {jurisdiction} because no "
        "current approval could be found for them, which looks like a wrong collection or review database. "
        "Only what someone recorded came down, and nothing was published. "
        + CHECK_FIRST.format(command=command, count=inferred)
    )


def too_large_texts(corpus: Corpus, jurisdiction: str, texts: Texts) -> list[dict]:
    """Each public text of the jurisdiction that the website's record page cannot show
    (operations.record_page), as the run's report names it: the text, why, and the document whose
    current approval binds it, where one does. A text read from an earlier official file has none."""
    documents = {
        (work, sha): bound.document
        for (work, _), bounds in texts.binding().items()
        for bound in bounds
        for sha in bound.hashes
    }
    found = record_page.unshown(corpus, jurisdiction)
    shared = Counter((unshown.work, unshown.language) for unshown in found)
    return [
        {
            # A record's language names one text, unless an earlier file's text is too large as well.
            "text": f"{u.work} ({u.language})"
            + (f", text {u.version}" if shared[u.work, u.language] > 1 else ""),
            "document": documents.get((u.work, u.content_hash)),
            "version": u.version,
            "why": u.why,
        }
        for u in found
    ]


def _retire_merged(texts, approved, corpus, rights, new_ids):
    """Only an exact, newly verified replacement can retire its own earlier versions.

    A later reapproval of the child must never retire a parent a second time.
    Independent supporting documents or a stale comparison need a fresh decision.
    """
    documents = {
        d.document: d for group in texts.bound.values() for d in group if (d.preference or {}).get("parents")
    }
    items = [i for i in approved if i.document_id in documents]
    if not items:
        return
    by_id = {v.id: v for v in corpus.versions}
    retiring = set()
    for item in items:
        verified = texts.verified.get(item.document_id, set())
        if not verified:
            continue
        bound = documents[item.document_id]
        if not item.reading_rank or len(verified) != 1 or item.parent or not bound.preference:
            raise Refused("The replacement needs one verified new reading.")
        child = by_id[next(iter(verified))]
        parents = bound.preference.get("parents")
        if (
            child.prior_version_id
            or not parents
            or child.id in parents
            or not rights_decision(rights[item.work], child).full_text
        ):
            raise Refused("Ambiguous replacement or unavailable child.")
        if child.id not in new_ids:
            previous = (bound.previous_versions.get(child.id) or {}).get("preference") or {}
            # A lost workbench acknowledgement can leave no local proof yet.
            # The journal must independently match this already issued binding.
            if previous and previous.get("parents") != parents:
                raise Refused("Cannot add a replacement history to an existing version.")
            continue
        choice = bound.by_revision[bound.revision]["reading_choice"]
        for proof in choice["merged_from"]:
            vid = proof["version"]
            prior = by_id.get(vid)
            earlier = bound.previous_versions.get(vid) or {}
            approval = bound.by_revision.get(proof.get("revision")) or {}
            previous = approval.get("reading_choice") or {}
            if (
                not prior
                or vid in new_ids
                or vid in retiring
                or prior.source_id != item.work
                or _place(prior) != item.place
                or prior.content_hash == child.content_hash
                or approval.get("decision") != "approved"
                or prior.content_hash != approval.get("text_sha256")
                or previous.get("reading") != proof.get("reading")
                or prior.content_hash != proof.get("wording")
                or earlier.get("revision") != proof.get("revision")
                or earlier.get("identity") != approval_identity(approval)
                or (earlier.get("preference") or {}).get("reading") != previous.get("reading")
                or not rights_decision(rights[item.work], prior).full_text
                or revoked_since(bound, earlier, TEXT_SUBSTANCE)
                or any(
                    other is not bound
                    and (vid in other.previous_versions or prior.content_hash in other.hashes)
                    for other in texts.bound.get((item.work, item.language), [])
                )
            ):
                raise Refused("A predecessor is unverified or has separate support.")
            retiring.add(vid)
    texts.moved.update(retiring)


def publish_texts(
    store, jurisdiction: str, texts: Texts, decision: dict, dry_run=False, *, series_versions=None
) -> dict:
    """Write each approved text not yet published, with its structure and rights, and take down the
    texts no current approval binds, in one write (the change log records what changed), so a correction
    replaces what it corrects. A text already published with the same bytes and structure is left as it
    is. Returns what was done, and which public texts the record page cannot show (too_large_texts):
    those are published like any other."""
    corpus = store.load()
    sources = {s.id: s for s in corpus.sources}
    rights = {r.source_id: r for r in corpus.rights}
    report = {"published": [], "unchanged": [], "skipped": dict(texts.skipped), "files_disagree": {}}
    named = set()  # works whose note must say a text is back or new
    approved = []
    merged = merged_identities(store)
    for item in texts.approved:
        if item.work in merged:
            # AR09: nothing of a merged ID approved again is written, its rights included.
            report["skipped"][item.document_id] = MERGED_REFUSED
            continue
        if item.document_type not in decision["document_types"]:
            report["skipped"][item.document_id] = f"the text decision does not cover {item.document_type}s"
            continue
        if item.work not in sources or item.work not in rights:
            report["skipped"][item.document_id] = (
                "waiting for Main Law approval: its parent work is not yet published"
                if item.component_role in ("annex", "opinion")
                else "its catalogue record is not published: run `records` first"
            )
            continue
        if item.component_role in ("annex", "opinion") and not rights_decision(rights[item.work]).metadata:
            report["skipped"][item.document_id] = (
                "waiting for Main Law approval: its parent record is unavailable"
            )
            continue
        if rights[item.work].privacy_status == "blocked":
            report["skipped"][item.document_id] = (
                "its record's privacy review is blocked: only an operator can clear it"
            )
            continue
        approved.append(item)
    stored: dict[str, list] = {}
    for node in corpus.structure:
        stored.setdefault(node.version_id, []).append(node)
    by_work: dict[str, dict[tuple, list[ApprovedText]]] = {}  # a work's texts, each with its files
    for item in approved:
        key = (*item.place, item.text.text_sha256)
        by_work.setdefault(item.work, {}).setdefault(key, []).append(item)
    for work, groups in by_work.items():
        before = [v for v in corpus.versions if v.source_id == work]
        linked = rights[work].privacy_status in PRIVACY_CLEARED
        was_public = set(rights[work].approved_content_hashes)
        # Reopening a hash for a different language or component must not restore a
        # previously withdrawn version. An exact reapproval can reuse its old ID.
        for v in before:
            if (
                not v.serialization_profile
                or v.content_hash in was_public
                or v.verification_status != "verified"
            ):
                continue
            if not any(key[-1] == v.content_hash for key in groups):
                continue
            candidates = groups.get((*_place(v), v.content_hash), [])
            if not candidates or not any(
                _as_approved(item, v, stored.get(v.id, [])) for item in _current(candidates)
            ):
                _put(corpus, "versions", v.model_copy(update={"verification_status": "rejected"}))
        before = [v for v in corpus.versions if v.source_id == work]
        granted_before, served = rights[work], set()
        rights[work], made, held = _settle(
            before, texts, groups, sources[work], rights[work], decision, linked, stored
        )
        for key, items in groups.items():
            chosen, new = made.get(key, (None, []))
            for version, nodes in new:
                corpus.versions.append(version)
                corpus.structure.extend(nodes)
            if new:
                version, nodes = new[0]
                report["published"].append(
                    {"document": chosen.document_id, "version": version.id, "nodes": len(nodes)}
                )
            if key in held:
                report["skipped"].update({item.document_id: NOT_AS_APPROVED for item in items})
                continue
            # A word hash can name several different structures. Credit each file only for
            # versions matching its approval, including the stored links and provenance.
            candidates = [(v, stored.get(v.id, [])) for v in before if (*_place(v), v.content_hash) == key]
            for item in items:
                texts.verified[item.document_id] = {
                    v.id for v, nodes in [*candidates, *new] if _as_approved(item, v, nodes)
                }
                served |= texts.verified[item.document_id]
            report["unchanged"].extend(item.document_id for item in items if item is not chosen)
            report["files_disagree"] |= _disagreeing(items)
            if new or key[-1] not in was_public:
                named.add(work)
        rights[work] = _granted_versions(rights[work], granted_before, before, served)
    for record in rights.values():
        _put(corpus, "rights", record)
    for work in sorted(named):
        note = _text_note(rights[work])
        _put(corpus, "sources", sources[work].model_copy(update={"catalogue_note": note}))
    if texts.confidential:
        _take_down_records(corpus, texts.confidential)
    # A reassignment cannot strand the prior language before the new one is readable.
    for vid, moved in list(texts.moves.items()):
        if not moved.current or moved.document in report["skipped"]:
            continue
        for item in approved:
            if item.document_id != moved.document:
                continue
            if any(
                v.source_id == item.work
                and _place(v) == item.place
                and v.id in texts.verified.get(item.document_id, ())
                and rights_decision(rights[item.work], v).full_text
                for v in corpus.versions
            ):
                del texts.moves[vid]
                texts.moved.add(vid)
                texts.bound.setdefault(
                    (item.work, next(v.language for v in corpus.versions if v.id == vid)), []
                )
    # Retirement belongs only to the atomic positive projection, never a later negative-only retry.
    outgoing = replace(texts, moved=texts.moved.copy())
    _retire_merged(outgoing, approved, corpus, rights, {item["version"] for item in report["published"]})
    report |= take_down_texts(corpus, outgoing)
    loaded = corpus._loaded
    corpus = Corpus.model_validate(corpus.model_dump(mode="json"))  # every span, hash and link checked
    # Preserve the inputs for Store.save's concurrent withdrawal check across revalidation.
    corpus._loaded = loaded
    rights = {r.source_id: r for r in corpus.rights}
    for entry in report["published"]:
        version = next(v for v in corpus.versions if v.id == entry["version"])
        if not rights_decision(rights[version.source_id], version).full_text:
            raise Refused(f"{entry['document']}: the rights record would not serve this text")
    report["too_large_for_record_page"] = too_large_texts(corpus, jurisdiction, texts)
    if series_versions is not None:
        # The catalogue save copies appearances in its transaction. Credit only the exact
        # versions this document verified, including an unchanged version on a repeat run.
        for item in texts.approved:
            series_versions[item.document_id] = texts.verified.get(item.document_id, set())
    if not dry_run:
        store.save(corpus, confidential=texts.withheld)
    return report


# ---------- a run: nightly, or asked for from the workbench (the publish job) ----------
class PublicationLog:
    """A run and where each document it looked at stands in public view, in the review database's
    publishing tables (workbench.store), written with the publisher's own login, which can change
    nothing else there."""

    def __init__(self, engine):
        self.engine = engine
        self._turn = None  # the connection that holds the run lock, while this log's run is going

    def take_turn(self, wait: float | None = None) -> bool:
        """Hold the one turn publishing runs take, waiting up to ``wait`` seconds for a run that has it
        (PUBLISH_RUN_WAIT_SECONDS, else RUN_WAIT_SECONDS). True when newly taken; RunInProgress when the
        wait ends first: nothing was started, and a run asked for stays asked for. Only PostgreSQL has
        the lock; any other database is one process's own."""
        if self.engine.dialect.name != "postgresql" or self._turn is not None:
            return False
        if wait is None:
            wait = float(os.environ.get("PUBLISH_RUN_WAIT_SECONDS", RUN_WAIT_SECONDS))
        # A connection of its own, outside the pool: closing it ends the session, and the lock with it.
        held = self.engine.connect().execution_options(isolation_level="AUTOCOMMIT")
        held.detach()
        try:
            until = time.monotonic() + wait
            while not held.scalar(sql_text(f"SELECT pg_try_advisory_lock({RUN_LOCK})")):
                if time.monotonic() >= until:
                    raise RunInProgress(
                        "A publishing run is in progress: nothing was started. A run asked for from the"
                        " workbench stays asked for and is taken up by the next run."
                    )
                time.sleep(min(RUN_POLL_SECONDS, max(0.05, until - time.monotonic())))
        except BaseException:
            held.close()
            raise
        self._turn = held
        return True

    def release(self) -> None:
        """Give the turn back. Safe to call when it is not held."""
        held, self._turn = self._turn, None
        if held is None:
            return
        try:
            held.scalar(sql_text(f"SELECT pg_advisory_unlock({RUN_LOCK})"))
        except Exception:  # noqa: BLE001 - a lost connection has already dropped the lock
            logger.warning("The publishing turn's connection was lost before it was given back")
        finally:
            held.close()

    def start(self) -> tuple[int, str, str | None]:
        """Takes up the runs asked for from the workbench (the oldest is this run; those asked for
        since are covered by it), else starts a scheduled one: (run, trigger, who asked). It first takes
        the turn (take_turn), so only one run is going at a time."""
        taken = self.take_turn()
        try:
            return self._start(taken)
        except BaseException:
            self.release()
            raise

    def _start(self, taken: bool) -> tuple[int, str, str | None]:
        now = datetime.now(UTC)
        with self.engine.begin() as db:
            # A run still "running" past the job's time limit was stopped and never wrote its end: record
            # it. So is any run still "running" when the turn was free: its process died and dropped it.
            stopped = update(publication_run).where(publication_run.c.status == "running")
            if not taken:
                stopped = stopped.where(publication_run.c.started_at < now - PUBLISH_TIME_LIMIT)
            db.execute(stopped.values(status="failed", finished_at=now, error=STOPPED_RUN))
            # Requested runs another start is taking up are skipped, not waited for; each update holds only
            # while the run is still requested, so a run another start took up, or that has ended since, is
            # never written over (AG-M7S5-01).
            asked = db.execute(
                select(publication_run)
                .where(publication_run.c.status == "requested")
                .order_by(publication_run.c.id)
                .with_for_update(skip_locked=True)
            ).all()
            still_asked = (publication_run.c.status == "requested",)
            run = next(
                (
                    row
                    for row in asked
                    if db.execute(
                        update(publication_run)
                        .where(publication_run.c.id == row.id, *still_asked)
                        .values(status="running", started_at=now)
                    ).rowcount
                ),
                None,
            )
            if run is not None:
                for other in asked:
                    if other.id == run.id:
                        continue
                    db.execute(
                        update(publication_run)
                        .where(publication_run.c.id == other.id, *still_asked)
                        .values(
                            status="covered", started_at=now, finished_at=now, summary={"covered_by": run.id}
                        )
                    )
                return run.id, "manual", run.requested_by
            run = db.execute(
                insert(publication_run).values(
                    requested_at=now, trigger="schedule", status="running", started_at=now, summary={}
                )
            ).inserted_primary_key[0]
        return run, "schedule", None

    def finish(self, run: int, status: str, summary: dict, error: str | None = None) -> bool:
        """Records how a running run ended, with what it reconciled and its inputs as typed columns. A run
        the next start already recorded as stopped (past PUBLISH_TIME_LIMIT) keeps that: a late end never
        overwrites it (AR22, the stale writer). Returns whether it was recorded."""
        bounded = (summary.get("scope") or {}).get("bounded")
        scope = {True: "bounded", False: "full"}.get(bounded) if isinstance(bounded, bool) else None
        inputs = summary.get("inputs") if isinstance(summary.get("inputs"), str) else None
        with self.engine.begin() as db:
            done = db.execute(
                update(publication_run)
                .where(publication_run.c.id == run, publication_run.c.status == "running")
                .values(
                    status=status, finished_at=datetime.now(UTC), summary=summary, error=error, scope=scope,
                    inputs=inputs,
                )
            ).rowcount  # fmt: skip
        if not done:
            logger.warning(
                "Run %s was already recorded as ended; its %s end is not written over it", run, status
            )
        self.release()
        return bool(done)

    def statuses(self) -> dict[str, dict]:
        with self.engine.connect() as db:
            return {row.document_id: dict(row._mapping) for row in db.execute(select(publication_status))}

    def last_outcome(self, before: int) -> tuple[str, str | None, datetime | None] | None:
        """How the latest run that ended before run ``before`` ended (succeeded or failed), its inputs, and
        when the latest run that succeeded reconciling the whole catalogue started (None if not within
        FULL_EVERY). Read from the typed columns: a run whose scope is unknown is not a full one."""
        since = datetime.now(UTC) - FULL_EVERY
        with self.engine.connect() as db:
            rows = db.execute(
                select(
                    publication_run.c.status,
                    publication_run.c.inputs,
                    publication_run.c.started_at,
                    publication_run.c.scope,
                )  # fmt: skip
                .where(publication_run.c.id < before)
                .where(publication_run.c.status.in_(("succeeded", "failed")))
                .order_by(publication_run.c.id.desc())
                .limit(400)
            ).all()
        if not rows:
            return None
        full = next(
            (
                _aware(row.started_at)
                for row in rows
                if row.status == "succeeded"
                and row.started_at
                and _aware(row.started_at) >= since
                and row.scope == "full"
            ),
            None,
        )
        return rows[0].status, rows[0].inputs, full

    def record(self, run: int, rows: list[dict], previous: dict[str, dict]) -> None:
        """Each document's standing after this run, keeping when it first became public."""
        now = datetime.now(UTC)
        with self.engine.begin() as db:
            for row in rows:
                before = previous.get(row["document_id"]) or {}
                values = {
                    **row,
                    "details_since": (before.get("details_since") or now)
                    if row["details"] == "public"
                    else None,
                    "text_since": (before.get("text_since") or now) if row["text"] == "public" else None,
                    "run_id": run,
                    "updated_at": now,
                }
                done = db.execute(
                    update(publication_status)
                    .where(publication_status.c.document_id == row["document_id"])
                    .values(**values)
                )
                if not done.rowcount:
                    db.execute(insert(publication_status).values(**values))

    def appearances(self, run: int, outcomes: dict[str, tuple[int, str | None]]) -> None:
        """What this run made of each appearance it looked at, in place of what an earlier one had."""
        now = datetime.now(UTC)
        with self.engine.begin() as db:
            for occurrence_id, (revision, outcome) in sorted(outcomes.items()):
                values = {"revision": revision, "outcome": outcome, "run_id": run, "at": now}
                mine = appearance_outcome.c.occurrence_id == occurrence_id
                if not db.execute(update(appearance_outcome).where(mine).values(**values)).rowcount:
                    db.execute(insert(appearance_outcome).values(occurrence_id=occurrence_id, **values))


def record_withdrawals_on_failure(log, number, previous, store):
    """A later refusal cannot undo a committed withdrawal or leave its pill public.
    Only record proven losses, never infer success for a pending replacement."""
    corpus = store.load()
    public = {r.source_id for r in corpus.rights if rights_decision(r).metadata}
    versions = _public_reviewed_texts(corpus)
    readable = {v.id for v in versions}
    with_text = {v.source_id for v in versions}
    updates = []
    for status in previous.values():
        row = dict(status)
        evidence = row.get("publication_evidence") or {}
        supports = set(evidence.get("versions", {}))
        if row["details"] == "public" and row["work"] not in public:
            row.update(details="taken_down", approved_at=None, publication_evidence=None)
        if row["text"] == "public" and (
            row["work"] not in with_text or (supports and supports.isdisjoint(readable))
        ):
            row["text"] = "withdrawn"
            if row.get("publication_evidence"):
                row["publication_evidence"] = evidence | {"versions": {}}
        if row != status:
            row["reason"] = "Withdrawn before the publication run stopped. Check the failed run."
            updates.append(row)
    if updates:
        log.record(number, updates, previous)


def _reasons(skipped: dict, most: int | None = 50) -> dict:
    """Why each document was not published, for the run's report (the first `most`, or all when None)."""
    items = list(skipped.items()) if most is None else list(skipped.items())[:most]
    return {key: str(why)[:300] for key, why in items}


def _count(report: dict) -> dict:
    return {
        key: len(value) if isinstance(value, (list, dict, set)) else value for key, value in report.items()
    }


@dataclass
class Reading:
    """What one country's run needs to know of the approvals, read before anything is written, so a run
    that cannot read them changes nothing. It holds no text: those are built when they are published."""

    jurisdiction: str
    documents: dict[str, dict]  # document -> what the library says of it
    approved: list[Approved]
    waiting: set[str]
    texts: Texts  # what each document's approvals bind
    left: dict[str, str] = field(default_factory=dict)  # a document no longer here -> its work
    # A public work whose document was merged into another of this collection (ingestion.nicn.fold_copies;
    # DAT-01, D2 2026-12-06) -> the work it went into: taken down with the kept work naming it.
    merges: dict[str, str] = field(default_factory=dict)

    def work(self, document: str) -> str:
        return published_work_id(self.documents[document])

    def key(self, document: str) -> tuple[str, str]:
        return self.work(document), language_of(self.documents[document].get("language"))


def legacy_reassignment(act, previous, texts, library, review):
    """A moved legacy row cannot authorise a write at a guessed destination.
    Still apply explicit denials to its last public work."""
    old = (previous or {}).get(act["id"]) or {}
    if not legacy_record(old) or old["work"] == published_work_id(act):
        return False
    now = review.state(act)
    bound = read_approvals(texts, act | {"work": old["work"]}, now, library, review)
    if names_withheld(now):
        texts.confidential.add(old["work"])
    bound.hashes.clear()
    return True


def read_country(review, library, review_store, jurisdiction: str, ids: set[str], previous=None) -> Reading:
    texts = Texts()
    documents = {}
    for i in sorted(ids):
        act = library.act(i)
        if not legacy_reassignment(act, previous, texts, library, review):
            documents[i] = act
    approved, waiting = from_workbench(
        review, library, review_store, jurisdiction, only=set(documents), into=texts
    )
    return Reading(jurisdiction, documents, approved, waiting, texts)


def legacy_versions(corpus, jurisdiction, texts, previous):
    """Absence or a changed language is not a denial. Keep unmatched public versions
    visible and attributable to the unresolved row, never to a guessed approval."""
    unresolved = {
        i: previous[i] for i in unreconciled(previous, jurisdiction) if previous[i]["text"] == "public"
    }
    if not unresolved:
        return
    versions = {}
    for v in _public_reviewed_texts(corpus):
        versions.setdefault(v.source_id, []).append(v)
    by_doc = {b.document: b for group in texts.bound.values() for b in group}
    for doc, old in unresolved.items():
        bound = by_doc.get(doc)
        held = texts.legacy_versions[doc] = set()
        for v in versions.get(old["work"], []):
            if v.document_id and v.document_id != doc:
                continue
            if bound and not v.document_id:
                if bound.role != "main" and v.content_hash not in (bound.past or set()):
                    continue
                if v.language != bound.language:
                    # Identical translations can share a hash. Prefer a known owner
                    # in the original language over a speculative language change.
                    local = texts.bound.get((v.source_id, v.language), [])
                    if _owners(v, local) or v.content_hash not in (bound.past or set()) | bound.revoked:
                        continue
            held.add(v.id)
            if bound and (
                bound.why
                or v.content_hash in bound.revoked
                or legacy_denial(bound, TEXT_SUBSTANCE, v.content_hash)
                or (
                    any(d["decision"] == "revoked" for d in bound.decisions)
                    and _place(v)
                    != (bound.language, None if bound.role == "main" else bound.role, bound.component_key)
                )
            ):
                texts.unsupported.add(v.id)
            else:
                texts.preserve.add(v.id)


def account_for(corpus: Corpus, reading: Reading, previous: dict[str, dict], told=lambda works: {}) -> None:
    """Add to a country's reading what its documents alone cannot say. A text or a record a run published
    whose document is no longer looked at comes down; a record no run published has no status, and is left
    alone. A public record that still names someone now withheld comes down too (still_naming), approval or
    no approval, and whether or not what would replace it can be published: it returns without the name at a
    later run."""
    legacy_versions(corpus, reading.jurisdiction, reading.texts, previous)
    note_absent(corpus, reading.jurisdiction, reading.texts)
    account_for_log(reading, previous)
    for work in still_naming(corpus, reading.approved, told):
        reading.waiting.add(work)
        reading.texts.withheld.add(work)


def account_for_log(reading: Reading, previous: dict[str, dict]) -> None:
    """The part of account_for the publication log alone answers, with no catalogue read: documents that
    left or merged, and what the decisions since each document's publication say (settle_edits). A bounded
    run plans from it (S2 M7 step 3)."""
    works = {reading.work(i) for i in reading.documents}
    into = {
        merged: reading.work(document)
        for document, act in reading.documents.items()
        for merged in act.get("merged_ids") or ()
    }
    for document, status in previous.items():
        if (
            status["jurisdiction"] == reading.jurisdiction
            and document not in reading.documents
            and "public" in (status["details"], status["text"])
        ):
            reading.left[document] = status["work"]
            if legacy_record(status):
                continue
            if status["work"] not in works:
                if into.get(document) and into[document] != status["work"]:
                    reading.merges[status["work"]] = into[document]
                else:
                    reading.waiting.add(status["work"])
    settle_edits(reading.texts, previous, reading.waiting, {item.work for item in reading.approved})
    reading.approved = [a for a in reading.approved if a.work not in reading.texts.confidential]


def stood_under(status: dict | None) -> datetime | None:
    """The approval a run last found a document public under (publication_status.approved_at): the one it
    read, never when the run ended, so a decision recorded while a run finished is not taken for one it saw.
    None where no run found it so."""
    if not status or "public" not in (status.get("details"), status.get("text")):
        return None
    return _aware(status["approved_at"]) if status.get("approved_at") else None


def approval_identity(decision):
    """Detect an unrelated history reusing a document and revision number."""
    fields = (
        "content_sha256",
        "details_sha256",
        "text_sha256",
        "structure_sha256",
        "serialization_profile",
        "structure_rules",
        "decision",
    )
    mask = (decision.get("materials") or {}).get("withheld_wording")
    if decision.get("reading_choice"):
        fields += ("reading_choice",)
    cleared = (decision.get("materials") or {}).get("withheld_cleared")
    also = [cleared] if cleared else []
    return hashlib.sha256(
        json.dumps([mask, *[decision.get(k) for k in fields], *also], sort_keys=True).encode()
    ).hexdigest()


def after_publication(decision, proof):
    """The workbench orders decisions by revision. Older rows have only a timestamp."""
    if decision.get("revision") is not None and proof.get("revision") is not None:
        last = proof.get("answered_through", proof["revision"])
        return decision["revision"] > last or (
            decision["revision"] == last and decision["decision"] == "revoked"
        )
    when = decision.get("created_at")
    if not when:
        return decision["decision"] == "revoked"
    if not proof.get("at"):
        return True
    delta = _aware(when) - _aware(proof["at"])
    return delta.total_seconds() > 0 or (not delta and decision["decision"] == "revoked")


def record_proof(status):
    if not status or status.get("details") != "public":
        return {}
    if status.get("publication_evidence") is not None:
        return status["publication_evidence"].get("record") or {}
    when = stood_under(status)
    return {"at": when.isoformat()} if when else {}


def restrictions(decisions, proof):
    """Decisions after the last successful publication, shared with the workbench."""
    recent = [d for d in decisions if after_publication(d, proof)]
    masks = [m for d in recent if (m := (d.get("materials") or {}).get("withheld_wording"))]
    return (
        any(d["decision"] == "revoked" for d in recent),
        any(mask != proof.get("mask") for mask in masks),
        bool(masks or proof.get("mask")),
    )


RECORD_SUBSTANCE = ("details_sha256",)
TEXT_SUBSTANCE = ("text_sha256", "structure_sha256", "serialization_profile", "structure_rules")


def ordered_approvals(bound):
    revisions = list(bound.by_revision)
    return (
        bool(revisions)
        and revisions[0] == bound.revision
        and len(revisions) == len(bound.decisions)
        and all(type(r) is int and r > 0 for r in revisions)
        and all(a == b + 1 for a, b in zip(revisions, revisions[1:], strict=False))
    )


def same_approval(bound, was, fields):
    now = bound.by_revision[bound.revision]
    return (was.get("materials") or {}).get("withheld_wording") == bound.mask and all(
        was.get(k) and was[k] == now.get(k) for k in fields
    )


def legacy_denial(bound, fields, served_hash=None):
    """Without a baseline, a later approval can resolve a historical denial only
    if every possible earlier approval had the same substance."""
    if not any(d["decision"] == "revoked" for d in bound.decisions):
        return False
    if not ordered_approvals(bound):
        return True
    possible = [d for d in bound.decisions if d["decision"] == "approved"]
    if served_hash:
        # A denial of different words cannot describe this public version.
        # Keep missing hashes and all equal-word structures in contention.
        possible = [d for d in possible if not d.get("text_sha256") or d["text_sha256"] == served_hash]
    return (
        bound.decisions[0]["decision"] != "approved"
        or not possible
        or not all(same_approval(bound, d, fields) for d in possible)
    )


def answered(bound, prior, fields):
    """Whether the approval that covers the document as it stands approves exactly what `prior` published.

    A revocation followed by such an approval leaves nothing public that is not approved now, whether or
    not this run can publish. Anything else the revocation still takes down. Without numbered decisions
    or the hashes to compare, nothing is assumed."""
    if not bound.current or not ordered_approvals(bound):
        return False
    was = bound.by_revision.get(prior.get("revision"))
    now = bound.by_revision[bound.revision]
    if not was or was["decision"] != "approved" or now["decision"] != "approved":
        return False
    if prior["revision"] >= bound.revision:
        return False
    if fields == TEXT_SUBSTANCE and (
        prior.get("language") != bound.language
        or prior.get("role") != bound.role
        or prior.get("component_key") != bound.component_key
    ):
        return False
    if fields == RECORD_SUBSTANCE and bound.role != "main":
        return False
    return same_approval(bound, was, fields)


def revoked_since(bound, prior, fields):
    if not restrictions(bound.decisions, prior)[0]:
        return False
    return not answered(bound, prior, fields)


def confirmed_proof(bound, prior, fields):
    # An approval of the same edition can settle a denial even when no new text was written.
    # Preserve the original provenance and check the confirming decision on subsequent runs.
    if restrictions(bound.decisions, prior)[0] and answered(bound, prior, fields):
        return prior | {"answered_through": bound.revision, "answer_identity": bound.identity}
    return prior


def revoked_document(bound, proof):
    """Whether a revocation stands against everything this document has public.

    A revocation older than the newest thing published from the document was answered by the approval
    that published it, so an ordinary edit afterwards does not bring it back to life."""
    held = [(proof, RECORD_SUBSTANCE)] if proof else []
    held += [(prior, TEXT_SUBSTANCE) for prior in bound.previous_versions.values()]
    if not held:
        return restrictions(bound.decisions, proof)[0]
    return all(revoked_since(bound, prior, fields) for prior, fields in held)


def legacy_record(status):
    return (
        "public" in (status.get("details"), status.get("text")) and status.get("publication_evidence") is None
    )


def unreconciled(previous, jurisdiction=None):
    """The old run time and even approved_at can name an approval never served."""
    return sorted(
        doc
        for doc, status in previous.items()
        if (jurisdiction is None or status.get("jurisdiction") == jurisdiction) and legacy_record(status)
    )


EVIDENCE_WAITS = (
    "Published before approval evidence was kept. Check the public version and its document. "
    "If it was edited, approve it again to confirm it."
)


def settle_edits(texts: Texts, previous: dict[str, dict], waiting: set[str], approved: set[str]) -> None:
    """Evaluate the decisions since actual publication, including unpublished intermediate ones."""
    revoked_records = set()
    version_support = set()
    kept_records = set()
    for (work, language), documents in texts.bound.items():
        for bound in documents:
            old = previous.get(bound.document) or {}
            if old.get("work", work) != work:
                texts.mismatched.add(bound.document)
                old = {}
            if legacy_record(old):
                # No invented baseline. Until its current approval writes it (publish_statuses rows,
                # settled), only an explicit live denial acts on it.
                if bound.role == "main":
                    if bound.why == "revoked" or legacy_denial(bound, RECORD_SUBSTANCE):
                        revoked_records.add(work)
                    elif bound.current or bound.waits:
                        kept_records.add(work)
                    else:
                        waiting.discard(work)
                if bound.waits and bound.mask:
                    texts.confidential.add(work)
                    texts.withheld.add(work)
                continue
            evidence = old.get("publication_evidence")
            bound.previous_versions = (evidence or {}).get("versions", {})
            proof = record_proof(old)
            by_revision = bound.by_revision
            for prior in [proof, *bound.previous_versions.values()]:
                confirmation = prior.get("answered_through")
                if confirmation is not None and (
                    confirmation not in by_revision
                    or approval_identity(by_revision[confirmation]) != prior.get("answer_identity")
                ):
                    texts.mismatched.add(bound.document)
                rev = prior.get("revision")
                if (
                    rev is not None
                    and prior.get("identity")
                    and (rev not in by_revision or approval_identity(by_revision[rev]) != prior["identity"])
                ):
                    texts.mismatched.add(bound.document)
            _, unsafe, restricted = restrictions(bound.decisions, proof)
            revoked = revoked_document(bound, proof)
            if bound.waits and bound.mask:
                restricted = True
                unsafe |= proof.get("mask") != bound.mask
            if proof and revoked_since(bound, proof, RECORD_SUBSTANCE):
                revoked_records.add(work)
            elif proof and bound.role == "main" and not bound.why and (bound.current or bound.waits):
                # An unrelated new document has no standing until it actually publishes.
                kept_records.add(work)
            # Published with nothing withheld, and approved since with something withheld: what is public is
            # the old wording, whoever it names. It comes down, and returns as approved at a later run.
            unmasked = bool(proof) and bound.current and bound.mask and not proof.get("mask")
            if (unsafe and (bound.waits or (old.get("details") == "public" and not bound.mask))) or (
                unmasked and old.get("details") == "public"
            ):
                texts.confidential.add(work)
                texts.withheld.add(work)
                waiting.add(work)
            if bound.waits:
                if restricted:
                    texts.withheld.add(work)
                if revoked or (not proof and not bound.previous_versions) or work in texts.confidential:
                    bound.waits, bound.edited, bound.hashes = False, False, set()
                    if revoked:
                        bound.why = "revoked"
                    texts.edited.get(work, set()).discard(bound.document)
            for vid, prior in bound.previous_versions.items():
                if bound.why or revoked_since(bound, prior, TEXT_SUBSTANCE):
                    texts.unsupported.add(vid)
                elif bound.current or bound.waits:
                    version_support.add(vid)
                    if (
                        prior.get("language") != language
                        or prior.get("role", bound.role) != bound.role
                        or prior.get("component_key") != bound.component_key
                    ):
                        texts.moves[vid] = bound
    texts.unsupported.difference_update(version_support)
    texts.revoked_records.update(revoked_records - kept_records)
    if texts.withheld:
        for item in texts.approved:
            if item.work in texts.withheld:
                texts.skipped[item.document_id] = NAMES_WITHHELD
        texts.approved = [item for item in texts.approved if item.work not in texts.withheld]
    waiting.update(revoked_records - kept_records)
    for work in [work for work, holding in texts.edited.items() if not holding]:
        del texts.edited[work]
        texts.statuses.pop(work, None)
        if work not in approved:
            waiting.add(work)


def still_naming(corpus: Corpus, approved: list[Approved], told=lambda works: {}) -> set[str]:
    """The public records whose details now withhold a name that something public still gives: the record's
    title, citation, summary, reviewed details, official link or an alias, or what the change log still tells of it (``told``,
    changes.feed.Feed.told_of), its own events or another record's that name it. Such a record comes down in
    confidence, and that is what stops the log telling anything announced before (changes.feed)."""
    sources = {s.id: s for s in corpus.sources}
    public = {r.source_id for r in corpus.rights if r.metadata_public}
    found, unnamed = set(), {}
    for item in approved:
        if item.work not in public or item.work not in sources or not withholds(item.record):
            continue
        # A record that withholds is published without details: one that shows them was published before.
        if sources[item.work].details is not None:
            found.add(item.work)
        source = sources[item.work]
        said = f"summary:{hashlib.sha256((source.summary or '').encode()).hexdigest()}"
        if _untold(item, source.title, source.citation) or (source.summary and said not in item.cleared):
            found.add(item.work)  # a name its Details never gave (F02, V01)
        if names := no_longer_named(sources[item.work], item):
            unnamed[item.work] = names
    logged = told(set(unnamed))
    records = {item.work: item.record for item in approved}
    for work, names in unnamed.items():
        source = sources[work]
        cited = [c.value for c in corpus.citations if c.source_id == work]
        said = logged.get(work) or {"words": [], "links": []}
        if names_anyone(
            [
                source.title,
                source.citation,
                source.summary,
                *details_words(source.details),
                *cited,
                *said["words"],
            ],
            names,
            links=[str(source.canonical_url), *said["links"]],
            shown=parties_shown(records[work]),
        ):
            found.add(work)
    return found


def no_longer_named(source, item: Approved) -> list[str]:
    """The names withheld from a record, with those only its public details still give."""
    public = source.details.case_parties if source is not None and source.details is not None else ()
    return withheld_names(item.record, [*item.ever_named, *(p.name for p in public)])


def told_by(store):
    """What the public change log still tells of records (changes.feed.Feed.told_of), for account_for: a
    catalogue in PostgreSQL keeps one, a pilot's SQLite file none."""

    def told(works: set[str]) -> dict[str, dict[str, list[str]]]:
        if not works or store.engine.dialect.name != "postgresql":
            return {}
        from changes.feed import Feed

        with store.engine.connect() as conn:
            return Feed(conn, None, keyed=True).told_of(works)

    return told


NOT_CURRENT = "its approval is not current: approve it again"
EDIT_WAITS = "it was changed after its approval: what was public stays as it was until it is approved again"


def publish_country(
    reading: Reading,
    review,
    library,
    review_store,
    public_store,
    taken: dict,
    previous: dict[str, dict],
    *,
    unresolved_versions: dict[str, list[str]],
    series_versions: dict[str, set[str]],
    cap: int | None = 50,
):
    """One country's run, after its take-downs (`taken`): its details, then its texts, each under its
    decision; and where each of its documents stands afterwards, in words a reviewer reads. A record taken
    down, or with a text withdrawn in confidence, in this run is not touched again until a later one, so
    nothing names it beside a withdrawal that names nothing. Whatever the decisions allow, the summary
    names each public text the record page cannot show (too_large_texts)."""
    jurisdiction = reading.jurisdiction
    rows = {
        i: {
            "document_id": i,
            "work": reading.work(i),
            "jurisdiction": jurisdiction,
            "details": "waiting",
            "text": "waiting",
            "reason": "",
            "approved_at": None,
        }
        for i in reading.documents
    }
    drafts = {reading.work(i) for i in reading.documents if reading.texts.of(i).why == "draft"}
    for i, row in rows.items():
        if reading.work(i) in taken["taken_down"]:
            why = (
                "names are withheld in this case: its details return without them at a later run"
                if reading.work(i) in reading.texts.withheld
                else DRAFT_REFUSED
                if reading.work(i) in drafts
                else "its approval lapsed or was revoked"
            )
            row.update(details="taken_down", reason=why)

    written_records = set()
    text_snapshot = reading.texts

    def settled():
        """Only credit an approval that reached the corresponding public record or version."""
        corpus = public_store.load()
        rights = {r.source_id: r for r in corpus.rights}
        live = {}
        for version in corpus.versions:
            if (
                version.serialization_profile
                and rights_decision(rights.get(version.source_id), version).full_text
            ):
                live.setdefault((version.source_id, version.language), []).append(version)
        by_document = {b.document: b for docs in reading.texts.bound.values() for b in docs}
        by_text = {b.document: b for docs in text_snapshot.bound.values() for b in docs}
        served = {v.id for vs in live.values() for v in vs}
        for i, row in rows.items():
            bound = by_document.get(i, Bound(i))
            text = by_text.get(i, bound)
            old = previous.get(i) or {}
            actual = rights.get(row["work"])
            if row["details"] == "blocked" and actual and rights_decision(actual).metadata:
                row["details"] = "public"
            # A row from before publication evidence was kept takes its evidence from this run's own
            # writes under the current approval, never from the old run's clock (owner, 2026-12-18).
            legacy = legacy_record(old)
            proof = record_proof(old) if row["details"] == "public" and not legacy else {}
            if row["work"] in written_records:
                proof = bound.proof() if bound.record_candidate else {}
            elif proof:
                proof = confirmed_proof(bound, proof, RECORD_SUBSTANCE)
            versions = {
                vid: confirmed_proof(text, prior, TEXT_SUBSTANCE)
                for vid, prior in text.previous_versions.items()
                if vid in served and not text.why and not revoked_since(text, prior, TEXT_SUBSTANCE)
            }
            for v in live.get(reading.key(i), []):
                if not _owners(v, [text]) or text.why or v.content_hash in text.revoked:
                    continue
                if v.id in text_snapshot.verified.get(i, ()):
                    versions[v.id] = text.proof() | {
                        "language": v.language,
                        "role": v.component_role or "main",
                        "component_key": v.component_key,
                    }
            row["publication_evidence"] = {"record": proof, "versions": versions}
            row["approved_at"] = _aware(proof["at"]) if proof.get("at") else None
            if legacy:
                pending = (reading.texts.legacy_versions.get(i, set()) & served) - versions.keys()
                if pending:
                    unresolved_versions[i] = sorted(pending)
                if pending or (
                    row["details"] == "public"
                    and bound.role == "main"
                    and not proof
                    and bound.why != "revoked"
                ):
                    row["publication_evidence"] = None
                    row["approved_at"] = None
                    if pending or versions:
                        row["text"] = "public"
                    row["reason"] = EVIDENCE_WAITS
                    continue
            if bound.edited and row["details"] in ("public", "waiting"):
                row["reason"] = row["reason"] or (EDIT_WAITS if row["details"] == "public" else NOT_CURRENT)
            if versions:
                row["text"] = "public"
            elif row["text"] in ("waiting", "public") and old.get("text") in ("public", "withdrawn"):
                row.update(text="withdrawn", reason=row["reason"] or "its approval lapsed or was revoked")
        for document, work in reading.left.items():
            old = previous[document]
            record_live = legacy_record(old) and work in rights and rights_decision(rights[work]).metadata
            text_live = reading.texts.legacy_versions.get(document, set()) & served
            if text_live:
                unresolved_versions[document] = sorted(text_live)
            rows[document] = {
                "document_id": document,
                "work": work,
                "jurisdiction": jurisdiction,
                "details": "public" if record_live else "taken_down",
                "text": "public" if text_live else "withdrawn",
                "reason": EVIDENCE_WAITS if record_live else "its document is no longer in the collection",
                "approved_at": None,
                "publication_evidence": None,
            }
        return list(rows.values())

    def name_too_large(summary: dict, found: list[dict] | None = None) -> dict:
        """Say on the run, and beside each one's document, which public texts the record page cannot
        show: found by publishing the texts, or read from the catalogue where no text could be published."""
        if found is None:
            found = too_large_texts(public_store.load(), jurisdiction, reading.texts)
        summary["texts"]["too_large_for_record_page"] = len(found)
        summary["texts_too_large"] = _reasons({entry["text"]: entry["why"] for entry in found}, most=cap)
        for entry in found:
            row = rows.get(entry["document"])
            if row is not None and not row["reason"]:
                row["reason"] = f"{record_page.TOO_LARGE}: {entry['why']}"
        return summary

    done = {"taken_down": len(taken["taken_down"])}
    undone = {"withdrawn": len(taken["withdrawn"]), "superseded": len(taken["superseded"])}
    try:
        decision = current_decision(jurisdiction)
    except Refused as refused:
        if taken.get("replacing"):
            removed = withdraw_unreplaced(public_store, taken["replacing"])
            if removed:
                taken["records_public"].difference_update(removed)
                done["taken_down"] += len(removed)
                for row in rows.values():
                    if row["work"] in removed:
                        row.update(details="taken_down", reason=str(refused))
        for i, row in rows.items():
            if row["details"] == "taken_down":
                continue
            still = reading.work(i) in taken["records_public"]
            row.update(details="public" if still else "blocked", reason=str(refused))
            if row["text"] == "waiting" and not still:
                row["text"] = "blocked"
        blocked = {"blocked": str(refused), "records": done, "texts": undone}
        # A checked status is published under the catalogue decision like the rest of a record: without one
        # it waits, and the run says for which records, so nobody takes the public status for the checked one.
        waits = publish_statuses(
            _DryRunStore(public_store), reading.texts, untouched=set(taken["taken_down"])
        )
        if waits:
            blocked["statuses_waiting"] = waits if cap is None else waits[:cap]
        return name_too_large(blocked), settled()
    held_back = set(taken["taken_down"]) | set(taken["in_confidence"])
    approved = [item for item in reading.approved if item.work not in held_back]
    records = publish_records(public_store, jurisdiction, approved, taken.get("replacing", set()), decision)
    # Once this write succeeded, later failures cannot undo a valid replacement.
    if "replacing" in taken:
        taken["replacing"].clear()
    if records["taken_down"]:
        held_back.update(records["taken_down"])
        done["taken_down"] += len(records["taken_down"])
        for row in rows.values():
            if row["work"] in records["taken_down"]:
                row.update(details="taken_down", reason="its replacement could not be published")
    publish_statuses(public_store, reading.texts, untouched=held_back)
    public = set(records["published"]) | set(records["updated"])
    written_records.update(public)
    for i, row in rows.items():
        work = reading.work(i)
        if work in public:
            row["details"] = "public"
        elif work in records["skipped"] and work not in held_back:
            row.update(details="blocked", reason=records["skipped"][work])
        elif work in taken["in_confidence"] and work in taken["records_public"]:
            row["details"] = "public"
        elif work in reading.texts.edited and work in taken["records_public"]:
            row["details"] = "public"
        elif work in drafts and row["details"] != "taken_down":
            row.update(details="blocked", reason=DRAFT_REFUSED)
        elif work in reading.waiting and row["details"] != "taken_down":
            row["reason"] = NOT_CURRENT
    summary = {
        "decision_until": decision["expires_at"][:10],
        "records": _count(records) | done,
        "records_skipped": _reasons(records["skipped"], most=cap),
    }
    try:
        text_decision = current_text_decision(jurisdiction)
    except Refused as refused:
        for i, row in rows.items():
            if row["details"] != "public" or row["text"] != "waiting":
                continue
            if reading.documents[i].get("text_held"):
                row["text"] = "held"
            elif reading.texts.of(i).hashes and not reading.texts.of(i).edited:
                row.update(text="no_decision", reason=str(refused))
        summary["texts"] = {"blocked": str(refused)} | undone
        return name_too_large(summary), settled()
    # A country's texts are built here, and let go with it: they are the bulk of what a run could hold.
    texts = texts_from_workbench(
        review, library, review_store, jurisdiction, only=set(reading.documents), drafts=reading.texts.drafts
    )
    texts.preserve.update(reading.texts.preserve)
    texts.unsupported.update(reading.texts.unsupported)
    settle_edits(texts, previous, set(), set())
    texts.approved = [a for a in texts.approved if a.work not in held_back]
    text_snapshot = texts
    report = publish_texts(public_store, jurisdiction, texts, text_decision, series_versions=series_versions)
    published = {entry["document"] for entry in report["published"]} | set(report["unchanged"])
    for i, row in rows.items():
        if i in published:
            row["text"] = "public"
        elif i in report["skipped"]:
            why = report["skipped"][i]
            kind = (
                "held"
                if why.startswith("its text is held")
                else "not_covered"
                if "does not cover" in why
                else "blocked"
            )
            row["text"] = kind
            row["reason"] = row["reason"] or why
    summary["text_decision_until"] = text_decision["expires_at"][:10]
    summary["texts"] = _count(report)
    for key, count in undone.items():
        summary["texts"][key] += count
    summary["texts_skipped"] = _reasons(report["skipped"], most=cap)
    summary["texts_disagree"] = _reasons(report["files_disagree"], most=cap)
    return name_too_large(summary, report["too_large_for_record_page"]), settled()


def _activation_inputs(reading):
    """Commit to both decisions, approval history, applicable holds and reviewed metadata."""
    from operations.activation import digest

    def encode(value):
        if is_dataclass(value):
            return {f.name: encode(getattr(value, f.name)) for f in fields(value)}
        if hasattr(value, "model_dump"):
            return value.model_dump(mode="json")
        if isinstance(value, dict):
            return sorted((json.dumps(encode(k), sort_keys=True), encode(v)) for k, v in value.items())
        if isinstance(value, (tuple, list)):
            return [encode(x) for x in value]
        if isinstance(value, (set, frozenset)):
            return sorted(encode(x) for x in value)
        if isinstance(value, date):
            return value.isoformat()
        return value

    def decision(fn):
        try:
            return fn(reading.jurisdiction)
        except Refused:
            return None

    return digest(encode([reading, decision(current_decision), decision(current_text_decision)]))


class _DryRunStore:
    """In-memory view of a catalogue Store for `run --dry-run`: loads the live catalogue once, keeps
    simulated take-downs, record writes and text writes in memory so `texts` evaluates against the
    records `records` would publish, and never writes to the database."""

    def __init__(self, real):
        self.engine = real.engine
        self._real = real
        self._corpus: Corpus | None = None

    def load(self) -> Corpus:
        if self._corpus is None:
            self._corpus = self._real.load()
        return self._corpus.model_copy(deep=True)

    def save(self, corpus: Corpus, confidential=(), *, lift_privacy_block: bool = False) -> None:
        self._corpus = Corpus.model_validate(corpus.model_dump(mode="json"))
        self._corpus._loaded = corpus._loaded


class _Scoped:
    """A routine run's view of the catalogue: only the works its plan names, read with Store.load_works and
    saved as any corpus is (Store.save writes only rows changed and refuses a row changed since it was read,
    so a row outside the plan is never written). S2 M7 step 3, AR20."""

    def __init__(self, real, works):
        self.engine = real.engine
        self._real = real
        self.works = frozenset(works)

    def load(self) -> Corpus:
        return self._real.load_works(self.works)

    def save(self, corpus: Corpus, confidential=(), *, lift_privacy_block: bool = False) -> None:
        try:
            self._real.save(
                corpus,
                confidential=confidential,
                lift_privacy_block=lift_privacy_block,
                bounded=True,
                works=self.works,
            )
        except Conflict as conflict:
            conflict.bounded_run = True  # run() starts again from fresh evidence, once
            raise


def _inventory_of(store):
    """The store's inventory (api.store.Store.inventory), or None where it cannot read only some works."""
    if hasattr(store, "inventory") and hasattr(store, "load_works"):
        return store.inventory()
    return None


def _public_count(reading: Reading, inventory) -> int:
    """planned_take_downs' count of a country's public works, from the inventory: the works its documents
    and waiting name with a public record, and those with a public reviewed text it binds or no document
    accounts for (note_absent)."""
    works = {reading.work(i) for i in reading.documents} | reading.waiting
    records = {w for w in works if w in inventory.flagged}
    binding = reading.texts.binding()
    readable = {w for w, _language in inventory.reviewed}
    absent = {
        w
        for w, language in inventory.reviewed
        if inventory.places.get(w) == reading.jurisdiction and (w, language) not in binding
    }
    return len(records | (readable & ({key[0] for key in binding} | absent)))


# The code a run's outcome rests on: every Python file of these packages, and the schema's data files. A
# deploy that changes any of them makes the next run a full one (AG-M7S23-02: a list of chosen files missed
# the text builder). test_m7_bounded_findings checks every module a run loads is among them.
RULE_PACKAGES = (
    "accounts",
    "api",
    "changes",
    "exports",
    "ingestion",
    "operations",
    "retrieval",
    "rights",
    "schema",
    "workbench",
)
# A bounded run is a full one again when none has reconciled the whole catalogue for this long: whatever
# changed outside the log and the inventory's view (a direct edit of a catalogue row) is put right weekly.
FULL_EVERY = timedelta(days=7)
# A bounded run also reads a few works its plan leaves out, picked at random (C4): publishing them again
# must change nothing. One that changes was missed by the plan, so the next run reconciles everything.
CONTROL_WORKS = 3
CONTROL_LINKED = 25  # a pick brings in the works linked to it; one linked to more is not picked


def rule_files() -> list[str]:
    root = Path(__file__).resolve().parents[1]
    found = [
        path.relative_to(root).as_posix()
        for package in RULE_PACKAGES
        for path in (root / package).rglob("*.py")
        if "__pycache__" not in path.parts
    ]
    found += [path.relative_to(root).as_posix() for path in (root / "schema").rglob("*.json")]
    return sorted(found)


def _file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_inputs(countries, readings=(), series=None) -> str | None:
    """A digest of what a run's outcome rests on besides the approvals, the log and the catalogue: each
    country's catalogue and text decisions as they stand now (an expired one reads as its refusal), the
    work aliases, the code (rule_files), the approvers' names as the review database gives them (a record
    names its reviewer), and the series and publications the workbench has checked (series_export): a
    bounded run reads only the works its plan names, so a publication checked for any other record is
    copied by the full run this change calls for. A bounded run needs the same as the last run that succeeded
    (_bounded_scope); None when it cannot be read, and the run is then full."""
    root = Path(__file__).resolve().parents[1]

    def decision(fn, country):
        try:
            return fn(country)
        except Refused as refused:
            return {"refused": str(refused)}

    try:
        state = {
            "rules": {name: _file_digest(root / name) for name in rule_files()},
            "aliases": PUBLISHED_WORK_ALIASES,
            "approvers": sorted({item.approver for reading in readings for item in reading.approved}),
            "series": hashlib.sha256(json.dumps(series, sort_keys=True, default=str).encode()).hexdigest(),
            "decisions": {
                country: [decision(current_decision, country), decision(current_text_decision, country)]
                for country in sorted(countries)
            },
        }
    except (OSError, ValueError, KeyError):
        return None
    return hashlib.sha256(json.dumps(state, sort_keys=True, default=str).encode()).hexdigest()


def _carry_too_large(
    country: dict, previous: dict[str, dict], looked_at: set[str], jurisdiction: str, cap
) -> None:
    """A bounded run reads only the works its plan names. A public text it did not read keeps what the last
    run found of it, as its document's standing still says, and the run's report still names it."""
    prefix = f"{record_page.TOO_LARGE}: "
    carried = {}
    for document, row in previous.items():
        if document in looked_at or row.get("jurisdiction") != jurisdiction or row.get("text") != "public":
            continue
        if (reason := row.get("reason") or "").startswith(prefix):
            for proof in ((row.get("publication_evidence") or {}).get("versions") or {}).values():
                carried[f"{row['work']} ({proof.get('language')})"] = reason[len(prefix) :]
    if carried:
        texts = country.setdefault("texts", {})
        texts["too_large_for_record_page"] = texts.get("too_large_for_record_page", 0) + len(carried)
        country["texts_too_large"] = _reasons({**carried, **(country.get("texts_too_large") or {})}, most=cap)


def _controls(candidates, linked) -> frozenset[str]:
    """CONTROL_WORKS works at random among ``candidates``, each with the works linked to it: read together,
    as the plan reads linked works, so that a link never looks cut."""
    picked: set[str] = set()
    ids = sorted(candidates)
    for work in random.sample(ids, min(len(ids), 4 * CONTROL_WORKS)):
        together = {work} | linked({work})
        if len(together) <= CONTROL_LINKED and together <= candidates:
            picked |= together
            if len(picked) >= CONTROL_WORKS:
                break
    return frozenset(picked)


def _as_catalogued(corpus, works) -> dict[str, list]:
    """Each work's record, rights, texts, parts, citations and amendments as the catalogue holds them, to
    compare before and after one run."""
    found: dict[str, list] = {work: [] for work in works}
    owners = {"sources": ("id",), "amendments": ("source_id", "target_source_id")}
    for kind in ("sources", "rights", "versions", "structure", "citations", "amendments"):
        for row in getattr(corpus, kind):
            for name in owners.get(kind, ("source_id",)):
                if (work := getattr(row, name)) in found:
                    found[work].append((kind, row.id, row.model_dump_json()))
    return {work: sorted(rows) for work, rows in found.items()}


def _bounded_scope(readings, previous, store, last, inventory, told, inputs=None):
    """The works a routine run reads and writes, and each country's reading as account_for's log part
    leaves it (for the country-wide checks), or None and why the whole catalogue must be reconciled.
    Bounded only after a run that succeeded, with no document published before evidence was kept, and
    when no country's plan is unsure (operations.affected). Beside the plan, a work comes in whose
    catalogue state the inventory shows differs from what the log says the last run left (an operator's
    write, an expiry), and one with names withheld that the change log still names (still_naming)."""
    from operations import affected

    status, last_inputs, full_at = last or (None, None, None)
    if status != "succeeded":
        return None, "the last run did not succeed" if status else "no run has ended yet"
    if full_at is None:
        return None, f"no full reconciliation in the last {FULL_EVERY.days} days"
    if inputs is None or last_inputs != inputs:
        if last_inputs is None:
            return None, "the last run's inputs are unknown, or its control found a work its plan missed"
        return None, "the decisions or the rules changed since the last run"
    if unreconciled(previous):
        return None, "documents published before evidence was kept"
    held, merged = privacy_holds(store), merged_identities(store)
    now = datetime.now(UTC)
    expiring = {work for work, at in inventory.expires.items() if at <= now}
    probes = []
    for reading in readings:
        probe = copy.deepcopy(reading)
        account_for_log(probe, previous)
        probes.append(probe)
    # Every work a reviewed relation of any country names, by the work it names (catalogue_links, both
    # directions): a work published or changed brings in the works whose relations point at it (AR20's
    # inbound references; AG-M7S23-01).
    inbound: dict[str, set[str]] = {}
    for probe in probes:
        for item in probe.approved:
            for newer, older, _kind in _stated_links([item], None).values():
                inbound.setdefault(newer, set()).add(item.work)
                inbound.setdefault(older, set()).add(item.work)
    works = set()
    links = []
    for probe in probes:
        country = probe.jurisdiction
        also = []
        shown_texts = set()
        for row in previous.values():
            if row.get("jurisdiction") != country:
                continue
            work = row.get("work")
            if (row.get("details") == "public") != (work in inventory.records):
                also.append((work, "its record is not as the last run left it"))
            evidence = row.get("publication_evidence") or {}
            if row.get("text") == "public":
                # What the public projection serves now (an expiry, a privacy block, an operator's write).
                shown = {(work, p.get("language")) for p in (evidence.get("versions") or {}).values()}
                if not shown or not shown <= inventory.served:
                    also.append((work, "a text the last run left public is not served now"))
                shown_texts |= shown
        for work, language in inventory.reviewed | inventory.served:
            if inventory.places.get(work) == country and (work, language) not in shown_texts:
                also.append((work, "a public text the last run did not leave public"))
        unnamed = {
            item.work: names
            for item in probe.approved
            if (names := withheld_names(item.record, item.ever_named)) and item.work in inventory.flagged
        }
        logged = told(set(unnamed)) if unnamed else {}
        shown_parties = {i.work: parties_shown(i.record) for i in probe.approved if i.work in unnamed}
        for work, names in unnamed.items():
            said = logged.get(work) or {"words": [], "links": []}
            if names_anyone(said["words"], names, links=said["links"], shown=shown_parties[work]):
                also.append((work, "the change log still names someone now withheld"))
        # A text held in the collection, or no longer held, is said on its document (texts_from_workbench).
        for document, act in probe.documents.items():
            row = previous.get(document)
            if row is not None and bool(act.get("text_held")) != (row.get("text") == "held"):
                also.append((probe.work(document), "its text was held or released in the collection"))
        # A legal status is checked outside the approval (Approved.status): a public record whose status as
        # this run would publish it differs from the one it shows (set, changed or cleared; AG-M7S23-03).
        for item in probe.approved:
            if item.work not in inventory.flagged:
                continue
            would = published_status(item.record, item.status, withholds(item.record))
            shown = inventory.statuses.get(item.work) or {}
            if any(_as_stored(f, would.get(f)) != _plain(shown.get(f)) for f in STATUS_FIELDS):
                also.append((item.work, "its published legal status is not the one it has now"))
        # Links: one this country's approvals state between works the catalogue holds that is not stored and
        # checked, or one stored between two of its approved works that neither states any more.
        stated = _stated_links(probe.approved, inventory.classes)
        for link_id, (newer, older, _kind) in stated.items():
            _s, _t, verified, evidence = inventory.links.get(link_id) or (None, None, False, None)
            if not verified:
                also += [(work, "a link its approval states is not published") for work in (newer, older)]
            elif evidence != inventory.urls.get(newer):  # it cites its asserting work's official link
                also += [
                    (work, "a link cites an official link its work no longer has") for work in (newer, older)
                ]
        approved_works = {item.work for item in probe.approved}
        for link_id, (source, target, verified, _evidence) in inventory.links.items():
            if (
                link_id.startswith("link-")
                and verified
                and link_id not in stated
                and {source, target} <= approved_works
            ):
                also += [(work, "a published link no approval states") for work in (source, target)]
        approved = {}
        for item in probe.approved:
            approved.setdefault(item.work, []).append(item)

        def linked(found, approved=approved):
            targets = {
                PUBLISHED_WORK_ALIASES.get(r.target.work_uri, r.target.work_uri)
                for work in found
                for item in approved.get(work, ())
                for r in item.record.relations
            }
            pointing = {source for work in found for source in inbound.get(work, ())}
            return (store.linked(found) | targets | pointing) - {None, ""}

        found = affected.plan(
            probe, previous, held=held, merged=merged, expiring=expiring & approved_works, linked=linked,
            catalogue=inventory, also=also,
        )  # fmt: skip
        if found.full:
            return None, found.reasons.get("*", "the plan is unsure")
        works |= found.works
        links.append(linked)
    control = _controls(
        {w for w in inventory.records if inventory.places.get(w) in {p.jurisdiction for p in probes}} - works,
        lambda one: set().union(*(find(one) for find in links)),
    )
    return (frozenset(works), probes, control), None


def _plain(value):
    """A status field as stored and as built compared alike: a date or a link as its text, none as None."""
    return None if value is None else str(value)


_STATUS_ADAPTERS: dict = {}


def _as_stored(field: str, value):
    """A status field as a Source would store it (AG-M7S23F-02): a link normalised as HttpUrl does, text
    stripped as the models strip it, in its JSON form. A value no Source would take reads as itself, so it
    differs from what is stored and the work is planned: a full run would refuse it the same way."""
    if value is None:
        return None
    from pydantic import ConfigDict, TypeAdapter

    adapter = _STATUS_ADAPTERS.get(field)
    if adapter is None:
        annotation = Source.model_fields[field].annotation
        adapter = _STATUS_ADAPTERS[field] = TypeAdapter(
            annotation, config=ConfigDict(str_strip_whitespace=True)
        )
    try:
        return _plain(adapter.dump_python(adapter.validate_python(value), mode="json"))
    except ValueError:
        return _plain(value)


def run(review, library, review_store, public_store, log: "PublicationLog", **options) -> dict:
    """A publishing run (_run_once). A bounded run that meets a row another writer changed under its work
    locks (api.store.Conflict) is recorded as failed and started again from fresh evidence, once (AR20);
    after a failed run the next is a full one."""
    try:
        try:
            return _run_once(review, library, review_store, public_store, log, **options)
        except Conflict as conflict:
            if not getattr(conflict, "bounded_run", False) or options.get("dry_run"):
                raise
        return _run_once(review, library, review_store, public_store, log, **options)
    finally:
        if hasattr(log, "release"):
            log.release()  # however the run ended


def _run_once(
    review,
    library,
    review_store,
    public_store,
    log: "PublicationLog",
    *,
    activation_log=None,
    allow_take_downs=0,
    dry_run: bool = False,
    full: bool = False,
) -> dict:
    """A publishing run. Every approval is read first, and a read that fails or finds nothing to read stops
    the run with nothing changed. Then every country's take-downs, which no decision can stop and no later
    failure can undo, or only those someone recorded when the rest look wrong, which stops the run there;
    then every country with an approved document, its details then its texts; and each document's standing
    recorded for the workbench. With ``dry_run=True``, simulates the whole run in memory without writing to
    either database and reports uncapped skip lists. With ``full=True``, reconciles the whole catalogue
    instead of only the works the run's plan names (_bounded_scope). A failure is recorded and raised."""
    if dry_run:
        number, trigger, by = None, "dry_run", None
        target_store = _DryRunStore(public_store)
    else:
        number, trigger, by = log.start()
        target_store = public_store
    cap: int | None = None if dry_run else 50
    summary: dict = {"trigger": trigger, "requested_by": by, "countries": {}}
    pending_replacements = {}
    withdrawals_started = False
    try:
        named = review_store.approved_ids()
        documents = library.documents()
        listed = {d["id"]: d for d in documents if d["id"] in named and not d.get("part")}
        missing = named - {d["id"] for d in documents}
        if missing:  # what they published comes down, within refused_take_downs: said on the run either way
            summary["not_in_collection"] = sorted(missing) if cap is None else sorted(missing)[:cap]
        previous = log.statuses()
        protected = activation_log is not None and not dry_run
        told = told_by(target_store)
        # A routine run reads the catalogue's keys and public flags first (an inventory check, counted on the
        # run), then only the works its plan names (S2 M7 step 3, AR20). Dry runs, protected activation and
        # an explicit reconciliation (`full`) read the whole catalogue, as does a run the plan is unsure of.
        inventory = None if dry_run or protected or full else _inventory_of(target_store)
        corpus = None
        if inventory is None:
            corpus = target_store.load()
            public_works = {v.source_id for v in _public_reviewed_texts(corpus)}
            places = {s.id: s.jurisdiction_id for s in corpus.sources}
        else:
            summary["inventory"] = {"checks": 1, "rows": inventory.rows}
            public_works = {work for work, _language in inventory.reviewed}
            places = inventory.places
        public_before = [s for s in previous.values() if "public" in (s["details"], s["text"])]
        countries = {d.get("jurisdiction") for d in listed.values() if d.get("jurisdiction")}
        countries |= {places[work] for work in public_works} | {s["jurisdiction"] for s in public_before}
        readings = []
        frozen = {}
        unavailable = set()
        for country in sorted(countries):
            ids = {i for i, d in listed.items() if d.get("jurisdiction") == country}
            reading = read_country(review, library, review_store, country, ids, previous)
            if protected:
                try:
                    frozen[country] = _activation_inputs(reading)
                except Exception:
                    # A missing positive decision or unencodable manifest is not a veto
                    # over an already established denial. Report after all take-downs.
                    unavailable.add(country)
            readings.append(reading)
        series_checked = series_export(review_store, library)
        summary["inputs"] = rules_inputs = run_inputs(countries, readings, series_checked)
        scope, why = (None, "a dry run, protected activation or a full reconciliation")
        if inventory is not None:
            last = log.last_outcome(number)
            scope, why = _bounded_scope(readings, previous, target_store, last, inventory, told, rules_inputs)
        run_store, checked = target_store, readings
        if scope is None:
            summary["scope"] = {"bounded": False, "why": why}
            corpus = corpus if corpus is not None else target_store.load()
            for reading in readings:
                account_for(corpus, reading, previous, told)
            planned = {
                reading.jurisdiction: planned_take_downs(
                    corpus,
                    {reading.work(i) for i in reading.documents},
                    reading.waiting,
                    reading.texts,
                    frozenset(reading.merges),
                )
                for reading in readings
            }
        else:
            planned_works, checked, control = scope
            works = planned_works | control
            scope = (works, checked)
            summary["scope"] = {"bounded": True, "works": len(planned_works)}
            run_store = _Scoped(target_store, works)
            corpus = run_store.load()
            before_control = _as_catalogued(corpus, control)
            narrowed = {d: row for d, row in previous.items() if row.get("work") in works}
            readings, planned = [], {}
            for probe in checked:
                ids = {i for i in probe.documents if probe.work(i) in works}
                reading = read_country(review, library, review_store, probe.jurisdiction, ids, previous)
                account_for(corpus, reading, narrowed, told)
                inferred, _ = planned_take_downs(
                    corpus,
                    {reading.work(i) for i in reading.documents},
                    reading.waiting,
                    reading.texts,
                    frozenset(reading.merges),
                )
                # How many works are public in the country is read from the inventory, never the bounded set.
                planned[probe.jurisdiction] = (inferred, _public_count(probe, inventory))
                probe.texts.inferred = reading.texts.inferred
                probe.texts.withheld |= reading.texts.withheld
                readings.append(reading)
        if public_works and not previous and named and listed:
            # An unrelated review database can contain plausible approvals while
            # lacking every run that supplied the live catalogue.
            raise Refused(
                "Reviewed texts are public but this review database has no publication history. Reconcile the inputs before publishing."
            )
        legacy = unreconciled(previous)
        if legacy:
            summary["publication_evidence_missing"] = legacy
        total = sum(inferred for inferred, _ in planned.values())
        if not named and (public_works or public_before) and allow_take_downs < max(total, 1):
            raise Refused(
                "The review database names no approval, yet reviewed records or texts are public. "
                "Nothing was published or taken down. " + CHECK_FIRST.format(command="run", count=total)
            )
        if named and not listed and allow_take_downs < max(total, 1):
            raise Refused(
                f"The collection holds none of the {len(named)} documents the approvals name. "
                "Nothing was published or taken down. " + CHECK_FIRST.format(command="run", count=total)
            )
        stale = {r.jurisdiction: newly_out_of_date(r.texts, previous) for r in checked}
        refusals = [
            refusal
            for country, (inferred, public) in planned.items()
            if (
                refusal := refused_take_downs(
                    country, inferred, public, allow_take_downs, stale=stale[country]
                )
            )
        ]
        for reading in checked:  # the whole country's approvals, bounded run or not
            if reading.texts.invalid_preference:
                refusals.append("Reading preference history is incomplete.")
            if not dry_run and reading.texts.has_preferences():
                # The CLI supplies a URL. configure() below verifies the actual
                # PostgreSQL pair after the independent recorded withdrawals.
                if not protected:
                    refusals.append("Reading preferences require protected catalogue activation.")
            if reading.texts.mismatched:
                refusals.append(history_mismatch(reading.texts))
        # The catalogue is the bulk of what a run holds: each step below reads it for itself.
        del corpus
        taken, summary["take_downs"] = {}, {}
        try:
            fenced = review_store.publication_fenced()
        except Exception:
            # A missing grant or schema must block publication, never a known withdrawal.
            refusals.append("Could not verify the review database recovery state.")
            fenced = False
        if fenced:
            refusals.append(
                "The review database was restored. Reconcile revocations before resuming publication."
            )
        for reading in readings:
            replacing = set()
            if not refusals and not unavailable and reading.texts.revoked_records:
                try:
                    current_decision(reading.jurisdiction)
                except Refused:
                    pass  # Without a catalogue decision, the denial must run immediately.
                else:
                    replacing = (
                        reading.texts.revoked_records
                        & {a.work for a in reading.approved}
                        - reading.texts.withheld
                        - reading.texts.confidential
                    )
            pending_replacements[reading.jurisdiction] = replacing
            withdrawals_started = True
            done = take_down(
                run_store,
                reading.jurisdiction,
                reading.waiting - replacing,
                reading.texts,
                recorded_only=bool(refusals),
                merges=reading.merges,
            )
            done["replacing"] = replacing.copy() if protected else replacing
            taken[reading.jurisdiction] = done
            summary["take_downs"][reading.jurisdiction] = {
                key: len(done[key])
                for key in ("taken_down", "merged", "withdrawn", "superseded", "unbound_hashes")
            }
        # Which series each record was published in (operations.series; M11b-02). Its safety part comes
        # with the take-downs: no refusal below stops it, and a failure of it fails the run.
        series_step = series_step_for(
            series_checked, target_store, readings, library, scope=None if scope is None else scope[0]
        )
        if not dry_run:
            series_step.safety(target_store.engine)
        if unavailable:
            refusals.append("Activation evidence unavailable for " + ", ".join(sorted(unavailable)))
        if refusals:
            raise Refused(" ".join(refusals))
        rows: list[dict] = []
        if not dry_run:
            from operations.activation_postgres import configure

            activation_log = configure(target_store.engine, activation_log)
        if protected:
            from operations import legal_changes
            from operations.activation import activate_batch, catalogue_revision, digest

            summary["activations"] = {}
            with target_store.engine.connect() as db:
                expected = catalogue_revision(db)

            def related_inputs():
                heads = legal_changes.reviewed(review_store.legal_event_revisions())
                names = review_store.names({h["author"] for h in heads.values()}) if heads else {}
                held = privacy_holds(target_store) | {w for r in readings for w in r.texts.withheld}
                decisions = review_store.inclusion_decisions(heads) if heads else []
                return heads, names, held, decisions

            def fingerprint(heads, names, held, decisions, register=None):
                return digest(
                    [
                        frozen,
                        json.dumps(
                            [
                                heads,
                                names,
                                sorted(held),
                                PUBLISHED_WORK_ALIASES,
                                decisions,
                                series_step.export if register is None else register,
                            ],
                            sort_keys=True,
                            default=str,
                        ),
                    ]
                )

            heads, names, held, decisions = related_inputs()
            inputs = fingerprint(heads, names, held, decisions)

        # Events may join works in different countries. Stage all positive
        # selections together, after the independently committed restrictions.
        staged = _DryRunStore(target_store) if protected else run_store
        unresolved_versions = {}
        if not protected and not dry_run:
            target_store.before_changes = series_step.copy
        for reading in readings:
            summary["countries"][reading.jurisdiction], found = publish_country(
                reading,
                review,
                library,
                review_store,
                staged,
                taken[reading.jurisdiction],
                previous,
                unresolved_versions=unresolved_versions,
                series_versions=series_step.texts,
                cap=cap,
            )
            # The final copy (and protected activation) can also use an earlier
            # publication that still stands through a pending edit.
            for row in found:
                proof = row.get("publication_evidence") or {}
                series_step.texts[row["document_id"]] = set(proof.get("versions", ()))
            if not protected:
                pending_replacements.pop(reading.jurisdiction)
            if scope is not None:
                looked_at = {row["document_id"] for row in found}
                _carry_too_large(
                    summary["countries"][reading.jurisdiction], previous, looked_at, reading.jurisdiction, cap
                )
            rows += found
        if protected:
            rechecked = None

            def recheck():
                nonlocal rechecked
                if review_store.publication_fenced():
                    raise Refused("Review recovery started during activation")
                try:
                    for country in sorted(frozen):
                        ids = {i for i, d in listed.items() if d.get("jurisdiction") == country}
                        current = read_country(review, library, review_store, country, ids, previous)
                        if _activation_inputs(current) != frozen[country]:
                            raise Refused("Approval, hold or decision changed during activation")
                    current_related = related_inputs()
                finally:
                    # Read withdrawals last, even if a country check already vetoed activation.
                    rechecked = series_export(review_store, library)
                if fingerprint(*current_related, register=rechecked) != inputs:
                    raise Refused("Reviewed events or privacy restrictions changed during activation")

            def related(connection):
                answers = inclusion_answers(
                    heads, decisions, {**previous, **_by_document(rows)}, staged.load()
                )
                result = legal_changes.publish(
                    target_store.engine, heads, names, PUBLISHED_WORK_ALIASES, held, connection=connection,
                    answers=answers,
                )  # fmt: skip
                if "changes_table" in result:
                    raise Refused("Cannot publish without the legal changes table")
                summary["legal_changes"] = result

            jurisdictions = sorted(frozen)
            try:
                operation, receipt, replayed = activate_batch(
                    target_store.engine,
                    activation_log,
                    country=jurisdictions,
                    works=[row["work"] for row in rows],
                    inputs=inputs,
                    expected=expected,
                    projected=staged.load(),
                    recheck=recheck,
                    related=related,
                    rows=rows,
                    before_changes=series_step.copy,
                )
            except Exception:
                # A refusal rolls back the positive copy and releases the catalogue lock.
                # Commit any withdrawal we observed separately, also on a refused replay.
                if rechecked is not None:
                    series_step.withdrawn_since(rechecked, target_store.engine)
                raise
            if replayed:
                summary["legal_changes"] = {"replayed": True}
            for country in jurisdictions:
                works = {digest(row["work"]) for row in rows if row["jurisdiction"] == country}
                owned = {k: v for k, v in receipt.get("works", {}).items() if k in works}
                summary["activations"][country] = {
                    "operation": operation,
                    "events": sum(len(v["events"]) for v in owned.values()),
                    "works": owned,
                    "revision": receipt["revision"],
                    "replayed": replayed,
                }
            pending_replacements.clear()
        # After the run: the documents still without evidence, each waiting for a person.
        summary.pop("publication_evidence_missing", None)
        if waiting_for_evidence := sorted(row["document_id"] for row in rows if legacy_record(row)):
            summary["publication_evidence_missing"] = waiting_for_evidence
            if unresolved_versions:
                summary["publication_versions_to_check"] = unresolved_versions
        if not protected:
            target_store.before_changes = None
            if not dry_run:
                series_step.withdrawn_since(series_export(review_store), target_store.engine)
            series_step.finish(target_store.engine, dry_run=dry_run)
        summary["series"] = series_step.window(target_store.engine)
        if not protected:
            versions = None
            if scope is not None:  # the inventory's, and what this run added
                after = run_store.load().versions
                versions = inventory.versions | {v.id: (v.source_id, v.content_hash) for v in after}
            summary["legal_changes"] = publish_legal_changes(
                review_store, run_store, [*readings, *checked] if scope else readings, dry_run=dry_run,
                statuses={**previous, **_by_document(rows)}, versions=versions,
            )  # fmt: skip
        if scope is not None:
            now_held = _as_catalogued(run_store.load(), control)
            standing = {
                row["work"]
                for row in rows
                if row["work"] in control
                and any(
                    row[k] != (previous.get(row["document_id"]) or {}).get(k) for k in ("details", "text")
                )
            }
            missed = sorted({w for w in control if now_held[w] != before_control[w]} | standing)
            summary["control"] = {"works": sorted(control), "changed": missed}
            if missed:  # with no inputs recorded, the next run is a full one
                summary["inputs"] = None
        if not dry_run:
            log.record(number, rows, previous)
            log.appearances(number, series_step.outcomes)
    except Exception as error:
        target_store.before_changes = None
        if not dry_run:
            try:
                # A refused or interrupted positive pass cannot veto a recorded denial.
                if any(pending_replacements.values()):
                    withdraw_unreplaced(target_store, set().union(*pending_replacements.values()))
                if withdrawals_started:
                    try:
                        record_withdrawals_on_failure(log, number, previous, target_store)
                    except Exception:
                        summary["withdrawal_status_unconfirmed"] = True
            finally:
                log.finish(number, "failed", summary, f"{type(error).__name__}: {error}"[:2000])
        raise
    if dry_run:
        return {"run": None, "dry_run": True, **summary}
    log.finish(number, "succeeded", summary)
    return {"run": number, **summary}


def series_export(review_store, library=None) -> dict:
    """What the workbench has checked of series and publications (workbench.series.export). A read that
    fails stops the run: a withdrawal in confidence it could not read would stay shown, so nothing is
    published on a guess (KW-SR-03, W03; design 3.1)."""
    from workbench import series as register

    try:
        current = register.export(review_store)
        if library is None:
            return current
        # Recheck old as well as new evidence against the collection. Bind the
        # bounds to the run inputs and to the protected activation's second read.
        pages = {}
        appearances = []
        for item in current["appearances"]:
            evidence = item["evidence"]
            if not evidence.get("url"):
                document = evidence.get("document")
                if document not in pages:
                    pages[document] = register.document_pages(library, document)
                item = item | {"page_count": pages[document]}
            appearances.append(item)
        return current | {"appearances": appearances}
    except Exception as error:
        raise Refused(
            f"The series register could not be read ({type(error).__name__}): nothing is published until it"
            " can be, since a publication withdrawn in confidence could not be hidden"
        ) from error


def series_step_for(export, target_store, readings, library=None, scope=None):
    """This run's series step (operations.series.Step) over what series_export read. The records that
    show no publication are those held for privacy, with names withheld, or being withdrawn for a reason
    that is not told. In a bounded run the readings name only the works of its plan: a publication of
    any other record stays as it is (operations.series._eligible)."""
    from operations.series import Step
    from operations.series import host as series_host

    held = dict.fromkeys(privacy_holds(target_store) | privacy_blocked(target_store), "privacy_hold")
    for reading in readings:
        held |= dict.fromkeys(reading.texts.confidential, "privacy_hold")
        held |= dict.fromkeys(reading.texts.withheld, "names_withheld")
    return Step(
        export,
        approved={a.work: a.record for r in readings for a in r.approved},
        aliases=PUBLISHED_WORK_ALIASES,
        merges={old: kept for r in readings for old, kept in r.merges.items()},
        held=held,
        mirrors={
            series_host(manifest.get("retrieval_mirror"))
            for manifest, _ in getattr(library, "collections", ())
        },
        scope=scope,
        # The initial readings deliberately contain no built texts. The text pass
        # supplies exact verified version IDs before each save, one country at a time.
        texts={
            bound.document: set()
            for r in readings
            for group in r.texts.bound.values()
            for bound in group
            if bound.why
        },
    )


def _by_document(rows: list[dict]) -> dict[str, dict]:
    return {row["document_id"]: row for row in rows}


def inclusion_answers(heads: dict, decisions: list[dict], statuses: dict[str, dict], corpus) -> dict:
    """Each reviewed event's reviewed "in this text?" answers, by the published versions each answered
    document served under its approval (publication_status.publication_evidence) with the words answered
    for (S1 Q04.2; workbench.inclusion). A document without evidence of what it served answers for none."""
    from workbench import inclusion

    served = {
        document: set(((row or {}).get("publication_evidence") or {}).get("versions") or {})
        for document, row in statuses.items()
    }
    # Each version's work and hash: from the catalogue, or a bounded run's inventory (api.store.Inventory).
    versions = (
        corpus if isinstance(corpus, dict) else {v.id: (v.source_id, v.content_hash) for v in corpus.versions}
    )
    affected = {
        event_id: PUBLISHED_WORK_ALIASES.get(work, work)
        for event_id, head in heads.items()
        if (work := head["event"].get("affected_work"))
    }
    return inclusion.by_version(inclusion.reviewed(heads, decisions), served, versions, affected)


def publish_legal_changes(
    review_store,
    target_store,
    readings,
    *,
    dry_run: bool = False,
    statuses: dict[str, dict] | None = None,
    versions: dict | None = None,
) -> dict:
    """The reviewed legal events and changes, after the records and texts they belong to
    (operations.legal_changes; legal-status plan, Phase 2B). It never stops the run: an events table it
    cannot read (a missing grant) leaves what is published as it is, and any other failure is reported.
    ``statuses``: each document's standing after the run, for what its answers are published for.
    ``versions``: each version's work and hash, where a bounded run read them from its inventory."""
    from operations import legal_changes

    try:
        heads = legal_changes.reviewed(review_store.legal_event_revisions())
        decisions = review_store.inclusion_decisions(heads) if heads else []
    except Exception as error:  # noqa: BLE001 - the run goes on; what is published stays
        print(
            f"Legal events not read ({type(error).__name__}): published events and changes are left as they are"
        )
        return {"not_read": type(error).__name__}
    try:
        names = review_store.names({h["author"] for h in heads.values()}) if heads else {}
        held = privacy_holds(target_store) | {w for r in readings for w in r.texts.withheld}
        answers = (
            inclusion_answers(heads, decisions, statuses or {}, versions or target_store.load())
            if heads
            else {}
        )
        return legal_changes.publish(
            target_store.engine, heads, names, PUBLISHED_WORK_ALIASES, held, dry_run=dry_run, answers=answers
        )
    except Exception as error:  # noqa: BLE001 - reported on the run; records and texts are published
        print(f"Legal events and changes not published ({type(error).__name__}: {error})"[:500])
        return {"failed": f"{type(error).__name__}: {error}"[:500]}


def _kept(words: str | None) -> str | None:
    """A node's label or heading as a stored node keeps it: the schema's models strip a string's spaces
    (schema.models.Model), and nothing left is no label. Compared unstripped, a label built as "oath " never
    matched the "oath" read back, and every run published another copy of the same text: by 10 December 2026
    the Nigeria Tax Act 2025 had 18 and the Constitution 19, and the page opened an old one."""
    return (words or "").strip() or None


def _place(version: SourceVersion) -> tuple:
    role = version.component_role
    return version.language, None if role == "main" else role, version.component_key or None


def _unreplaced(versions: list[SourceVersion], among: list[SourceVersion]) -> list[SourceVersion]:
    replaced = {v.prior_version_id for v in among if v.prior_version_id}
    return [v for v in versions if v.id not in replaced]


def _served(versions: list[SourceVersion], among: list[SourceVersion] | None = None) -> SourceVersion | None:
    """The one of `versions` that the record page opens (api.reader.reader_text), all the texts it chooses
    from being `among`: the latest not replaced by another. A new text replaces that one, so the texts stay
    one line. Copies of one reading share its retrieval time and could share an approval time, and naming any
    of them left several unreplaced."""
    return max(_unreplaced(versions, among or versions) or versions, key=reader.age, default=None)


class Line:
    """The versions of one approved text: those with its words and those its documents had before, but none
    that another document's approval binds now in the same place, which is a text of its own.

    Publishing asks one question of it: which would readers open once this run's take-downs are made? If
    that is the approved text, nothing is done. If not, a version is stored only when it would be the one
    opened. So the next run, asking the same question, always finds nothing to do: no difference between
    what is approved and what is stored can make runs add copies for ever (as from 1 to 11 December 2026)."""

    def __init__(self, work: list[SourceVersion], texts: Texts, items: list[ApprovedText], stored: dict):
        first = items[0]
        self.work, self.place, self.sha = work, first.place, first.text.text_sha256
        self.same = lambda version: _published(items, version, stored)
        self.texts = Texts(
            approved=[item for item in texts.approved if item.work == first.work],
            bound={key: documents for key, documents in texts.bound.items() if key[0] == first.work},
            withheld=texts.withheld & {first.work},
        )
        places = {item.document_id: item.place for item in self.texts.approved}
        bound = [d for documents in self.texts.binding().values() for d in documents]
        here = [d for d in bound if places.get(d.document, self.place) == self.place]
        self.bound = {sha for document in bound for sha in document.hashes} | {self.sha}
        self.others = {sha for document in here for sha in document.hashes} - {self.sha}
        # None where a document's approvals were not read: it answers for every text of its language.
        pasts = [item.past for item in items]
        self.past = None if None in pasts else set().union(*pasts)
        # What the documents approved in this place have, or had. Anything else read here is no one's: the
        # words of an annex that the main text once had, or the history of a main text since made an annex.
        pasts = [d.past for d in here if d.hashes] + [
            item.past for item in self.texts.approved if item.place == self.place
        ]
        theirs = set().union(*(past or () for past in pasts)) | self.others | {self.sha}
        self.known = theirs | (set() if None not in pasts else {v.content_hash for v in work} - self.bound)

    def _stray(self, version: SourceVersion) -> bool:
        return bool(version.serialization_profile) and version.content_hash not in self.known

    def _mine(self, versions: list[SourceVersion]) -> list[SourceVersion]:
        return [
            v
            for v in versions
            if _place(v) == self.place
            and (
                v.content_hash == self.sha
                or ((self.past is None or v.content_hash in self.past) and v.content_hash not in self.others)
            )
        ]

    def _public(self, record: RightsRecord, new: Sequence[SourceVersion] = ()) -> list[SourceVersion]:
        """This place's versions that are public after this run, with `new` stored."""
        versions = [*self.work, *new]
        # Planning simulates by hash: every version it looks at with a granted hash is named on the copy it
        # plans with, so decide answers as the hash rule would; the record written names only what served.
        hashes = set(record.approved_content_hashes)
        record = record.model_copy(
            update={"approved_versions": sorted({v.id for v in versions if v.content_hash in hashes})}
        )
        after = SimpleNamespace(versions=versions, rights=[record])
        take_down_texts(after, self.texts)
        hashes = set(after.rights[0].approved_content_hashes)
        public = [
            v for v in after.versions if v.content_hash in hashes and v.verification_status == "verified"
        ]
        return [v for v in public if _place(v) == self.place]

    def opened(self, record: RightsRecord) -> SourceVersion | None:
        """The version readers open after this run."""
        among = self._public(record)
        first = _served(among)
        if first is not None and self._stray(first):
            return first
        return _served(self._mine(among), among)

    def ahead_of(self, new: list[SourceVersion], record: RightsRecord) -> list[SourceVersion]:
        """The versions readers could open rather than `new` (one text), but for those that say the same as
        it. One that only its ID puts behind counts: IDs are minted by chance."""
        among = self._public(record, new)
        ours = {v.id for v in new}
        theirs = {v.id for v in self._mine(among)} | {v.id for v in among if self._stray(v)}
        age = reader.age(new[0])[:-1]
        rivals = [v for v in _unreplaced(among, among) if v.id in theirs - ours and not self.same(v)]
        return sorted((v for v in rivals if reader.age(v)[:-1] >= age), key=reader.age, reverse=True)

    def next_versions(self, item, source, record, linked: bool) -> list[tuple] | None:
        """The text as a new version, with its nodes: in place of the one its documents had last, or else of
        the one readers open. A version names one that it replaces: where several earlier texts would each be
        opened before it, it is stored once in place of each. Copies of one text count as one
        (api.catalogue._latest_readings), and a law approved is never kept back for the history it has.
        None when it would not be stored as it was approved."""
        version, nodes = version_from(item, source, None)
        if not _as_approved(item, version, nodes):
            return None
        if item.reading_rank:
            # A choice is never a derivation. Even a single parent needs an
            # explicit signed comparison with a prior approval of this file.
            if item.parent:
                proof = item.parent
                parent = next((v for v in self.work if v.id == proof["version"]), None)
                approval = self.texts.of(item.document_id).by_revision.get(proof["revision"]) or {}
                if (
                    not parent
                    or _place(parent) != item.place
                    or parent.source_id != item.work
                    or parent.content_hash != proof["wording"]
                    or approval.get("decision") != "approved"
                    or (approval.get("reading_choice") or {}).get("reading") != proof["reading"]
                    or approval.get("text_sha256") != parent.content_hash
                ):
                    raise Refused("The stated predecessor cannot be verified.")
                version = version.model_copy(update={"prior_version_id": parent.id})
            return [(version, nodes)]
        for prior in [_served(self._mine(self.work)), self.opened(record)] if linked else [None]:
            first = version.model_copy(update={"prior_version_id": prior.id if prior else None})
            if not self.ahead_of([first], record):
                break
        made = [(first, nodes)]
        replaced = set()
        while ahead := self.ahead_of([v for v, _ in made], record):
            if ahead[0].id in replaced or len(replaced) >= len(self.work):
                raise Refused(
                    f"Reader selection cannot advance for {source.id}. Check the competing readings."
                )
            replaced.add(ahead[0].id)
            another, rows = version_from(item, source, ahead[0])
            made.append((another, rows))
        return made


SETTLEMENT_LIMIT = 10


def _settle(before, texts, groups, source, record, decision, linked: bool, stored: dict) -> tuple:
    """A work's approved texts (`groups`), each made the one readers open in its place: its rights record, the
    versions to store with their nodes (by group, with the document they are from), and the groups held.

    A version for one text can take down or replace what another was settled on (both were read from one
    file, or had the same words before), so each is asked again until none changes. A version this run
    proposed and no longer needs is never stored."""
    made: dict[tuple, tuple] = {}
    for _ in range(SETTLEMENT_LIMIT):
        changed, held = False, set()
        for key, items in groups.items():
            others = [v for other, (_item, new) in made.items() if other != key for v, _nodes in new]
            line = Line([*before, *others], texts, items, stored)
            theirs = text_rights(record, decision, [*record.approved_content_hashes, key[-1]])
            # Planning asks what this approval would open, by hash (Line._public reads hashes, never
            # decide); only the versions it actually served are then named on the record
            # (_granted_versions), and the record written is checked against them.
            theirs = theirs.model_copy(update={"approved_versions": []})
            opened = line.opened(theirs)
            if any(i.reading_rank for i in items):
                # Preferences order independent alternatives without replacing another file.
                if any(line.same(v) for v in before):
                    changed |= made.pop(key, None) is not None
                elif key not in made:
                    chosen = _file_to_publish(items, opened)
                    new = line.next_versions(chosen, source, theirs, linked)
                    if new is None:
                        held.add(key)
                        continue
                    made[key], changed = (chosen, new), True
            elif line.same(opened):
                changed |= made.pop(key, None) is not None
            elif key not in made or line.ahead_of([v for v, _nodes in made[key][1]], theirs):
                changed |= made.pop(key, None) is not None
                chosen = _file_to_publish(items, opened)
                new = line.next_versions(chosen, source, theirs, linked)
                if new is None:
                    held.add(key)
                    continue
                made[key], changed = (chosen, new), True
            record = theirs
        if not changed:
            return record, made, held
    raise Refused(
        f"Reader selection did not stabilise after {SETTLEMENT_LIMIT} passes for {source.id}. Retry after checking the approved alternatives."
    )


# What a version says of its text that an approval gives, beside its words and structure.
TOLD = (
    "raw_hash",
    "content_hash",
    "serialization_profile",
    "effective_from",
    "component_role",
    "component_key",
    "component_order",
    "component_title",
    "component_pages",
    "component_status_override",
    "component_status_note",
)


def _as_approved(item: ApprovedText, version: SourceVersion, nodes: list) -> bool:
    if item.reading_rank:
        url = item.official_copy_url or (None if item.from_mirror else item.provenance.get("url"))
        if (url and str(version.canonical_url) != url) or version.retrieved_at != datetime.fromisoformat(
            item.provenance["retrieved_at"]
        ):
            return False
    given = {
        "raw_hash": item.provenance["sha256"],
        "content_hash": item.text.text_sha256,
        "serialization_profile": item.text.profile_id,
    }
    return all(
        (_kept(value) if isinstance(value, str) else value) == getattr(version, name)
        for name in TOLD
        for value in [given[name] if name in given else getattr(item, name)]
    ) and _structure_of(nodes) == _canonical_nodes(item.text)


def _newest_first(items: list[ApprovedText]) -> list[ApprovedText]:
    return sorted(
        items, key=lambda item: (item.reading_rank, item.approved_at, item.document_id), reverse=True
    )


def _reading(item: ApprovedText) -> tuple:
    """How a file reads its text, but for the pages: each file has its own."""
    told = [
        getattr(item, name) for name in TOLD if name.startswith("component_") and name != "component_pages"
    ]
    rows = [(*row[:PAGES], *row[PAGES + 2 :]) for row in _canonical_nodes(item.text)]
    return item.text.profile_id, told, rows


def _current(items: list[ApprovedText]) -> list[ApprovedText]:
    """The files of one text that may be the one published: those that read it as the one approved last does,
    and of each file its latest reading. An approval is a person's word on what they saw, so the latest
    decides, as it does between two approvals of one document. Nothing is held for files that disagree."""
    newest = _newest_first(items)
    wanted, seen, current = _reading(newest[0]), set(), []
    for item in newest:
        if item.provenance["sha256"] not in seen and (item is newest[0] or _reading(item) == wanted):
            current.append(item)
        seen.add(item.provenance["sha256"])
    return current


def _published(items: list[ApprovedText], opened: SourceVersion | None, stored: dict) -> bool:
    return opened is not None and any(
        _as_approved(item, opened, stored.get(opened.id, [])) for item in _current(items)
    )


def _file_to_publish(items: list[ApprovedText], opened: SourceVersion | None) -> ApprovedText:
    """Of the files that may be published, the one whose earlier reading is open now, else the latest."""
    current = _current(items)
    return next((i for i in current if opened and i.provenance["sha256"] == opened.raw_hash), current[0])


def _disagreeing(items: list[ApprovedText]) -> dict[str, str]:
    """The files whose reading of the text is not the one published, for the run's report."""
    if len(items) == 1:
        return {}
    newest = _newest_first(items)[0]
    wanted = _reading(newest)
    return {
        item.document_id: FILES_DISAGREE.format(chosen=newest.document_id)
        for item in items
        if _reading(item) != wanted
    }


PAGES = 9  # where a row of _canonical_nodes has the part's first page, and then its last


def _canonical_nodes(text) -> list[tuple]:
    """The structure a text would be stored with (version_from), by locator: all an approval binds of it but
    an opinion's judge, which no stored node holds."""
    nodes = text.structure.nodes
    locators = {n.locator for n in nodes}
    return sorted(
        (
            (
                n.locator,
                n.kind,
                _kept(n.label),
                _kept(n.heading),
                n.start,
                n.end,
                n.cell_states or None,
                n.parent.locator if n.parent else None,
                n.order,
                n.page_start,
                n.page_end,
                n.target if n.target in locators else None,  # one naming no part is stored as none
            )
            for n in nodes
        ),
        key=lambda row: row[0],  # no two parts share a locator
    )


def _structure_of(rows: list[StructureNode]) -> list[tuple]:
    """A stored version's structure, as _canonical_nodes gives a built one's. Compared without the parent,
    the order, the pages and what a contents entry points to, an approved correction to one of those alone
    was taken for the text already published and never reached readers (review of 2026-12-17, finding 4.3)."""
    locator = {n.id: n.locator for n in rows}
    return sorted(
        (
            (
                n.locator,
                n.kind,
                _kept(n.label),
                _kept(n.heading),
                n.start_byte,
                n.end_byte,
                n.cell_states or None,
                locator.get(n.parent_id),
                n.order,
                n.page,
                n.page_end,
                locator.get(n.target_node_id),
            )
            for n in rows
        ),
        key=lambda row: row[0],
    )


def records_only(
    review,
    library,
    review_store,
    store,
    jurisdiction: str,
    decision: dict | None,
    *,
    allow_take_downs=0,
    dry_run=False,
    previous: dict[str, dict] | None = None,
) -> dict:
    """One country's records, without a run (python -m operations.publish records). What a run takes down
    comes down here too, its texts included: a public record that now withholds a name, with every text
    of it (findings 2026-11-16, item 34: a text stayed public here where a run took it down), and what an
    out-of-date approval can no longer keep (settle_edits, from what the runs recorded: `previous`)."""
    previous = previous or {}
    ids = {
        d["id"] for d in library.documents() if d.get("jurisdiction") == jurisdiction and not d.get("part")
    }
    reading = read_country(review, library, review_store, jurisdiction, ids, previous)
    texts, approved, waiting = reading.texts, reading.approved, reading.waiting
    corpus = store.load()
    legacy_versions(corpus, jurisdiction, texts, previous)
    settle_edits(texts, previous, waiting, {item.work for item in approved})
    # As in a run: a public record that still names someone now withheld comes down, in confidence.
    naming = still_naming(corpus, approved, told_by(store)) | texts.confidential
    waiting |= naming
    texts.withheld |= naming
    approved = [item for item in approved if item.work not in naming]
    inferred, public = planned_take_downs(corpus, {a.work for a in approved}, waiting, texts)
    del corpus
    refusal = refused_take_downs(
        jurisdiction, inferred, public, allow_take_downs, command="records",
        stale=newly_out_of_date(texts, previous),
    )  # fmt: skip
    if texts.has_preferences() and not dry_run:
        refusal = "Use the coordinated run for reading preferences"
    if texts.mismatched:
        refusal = history_mismatch(texts)
    if refusal:
        take_down(store, jurisdiction, waiting, texts, dry_run, recorded_only=True)
        raise Refused(refusal)
    if decision is None:
        try:
            decision = current_decision(jurisdiction)
        except Refused:
            take_down(store, jurisdiction, waiting, texts, dry_run, recorded_only=True)
            raise
    replacing = texts.revoked_records & {a.work for a in approved} - texts.withheld
    taken = take_down(store, jurisdiction, waiting - replacing, texts, dry_run)
    try:
        report = publish_records(
            store, jurisdiction, approved, waiting, decision, dry_run, confidential=texts.withheld
        )
    except Exception:
        if replacing and not dry_run:
            withdraw_unreplaced(store, replacing)
        raise
    publish_statuses(store, texts, dry_run, untouched=set(taken["in_confidence"]))
    return report | {
        "taken_down": sorted({*taken["taken_down"], *report["taken_down"]}),
        "texts_taken_down": sorted(taken["withdrawn"]),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    decide_cmd = commands.add_parser("decide")
    decide_cmd.add_argument("--jurisdiction", required=True)
    decide_cmd.add_argument("--by", required=True, help="Who decides: a full name")
    decide_cmd.add_argument("--months", type=int, default=12)
    decide_cmd.add_argument("--evidence", action="append", default=[])
    decide_cmd.add_argument("--basis", default="")
    decide_cmd.add_argument("--legal-note", default="")
    allowance = argparse.ArgumentParser(add_help=False)
    allowance.add_argument(
        "--allow-take-downs",
        type=int,
        default=0,
        metavar="N",
        help="Having looked: let through up to N take-downs in a country that rest only on not finding a "
        "current approval (refused_take_downs)",
    )
    records = commands.add_parser("records", parents=[allowance])
    records.add_argument("--jurisdiction", required=True)
    records.add_argument("--dry-run", action="store_true")
    decide_text_cmd = commands.add_parser("decide-text")
    decide_text_cmd.add_argument("--jurisdiction", required=True)
    decide_text_cmd.add_argument("--by", required=True, help="Who decides: a full name")
    decide_text_cmd.add_argument("--months", type=int, default=12)
    decide_text_cmd.add_argument("--evidence", action="append", default=[])
    decide_text_cmd.add_argument("--types", nargs="+", default=["act", "constitution"])
    decide_text_cmd.add_argument("--rights-holder", required=True)
    decide_text_cmd.add_argument("--licence", required=True, help="The terms, or why none are needed")
    decide_text_cmd.add_argument("--licence-url")
    decide_text_cmd.add_argument("--attribution", help="Attribution readers must give, if any")
    decide_text_cmd.add_argument("--database-rights", default="")
    decide_text_cmd.add_argument("--basis", required=True, help="Why these texts may be republished")
    decide_text_cmd.add_argument("--privacy-checked", action="store_true")
    texts_cmd = commands.add_parser("texts", parents=[allowance])
    texts_cmd.add_argument("--jurisdiction", required=True)
    texts_cmd.add_argument("--dry-run", action="store_true")
    run_cmd = commands.add_parser(
        "run", parents=[allowance], help="every country's details and texts, as the publish job runs them"
    )
    run_cmd.add_argument(
        "--dry-run",
        action="store_true",
        help="simulate the run in memory without writing to either database, with uncapped skip lists",
    )
    run_cmd.add_argument(
        "--full",
        action="store_true",
        help="reconcile the whole catalogue, not only the works the run's plan names",
    )
    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            settings.load()
            engine = create_engine(os.environ["ALVARY_REVIEW_DATABASE_URL"])  # the publisher's login
            review_store = ReviewStore(engine)
            library = Library()
            summary = run(
                Review(review_store, library, registry()),
                library,
                review_store,
                Store(engine_for()),
                PublicationLog(engine),
                activation_log=os.environ.get("ALVARY_ACTIVATION_DATABASE_URL"),
                allow_take_downs=args.allow_take_downs,
                dry_run=args.dry_run,
                full=args.full,
            )
            print(json.dumps(summary, indent=2, default=str))
            return 0
        if args.command == "decide-text":
            decision = decide_text(
                args.jurisdiction,
                args.by,
                args.months,
                args.evidence,
                types=args.types,
                rights_holder=args.rights_holder,
                licence=args.licence,
                licence_url=args.licence_url,
                attribution=args.attribution,
                database_rights=args.database_rights,
                basis=args.basis,
                privacy_checked=args.privacy_checked,
            )
            print(
                f"Recorded {text_decision_path(args.jurisdiction).name}, revision {decision['revision']}, "
                f"until {decision['expires_at'][:10]}. Commit it with the texts it publishes."
            )
            return 0
        if args.command in ("texts", "records"):
            settings.load()
            from operations.activation_postgres import installed

            manual_store = Store(engine_for())
            if not args.dry_run and (
                "ALVARY_ACTIVATION_DATABASE_URL" in os.environ or installed(manual_store.engine)
            ):
                raise Refused("Use the coordinated run for positive publication")
        if args.command == "texts":
            review_store = ReviewStore(create_engine(os.environ["ALVARY_REVIEW_DATABASE_URL"]))  # read only
            if review_store.publication_fenced():
                raise Refused("Reconcile the restored review database before manual publication.")
            library = Library()
            review = Review(review_store, library, registry())
            previous = PublicationLog(review_store.engine).statuses()
            texts = texts_from_workbench(review, library, review_store, args.jurisdiction, previous=previous)
            store = manual_store
            corpus = store.load()
            legacy_versions(corpus, args.jurisdiction, texts, previous)
            settle_edits(texts, previous, set(), set())
            if texts.withheld:
                approved, _ = from_workbench(review, library, review_store, args.jurisdiction)
                texts.confidential |= still_naming(corpus, approved, told_by(store))
            note_absent(corpus, args.jurisdiction, texts)
            inferred, public = planned_take_downs(corpus, set(), set(), texts)
            del corpus
            refusal = refused_take_downs(
                args.jurisdiction, inferred, public, args.allow_take_downs, command="texts",
                stale=newly_out_of_date(texts, previous),
            )  # fmt: skip
            if texts.has_preferences() and not args.dry_run:
                refusal = "Use the coordinated run for reading preferences"
            if texts.mismatched:
                refusal = history_mismatch(texts)
            if refusal:
                take_down(store, args.jurisdiction, set(), texts, args.dry_run, recorded_only=True)
                raise Refused(refusal)
            try:
                decision = current_text_decision(args.jurisdiction)
                current_decision(args.jurisdiction)
            except Refused:
                take_down(store, args.jurisdiction, set(), texts, args.dry_run, recorded_only=True)
                raise
            report = publish_texts(store, args.jurisdiction, texts, decision, args.dry_run)
            print(json.dumps(report, indent=2))
            return 0
        if args.command == "decide":
            decision = decide(
                args.jurisdiction, args.by, args.months, args.evidence, args.basis, args.legal_note
            )
            print(
                f"Recorded {decision_path(args.jurisdiction).name}, revision {decision['revision']}, until {decision['expires_at'][:10]}."
            )
            print("Commit it: the decision is part of the public record of why these entries are published.")
            return 0
        settings.load()
        review_store = ReviewStore(create_engine(os.environ["ALVARY_REVIEW_DATABASE_URL"]))  # read only
        if review_store.publication_fenced():
            raise Refused("Reconcile the restored review database before manual publication.")
        library = Library()
        review = Review(review_store, library, registry())
        report = records_only(
            review, library, review_store, manual_store, args.jurisdiction, None,
            allow_take_downs=args.allow_take_downs, dry_run=args.dry_run,
            previous=PublicationLog(review_store.engine).statuses(),
        )  # fmt: skip
        print(json.dumps(report, indent=2))
        return 0
    except Refused as refused:
        raise SystemExit(str(refused)) from None


if __name__ == "__main__":
    raise SystemExit(main())
