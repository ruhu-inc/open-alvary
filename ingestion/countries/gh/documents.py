"""Ghana's stored PDFs as review documents once the cloud has read them (multi-country design, Phase 3).

Ghana's files are one law or one regulator's document each (the Parliament repository's Acts, decrees and
instruments, the regulators' libraries, the Constitution), so a file is one document: its whole reading,
the Layout Parser's reconciled with the OCR's (ingestion.ng_documents.cloud_reading). Its id comes from
the official number the listing gives ("Act 1038" -> gh-act-1038-2020, "L.I. 2415" -> gh-li-2415-2020,
"PNDCL 138" -> gh-pndcl-138-1986), else from its type and title. Its details are suggested from the
listing, the catalogue's words as their evidence; a reviewer confirms them from the printed text.

One Act the repository keeps only as a Word file is read from its own words (WORD_FILES, owner, 2026-12-16:
every fetched file into staging, ready for review).

The collection is written in Nigeria's and Rwanda's layout (files/<sha256>/<id>.{reading,provenance,
document}.json, issues/<sha256>.json, manifest.json), by this module's own BucketCollection: a plain
module, so nothing in Nigeria's or Rwanda's preparation changes for Ghana.
"""

import json
import re

from ingestion import accounting, id_ledger, web_files
from ingestion.ng_documents import (  # noqa: F401 - the fill's names, kept here for Ghana's callers
    ONE_READING,
    cloud_reading,
    fill_from_ocr,
    mark_one_reading,
    ocr_lines,
    ocr_page_nodes,
)
from schema.kinds import record_kind

COUNTRY = "gh"
# The version of this preparation: a file prepared by an earlier one is prepared again.
PIPELINE = "gh-pdf-2026-12-07.1"  # 12-07: pages the Layout Parser could not read, from the OCR

RIGHTS_BASIS = (
    "Private review only. Ghanaian texts are not reviewed for publication until the rights review the owner "
    "set for before review starts (2026-12-06). The Copyright Act, 2005 (Act 690), s. 8(1) says copyright "
    "does not vest in an enactment or a court decision; the sources' own terms are in the survey of "
    "5 December 2026 (private-staging/gh-survey/)."
)
HELD_NOTE = (
    "Not listed for review: a compilation of several laws (until it is cut into them), and a PDF the Layout "
    "Parser read only in part (until it is read through). Each entry gives its reason."
)

# Official number series, as the listings write them, to the id's series.
SERIES = [
    (re.compile(r"^act\b", re.I), "act"),
    (re.compile(r"^l\.?\s*i\b", re.I), "li"),
    (re.compile(r"^c\.?\s*i\b", re.I), "ci"),
    (re.compile(r"^e\.?\s*i\b", re.I), "ei"),
    (re.compile(r"^pndc\s*l\b", re.I), "pndcl"),
    (re.compile(r"^nrcd\b", re.I), "nrcd"),
    (re.compile(r"^nlcd\b", re.I), "nlcd"),
    (re.compile(r"^smcd\b", re.I), "smcd"),
    (re.compile(r"^afrcd\b", re.I), "afrcd"),
]
NUMBER = re.compile(r"(\d+[A-Za-z]?)\s*$")
YEAR = re.compile(r"\b(1[89]\d\d|20\d\d)\b")
PUBLISHERS = {
    "parliament-repository": "Parliament of Ghana",
    "parliament-acts-list": "Parliament of Ghana",
    "osp-constitution": "Office of the Special Prosecutor",
    "judicial-service": "Judicial Service of Ghana",
    "judicial-constitution": "Judicial Service of Ghana",
    "bog": "Bank of Ghana",
    "sec": "Securities and Exchange Commission, Ghana",
    "nca": "National Communications Authority",
    "mincom": "Minerals Commission",
    "purc": "Public Utilities Regulatory Commission",
    "energycom": "Energy Commission",
    "petrocom": "Petroleum Commission",
    "nic": "National Insurance Commission",
}
# Acts the repository keeps as a Word file and in no PDF, read by ingestion.web_files.
WORD_FILES = frozenset(
    {
        # Judiciary (Retention of Revenue) Act, 2003 (Act 661)
        "6c36407db75b4ab6331d3823b160dcfa7d9ded86f09e506199d3a647967fbd7d",
    }
)
HELD_TYPES = {"compilation": "a compilation of several laws: held until it is cut into its laws"}


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")


