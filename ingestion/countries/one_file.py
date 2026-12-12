"""Collections whose stored files are one document each, as review documents once the cloud has read them.

South Africa's, Uganda's and OHADA's official sources, Tanzania's banking and fintech regulators and
Rwanda's financial regulators publish one law, regulation, directive or guideline per file, as Ghana's do
(ingestion.countries.gh.documents, whose rules these follow). A file is one document: its whole reading,
the Layout Parser's reconciled with the OCR's (ingestion.ng_documents.cloud_reading), pages the Layout
Parser could not read filled from the OCR and flagged as read once. Its id comes from the collection's
prefix, the listing's type and its official number and year ("Act 56 of 1991" -> za-act-56-1991), else
its title; its details are suggested from the listing, the catalogue's words as their evidence, for a
reviewer to confirm from the printed text.

Held, each with its reason, and not listed for review: a whole gazette or journal issue and a compilation
of several instruments (until each is cut into them), and a file the Layout Parser read only in part.

Owner, 2026-12-12: "Let's work on making these prepared in staging workbench: ... 3. Banking regulators:
Ghana, Uganda, South Africa, Tanzania, OHADA, Rwanda; 4. South Africa, Uganda, OHADA laws (outside
banking)". A collection is written in Nigeria's, Rwanda's and Ghana's layout (files/<sha256>/<id>.{reading,
provenance,document}.json, issues/<sha256>.json, manifest.json), into a new folder only.
"""

import json
import re
from dataclasses import dataclass, field

from ingestion import id_ledger
from ingestion.ng_documents import cloud_reading, fill_from_ocr, mark_one_reading
from schema.kinds import record_kind

# The version of this preparation: a file prepared by an earlier one is prepared again.
PIPELINE = "one-file-2026-12-12.1"

PRIVATE = (
    "Private review only: not reviewed for publication until the owner approves the rights rows for "
    "this collection's sources (docs/rights-basis.md; owner 2026-12-10, rights rows before review)."
)
WHOLE_ISSUE = "a whole gazette or journal issue of many instruments: held until it is cut into them"
COMPILATION = "a compilation of several instruments: held until it is cut into them"


@dataclass(frozen=True)
class Collection:
    """One collection's rules: where its ledger, files and readings are, and how its ids are made."""

    name: str  # its folder and ledger under state/: "za", "rw-regulators"
    store_country: str  # its files and readings: sources/<store_country>/, readings/<store_country>/
    jurisdiction: str
    id_prefix: str
    language: str
    description: str
    rights_basis: str = PRIVATE
    kinds: str = ""  # schema.kinds' country for its types; else its jurisdiction
    sources: frozenset[str] | None = None  # only these sources; None for every stored PDF
    publishers: dict[str, str] = field(default_factory=dict)
    # A source's own id prefix and jurisdiction, where they differ from the collection's (OHADA's regional
    # bodies; Rwanda's regulators, whose ids must never meet the Gazette's).
    source_prefix: dict[str, str] = field(default_factory=dict)
    source_jurisdiction: dict[str, str] = field(default_factory=dict)
    held_types: dict[str, str] = field(default_factory=dict)


