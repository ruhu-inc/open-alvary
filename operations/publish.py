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
import hashlib
import json
import os
import re
import unicodedata
import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote_plus, urlsplit

from sqlalchemy import create_engine, insert, select, update
from sqlalchemy import text as sql_text

from api import reader
from api.catalogue import NAME_WITHHELD
from api.search import normalize_citation
from api.store import Store, engine_for
from ingestion import settings
from operations import record_page
from rights.policy import PRIVACY_CLEARED
from rights.policy import decide as rights_decision
from schema.jurisdictions import catalogue_entry, registry
from schema.models import (
    Amendment,
    Authority,
    Citation,
    Corpus,
    Edition,
    Language,
    LanguageRule,
    PartyStatus,
    Permission,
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
from workbench import content
from workbench.content import Library
from workbench.review import Review
from workbench.store import PUBLISH_TIME_LIMIT, STOPPED_RUN, publication_run, publication_status
from workbench.store import Store as ReviewStore

DECISIONS = Path(__file__).resolve().parents[1] / "ingestion" / "decisions"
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
        for listed in documents:
            act = library.act(listed["id"])
            now = review.state(act)
            if into is not None:
                read_approvals(into, act, now, library)
            if not now["approved"]:
                if into is not None and stays_public(review, act, now):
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
            found = found or {
                "record": record,
                "languages": [],
                "head": head,
                "confirmed": set(),
                "has_publication_url": False,
            }
            if ((now.get("view") or {}).get("values") or {}).get("publication.url"):
                found["has_publication_url"] = True
            confirmed = (head.get("materials") or {}).get("withheld_wording")
            if isinstance(confirmed, str):
                found["confirmed"].add(confirmed)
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
            )
        )
    return approved, waiting


def edit_waits(now: dict) -> bool:
    """Whether a document's latest approval was not revoked and no longer covers it: its pages or details
    were changed, or read again, since. What was published under it stays until the document is approved
    again (owner, 2026-12-17); nothing new is published from it."""
    head = now["head"]
    return bool(head and head["decision"] == "approved" and not now["approved"])


def stays_public(review, act: dict, now: dict) -> bool:
    """Whether a document whose approval is out of date keeps its work's record public as it stands. Never
    one whose details now withhold names: what is public may name someone. And only a main text does, as its
    approval found it: an annex edited does not hold up a record whose main text was revoked."""
    return (
        edit_waits(now) and not names_withheld(now) and review.role_when_approved(act, now["head"]) == "main"
    )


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
}  # fmt: skip
# Words that join or title a name and say nothing of whose it is.
PARTICLES = {
    "v", "vs", "and", "of", "the", "in", "re", "de", "da", "das", "do", "dos", "di", "del", "della", "du", "la",
    "le", "van", "von", "der", "den", "ten", "ter", "bin", "binti", "bint", "ibn", "al", "el", "ben", "mr",
    "mrs", "ms", "miss", "dr", "chief", "alhaji", "alhaja", "hon", "sir", "prof", "mallam", "madam", "otherwise",
}  # fmt: skip