def year_of(listed: dict) -> int | None:
    for value in (listed.get("year"), listed.get("date_issued"), listed.get("title")):
        found = YEAR.search(str(value or ""))
        if found:
            return int(found.group(1))
    return None


def official_number(listed: dict) -> tuple[str, str] | None:
    """(series, number) from the listing's official number: ("act", "1038"), ("li", "2415")."""
    number = str(listed.get("number") or (listed.get("file") or {}).get("number") or "").strip()
    for pattern, series in SERIES:
        if pattern.search(number):
            found = NUMBER.search(number)
            if found:
                return series, found.group(1).lower()
    return None


def revised(listed: dict) -> bool:
    text = " ".join(
        str(v or "")
        for v in (
            (listed.get("file") or {}).get("version"),
            listed.get("version"),
            (listed.get("file") or {}).get("name"),
        )
    )
    return bool(re.search(r"\brev(ised)?\b", text, re.I))


def title_of(listed: dict, reading: dict) -> str:
    """The listing's title, an all-capitals one in title case; else the reading's first heading."""
    title = " ".join(str(listed.get("title") or "").split())
    if title and title.isupper():
        title = re.sub(
            r"\b(Of|And|The|In|On|For|To|By|Or|A|An)\b", lambda m: m.group(1).lower(), title.title()
        )
        title = title[:1].upper() + title[1:]
    if title:
        return title
    for page in reading.get("pages") or []:
        for node in page.get("nodes") or []:
            if node.get("kind") in ("title", "heading") and (node.get("text") or "").strip():
                return " ".join(node["text"].split())[:300]
    return ""


def document_id(record: dict, title: str) -> str:
    listed = record.get("listed") or {}
    year = year_of(listed)
    found = official_number(listed)
    if found:
        series, number = found
        base = f"gh-{series}-{number}" + (f"-{year}" if year else "")
    else:
        kind = slug(record.get("type") or "document")
        base = f"gh-{kind}-{slug(title)[:90] or 'untitled'}"
        if year and str(year) not in base:
            base += f"-{year}"
    return base + ("-rev" if revised(listed) else "")


def suggested(record: dict, title: str, document_id_: str) -> tuple[dict, dict]:
    """The details the listing gives, in the record's keys, each with the catalogue as its evidence."""
    listed = record.get("listed") or {}
    source = record.get("source") or ""
    publisher = listed.get("publisher") or PUBLISHERS.get(source) or ""
    values: dict = {
        "expressions": [{"language": "en", "script": "Latn", "direction": "ltr", "this_text": "yes"}],
        "text.form": "official_website",
        "publication.kind": "official_website",
    }
    kind = record_kind(COUNTRY, record.get("type"))
    if kind:
        family, type_, subtype = kind
        values["identity.family"], values["identity.type"] = family, type_
        if subtype:
            values["identity.local_subtype"] = subtype
    if title:
        values["identity.title"] = title
    number = str(listed.get("number") or "").strip()
    if number:
        values["identity.number.value"] = number
    year = year_of(listed)
    if year:
        values["identity.year"] = str(year)
    if publisher:
        values["publication.publisher"] = publisher
        values["publication.name"] = publisher
        values["text.version.label"] = f"As published by {publisher}" + (
            " (revised edition)" if revised(listed) else ""
        )
    if record.get("url"):
        values["publication.url"] = record["url"]
    where = record.get("listing_url") or record.get("url") or source
    evidence = {
        key: {"value": value, "page": None, "evidence": f"The catalogue's listing ({where})"}
        for key, value in values.items()
    }
    return values, evidence


def documents(reading: dict, record: dict) -> list[tuple[dict, dict]]:
    """The file's one document and its reading: (manifest document, reading)."""
    listed = record.get("listed") or {}
    title = title_of(listed, reading)
    doc_id = document_id(record, title)
    values, evidence = suggested(record, title, doc_id)
    pages = [p["page"] for p in reading["pages"]]
    document = {
        "id": doc_id,
        "type": record.get("type") or "document",
        "title": title,
        "jurisdiction": COUNTRY,
        "language": "en",
        "url": record.get("url"),
        "pages": [min(pages), max(pages)] if pages else [],
        "listed_title": listed.get("title"),
        "suggested": values,
        "suggested_evidence": evidence,
    }
    number = listed.get("number")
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