COLLECTIONS: dict[str, Collection] = {
    "za": Collection(
        name="za",
        store_country="za",
        jurisdiction="za",
        id_prefix="za",
        language="en",
        description="South Africa: official texts for review, from the official sources the owner approved "
        "(gov.za's Acts, notices and Constitution, Parliament's Acts, the Department of Justice's "
        "Constitution, and the financial regulators' libraries)",
        rights_basis="Private review only, until review under the rights rows ZA-1 to ZA-4 the owner "
        "approved on 2026-12-10 (docs/rights-basis.md).",
        publishers={
            "govza-acts": "Government of South Africa (gov.za)",
            "govza-notices": "Government of South Africa (gov.za)",
            "govza-constitution": "Government of South Africa (gov.za)",
            "parliament-acts": "Parliament of the Republic of South Africa",
            "dojcd-constitution": "Department of Justice and Constitutional Development",
            "fic": "Financial Intelligence Centre",
            "ncr": "National Credit Regulator",
        },
        held_types={"compilation": COMPILATION, "gazette": WHOLE_ISSUE},
    ),
    "ug": Collection(
        name="ug",
        store_country="ug",
        jurisdiction="ug",
        id_prefix="ug",
        language="en",
        description="Uganda: official texts for review, from the official sources the owner approved "
        "(Parliament's Acts, the Constitution, and the regulators' libraries)",
        publishers={
            "parliament-acts": "Parliament of Uganda",
            "ulrc-constitution": "Uganda Law Reform Commission",
            "bou": "Bank of Uganda",
            "cma": "Capital Markets Authority",
            "ira": "Insurance Regulatory Authority of Uganda",
            "urbra": "Uganda Retirement Benefits Regulatory Authority",
            "umra": "Uganda Microfinance Regulatory Authority",
            "dpf": "Deposit Protection Fund of Uganda",
            "pdpo": "Personal Data Protection Office",
            "ucc": "Uganda Communications Commission",
            "nema": "National Environment Management Authority",
            "ppda": "Public Procurement and Disposal of Public Assets Authority",
            "ursb": "Uganda Registration Services Bureau",
        },
        held_types={"compilation": COMPILATION, "gazette": WHOLE_ISSUE},
    ),
    # Tanzania: only its banking and fintech regulators are read (owner 2026-12-10, "Approve all six").
    "tz": Collection(
        name="tz",
        store_country="tz",
        jurisdiction="tz",
        id_prefix="tz",
        language="en",
        description="Tanzania: the banking and fintech regulators' texts for review (the Bank of Tanzania "
        "and the Financial Intelligence Unit)",
        sources=frozenset({"bot", "fiu"}),
        publishers={"bot": "Bank of Tanzania", "fiu": "Financial Intelligence Unit"},
        held_types={"compilation": COMPILATION, "gazette": WHOLE_ISSUE},
    ),
    # OHADA and the regional bodies its catalogue shares: each instrument under its own body's code.
    "ohada": Collection(
        name="ohada",
        store_country="ohada",
        jurisdiction="aa-ohada",
        id_prefix="aa-ohada",
        language="fr",
        kinds="ohada",
        description="OHADA and the regional bodies of its catalogue (BCEAO, the UMOA Banking Commission, "
        "CIMA, GABAC, UEMOA, OAPI): official texts for review",
        publishers={
            "ohada-uniform-acts": "OHADA",
            "ohada-treaties": "OHADA",
            "ohada-jo": "OHADA",
            "bceao": "Banque Centrale des États de l'Afrique de l'Ouest (BCEAO)",
            "cb-umoa": "Commission Bancaire de l'UMOA",
            "cima": "Conférence Interafricaine des Marchés d'Assurances (CIMA)",
            "gabac": "Groupe d'Action contre le Blanchiment d'Argent en Afrique Centrale (GABAC)",
            "uemoa-edocucenter": "Union Économique et Monétaire Ouest Africaine (UEMOA)",
            "oapi": "Organisation Africaine de la Propriété Intellectuelle (OAPI)",
        },
        source_prefix={
            "bceao": "aa-uemoa-bceao",
            "cb-umoa": "aa-uemoa-cb",
            "uemoa-edocucenter": "aa-uemoa",
            "cima": "aa-cima",
            "gabac": "aa-cemac-gabac",
            "oapi": "aa-oapi",
        },
        source_jurisdiction={
            "bceao": "aa-uemoa",
            "cb-umoa": "aa-uemoa",
            "uemoa-edocucenter": "aa-uemoa",
            "cima": "aa-cima",
            "gabac": "aa-cemac",
            "oapi": "aa-oapi",
        },
        held_types={"compilation": COMPILATION, "gazette": WHOLE_ISSUE},
    ),
    # Rwanda's financial regulators: their files and readings beside the Gazette's (sources/rw/,
    # readings/rw/), their ledger under state/rw-regulators/, their ids each under its regulator's name.
    "rw-regulators": Collection(
        name="rw-regulators",
        store_country="rw",
        jurisdiction="rw",
        id_prefix="rw",
        language="en",
        description="Rwanda: the financial regulators' texts for review (the National Bank of Rwanda, the "
        "Capital Market Authority and the Financial Intelligence Centre)",
        publishers={
            "bnr": "National Bank of Rwanda",
            "cma": "Capital Market Authority",
            "fic": "Financial Intelligence Centre",
        },
        source_prefix={"bnr": "rw-bnr", "cma": "rw-cma", "fic": "rw-fic"},
        held_types={"compilation": COMPILATION, "gazette": WHOLE_ISSUE},
    ),
}

YEAR = re.compile(r"\b(1[89]\d\d|20\d\d)\b")
SMALL_WORDS = re.compile(r"\b(Of|And|The|In|On|For|To|By|Or|A|An|With|Under)\b")
# Words a listing writes around a number that the id leaves out: "S.I. No. 43" -> si-43, "GN No. 853E of
# 2023" -> gn-853e-2023, "N°002-25" -> 002-25.
NUMBER_WORDS = re.compile(r"\b(no|nos|number|n°|n º|nº|of|du|de)\b\.?|n°|nº", re.I)


