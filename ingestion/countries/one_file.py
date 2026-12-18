"""Collections whose stored files are one document each, as review documents once the cloud has read them.

South Africa's, Uganda's and OHADA's official sources, Tanzania's banking and fintech regulators and
Rwanda's financial regulators publish one law, regulation, directive or guideline per file, as Ghana's do
(ingestion.countries.gh.documents, whose rules these follow). A file is one document: its whole reading,
the Layout Parser's reconciled with the OCR's (ingestion.ng_documents.cloud_reading), pages the Layout
Parser could not read filled from the OCR and flagged as read once. Its id comes from the collection's
prefix, the listing's type and its official number and year ("Act 56 of 1991" -> za-act-56-1991), else
its title; its details are suggested from the listing, the catalogue's words as their evidence, for a
reviewer to confirm from the printed text.

Three kinds of file are not one document (owner, 2026-12-16: every fetched file into staging, ready for
review). A gazette issue or a compilation named in its collection's cuts.json is cut into the instruments
listed there, each opening at the top of its first page and ending on its last, found offline and checked
by eye; the rest of the issue stays held, with the reason the list gives. A notice printed in two official
languages one after the other (South Africa's) is cut by language (ingestion.page_language), the English
keeping the file's id; one that prints both on a page stays whole, and says which pages. And a source's
text published only as a web page is read from the page (ingestion.web_files), where WEB_FILES names it.

Held, each with its reason, and not listed for review: a whole gazette or journal issue and a compilation
of several instruments not cut, and a file the Layout Parser read only in part.

Owner, 2026-12-12: "Let's work on making these prepared in staging workbench: ... 3. Banking regulators:
Ghana, Uganda, South Africa, Tanzania, OHADA, Rwanda; 4. South Africa, Uganda, OHADA laws (outside
banking)". A collection is written in Nigeria's, Rwanda's and Ghana's layout (files/<sha256>/<id>.{reading,
provenance,document}.json, issues/<sha256>.json, manifest.json), into a new folder only.
"""

import json
import re
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from ingestion import accounting, id_ledger, page_language, web_files
from ingestion.ng_documents import cloud_reading, fill_from_ocr, mark_one_reading, part
from schema.kinds import record_kind

# The version of this preparation: a file prepared by an earlier one is prepared again.
PIPELINE = "one-file-2026-12-16.1"

PRIVATE = (
    "Private review only: not reviewed for publication until the owner approves the rights rows for "
    "this collection's sources (docs/rights-basis.md; owner 2026-12-10, rights rows before review)."
)
WHOLE_ISSUE = "a whole gazette or journal issue of many instruments: held until it is cut into them"
COMPILATION = "a compilation of several instruments: held until it is cut into them"

# Official texts published as a web page and in no PDF of their own, by file: OHADA's Treaty as signed in
# 1993 and the Treaty of Quebec that revised it in 2008, on ohada.org. A source's other pages are not texts.
WEB_FILES = frozenset(
    {
        "b5b534bb877d19e70674204d8387b91e8f431e416408f994c095f6ef8f5d7989",
        "98da232b148764275c69096f74def29894efb24df8d83dd1a217968462674e8e",
    }
)
# A file the Layout Parser refuses whole, on every try ("400 ... could not be processed" or "500 Internal
# error"), whose words are the OCR's alone, every page flagged as read once: the owner's answer for pages it
# refuses (2026-12-07, 2026-12-12), here for all of a file's.
OCR_ONLY = frozenset(
    {
        # Uganda: National Environment (Oil Spill Prevention, Preparedness and Response) Regulations, 2020
        "8c35595d262c442bac0b97fc794d5090efa04caf49e9cb8d57d4cb7a3899d4ba",
    }
)
# The languages a listing puts after a notice's title ("(English/ Afrikaans)", "[English / isiZulu]"): of
# the file, and no longer true of one of its parts.
TITLE_LANGUAGES = re.compile(
    r"[\s:]*(?:[(\[]\s*English[a-z]?\b(?:\s*/|\s+and\b|\s)|\bEnglish\s*/)\s*[^\W\d_]+\s*(?:[)\]]|$)", re.I
)
# Notices wholly in Afrikaans whose listing gives no language, prepared as English on 2026-12-12 before
# languages were told: their ids are recorded under that language, and stay so until a reviewer says.
LISTED_AS_MAIN = frozenset(
    {
        "edeebf9fe55d00d83287fe44777c3b1f620b47165891628fc53883f7296ec71d",  # GoN 7300 of 2026
        "48aafe4eb358d65f34f8ddb6a969769a19757ebfb9b249586232e96743c01fe2",  # GoN 5130 of 2024
        "0478a68f9770803d0b0cb412c8c0e8fdfc4a2d65376f5f1acf957cd4f8f30eaf",  # GoN 6550 of 2025
    }
)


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
    # Sources whose files print one text in two or more official languages, one after the other.
    split_languages: frozenset[str] = frozenset()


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
        split_languages=frozenset({"govza-notices"}),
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