def new_manifest() -> dict:
    return {
        "collection": COUNTRY,
        "jurisdiction": COUNTRY,
        "description": "Ghana: official texts for review, from the official sources the owner approved on "
        "2026-12-05 and 2026-12-06 (the Parliament repository, the Constitution, and regulators' libraries)",
        "rights_basis": RIGHTS_BASIS,
        "documents": [],
    }


class BucketCollection:
    """Ghana's review documents in the corpus bucket, in Nigeria's and Rwanda's layout. A file whose index
    was written by this pipeline with the readings there are now is not prepared again."""

    def __init__(self, store, prefix: str, pipeline: str = PIPELINE):
        self.store, self.prefix, self.pipeline = store, prefix, pipeline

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
            self.store, COUNTRY, self.prefix, sorted(chosen, key=lambda d: d["id"]), log=log
        )
        manifest = {
            **new_manifest(),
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


def prepare_pdfs(store, items: dict, chosen: list[str], collection: BucketCollection, log=print) -> dict:
    """Each chosen stored PDF whose Layout Parser reading is in the bucket, and each Word file named in
    WORD_FILES, into the collection. A PDF not yet read waits; one read only in part, and a compilation, are held; one that fails is noted and
    the rest go on."""
    counts = {"prepared": 0, "documents": 0, "waiting": 0, "skipped_done": 0, "held": 0, "failed": 0}
    for item_id in chosen:
        record = items[item_id]
        sha = record.get("sha256")
        stored = str(record.get("stored") or "")
        word = sha in WORD_FILES and stored.endswith(".docx")
        if not word and (not sha or record.get("format", "pdf") != "pdf" or not stored.endswith(".pdf")):
            continue
        layout, check = f"readings/{COUNTRY}/docai/{sha}.json", f"readings/{COUNTRY}/ocr/{sha}.json"
        if word:
            used: dict = {"word": web_files.READER}
        elif not store.exists(layout):
            counts["waiting"] += 1
            continue
        else:
            used = {"docai": True, "ocr": store.exists(check)}
        if collection.done(sha, used):
            counts["skipped_done"] += 1
            continue
        try:
            suffix = ".docx" if word else ".pdf"
            source_object = f"sources/{COUNTRY}/{record['source']}/{sha}{suffix}"
            listed = record.get("listed") or {}
            filled: list[int] = []
            if word:
                reading, reason = (
                    web_files.read(store.get(source_object), suffix, record["source"], sha),
                    None,
                )
            else:
                docai = json.loads(store.get(layout))
                ocr = json.loads(store.get(check)) if used["ocr"] else None
                read, whole = len(docai["pages"]), len(ocr["pages"]) if ocr else 0
                docai, filled = fill_from_ocr(docai, ocr)
                reason = HELD_TYPES.get(record.get("type") or "") or (
                    f"the Layout Parser read only {read} of its {whole} pages"
                    if whole > len(docai["pages"])
                    else None
                )
            if reason:
                title = " ".join(str(listed.get("title") or "").split())
                entry = {
                    "id": document_id(record, title),
                    "title": title,
                    "type": record.get("type"),
                    "url": record.get("url"),
                    "source_object": source_object,
                    "reason": reason,
                }
                collection.finish(sha, [], record["source"], {**used, "docai_pages": read}, held=[entry])
                counts["held"] += 1
                continue
            if not word:
                reading = mark_one_reading(cloud_reading(docai, ocr), filled)
            sidecar_name = source_object[: -len(suffix)] + ".json"
            sidecar = json.loads(store.get(sidecar_name)) if store.exists(sidecar_name) else {}
            found = documents(reading, record)
            # A page with printed words that no document holds, or that the Layout Parser read as empty, is
            # named in the index and the manifest, and flagged on its document (accounting.cloud_file).
            account = accounting.cloud_file(reading, [p for _, p in found])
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
                if word:
                    provenance["media_type"] = document["media_type"] = web_files.DOCX
                entries.append(collection.write(document, part_reading, provenance, sha))
            collection.finish(
                sha,
                entries,
                record["source"],
                {**used, "ocr_only_pages": filled} if filled else used,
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