TITLE_NUMBER = re.compile(r"\b(?:N[o°º]|Number)\.?\s*:?\s*(\d[\w/.-]*\d|\d)", re.I)


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")


def ascii_slug(text: str) -> str:
    """A slug of text in any Latin script: accents dropped ("Règlement" -> reglement)."""
    import unicodedata

    plain = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return slug(plain)


def title_slug(title: str, kind: str) -> str:
    """The title as an id's words: without a leading "The" or the type's own word (ug-act-income-tax-act,
    not ug-act-the-income-tax-act), cut at a word within 80 characters."""
    words = ascii_slug(title).split("-")
    while words and (words[0] == "the" or words[0].rstrip("s") == kind.split("-")[0].rstrip("s")):
        words = words[1:]
    out = ""
    for word in words:
        if len(out) + len(word) + 1 > 80:
            break
        out = f"{out}-{word}" if out else word
    return out or "untitled"


def year_of(listed: dict) -> int | None:
    for key in ("year", "gn_year", "document_date", "date", "adopted", "posted", "date_posted", "title"):
        found = YEAR.search(str(listed.get(key) or ""))
        if found:
            return int(found.group(1))
    return None


def number_of(listed: dict) -> str:
    """The listing's official number as the id writes it: "56" for "Act 56 of 1991", "si-43", "pcc-01"."""
    if listed.get("act_number"):
        return ascii_slug(str(listed["act_number"]))
    if listed.get("notice_number"):
        kind = str(listed.get("notice_kind") or "").strip()
        return ascii_slug(f"{kind} {listed['notice_number']}")
    if listed.get("gn_number"):
        return ascii_slug(f"gn {listed['gn_number']}")
    number = str(listed.get("number") or "").strip()
    if not number:  # a regulator's title naming its number: "Directive N°2000/2020-00016 [613] on ..."
        found = TITLE_NUMBER.search(str(listed.get("title") or ""))
        number = found.group(1) if found else ""
    return ascii_slug(NUMBER_WORDS.sub(" ", number.replace(".", ""))) if number else ""


def title_of(listed: dict, reading: dict, language: str) -> str:
    """The listing's title (an English one in capitals in title case); else the reading's first heading."""
    title = " ".join(str(listed.get("title") or listed.get("short_title") or "").split())
    if title and title.isupper() and language == "en":
        title = SMALL_WORDS.sub(lambda m: m.group(1).lower(), title.title())
        title = title[:1].upper() + title[1:]
    if title:
        return title
    for page in reading.get("pages") or []:
        for node in page.get("nodes") or []:
            if node.get("kind") in ("title", "heading") and (node.get("text") or "").strip():
                return " ".join(node["text"].split())[:300]
    return ""


def language_of(collection: Collection, listed: dict) -> str:
    language = str(listed.get("language") or "").strip().lower()
    return language if re.fullmatch(r"[a-z]{2,3}", language) else collection.language


def document_id(collection: Collection, record: dict, title: str) -> str:
    listed = record.get("listed") or {}
    prefix = collection.source_prefix.get(record.get("source") or "", collection.id_prefix)
    kind = slug(record.get("type") or "document")
    year = year_of(listed)
    number = number_of(listed)
    if number:
        base = f"{prefix}-{kind}-{number}"
    else:
        base = f"{prefix}-{kind}-{title_slug(title, kind)}"
    if year and str(year) not in base:
        base += f"-{year}"
    language = language_of(collection, listed)
    if language != collection.language:
        base += f"-{language}"
    return base


def suggested(collection: Collection, record: dict, title: str) -> tuple[dict, dict]:
    """The details the listing gives, in the record's keys, each with the catalogue as its evidence."""
    listed = record.get("listed") or {}
    source = record.get("source") or ""
    publisher = listed.get("publisher") or collection.publishers.get(source) or ""
    language = language_of(collection, listed)
    values: dict = {
        "expressions": [{"language": language, "script": "Latn", "direction": "ltr", "this_text": "yes"}],
        "text.form": "official_website",
        "publication.kind": "official_website",
    }
    kind = record_kind(collection.kinds or collection.jurisdiction, record.get("type"))
    if kind:
        family, type_, subtype = kind
        values["identity.family"], values["identity.type"] = family, type_
        if subtype:
            values["identity.local_subtype"] = subtype
    if title:
        values["identity.title"] = title
    number = str(listed.get("citation") or listed.get("number") or "").strip()
    if number:
        values["identity.number.value"] = number
    year = year_of(listed)
    if year:
        values["identity.year"] = str(year)
    if publisher:
        values["publication.publisher"] = publisher
        values["publication.name"] = publisher
        values["text.version.label"] = f"As published by {publisher}"
    if record.get("url"):
        values["publication.url"] = record["url"]
    where = record.get("listing_url") or record.get("url") or source
    evidence = {
        key: {"value": value, "page": None, "evidence": f"The catalogue's listing ({where})"}
        for key, value in values.items()
    }
    return values, evidence