def _fold(word: str) -> str:
    """A word as names are compared: no accents (ọ is o), no case, no apostrophes."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", word) if not unicodedata.combining(c))
    return APOSTROPHES.sub("", plain.casefold())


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


def withheld_names(record) -> list[str]:
    """The party names a reviewer withheld: those marked Withheld, or every party when all names are."""
    profile = getattr(record, "profile", None)
    level = getattr(profile, "anonymisation", "none")
    if level == "none":
        return []
    return [
        p.name
        for p in profile.parties
        if (level == "full" or p.anonymised) and p.name.strip() not in ("", NAME_WITHHELD)
    ]


def withhold(text, names: list[str]):
    """The text with each withheld name, as a run of whole words in the same order, given as NAME_WITHHELD
    (without regard to case, accents or apostrophes). A name given otherwise (reversed, or in part) is
    left for still_named to refuse."""
    if not text:
        return text
    text = unicodedata.normalize("NFC", text)
    for name in sorted(names, key=len, reverse=True):
        wanted = [t[2] for t in _tokens(unicodedata.normalize("NFC", name))]
        if not wanted:
            continue
        found = _tokens(text)
        runs, at = [], 0
        while at + len(wanted) <= len(found):
            if [t[2] for t in found[at : at + len(wanted)]] == wanted:
                runs.append((found[at][0], found[at + len(wanted) - 1][1]))
                at += len(wanted)
            else:
                at += 1
        for begin, end in reversed(runs):
            text = text[:begin] + NAME_WITHHELD + text[end:]
    return text


def still_named(texts, names: list[str]) -> bool:
    """Whether a word of a withheld name is left in what would be published (a name cited differently,
    reversed, in part, or in another spelling of the same letters)."""
    words = name_words(names)
    for text in texts:
        for match in NAME_TOKEN.finditer(unicodedata.normalize("NFC", text or "")):
            if _forms(match.group()) & words:
                return True
    return False


def named_in_link(link: str | None, names: list[str]) -> bool:
    """Whether a link's path, query or fragment names a withheld party, however it spells the name there:
    a slug, an encoded space, another case, no accents. Its host is the publisher's, never a party's."""
    if not link or not names:
        return False
    found = urlsplit(link)
    said = _spelt(" ".join((found.path, found.query, found.fragment)))
    joined = f" {' '.join(said)} "
    if any(spelt and f" {' '.join(spelt)} " in joined for spelt in (_spelt(name) for name in names)):
        return True
    words = name_words(names)
    return any(w in words for w in said)


def _spelt(text: str) -> list[str]:
    plain = _fold(unquote_plus(text)).encode("ascii", "ignore").decode()
    return re.findall(r"[a-z0-9]+", plain)


def published_wording(work: str, record) -> dict:
    """What the catalogue will show of a record, with any withheld name given as NAME_WITHHELD: its title,
    citation, summary and other names (aliases), and whether a word of a withheld name is still in them.
    The approver sees and confirms exactly this (workbench approval); publishing checks it is unchanged."""
    withheld = withheld_names(record)
    citation = record.identity.citations[0].text if record.identity.citations else record.identity.title
    title = withhold(record.identity.title, withheld)
    citation = withhold(citation, withheld)
    summary = withhold(record.text.summary.text if record.text.summary else None, withheld)
    others = [
        c.value for c in aliases(work, citation, record.identity, withheld) if c.value not in (citation,)
    ]
    return {
        "title": title,
        "citation": citation,
        "summary": summary,
        "aliases": others,
        "names_left": bool(withheld) and still_named([title, citation, summary, *others], withheld),
    }


def wording_hash(work: str, record) -> str | None:
    """The hash of published_wording, which an approval of a record with names withheld records; None for
    a record that withholds no name."""
    if not withheld_names(record):
        return None
    shown = published_wording(work, record)
    words = [shown["title"], shown["citation"], shown["summary"] or "", *shown["aliases"]]
    return hashlib.sha256(json.dumps(words, ensure_ascii=False).encode()).hexdigest()


def names_anyone(texts, names: list[str], links=()) -> bool:
    """Whether what is public now names a withheld party: a whole name as it was withheld, a word of one
    (still_named), or either in a link."""
    return bool(names) and (
        any(withhold(text, names) != unicodedata.normalize("NFC", text) for text in texts if text)
        or still_named(texts, names)
        or any(named_in_link(link, names) for link in links)
    )


def catalogue_entries(item: Approved, decision: dict) -> dict:
    """The legacy catalogue rows for one approved work: its source, rights record, citation and
    issuing authority. Raises Refused when the record lacks what a catalogue entry needs."""
    record, place = item.record, item.record.place.code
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
    withheld = withheld_names(record)
    shown = published_wording(item.work, record)
    title, citation, summary = shown["title"], shown["citation"], shown["summary"]
    cited = aliases(item.work, citation, record.identity, withheld)
    if withheld and (shown["names_left"] or named_in_link(url, withheld)):
        raise Refused(
            f"{item.work}: names are withheld in this case, but its title, citations, summary or official link "
            "would still name a withheld party: edit them"
        )
    if withheld and wording_hash(item.work, record) not in item.confirmed:
        raise Refused(
            f"{item.work}: names are withheld in this case: approve it again, confirming its title, citation "
            "and summary as they will be published"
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
        **published_status(record, item.status, withheld),
        catalogue_note=f"Official texts: {names}. " + decision["legal_note"],
        summary=summary,
        year=record.identity.year,
        editions=editions(record),
        language_rule=language_rule(record),
        regional=regional_effect(record),
        treaty=treaty_status(record),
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


def aliases(work: str, citation: str, identity, withheld: list[str] | None = None) -> list[Citation]:
    """Every form a work is cited by in its reviewed details, each a citation alias (API-04): the
    citation the record shows first (with the ID it always had), then every other citation, such as
    a popular one ("NDPA"), and every alternative title. One per form, compared as citations are; any
    name withheld given as NAME_WITHHELD."""
    forms = [citation, *(c.text for c in identity.citations), *identity.alternative_titles]
    forms = [withhold(form, withheld or []) for form in forms]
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
FORWARD = {
    kind: kind
    for kind in ("repeals", "amends", "supersedes", "made_under", "commences", "transposes", "domesticates",
                 "implements", "ratifies", "cites")
}  # fmt: skip
BACKWARD = {
    "repealed_by": "repeals",
    "amended_by": "amends",
    "superseded_by": "supersedes",
    "enables": "made_under",
    "commenced_by": "commences",
    "transposed_by": "transposes",
    "domesticated_by": "domesticates",
    "implemented_by": "implements",
}
# Relations a record may state that the catalogue does not publish from it, and why: each is reported,
# never dropped silently. Judicial treatment is published from a judgment's reviewed citations instead,
# each with its paragraph and a legally qualified reviewer; appeal history is not published yet.
TREATMENT = ("overrules", "overruled_by", "follows", "distinguishes")
APPEAL = ("appeal_from", "appealed_to", "affirms", "reverses")
WITHHELD = {
    **{
        kind: "judicial treatment is published from the judgment's reviewed citations, with the paragraph "
        "and a doctrinal review (operations.citations), not from its details (EDT-01)"
        for kind in TREATMENT
    },
    **{
        kind: "appeal history waits for its own review of the case's identity and chain (EDT-01)"
        for kind in APPEAL
    },
}
NOT_PUBLISHED = "not a relationship kind the catalogue publishes yet"


def catalogue_links(approved: list[Approved], sources: dict[str, Source]) -> list[Amendment]:
    """The links between catalogued works from their reviewed details: what each repeals, amends,
    supersedes, commences, transposes, domesticates, implements, ratifies, cites or is made under, and
    the same links stated from the other end. Each is checked (a reviewer confirmed the details) and
    cites the asserting instrument's official link; a link to a work the catalogue does not hold is left
    out, and so are the kinds withheld_relations reports."""
    links: dict[str, Amendment] = {}
    for item in approved:
        for relation in item.record.relations:
            other = PUBLISHED_WORK_ALIASES.get(relation.target.work_uri, relation.target.work_uri)
            if not other or other == item.work or other not in sources or item.work not in sources:
                continue
            if relation.kind in FORWARD:
                newer, older, kind = item.work, other, FORWARD[relation.kind]
            elif relation.kind in BACKWARD:
                newer, older, kind = other, item.work, BACKWARD[relation.kind]
            else:
                continue
            link_id = f"link-{newer}-{kind}-{older}"
            links[link_id] = Amendment(
                id=link_id,
                source_id=newer,
                target_source_id=older,
                kind=kind,
                evidence_url=sources[newer].canonical_url,
                verified=True,
            )
    return sorted(links.values(), key=lambda link: link.id)


def withheld_relations(approved: list[Approved]) -> list[dict]:
    """The relations in approved works' reviewed details that the catalogue does not publish, each with
    the work, the other work (or its citation) and why."""
    return [
        {
            "work": item.work,
            "kind": relation.kind,
            "other": relation.target.work_uri or relation.target.citation,
            "reason": WITHHELD.get(relation.kind, NOT_PUBLISHED),
        }
        for item in approved
        for relation in item.record.relations
        if relation.kind not in FORWARD and relation.kind not in BACKWARD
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
    if jurisdiction not in by_id["jurisdictions"]:
        # From the project's jurisdiction profile; a regional body carries no country code (DAT-02).
        languages = {code for item in approved for code in (e.language for e in item.record.expressions)}
        corpus.jurisdictions.append(
            catalogue_entry(jurisdiction, name=NAMES.get(jurisdiction), languages=languages)
        )
    for item in approved:
        if item.work in held:
            report["skipped"][item.work] = (
                "an operator held it back for a confidential reason: only they lift it"
            )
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
        for code in entry["languages"]:
            if code not in by_id["languages"]:
                language = Language(id=code, name=LANGUAGES.get(code, code), tag=code)
                corpus.languages.append(language)
                by_id["languages"][code] = language
        if entry["authority"].id not in by_id["authorities"]:
            corpus.authorities.append(entry["authority"])
            by_id["authorities"][entry["authority"].id] = entry["authority"]
        for alias in entry["citations"]:
            _put(corpus, "citations", alias)
        _mask_old_aliases(corpus, item.work, withheld_names(item.record), {c.id for c in entry["citations"]})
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
    report["withheld"] = withheld_relations(approved)
    report["taken_down"] = _take_down_records(corpus, waiting)
    # A merge undone: a work published again under its own ID leaves the former_ids of the work it had
    # gone into, in the same write (DAT-01, D2 2026-12-06).
    back = {item.work for item in approved} - set(report["skipped"])
    report["unmerged"] = []
    for source in list(corpus.sources):
        returning = set(source.former_ids) & back
        if returning:
            _put(
                corpus,
                "sources",
                source.model_copy(update={"former_ids": sorted(set(source.former_ids) - returning)}),
            )
            report["unmerged"] += sorted(returning)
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


def _mask_old_aliases(corpus: Corpus, work: str, names: list[str], current: set[str]) -> None:
    """An alias the details no longer give stays (a save never deletes a row): with names withheld, it stops
    naming anyone, so nobody finds the record by a name it no longer shows."""
    for alias in list(corpus.citations) if names else ():
        if alias.source_id == work and alias.id not in current:
            value = withhold(alias.value, names)
            value = NAME_WITHHELD if still_named([value], names) else value
            if value != alias.value:
                _put(corpus, "citations", alias.model_copy(update={"value": value}))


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
    why: str | None = None  # what someone recorded when nothing is bound: "revoked" or "held"
    # Its approval is out of date and not revoked (edit_waits): `hashes` is then every text its approvals
    # accept, so whichever of them is public stays.
    edited: bool = False
    revoked_at: datetime | None = None  # when an approval of it was last revoked
    revoked: set[str] = field(default_factory=set)  # the texts it approved once and accepts no longer
    approved_at: datetime | None = (
        None  # when its latest approval was given, where that is its latest decision
    )
    current: bool = False  # that approval covers it as it stands
    waits: bool = False  # that approval is out of date (edit_waits), whether or not it binds a text
    masked: bool = False  # that approval confirmed a wording with names withheld
    role: str = "main"  # which of its work's texts it is: main, annex or opinion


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
    statuses: dict[str, dict] = field(default_factory=dict)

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


def read_approvals(found: Texts, act: dict, now: dict, library) -> Bound:
    """Add to `found` what this document's approvals bind, from its review state (workbench.review)."""
    head, approvals = now["head"], now.get("approvals")
    work = published_work_id(act)
    bound = Bound(act["id"])
    bound.role = ((now.get("component") or {}).get("values") or {}).get("component_role") or "main"
    if head and head["decision"] == "approved":
        bound.approved_at = _aware(head["created_at"]) if head.get("created_at") else None
        bound.masked = bool((head.get("materials") or {}).get("withheld_wording"))
        bound.current, bound.waits = bool(now["approved"]), edit_waits(now)
    if approvals is not None:
        bound.past = accepted_history(approvals)
        once = {a.get("text_sha256") for a in approvals if a["decision"] == "approved"} - {None}
        bound.revoked = once - bound.past
        revoked = [a["created_at"] for a in approvals if a["decision"] == "revoked" and a.get("created_at")]
        bound.revoked_at = max(map(_aware, revoked), default=None)
    found.bound.setdefault((work, language_of(act.get("language"))), []).append(bound)
    if names_withheld(now):
        found.withheld.add(work)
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
    """Whether a document's details, approved or not, withhold names in a sensitive case (owner,
    2026-10-27); read from what was saved, since an approval lapses the moment they are changed."""
    values = (now.get("view") or {}).get("values") or {}
    return (values.get("profile.anonymisation") or "none") != "none"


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