@cache
def cuts(country: str) -> dict[str, dict]:
    """The collection's issues and compilations to cut, by file: {"documents": [{"pages", "type", "title",
    "id_words", "year", "language"}], "rest": the reason the remainder stays held}, "rest" absent where the
    instruments are the whole issue."""
    listed = Path(__file__).parent / country / "cuts.json"
    return json.loads(listed.read_text(encoding="utf-8")) if listed.exists() else {}


def documents(collection: Collection, reading: dict, record: dict) -> list[tuple[dict, dict]]:
    """The file's documents, each with its reading: (manifest document, reading)."""
    cut = cuts(collection.name).get(record.get("sha256") or "")
    if cut and cut["documents"]:
        return _instruments(collection, reading, record, cut["documents"])
    if record.get("source") in collection.split_languages and record.get("sha256") not in LISTED_AS_MAIN:
        return _by_language(collection, reading, record)
    return [(_document(collection, reading, record), reading)]


def _document(collection: Collection, reading: dict, record: dict) -> dict:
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
    return document


def _instruments(
    collection: Collection, reading: dict, record: dict, listed_cuts: list[dict]
) -> list[tuple[dict, dict]]:
    """An issue's instruments, each from the pages its cut gives, its details from the cut's own words."""
    issue_title = " ".join(str((record.get("listed") or {}).get("title") or "").split())
    out = []
    for one in listed_cuts:
        first, last = one["pages"]
        portion = part(reading, list(range(first, last + 1)))
        if [page["page"] for page in portion["pages"]] != list(range(first, last + 1)):
            raise ValueError(f"the issue has no pages {first}-{last}")
        listed = {
            "title": one["title"],
            "number": one.get("id_words"),  # its number as the id writes it: "002 cm" for 002/2009/CM/OHADA
            "year": one.get("year"),
            "language": one.get("language"),
            "publisher": (record.get("listed") or {}).get("publisher"),
        }
        document = _document(collection, portion, {**record, "type": one["type"], "listed": listed})
        document["listed_title"] = issue_title
        evidence = f"Pages {first}-{last} of {issue_title or 'the issue'}, as it was cut into its instruments"
        values, why = document["suggested"], document["suggested_evidence"]
        for key in ("identity.title", "identity.year", "expressions"):
            if key in why:
                why[key] = {**why[key], "page": first, "evidence": evidence}
        # The number is left to the reviewer, from the page: the cut's is only the id's words.
        document.pop("number", None)
        values.pop("identity.number.value", None)
        why.pop("identity.number.value", None)
        if record.get("type") == "gazette":
            own = {"publication.kind": "journal_officiel", "text.form": "gazette_publication"}
            if issue_title:
                own["publication.name"] = issue_title
            for key, value in own.items():
                values[key] = value
                why[key] = {"value": value, "page": first, "evidence": evidence}
        out.append((document, portion))
    ids = [document["id"] for document, _ in out]
    if len(set(ids)) != len(ids):
        raise ValueError(f"two instruments of the issue come to one id: {sorted(ids)}")
    return out