def documents(collection: Collection, reading: dict, record: dict) -> list[tuple[dict, dict]]:
    """The file's one document and its reading: (manifest document, reading)."""
    listed = record.get("listed") or {}
    language = language_of(collection, listed)
    title = title_of(listed, reading, language)
    values, evidence = suggested(collection, record, title)
    pages = [p["page"] for p in reading["pages"]]
    document = {
        "id": document_id(collection, record, title),
        "type": record.get("type") or "document",
        "title": title,
        "jurisdiction": collection.source_jurisdiction.get(
            record.get("source") or "", collection.jurisdiction
        ),
        "language": language,
        "url": record.get("url"),
        "pages": [min(pages), max(pages)] if pages else [],
        "listed_title": listed.get("title"),
        "suggested": values,
        "suggested_evidence": evidence,
    }
    number = listed.get("citation") or listed.get("number")
    if number:
        document["number"] = number
    return [(document, reading)]


# --- the collection ------------------------------------------------------------------------------------

DETAILS = ("suggested", "suggested_evidence")


def split_entry(document: dict) -> tuple[dict, dict]:
    entry = {k: v for k, v in document.items() if k not in DETAILS and k != "summary"}
    if document.get("summary"):
        entry["page_count"] = document["summary"]["pages"]
        entry["flag_counts"] = document["summary"]["flags"]
    return entry, {k: document[k] for k in DETAILS if document.get(k) is not None}


def new_manifest(collection: Collection) -> dict:
    return {
        "collection": collection.name,
        "jurisdiction": collection.jurisdiction,
        "description": collection.description,
        "rights_basis": collection.rights_basis,
        "documents": [],
    }


HELD_NOTE = (
    "Not listed for review: a whole gazette or journal issue and a compilation of several instruments "
    "(until each is cut into them), and a PDF the Layout Parser read only in part. Each entry gives its reason."
)


class BucketCollection:
    """A collection's review documents in the corpus bucket, in Ghana's layout. A file whose index was
    written by this pipeline with the readings there are now is not prepared again."""

    def __init__(self, store, collection: Collection, prefix: str, pipeline: str = PIPELINE):
        self.store, self.collection, self.prefix, self.pipeline = store, collection, prefix, pipeline

    def done(self, sha: str, readings: dict | None = None) -> bool:
        name = f"{self.prefix}issues/{sha}.json"
        if not self.store.exists(name):
            return False
        index = json.loads(self.store.get(name))
        return index.get("pipeline") == self.pipeline and (index.get("readings") or {}) == (readings or {})

    def _put(self, name: str, data) -> None:
        self.store.put(name, json.dumps(data, ensure_ascii=False).encode(), "application/json", replace=True)

    def write(self, document: dict, reading_: dict, provenance: dict, sha: str) -> dict:
        folder = f"{self.prefix}files/{sha}/"
        entry, details = split_entry(document)
        entry["objects"] = f"files/{sha}/"
        self._put(f"{folder}{document['id']}.reading.json", reading_)
        self._put(f"{folder}{document['id']}.provenance.json", provenance)
        self._put(f"{folder}{document['id']}.document.json", details)
        return entry

    def finish(self, sha: str, entries: list[dict], source: str, readings: dict, held: list | None = None):
        index = {"pipeline": self.pipeline, "source": source, "documents": entries, "readings": readings}
        if held:
            index["held"] = held
        self._put(f"{self.prefix}issues/{sha}.json", index)

    def save_manifest(self, log=print) -> dict:
        """The manifest from every index. Two different files that came to one id are both kept, the
        later ones under the id with their file's fingerprint after it (their files copied to that name),
        so no text is lost; the id ledger then keeps each recorded id on its text (read only here)."""
        by_id: dict[str, list[dict]] = {}
        held: list[dict] = []
        for name in self.store.list(f"{self.prefix}issues/"):
            index = json.loads(self.store.get(name))
            held += index.get("held") or []
            for document in index.get("documents") or []:
                by_id.setdefault(document["id"], []).append(document)
        chosen: list[dict] = []
        for doc_id, group in sorted(by_id.items()):
            group.sort(key=lambda d: d["objects"])
            chosen.append(group[0])
            for other in group[1:]:
                sha8 = other["objects"].strip("/").rsplit("/", 1)[-1][:8]
                new_id = f"{doc_id}-{sha8}"
                for suffix in (".reading.json", ".provenance.json", ".document.json"):
                    old = f"{self.prefix}{other['objects']}{doc_id}{suffix}"
                    if self.store.exists(old):
                        self.store.put(
                            f"{self.prefix}{other['objects']}{new_id}{suffix}",
                            self.store.get(old),
                            "application/json",
                            replace=True,
                        )
                chosen.append({**other, "id": new_id, "kept_apart_from": doc_id})
        chosen = id_ledger.apply(
            self.store, self.collection.name, self.prefix, sorted(chosen, key=lambda d: d["id"]), log=log
        )
        manifest = {
            **new_manifest(self.collection),
            "documents": sorted(chosen, key=lambda d: d["id"]),
            "held": sorted(held, key=lambda d: d["id"]),
            "held_note": HELD_NOTE,
        }
        self._put(f"{self.prefix}manifest.json", manifest)
        return {"documents": len(manifest["documents"]), "held": len(held)}