def texts_from_workbench(review, library, store, jurisdiction: str, only=None) -> Texts:
    """Each language version whose latest approval covers its current pages, details and text, built
    again from those pages; refused when the text or structure differ from what the approval bound.
    With them, what each document's approvals bind, publishable or not. Of the documents in `only` when
    given."""
    found = Texts()
    raw_by_published: dict[str, set[str]] = {}
    for listed in library.documents():
        if listed.get("jurisdiction") != jurisdiction:
            continue
        if only is not None and listed["id"] not in only:
            continue
        act = library.act(listed["id"])
        raw = act.get("work") or act["id"]
        work = published_work_id(act)
        raw_by_published.setdefault(work, set()).add(raw)
        if len(raw_by_published[work]) > 1:
            clash = ", ".join(sorted(raw_by_published[work]))
            raise Refused(f"Distinct workbench works ({clash}) share published work id {work!r}")
        now = review.state(act, text=True)
        head, built = now["head"], now["text"]
        language = language_of(act.get("language"))
        approvals = read_approvals(found, act, now, library)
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
    return found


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
    raw = text.encode()
    nodes = built.structure.nodes
    ids = {id(node): f"nod_{uuid.uuid4()}" for node in nodes}
    by_locator = {node.locator: ids[id(node)] for node in nodes}
    rows = [
        StructureNode(
            id=ids[id(node)],
            source_id=item.work,
            version_id=version.id,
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
    return version, rows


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
    return [d for d in documents if d.role == "main"]


def _denied(version: SourceVersion, documents: list[Bound]) -> str | None:
    """Why a text comes down whatever else binds its words: every document it was read for had its approval
    of these words revoked, or its text held, and none of them binds them now."""
    own = _owners(version, documents)
    if not own or any(version.content_hash in d.hashes for d in own):
        return None
    sha = version.content_hash
    whys = [
        d.why
        if d.why in ("revoked", "held") and (d.past is None or sha in d.past or sha in d.revoked)
        else None
        for d in own
    ]
    return whys[0] if all(whys) else None


def _why_unbound(
    version: SourceVersion, work: str, documents: list[Bound], corrected: set[str], texts: Texts
) -> str | None:
    """Why a public reviewed text must come down, or None when it stays: exactly what a current approval
    binds, or the history of the document it was read for (TXP-04), a text read from another official file
    that no later reading of that file corrected, still true of that file and still cited."""
    if work in texts.withheld:
        return "withheld"
    if _denied(version, documents):
        return _denied(version, documents)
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
            if why == "replaced" and not _replacement_public(version, documents, record):
                continue  # the text approved in its place is not public yet: readers keep this one
            if why:
                denied = why in ("revoked", "held") and _denied(version, documents) is not None
                found.append(Unbound(version.id, key[0], key[1], version.content_hash, why, denied))
    return found


def _replacement_public(version: SourceVersion, documents: list[Bound], record: RightsRecord) -> bool:
    """Whether a text that a current approval replaces has its replacement public: a correction takes the
    place of what it corrects in the write that publishes it, never before (a run with no text decision, or
    a text that cannot be stored as approved, left the law with no text at all)."""
    own = [d for d in documents if d.hashes and (d.past is None or version.content_hash in d.past)]
    return any(sha in record.approved_content_hashes for d in own for sha in d.hashes)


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
        if not gone and not stray and not hold and not any(item.denied for item in mine):
            continue
        for item in mine:
            if item.content_hash not in gone and item.denied:
                # The same words stay public in another text of the work: this one alone stops being
                # served (rights.policy.decide reads a text's own verification beside the work's hashes).
                version = next(v for v in versions if v.id == item.version)
                if version.verification_status == "verified":
                    _put(corpus, "versions", version.model_copy(update={"verification_status": "rejected"}))
                    report["withdrawn"].append(f"{work} ({item.language})")
                    report["denied"].append(item.version)
                continue
            if item.content_hash not in gone:
                continue  # the same bytes are public in another version of the work
            if item.why == "replaced":
                report["superseded"].append(item.version)
            elif f"{work} ({item.language})" not in report["withdrawn"]:
                report["withdrawn"].append(f"{work} ({item.language})")
        report["unbound_hashes"].extend(sorted(stray))
        if work in texts.withheld:
            report["in_confidence"].append(work)
        remaining = [h for h in record.approved_content_hashes if h not in gone | stray]
        update = {"approved_content_hashes": remaining} | ({"privacy_status": "pending"} if hold else {})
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
    return recorded | texts.withheld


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
    coming_down = waiting & _recorded_works(texts) if recorded_only else waiting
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
    return len(inferred - merged), len(records | (readable & places))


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
            and work not in texts.withheld  # names withheld is a recorded reason, and that comes down
            and (previous.get(bound.document) or {}).get("reason") != EDIT_WAITS
        }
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
    if doubted <= allowed or not (doubted > limit or (doubted == public and public > 1)):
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


def publish_texts(store, jurisdiction: str, texts: Texts, decision: dict, dry_run=False) -> dict:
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
    for item in texts.approved:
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
            report["unchanged"].extend(item.document_id for item in items if item is not chosen)
            report["files_disagree"] |= _disagreeing(items)
            if new or key[-1] not in was_public:
                named.add(work)
    for record in rights.values():
        _put(corpus, "rights", record)
    for work in sorted(named):
        note = _text_note(rights[work])
        _put(corpus, "sources", sources[work].model_copy(update={"catalogue_note": note}))
    report |= take_down_texts(corpus, texts)
    corpus = Corpus.model_validate(corpus.model_dump(mode="json"))  # every span, hash and link checked
    rights = {r.source_id: r for r in corpus.rights}
    for entry in report["published"]:
        version = next(v for v in corpus.versions if v.id == entry["version"])
        if not rights_decision(rights[version.source_id], version).full_text:
            raise Refused(f"{entry['document']}: the rights record would not serve this text")
    report["too_large_for_record_page"] = too_large_texts(corpus, jurisdiction, texts)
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

    def start(self) -> tuple[int, str, str | None]:
        """Takes up the runs asked for from the workbench (the oldest is this run; those asked for
        since are covered by it), else starts a scheduled one: (run, trigger, who asked)."""
        now = datetime.now(UTC)
        with self.engine.begin() as db:
            # A run still "running" past the job's time limit was stopped and never wrote its end: record it.
            db.execute(
                update(publication_run)
                .where(publication_run.c.status == "running")
                .where(publication_run.c.started_at < now - PUBLISH_TIME_LIMIT)
                .values(status="failed", finished_at=now, error=STOPPED_RUN)
            )
            asked = db.execute(
                select(publication_run)
                .where(publication_run.c.status == "requested")
                .order_by(publication_run.c.id)
            ).all()
            if asked:
                run = asked[0]
                db.execute(
                    update(publication_run)
                    .where(publication_run.c.id == run.id)
                    .values(status="running", started_at=now)
                )
                for other in asked[1:]:
                    db.execute(
                        update(publication_run)
                        .where(publication_run.c.id == other.id)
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

    def finish(self, run: int, status: str, summary: dict, error: str | None = None) -> None:
        with self.engine.begin() as db:
            db.execute(
                update(publication_run)
                .where(publication_run.c.id == run)
                .values(status=status, finished_at=datetime.now(UTC), summary=summary, error=error)
            )

    def statuses(self) -> dict[str, dict]:
        with self.engine.connect() as db:
            return {row.document_id: dict(row._mapping) for row in db.execute(select(publication_status))}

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


def read_country(review, library, review_store, jurisdiction: str, ids: set[str]) -> Reading:
    texts = Texts()
    approved, waiting = from_workbench(review, library, review_store, jurisdiction, only=ids, into=texts)
    return Reading(jurisdiction, {i: library.act(i) for i in ids}, approved, waiting, texts)


def account_for(corpus: Corpus, reading: Reading, previous: dict[str, dict], told=lambda works: {}) -> None:
    """Add to a country's reading what its documents alone cannot say. A text or a record a run published
    whose document is no longer looked at comes down; a record no run published has no status, and is left
    alone. A public record that still names someone now withheld comes down too (still_naming), approval or
    no approval, and whether or not what would replace it can be published: it returns without the name at a
    later run."""
    note_absent(corpus, reading.jurisdiction, reading.texts)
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
            if status["work"] not in works:
                if into.get(document) and into[document] != status["work"]:
                    reading.merges[status["work"]] = into[document]
                else:
                    reading.waiting.add(status["work"])
    settle_edits(reading.texts, previous, reading.waiting, {item.work for item in reading.approved})
    for work in still_naming(corpus, reading.approved, told):
        reading.waiting.add(work)
        reading.texts.withheld.add(work)


def stood_under(status: dict | None) -> datetime | None:
    """The approval a run last found a document public under (publication_status.approved_at): the one it
    read, never when the run ended, so a decision recorded while a run finished is not taken for one it saw.
    None where no run found it so."""
    if not status or "public" not in (status.get("details"), status.get("text")):
        return None
    return _aware(status["approved_at"]) if status.get("approved_at") else None


def why_not_kept(
    stood: datetime | None, approved_at: datetime | None, revoked_at: datetime | None, masked: bool
) -> str | None:
    """Why what is public of a document whose approval is out of date does not stay, or None when it does.
    The one rule, for the publisher and for what the workbench tells a reviewer (workbench.publishing).

    - "unpublished": no run found it public under an approval (`stood`). An approval given and then edited
      before any run publishes nothing and holds nothing up.
    - "revoked": an approval was revoked since the one it stood under. What is public is what was revoked,
      whatever was approved after, the same words included.
    - "unmasked": it was approved with names withheld after the approval it stood under. What is public is
      from before the withholding, and may name someone.
    """
    if stood is None:
        return "unmasked" if masked else "unpublished"
    if revoked_at and revoked_at > stood:
        return "revoked"
    if masked and approved_at and approved_at > stood:
        return "unmasked"
    return None


def settle_edits(texts: Texts, previous: dict[str, dict], waiting: set[str], approved: set[str]) -> None:
    """Of the documents whose approval is out of date (Bound.waits), keep public only what why_not_kept
    allows, each document answering for itself: a main text, an annex or an opinion, in a run or in
    `records` or `texts` alone. What was revoked comes down as a revocation does; a record from before a
    withholding of names comes down in confidence, to return when the document is approved again."""
    for (work, _language), documents in texts.bound.items():
        for bound in documents:
            if not bound.waits:
                continue
            stood = stood_under(previous.get(bound.document))
            why = why_not_kept(stood, bound.approved_at, bound.revoked_at, bound.masked)
            if why is None:
                continue
            bound.waits, bound.edited, bound.hashes = False, False, set()
            if why == "revoked":
                bound.why = "revoked"
            if why == "unmasked":
                texts.withheld.add(work)
                waiting.add(work)
            texts.edited.get(work, set()).discard(bound.document)
    for work in [work for work, holding in texts.edited.items() if not holding]:
        del texts.edited[work]
        texts.statuses.pop(work, None)
        if work not in approved:
            waiting.add(work)


def still_naming(corpus: Corpus, approved: list[Approved], told=lambda works: {}) -> set[str]:
    """The public records whose details now withhold a name that something public still gives: the record's
    title, citation, summary, official link or an alias, or what the change log still tells of it (``told``,
    changes.feed.Feed.told_of), its own events or another record's that name it. Such a record comes down in
    confidence, and that is what stops the log telling anything announced before (changes.feed)."""
    sources = {s.id: s for s in corpus.sources}
    public = {r.source_id for r in corpus.rights if r.metadata_public}
    unnamed = {
        item.work: names
        for item in approved
        if (names := withheld_names(item.record)) and item.work in public and item.work in sources
    }
    logged = told(set(unnamed))
    found = set()
    for work, names in unnamed.items():
        source = sources[work]
        cited = [c.value for c in corpus.citations if c.source_id == work]
        said = logged.get(work) or {"words": [], "links": []}
        if names_anyone(
            [source.title, source.citation, source.summary, *cited, *said["words"]],
            names,
            links=[str(source.canonical_url), *said["links"]],
        ):
            found.add(work)
    return found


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
    for i, row in rows.items():
        if reading.work(i) in taken["taken_down"]:
            why = (
                "names are withheld in this case: its details return without them at a later run"
                if reading.work(i) in reading.texts.withheld
                else "its approval lapsed or was revoked"
            )
            row.update(details="taken_down", reason=why)

    def public_now(document: str) -> bool:
        bound = reading.texts.of(document)
        hashes = bound.hashes if bound.past is None else bound.past
        return any((reading.work(document), sha) in taken["texts_public"] for sha in hashes)

    def settled():
        """Each row, with what is true of its text whatever this run could do: a text still public is
        public, and one public before that this run did not publish has been withdrawn."""
        for i, row in rows.items():
            bound = reading.texts.of(i)
            if bound.edited and row["details"] in ("public", "waiting"):
                stays = row["details"] == "public"
                row["reason"] = row["reason"] or (EDIT_WAITS if stays else NOT_CURRENT)
            # The approval what is public of it stands under: the one read for this run where it is current,
            # the one an earlier run recorded while an edit waits (settle_edits reads it at the next run).
            row["approved_at"] = (
                stood_under(previous.get(i)) if bound.waits else bound.approved_at if bound.current else None
            )
            if row["text"] == "public":
                continue
            if public_now(i):
                row["text"] = "public"
            elif row["text"] == "waiting" and (previous.get(i) or {}).get("text") in ("public", "withdrawn"):
                row.update(text="withdrawn", reason=row["reason"] or "its approval lapsed or was revoked")
        return list(rows.values()) + [
            {
                "document_id": document,
                "work": work,
                "jurisdiction": jurisdiction,
                "details": "taken_down",
                "text": "withdrawn",
                "reason": "its document is no longer in the collection",
                "approved_at": None,
            }
            for document, work in reading.left.items()
        ]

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
    records = publish_records(public_store, jurisdiction, approved, set(), decision)
    publish_statuses(public_store, reading.texts, untouched=held_back)
    public = set(records["published"]) | set(records["updated"])
    for i, row in rows.items():
        work = reading.work(i)
        if work in public:
            row["details"] = "public"
        elif work in records["skipped"]:
            row.update(details="blocked", reason=records["skipped"][work])
        elif work in taken["in_confidence"] and work in taken["records_public"]:
            row["details"] = "public"
        elif work in reading.texts.edited and work in taken["records_public"]:
            row["details"] = "public"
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
    texts = texts_from_workbench(review, library, review_store, jurisdiction, only=set(reading.documents))
    report = publish_texts(public_store, jurisdiction, texts, text_decision)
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


def run(
    review,
    library,
    review_store,
    public_store,
    log: PublicationLog,
    *,
    allow_take_downs=0,
    dry_run: bool = False,
) -> dict:
    """A publishing run. Every approval is read first, and a read that fails or finds nothing to read stops
    the run with nothing changed. Then every country's take-downs, which no decision can stop and no later
    failure can undo, or only those someone recorded when the rest look wrong, which stops the run there;
    then every country with an approved document, its details then its texts; and each document's standing
    recorded for the workbench. With ``dry_run=True``, simulates the whole run in memory without writing to
    either database and reports uncapped skip lists. A failure is recorded and raised."""
    if dry_run:
        number, trigger, by = None, "dry_run", None
        target_store = _DryRunStore(public_store)
    else:
        number, trigger, by = log.start()
        target_store = public_store
    cap: int | None = None if dry_run else 50
    summary: dict = {"trigger": trigger, "requested_by": by, "countries": {}}
    try:
        named = review_store.approved_ids()
        documents = library.documents()
        listed = {d["id"]: d for d in documents if d["id"] in named and not d.get("part")}
        missing = named - {d["id"] for d in documents}
        if missing:  # what they published comes down, within refused_take_downs: said on the run either way
            summary["not_in_collection"] = sorted(missing) if cap is None else sorted(missing)[:cap]
        previous = log.statuses()
        corpus = target_store.load()
        public_texts = _public_reviewed_texts(corpus)
        places = {s.id: s.jurisdiction_id for s in corpus.sources}
        public_before = [s for s in previous.values() if "public" in (s["details"], s["text"])]
        countries = {d.get("jurisdiction") for d in listed.values() if d.get("jurisdiction")}
        countries |= {places[v.source_id] for v in public_texts} | {s["jurisdiction"] for s in public_before}
        readings = []
        for country in sorted(countries):
            ids = {i for i, d in listed.items() if d.get("jurisdiction") == country}
            reading = read_country(review, library, review_store, country, ids)
            account_for(corpus, reading, previous, told_by(target_store))
            readings.append(reading)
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
        total = sum(inferred for inferred, _ in planned.values())
        if not named and (public_texts or public_before) and allow_take_downs < max(total, 1):
            raise Refused(
                "The review database names no approval, yet reviewed records or texts are public. "
                "Nothing was published or taken down. " + CHECK_FIRST.format(command="run", count=total)
            )
        if named and not listed and allow_take_downs < max(total, 1):
            raise Refused(
                f"The collection holds none of the {len(named)} documents the approvals name. "
                "Nothing was published or taken down. " + CHECK_FIRST.format(command="run", count=total)
            )
        stale = {r.jurisdiction: newly_out_of_date(r.texts, previous) for r in readings}
        refusals = [
            refusal
            for country, (inferred, public) in planned.items()
            if (
                refusal := refused_take_downs(
                    country, inferred, public, allow_take_downs, stale=stale[country]
                )
            )
        ]
        # The catalogue is the bulk of what a run holds: each step below reads it for itself.
        del corpus, public_texts
        taken, summary["take_downs"] = {}, {}
        for reading in readings:
            done = take_down(
                target_store,
                reading.jurisdiction,
                reading.waiting,
                reading.texts,
                recorded_only=bool(refusals),
                merges=reading.merges,
            )
            taken[reading.jurisdiction] = done
            summary["take_downs"][reading.jurisdiction] = {
                key: len(done[key])
                for key in ("taken_down", "merged", "withdrawn", "superseded", "unbound_hashes")
            }
        if refusals:
            raise Refused(" ".join(refusals))
        rows: list[dict] = []
        for reading in readings:
            summary["countries"][reading.jurisdiction], found = publish_country(
                reading,
                review,
                library,
                review_store,
                target_store,
                taken[reading.jurisdiction],
                previous,
                cap=cap,
            )
            rows += found
        summary["legal_changes"] = publish_legal_changes(
            review_store, target_store, readings, dry_run=dry_run
        )
        if not dry_run:
            log.record(number, rows, previous)
    except Exception as error:
        if not dry_run:
            log.finish(number, "failed", summary, f"{type(error).__name__}: {error}"[:2000])
        raise
    if dry_run:
        return {"run": None, "dry_run": True, **summary}
    log.finish(number, "succeeded", summary)
    return {"run": number, **summary}


def publish_legal_changes(review_store, target_store, readings, *, dry_run: bool = False) -> dict:
    """The reviewed legal events and changes, after the records and texts they belong to
    (operations.legal_changes; legal-status plan, Phase 2B). It never stops the run: an events table it
    cannot read (a missing grant) leaves what is published as it is, and any other failure is reported."""
    from operations import legal_changes

    try:
        heads = legal_changes.reviewed(review_store.legal_event_revisions())
    except Exception as error:  # noqa: BLE001 - the run goes on; what is published stays
        print(
            f"Legal events not read ({type(error).__name__}): published events and changes are left as they are"
        )
        return {"not_read": type(error).__name__}
    try:
        names = review_store.names({h["author"] for h in heads.values()}) if heads else {}
        held = privacy_holds(target_store) | {w for r in readings for w in r.texts.withheld}
        return legal_changes.publish(
            target_store.engine, heads, names, PUBLISHED_WORK_ALIASES, held, dry_run=dry_run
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
        after = SimpleNamespace(versions=[*self.work, *new], rights=[record])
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
        for prior in [_served(self._mine(self.work)), self.opened(record)] if linked else [None]:
            first = version.model_copy(update={"prior_version_id": prior.id if prior else None})
            if not self.ahead_of([first], record):
                break
        made = [(first, nodes)]
        while ahead := self.ahead_of([v for v, _ in made], record):
            another, rows = version_from(item, source, ahead[0])
            made.append((another, rows))
        return made


def _settle(before, texts, groups, source, record, decision, linked: bool, stored: dict) -> tuple:
    """A work's approved texts (`groups`), each made the one readers open in its place: its rights record, the
    versions to store with their nodes (by group, with the document they are from), and the groups held.

    A version for one text can take down or replace what another was settled on (both were read from one
    file, or had the same words before), so each is asked again until none changes. A version this run
    proposed and no longer needs is never stored."""
    made: dict[tuple, tuple] = {}
    for _ in range(10):
        changed, held = False, set()
        for key, items in groups.items():
            others = [v for other, (_item, new) in made.items() if other != key for v, _nodes in new]
            line = Line([*before, *others], texts, items, stored)
            theirs = text_rights(record, decision, [*record.approved_content_hashes, key[-1]])
            opened = line.opened(theirs)
            if line.same(opened):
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
            break
    return record, made, held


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
    return sorted(items, key=lambda item: (item.approved_at, item.document_id), reverse=True)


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
    decision: dict,
    *,
    allow_take_downs=0,
    dry_run=False,
    previous: dict[str, dict] | None = None,
) -> dict:
    """One country's records, without a run (python -m operations.publish records). What a run takes down
    comes down here too, its texts included: a public record that now withholds a name, with every text
    of it (findings 2026-11-16, item 34: a text stayed public here where a run took it down), and what an
    out-of-date approval can no longer keep (settle_edits, from what the runs recorded: `previous`)."""
    texts = Texts()
    approved, waiting = from_workbench(review, library, review_store, jurisdiction, into=texts)
    previous = previous or {}
    settle_edits(texts, previous, waiting, {item.work for item in approved})
    corpus = store.load()
    # As in a run: a public record that still names someone now withheld comes down, in confidence.
    naming = still_naming(corpus, approved, told_by(store))
    waiting |= naming
    texts.withheld |= naming
    approved = [item for item in approved if item.work not in naming]
    inferred, public = planned_take_downs(corpus, {a.work for a in approved}, waiting, texts)
    del corpus
    refusal = refused_take_downs(
        jurisdiction, inferred, public, allow_take_downs, command="records",
        stale=newly_out_of_date(texts, previous),
    )  # fmt: skip
    if refusal:
        take_down(store, jurisdiction, waiting, texts, dry_run, recorded_only=True)
        raise Refused(refusal)
    taken = take_down(store, jurisdiction, waiting, texts, dry_run)
    report = publish_records(
        store, jurisdiction, approved, waiting, decision, dry_run, confidential=texts.withheld
    )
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
                allow_take_downs=args.allow_take_downs,
                dry_run=args.dry_run,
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
        if args.command == "texts":
            decision = current_text_decision(args.jurisdiction)
            current_decision(args.jurisdiction)  # a text is published only beside its catalogue record
            settings.load()
            review_store = ReviewStore(create_engine(os.environ["ALVARY_REVIEW_DATABASE_URL"]))  # read only
            library = Library()
            texts = texts_from_workbench(
                Review(review_store, library, registry()), library, review_store, args.jurisdiction
            )
            previous = PublicationLog(review_store.engine).statuses()
            settle_edits(texts, previous, set(), set())
            store = Store(engine_for())
            corpus = store.load()
            note_absent(corpus, args.jurisdiction, texts)
            inferred, public = planned_take_downs(corpus, set(), set(), texts)
            del corpus
            refusal = refused_take_downs(
                args.jurisdiction, inferred, public, args.allow_take_downs, command="texts",
                stale=newly_out_of_date(texts, previous),
            )  # fmt: skip
            if refusal:
                take_down(store, args.jurisdiction, set(), texts, args.dry_run, recorded_only=True)
                raise Refused(refusal)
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
        decision = current_decision(args.jurisdiction)
        settings.load()
        review_store = ReviewStore(create_engine(os.environ["ALVARY_REVIEW_DATABASE_URL"]))  # read only
        library = Library()
        review = Review(review_store, library, registry())
        report = records_only(
            review, library, review_store, Store(engine_for()), args.jurisdiction, decision,
            allow_take_downs=args.allow_take_downs, dry_run=args.dry_run,
            previous=PublicationLog(review_store.engine).statuses(),
        )  # fmt: skip
        print(json.dumps(report, indent=2))
        return 0
    except Refused as refused:
        raise SystemExit(str(refused)) from None


if __name__ == "__main__":
    raise SystemExit(main())