def _by_language(collection: Collection, reading: dict, record: dict) -> list[tuple[dict, dict]]:
    """A notice cut into its languages. The collection's own language keeps the file's id; each other one
    takes that id with its code after it, and each names the others as versions of one work. A notice
    with both languages on one page, where no cut falls between pages, stays one document."""
    document = _document(collection, reading, record)
    if document["language"] != collection.language:  # the listing says whose language it is
        return [(document, reading)]
    found = page_language.find(reading["pages"], collection.language)
    if found.mixed:
        document["two_language_pages"] = found.mixed
        return [(document, reading)]
    order = list(dict.fromkeys(found.pages[page["page"]] for page in reading["pages"]))
    if order == [collection.language] or not order:
        return [(document, reading)]
    work = document["id"]
    ids = {code: work if code == collection.language else f"{work}-{code}" for code in order}
    out = []
    for code in order:
        numbers = [page["page"] for page in reading["pages"] if found.pages[page["page"]] == code]
        portion = part(reading, numbers)
        title = " ".join(TITLE_LANGUAGES.sub("", document["title"]).split())
        if code != collection.language:
            title = f"{title} ({page_language.NAMES[code]})"
        expressions = [
            {
                "language": other,
                "script": "Latn",
                "direction": "ltr",
                "this_text": "yes" if other == code else "no",
            }
            for other in order
        ]
        told = {"value": expressions, "page": numbers[0], "evidence": "The words of the file's pages"}
        version = {
            **document,
            "id": ids[code],
            "title": title,
            "language": code,
            "pages": [numbers[0], numbers[-1]],
            "suggested": {**document["suggested"], "identity.title": title, "expressions": expressions},
            "suggested_evidence": {
                **document["suggested_evidence"],
                "identity.title": {**document["suggested_evidence"]["identity.title"], "value": title},
                "expressions": told,
            },
        }
        if len(order) > 1:
            version["work"] = work
            version["versions"] = ids
        out.append((version, portion))
    return out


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

    def finish(
        self,
        sha: str,
        entries: list[dict],
        source: str,
        readings: dict,
        held: list | None = None,
        left_out: list | None = None,
    ):
        index = {"pipeline": self.pipeline, "source": source, "documents": entries, "readings": readings}
        if held:
            index["held"] = held
        if left_out:  # the file's pages with printed words in no document, and why (accounting.cloud_file)
            index["left_out"] = left_out
        self._put(f"{self.prefix}issues/{sha}.json", index)

    def save_manifest(self, log=print) -> dict:
        """The manifest from every index. Two different files that came to one id are both kept, the
        later ones under the id with their file's fingerprint after it (their files copied to that name),
        so no text is lost; the id ledger then keeps each recorded id on its text (read only here)."""
        by_id: dict[str, list[dict]] = {}
        held: list[dict] = []
        indexes = []
        for name in self.store.list(f"{self.prefix}issues/"):
            index = json.loads(self.store.get(name))
            indexes.append((name, index))
            held += index.get("held") or []
            for document in index.get("documents") or []:
                by_id.setdefault(document["id"], []).append(document)
        chosen: list[dict] = []
        apart: dict[tuple[str, str], str] = {}  # (a file, an id it gave) -> the id it is kept under
        for doc_id, group in sorted(by_id.items()):
            group.sort(key=lambda d: d["objects"])
            chosen.append(group[0])
            for other in group[1:]:
                sha8 = other["objects"].strip("/").rsplit("/", 1)[-1][:8]
                new_id = f"{doc_id}-{sha8}"
                apart[(other["objects"], doc_id)] = new_id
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
        for document in chosen:  # language versions name each other by id
            if isinstance(document.get("versions"), dict):
                document["versions"] = {
                    code: apart.get((document["objects"], i), i) for code, i in document["versions"].items()
                }
        chosen = id_ledger.apply(
            self.store, self.collection.name, self.prefix, sorted(chosen, key=lambda d: d["id"]), log=log
        )
        for document in chosen:  # and share the work of the collection's own language, whatever its id became
            versions = document.get("versions")
            if isinstance(versions, dict):
                document["work"] = versions.get(self.collection.language) or next(iter(versions.values()))
        manifest = {
            **new_manifest(self.collection),
            "documents": sorted(chosen, key=lambda d: d["id"]),
            "held": sorted(held, key=lambda d: d["id"]),
            "held_note": HELD_NOTE,
        }
        left_out = accounting.manifest_left_out(indexes)
        if left_out:  # every page in no document, by reason and file; each file's index says how many words
            manifest["left_out"] = left_out
        self._put(f"{self.prefix}manifest.json", manifest)
        return {"documents": len(manifest["documents"]), "held": len(held)}


# --- preparing the files whose readings have arrived -------------------------------------------------


def stored_object(record: dict) -> str | None:
    """The stored PDF's name in the bucket ("sources/<country>/<source>/<sha>.pdf"), else None."""
    stored = str(record.get("stored") or "")
    if not stored.endswith(".pdf"):
        return None
    return re.sub(r"^gs://[^/]+/", "", stored)


def stored_text(record: dict) -> str | None:
    """The stored file this preparer reads: a PDF, or a web page named in WEB_FILES; else None."""
    stored = str(record.get("stored") or "")
    if record.get("sha256") in WEB_FILES and stored.endswith(".html"):
        return re.sub(r"^gs://[^/]+/", "", stored)
    return stored_object(record)


def read_web(store, source_object: str, record: dict) -> dict:
    """The reading of a web page's own text (ingestion.web_files)."""
    raw = store.get(source_object)
    return web_files.read(raw, ".html", record["source"], record["sha256"])