# --- preparing the files whose readings have arrived -------------------------------------------------


def stored_object(record: dict) -> str | None:
    """The stored PDF's name in the bucket ("sources/<country>/<source>/<sha>.pdf"), else None."""
    stored = str(record.get("stored") or "")
    if not stored.endswith(".pdf"):
        return None
    return re.sub(r"^gs://[^/]+/", "", stored)


def prepare_pdfs(store, items: dict, chosen: list[str], collection: BucketCollection, log=print) -> dict:
    """Each chosen stored PDF whose Layout Parser reading is in the bucket, into the collection. A file
    not yet read waits; one read only in part, a whole issue and a compilation are held; one that fails
    is noted and the rest go on."""
    rules = collection.collection
    counts = {"prepared": 0, "documents": 0, "waiting": 0, "skipped_done": 0, "held": 0, "failed": 0}
    for item_id in chosen:
        record = items[item_id]
        sha = record.get("sha256")
        source_object = stored_object(record)
        if not sha or not source_object:
            continue
        layout = f"readings/{rules.store_country}/docai/{sha}.json"
        check = f"readings/{rules.store_country}/ocr/{sha}.json"
        if not store.exists(layout):
            counts["waiting"] += 1
            continue
        used = {"docai": True, "ocr": store.exists(check)}
        if collection.done(sha, used):
            counts["skipped_done"] += 1
            continue
        try:
            docai = json.loads(store.get(layout))
            ocr = json.loads(store.get(check)) if used["ocr"] else None
            read, whole = len(docai["pages"]), len(ocr["pages"]) if ocr else 0
            listed = record.get("listed") or {}
            docai, filled = fill_from_ocr(docai, ocr)
            reason = rules.held_types.get(record.get("type") or "") or (
                f"the Layout Parser read only {read} of its {whole} pages"
                if whole > len(docai["pages"])
                else None
            )
            if reason:
                title = " ".join(str(listed.get("title") or "").split())
                entry = {
                    "id": document_id(rules, record, title),
                    "title": title,
                    "type": record.get("type"),
                    "url": record.get("url"),
                    "source_object": source_object,
                    "reason": reason,
                }
                collection.finish(sha, [], record["source"], {**used, "docai_pages": read}, held=[entry])
                counts["held"] += 1
                continue
            reading = mark_one_reading(cloud_reading(docai, ocr), filled)
            sidecar_name = source_object[: -len(".pdf")] + ".json"
            sidecar = json.loads(store.get(sidecar_name)) if store.exists(sidecar_name) else {}
            entries = []
            for document, part_reading in documents(rules, reading, record):
                provenance = {
                    "url": record.get("url"),
                    "final_url": sidecar.get("final_url") or record.get("url"),
                    "retrieved_at": sidecar.get("retrieved_at") or record.get("last_fetched"),
                    "sha256": sha,
                    "bytes": sidecar.get("bytes") or record.get("bytes"),
                    "source": record["source"],
                    "item": item_id,
                    "source_object": source_object,
                    "listing": listed,
                    "pages": document.get("pages"),
                }
                document = {**document, "summary": part_reading["summary"], "source_object": source_object}
                entries.append(collection.write(document, part_reading, provenance, sha))
            collection.finish(
                sha, entries, record["source"], {**used, "ocr_only_pages": filled} if filled else used
            )
            counts["prepared"] += 1
            counts["documents"] += len(entries)
        except Exception as error:  # noqa: BLE001 - noted and left for a later run
            counts["failed"] += 1
            log(f"failed {item_id}: {type(error).__name__}: {str(error)[:300]}")
    return counts