def prepare_pdfs(store, items: dict, chosen: list[str], collection: BucketCollection, log=print) -> dict:
    """Each chosen stored file whose reading is at hand, into the collection: a PDF once the Layout
    Parser's is in the bucket, a web page named in WEB_FILES from its own words. A PDF not yet read waits;
    one read only in part, and a whole issue and a compilation no list cuts, are held; one that fails is
    noted and the rest go on."""
    rules = collection.collection
    counts = {"prepared": 0, "documents": 0, "waiting": 0, "skipped_done": 0, "held": 0, "failed": 0}
    for item_id in chosen:
        record = items[item_id]
        sha = record.get("sha256")
        source_object = stored_text(record)
        if not sha or not source_object:
            continue
        web = not source_object.endswith(".pdf")
        layout = f"readings/{rules.store_country}/docai/{sha}.json"
        check = f"readings/{rules.store_country}/ocr/{sha}.json"
        if web:
            used: dict = {"web": web_files.READER}
        elif store.exists(layout):
            used = {"docai": True, "ocr": store.exists(check)}
        elif sha in OCR_ONLY and store.exists(check):
            used = {"docai": False, "ocr": True}
        else:
            counts["waiting"] += 1
            continue
        if collection.done(sha, used):
            counts["skipped_done"] += 1
            continue
        try:
            listed = record.get("listed") or {}
            cut = cuts(rules.name).get(sha) or {}
            filled: list[int] = []
            if web:
                reading, reason = read_web(store, source_object, record), None
            else:
                ocr = json.loads(store.get(check)) if used["ocr"] else None
                docai = (
                    json.loads(store.get(layout))
                    if used["docai"]
                    else {"sha256": sha, "version": ocr["version"], "pages": []}
                )
                read, whole = len(docai["pages"]), len(ocr["pages"]) if ocr else 0
                docai, filled = fill_from_ocr(docai, ocr)
                reason = (
                    f"the Layout Parser read only {read} of its {whole} pages"
                    if whole > len(docai["pages"])
                    else None
                )
                if not cut.get("documents"):
                    reason = cut.get("rest") or rules.held_types.get(record.get("type") or "") or reason
                if reason:
                    entry = held_entry(rules, record, source_object, reason)
                    collection.finish(sha, [], record["source"], {**used, "docai_pages": read}, held=[entry])
                    counts["held"] += 1
                    continue
                reading = mark_one_reading(cloud_reading(docai, ocr), filled)
                if not used["docai"]:
                    reading["primary"]["reader"] = "docai-ocr"
            sidecar_name = source_object.rsplit(".", 1)[0] + ".json"
            sidecar = json.loads(store.get(sidecar_name)) if store.exists(sidecar_name) else {}
            found = documents(rules, reading, record)
            # What an issue's cuts leave is still held, and named, with its pages.
            rest = None
            if cut.get("rest"):
                rest = [held_entry(rules, record, source_object, cut["rest"])]
                cut_pages = {
                    p for _, part_reading in found for p in (q["page"] for q in part_reading["pages"])
                }
                rest[0]["pages_held"] = [p["page"] for p in reading["pages"] if p["page"] not in cut_pages]
            # A page with printed words that no document holds and no held rest names, or that the Layout
            # Parser read as empty, is named in the index and the manifest, and flagged on its document
            # (accounting.cloud_file): before 2026-12-18 an issue cut without a rest lost its other pages.
            account = accounting.cloud_file(reading, [p for _, p in found], accounting.held_pages(rest))
            for _, part_reading in found:
                accounting.flag_lost_cloud_pages(part_reading, account["lost"])
            entries = []
            for document, part_reading in found:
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
                if web:
                    provenance["media_type"] = document["media_type"] = web_files.HTML
                entries.append(collection.write(document, part_reading, provenance, sha))
            collection.finish(
                sha,
                entries,
                record["source"],
                {**used, "ocr_only_pages": filled} if filled else used,
                held=rest,
                left_out=account["pages_left_out"] or None,
            )
            for reason, numbers in accounting.by_reason(account["pages_left_out"]).items():
                log(
                    f"{listed.get('title') or sha[:12]}: pages in no document ({reason}): {', '.join(map(str, numbers))}"
                )
            if account["pages_left_out"]:
                counts["pages_left_out"] = counts.get("pages_left_out", 0) + len(account["pages_left_out"])
            counts["prepared"] += 1
            counts["documents"] += len(entries)
        except Exception as error:  # noqa: BLE001 - noted and left for a later run
            counts["failed"] += 1
            log(f"failed {item_id}: {type(error).__name__}: {str(error)[:300]}")
    return counts


def held_entry(rules: Collection, record: dict, source_object: str, reason: str) -> dict:
    title = " ".join(str((record.get("listed") or {}).get("title") or "").split())
    return {
        "id": document_id(rules, record, title),
        "title": title,
        "type": record.get("type"),
        "url": record.get("url"),
        "source_object": source_object,
        "reason": reason,
    }
