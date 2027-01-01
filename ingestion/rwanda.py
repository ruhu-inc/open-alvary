"""Rwanda: the sources we catalogue and how their listings are read (docs/research/rwanda-corpus-strategy.md).

    python -m ingestion.rwanda catalogue                 # every source due, listing pages only
    python -m ingestion.rwanda catalogue --source rlrc-laws --force
    python -m ingestion.rwanda status                    # last check, last change, lag, counts

The catalogue reads listing pages only and records every listed file in the sync ledger; nothing is
downloaded. The Official Gazette (MINIJUST) is the source of record; the RLRC "Laws of Rwanda" tree
says what is in force or repealed and files each law under its subject.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import unquote

from ingestion import (
    accounting,
    corpus_store,
    filelist,
    gazette_layout,
    layout_parser,
    linked,
    ruled_tables,
    rw_gazette,
)
from ingestion.pipeline import MAX_BYTES
from ingestion.sync import Ledger, now, stamp

STAGING = Path(os.environ.get("ALVARY_RW_STAGING", "private-staging/rw"))
COUNTRY = "rw"

SOURCES = {
    "minijust-gazette": {
        "title": "Official Gazette of the Republic of Rwanda (MINIJUST archive)",
        "start": "https://www.minijust.gov.rw/official-gazette",
        "host": "https://www.minijust.gov.rw",
        "root": "/user_upload/Minijust/Official_gazettes_2/",
        "cadence": "daily",
    },
    "rlrc-laws": {
        "title": "Rwanda Law Reform Commission, Laws of Rwanda (in force, repealed, international)",
        "start": "https://www.rlrc.gov.rw/mandate/laws-of-rwanda",
        "host": "https://www.rlrc.gov.rw",
        "root": "/user_upload/RLRC/Laws_of_Rwanda_v2/",
        "cadence": "weekly",
    },
}

# --- what a file name says ---------------------------------------------------------------------------

KINDS = {
    "ol": "organic_law",
    "orl": "organic_law",
    "law": "law",
    "loi": "law",
    "loiorganique": "organic_law",
    "organiclaw": "organic_law",
    "po": "presidential_order",
    "ap": "presidential_order",  # arrêté présidentiel
    "arretepresidentiel": "presidential_order",
    "presidentialorder": "presidential_order",
    "pmo": "prime_ministers_order",
    "primeministersorder": "prime_ministers_order",
    "mo": "ministerial_order",
    "am": "ministerial_order",  # arrêté ministériel
    "arreteministeriel": "ministerial_order",
    "ministerialorder": "ministerial_order",
    "reg": "regulations",
    "regul": "regulations",
    "regulation": "regulations",
    "regulations": "regulations",
    "re": "practice_direction",
    "dl": "decree_law",
    "decretloi": "decree_law",
    "decree": "decree",
    "decret": "decree",
    "ordonnance": "ordinance",
    "ordonnanceloi": "ordinance",
    "ordonnancelegislative": "ordinance",
    "instructions": "instructions",
    "instruction": "instructions",
}
_KIND_WORDS = (
    r"Organic\s+Law|Loi\s+organique|Presidential\s+Order|Prime\s+Minister'?\s?s?\s+Order|Ministerial\s+Order"
    r"|Arr[êe]t[ée]\s+pr[ée]sidentiel|Arr[êe]t[ée]\s+minist[ée]riel|D[ée]cret[- ]loi"
    r"|Ordonnance(?:[- ]loi|\s+l[ée]gislative)?|ORL|OL|O\.\s?L|Law|Loi|P\.?\s?O|PMO|M\.?\s?O|A\.?\s?P|A\.?\s?M|REG|Regul"
    r"|Regulations?|RE|D\.?\s?L|Decree|D[ée]cret|Instructions?"
)
INSTRUMENT = re.compile(
    rf"\b({_KIND_WORDS})\b\.?\s*(?:n0|no|nº|n°|n)\.?\s*([0-9][0-9A-Za-z./-]*)",
    re.I,
)
INSTRUMENT_WITHOUT_NUMBER = re.compile(rf"\b({_KIND_WORDS})\b", re.I)
TREATY = re.compile(
    r"\b(convention|protocol|protocole|treaty|trait[ée]|charter|charte|agreement|accord|memorandum|amendment)",
    re.I,
)
TREATY_KINDS = {"protocole": "protocol", "traité": "treaty", "traite": "treaty", "charte": "charter"}


def _kind_key(word: str) -> str:
    plain = unicodedata.normalize("NFKD", word).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z]", "", plain)


OF_DATE = re.compile(r"\bof\s*(?:(\d{1,2})\s+(\d{1,2})\s+)?((?:19|20)\d\d)\b", re.I)


def _plain(name: str) -> str:
    return " ".join(re.sub(r"\.pdf$", "", name, flags=re.I).replace("_", " ").split())


def parse_rlrc(name: str, folder: str) -> dict:
    """Subject code, status, kind, number and year from an RLRC file name and its folder."""
    text = _plain(name)
    out: dict = {}
    code = re.match(r"^(\d+(?:\.\d+)*)(?:\.|\s)", text + " ")
    if code:
        out["subject_code"] = code.group(1)
    if "/Laws_in_force/" in folder:
        out["status"] = "in_force"
    elif "/Repealed_laws/" in folder:
        out["status"] = "repealed"
    elif "International_Legal_Instruments" in folder:
        out["status"] = "international"
    domain = re.search(r"/(?:Laws_in_force|Repealed_laws)/(\d+)\._([^/]+)/", folder)
    if domain:
        out["domain"] = f"{domain.group(1)} {domain.group(2).replace('_', ' ')}"
    if re.search(r"\bconstitution\b", text, re.I) and not INSTRUMENT.search(text):
        out["kind"] = "constitution"
    instrument = INSTRUMENT.search(text)
    if out.get("status") == "international":
        treaty = TREATY.search(text)
        word = treaty.group(1).lower() if treaty else "agreement"
        out["kind"] = TREATY_KINDS.get(
            word, {"accord": "agreement", "memorandum": "agreement", "amendment": "protocol"}.get(word, word)
        )
        instrument = None
    elif not instrument and "kind" not in out:
        bare = INSTRUMENT_WITHOUT_NUMBER.search(text)
        if bare and _kind_key(bare.group(1)) in KINDS:
            out["kind"] = KINDS[_kind_key(bare.group(1))]
    if instrument:
        out["kind"] = KINDS.get(_kind_key(instrument.group(1)), instrument.group(1).lower())
        out["number"] = instrument.group(2).strip(".-")
        if re.search(r"[./-]OL$", out["number"], re.I):  # "01-2012-OL", "001/2026.OL": an organic law
            out["kind"] = "organic_law"
        if out["kind"] == "organic_law" and re.search(r"B\.?O\.?R\.?U|\b19[1-5]\d\b", text):
            out["kind"] = (
                "ordinance"  # "O.L." in the Bulletin Officiel du Ruanda-Urundi: ordonnance législative
            )
        rest = text[instrument.end() :]
        dated = OF_DATE.match(rest.strip()) or OF_DATE.search(rest[:40])
        if dated:
            out["year"] = int(dated.group(3))
            if dated.group(1):
                out["date"] = f"{dated.group(3)}-{int(dated.group(2)):02d}-{int(dated.group(1)):02d}"
    if "year" not in out:
        years = re.findall(r"\b((?:19|20)\d\d)\b", text)
        if years:
            out["year"] = int(years[-1] if "kind" not in out else years[0])
    out["parsed"] = bool(out.get("kind") and out.get("year"))
    return out


def parse_gazette(name: str) -> dict:
    """Issue number, its edition (special, bis, ter) and date from a gazette file name. Names vary
    by era: "Official_Gazette_no_38_bis_of_22.09.2014", "24bis_of_11.06.2018", "Official Gazette
    nº 29 of 21/09/2020", "Igazeti ya Leta n° Idasanzwe yo ku wa 18/10/2024"."""
    text = _plain(name)
    out: dict = {}
    # One separator throughout ("14.11.2016", "21/09/2020", "29- 07- 2019", "16 05 2022" once the
    # underscores are spaces), so that an issue number followed by a date ("no 02 11.01.2021") is
    # not read as a date.
    date = re.search(
        r"(?<!\d)(\d{1,2})\s?([./-])\s?(\d{1,2})\s?\2\s?((?:19|20)?\d\d)(?!\d)", text
    ) or re.search(r"(?<!\d)(\d{1,2})( )(\d{1,2}) ((?:19|20)\d\d)(?!\d)", text)
    if date and 1 <= int(date.group(3)) <= 12 and 1 <= int(date.group(1)) <= 31:
        year = date.group(4) if len(date.group(4)) == 4 else f"20{date.group(4)}"
        out["date"] = f"{year}-{int(date.group(3)):02d}-{int(date.group(1)):02d}"
    if re.search(r"\b(sp[ée]?cial|idasanzwe|sp)\b", text, re.I):
        out["special"] = True
    edition = re.search(r"(?<=\d)\s*(bis|ter|quater)\b|\b(bis|ter|quater)\b", text, re.I)
    if edition:
        out[(edition.group(1) or edition.group(2)).lower()] = True
    number = re.search(
        r"(?:^|\bn(?:o|0|°|º|r)?\.?\s*|\bOG\s+)(\d{1,3})(?=\s*(?:bis|ter|quater)\b|\b)(?![./]\d)",
        text,
        re.I,
    )
    if number and int(number.group(1)) and not (date and number.start(1) == date.start(1)):
        out["number"] = int(number.group(1))
    out["parsed"] = bool(out.get("date") and (out.get("number") or out.get("special")))
    return out


def parse_item(source_id: str, item: dict) -> dict:
    """What a listed file's name says; a gazette whose shown name says too little is read again
    from the file name in its address, which the archive often writes more fully."""
    if source_id != "minijust-gazette":
        return parse_rlrc(item["name"], item["folder"])
    parsed = parse_gazette(item["name"])
    if not parsed["parsed"]:
        from_url = parse_gazette(unquote(item["url"].rsplit("/", 1)[-1]))
        if from_url["parsed"]:
            return from_url | {"from": "address"}
    return parsed


# --- the catalogue -----------------------------------------------------------------------------------


def catalogue(source_id: str, delay: float, max_pages: int, log=print) -> dict:
    source = SOURCES[source_id]
    run_id = f"{datetime.now(UTC).strftime('%Y-%m-%dT%H%M%S')}-catalogue-{source_id}"
    started = now()
    result = filelist.crawl(
        source["start"],
        source["root"],
        filelist.fetcher(source["host"]),
        delay=delay,
        max_pages=max_pages,
        log=log,
    )
    for item in result["files"]:
        item["size_bytes"] = filelist.size_bytes(item["size"])
        item["listed_date"] = filelist.listed_date(item["modified"])
        item["parsed"] = parse_item(source_id, item)
    ledger = Ledger(STAGING / "sync-ledger.json")
    newest = max((f["listed_date"] or "" for f in result["files"]), default="")
    changes = ledger.observe_listing(
        source_id,
        source["start"],
        source["cadence"],
        result,
        run_id,
        cursor={"newest_listed_date": newest, "files": len(result["files"])},
        at=started,
    )
    ledger.save()
    out_dir = STAGING / "catalogue"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{source_id}.json").write_text(
        json.dumps(
            {"source": source_id, **source, "checked_at": stamp(started), **result},
            ensure_ascii=False,
            indent=1,
        )
        + "\n"
    )
    total = sum(f["size_bytes"] or 0 for f in result["files"])
    summary = {
        "run": run_id,
        "source": source_id,
        "started_at": stamp(started),
        "finished_at": stamp(now()),
        "outcome": result["outcome"],
        "complete": result["complete"],
        "pages_read": result["pages_read"],
        "files": len(result["files"]),
        "bytes_listed": total,
        "unparsed": sum(1 for f in result["files"] if not f["parsed"]["parsed"]),
        "changes": {k: len(v) for k, v in changes.items()},
    }
    runs = STAGING / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    (runs / f"{run_id}.json").write_text(json.dumps({**summary, "changed_items": changes}, indent=1) + "\n")
    return summary


def reparse(source_id: str) -> dict:
    """Read the stored catalogue's names and sizes again with the current rules, without visiting
    the site."""
    path = STAGING / "catalogue" / f"{source_id}.json"
    data = json.loads(path.read_text())
    for item in data["files"]:
        item["size_bytes"] = filelist.size_bytes(item["size"])
        item["parsed"] = parse_item(source_id, item)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n")
    return {
        "source": source_id,
        "files": len(data["files"]),
        "bytes_listed": sum(f["size_bytes"] or 0 for f in data["files"]),
        "unparsed": sum(1 for f in data["files"] if not f["parsed"]["parsed"]),
    }


# --- fetching an approved selection ---------------------------------------------------------------

ALLOWED_HOSTS = {"www.rlrc.gov.rw", "www.minijust.gov.rw"}
LARGEST_GAZETTE = 128 * 1024**2  # the archive lists issues up to about 71 MB (scanned 2010s issues)


def size_limit(listed: dict) -> int:
    """The most a file may be: the usual ingestion limit, or a little over the size its listing
    shows (listings round), never more than the largest gazette allowed."""
    shown = filelist.size_bytes(listed.get("size", "")) or 0
    return max(MAX_BYTES, min(LARGEST_GAZETTE, int(shown * 1.25)))


def load_selection(path: Path) -> dict:
    """An operator-approved list of catalogue items to fetch: who approved it, when, and why."""
    selection = json.loads(Path(path).read_text())
    for key in ("approved_by", "approved_at", "purpose", "items"):
        if not selection.get(key):
            raise ValueError(f"selection {path} lacks {key}")
    return selection


RESERVE_BYTES = 30 * 1024**3  # free space left on the disk before a long fetch stops


class FetchStopped(Exception):
    """A long fetch stopped on purpose: the site refused, or the disk is nearly full."""


# Waits, in seconds, before trying a file again when the network itself fails: about an hour in all.
NETWORK_WAITS = (30, 60, 120, 300, 600, 600, 600, 600, 600)


def _signed_out(error: Exception) -> bool:
    """The Google sign-in has expired: nothing can be stored until the operator signs in again."""
    import google.auth.exceptions

    return isinstance(error, google.auth.exceptions.RefreshError)


def _network_trouble(error: Exception) -> bool:
    """A failure of the connection (name lookup, connect, timeout, a server error from the bucket,
    the Google sign-in unreachable), not of the file: worth waiting out rather than skipping."""
    import google.auth.exceptions
    import httpx
    import requests

    if isinstance(
        error,
        httpx.TransportError
        | requests.exceptions.ConnectionError
        | requests.exceptions.Timeout
        | google.auth.exceptions.TransportError,
    ):
        return True
    if isinstance(error, requests.exceptions.HTTPError) and error.response is not None:
        return error.response.status_code >= 500
    # The same from an Azure Blob container (a source website's server error is the file's failure).
    if isinstance(error, httpx.HTTPStatusError) and error.request.url.host.endswith(".blob.core.windows.net"):
        return error.response.status_code >= 500
    return isinstance(error, OSError)


DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def file_kind(data: bytes) -> tuple[str, str] | None:
    """What a fetched file is, by its bytes: a PDF (its header within the first kilobyte, as readers
    allow) or a Word document (a zip holding word/document.xml); anything else is not taken. A
    source's Word file is kept as it is: a better source than a PDF of it."""
    if b"%PDF-" in data[:1024]:
        return ".pdf", "application/pdf"
    if data.startswith(b"PK\x03\x04"):
        import io
        import zipfile

        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                if "word/document.xml" in archive.namelist():
                    return ".docx", DOCX
        except zipfile.BadZipFile:
            return None
    return None


def fetch_selection(
    selection: dict,
    delay: float = 4.0,
    log=print,
    keep_going: bool = False,
    store=None,
    keep_local: bool = True,
    sleep=time.sleep,
) -> list[dict]:
    """Fetch each selected file once: exact catalogue URLs on the allowed hosts, no redirects, the
    ingestion size limit, PDF only; stored by fingerprint with a provenance sidecar, ledger updated.

    With keep_going (a bulk run), a file that cannot be had (gone, not a PDF, larger than listed) is
    recorded and the run goes on; a refusal (401, 403, 429) still stops it at once, and so does free
    disk space falling below RESERVE_BYTES. When the network itself fails, the same file is tried
    again after a wait (NETWORK_WAITS, with a fresh connection), and after about an hour without a
    network the run stops rather than skipping everything. A run can be repeated: files already held
    are skipped."""
    import httpx

    def connect():
        return httpx.Client(timeout=120, headers={"User-Agent": filelist.user_agent()})

    ledger = Ledger(STAGING / "sync-ledger.json")
    results = []
    client = connect()
    try:
        for index, item_id in enumerate(selection["items"]):
            waits = 0
            while True:
                try:
                    results.append(
                        _fetch_one(
                            client, ledger, selection, item_id, index, delay, log, store, keep_local, sleep
                        )
                    )
                    break
                except FetchStopped:
                    raise
                except Exception as error:  # noqa: BLE001 - network waited out, file failures recorded
                    if _signed_out(error):
                        raise FetchStopped(
                            "stopped: the Google sign-in has expired; run `gcloud auth application-default login`"
                        ) from error
                    if _network_trouble(error):
                        if waits == len(NETWORK_WAITS):
                            raise FetchStopped(
                                "stopped: the network has been unavailable for about an hour"
                            ) from error
                        log(
                            f"network trouble ({type(error).__name__}); trying again in {NETWORK_WAITS[waits]} s"
                        )
                        sleep(NETWORK_WAITS[waits])
                        waits += 1
                        client.close()
                        client = connect()
                        continue
                    if not keep_going:
                        raise
                    ledger.data["items"].setdefault(item_id, {}).setdefault("history", []).append(
                        {"at": stamp(now()), "change": "fetch failed", "reason": str(error)[:300]}
                    )
                    ledger.save_items([item_id])
                    log(f"skipped {item_id}: {error}")
                    results.append({"item": item_id, "fetched": False, "error": str(error)[:300]})
                    break
    finally:
        client.close()
    return results


def _fetch_one(
    client, ledger, selection, item_id, index, delay, log, store=None, keep_local=True, sleep=time.sleep
) -> dict:
    import httpx

    record = ledger.data["items"].get(item_id)
    if record is None:
        raise ValueError(f"{item_id} is not in the catalogue")
    url = record["url"]
    parts = httpx.URL(url)
    if parts.scheme != "https" or parts.host not in ALLOWED_HOSTS:
        raise ValueError(f"{item_id}: {url} is not on an allowed host")
    held_here = (STAGING / "sources" / record["source"] / f"{record.get('sha256')}.pdf").exists()
    if record.get("sha256") and (held_here or record.get("stored")):
        return {"item": item_id, "sha256": record["sha256"], "fetched": False}
    if keep_local and shutil.disk_usage(STAGING).free < RESERVE_BYTES:
        raise FetchStopped(f"stopped: less than {RESERVE_BYTES // 1024**3} GiB free on the disk")
    if index:
        sleep(delay)
    with client.stream("GET", url, follow_redirects=False) as response:
        if response.status_code in (401, 403, 429):
            raise FetchStopped(f"stopped: the site answered {response.status_code} at {url}")
        if response.status_code != 200:
            raise ValueError(f"{item_id}: HTTP {response.status_code}")
        raw, limit = bytearray(), size_limit(record["listed"])
        for chunk in response.iter_bytes():
            raw.extend(chunk)
            if len(raw) > limit:
                raise ValueError(f"{item_id}: larger than its listing shows ({limit} bytes)")
        headers = {k: response.headers.get(k) for k in ("content-type", "last-modified", "etag")}
    kind = file_kind(bytes(raw))
    if kind is None:
        raise ValueError(f"{item_id}: not a PDF or a Word document")
    suffix, media_type = kind
    sha = hashlib.sha256(raw).hexdigest()
    sidecar = (
        json.dumps(
            {
                "item": item_id,
                "url": url,
                "listed": record["listed"],
                "retrieved_at": stamp(now()),
                "sha256": sha,
                "bytes": len(raw),
                "headers": headers,
                "selection": {k: selection[k] for k in ("approved_by", "approved_at", "purpose")},
            },
            ensure_ascii=False,
            indent=1,
        )
        + "\n"
    )
    if keep_local:
        folder = STAGING / "sources" / record["source"]
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{sha}{suffix}").write_bytes(raw)
        (folder / f"{sha}.json").write_text(sidecar)
    ledger.fetched(item_id, sha, len(raw))
    if suffix != ".pdf":
        ledger.data["items"][item_id]["format"] = suffix[1:]
    if store is not None:
        name = corpus_store.source_name(COUNTRY, record["source"], sha, suffix)
        store.put(name, bytes(raw), media_type, {"sha256": sha, "url": url})
        store.put(name[: -len(suffix)] + ".json", sidecar.encode(), "application/json")
        ledger.data["items"][item_id]["stored"] = store.uri(name)
    ledger.save_items([item_id])
    log(f"fetched {record['listed']['name']} ({len(raw) // 1024} KB)")
    return {"item": item_id, "sha256": sha, "fetched": True}


def push_held(store, log=print, staging: Path | None = None, country: str | None = None) -> int:
    """Upload to the corpus bucket every file already held here and not yet stored there (this
    country's staging folder by default; another country's when given)."""
    staging, country = staging or STAGING, country or COUNTRY
    ledger = Ledger(staging / "sync-ledger.json")
    pushed = 0
    for record in ledger.data["items"].values():
        sha = record.get("sha256")
        local = staging / "sources" / str(record.get("source")) / f"{sha}.pdf"
        if not sha or record.get("stored") or not local.exists():
            continue
        name = corpus_store.source_name(country, record["source"], sha)
        store.put(name, local.read_bytes(), "application/pdf", {"sha256": sha, "url": record["url"]})
        sidecar = local.with_suffix(".json")
        if sidecar.exists():
            store.put(name[: -len(".pdf")] + ".json", sidecar.read_bytes(), "application/json")
        record["stored"] = store.uri(name)
        pushed += 1
        log(f"stored {(record['listed'].get('name') or record['listed'].get('title') or record['url'])[:70]}")
    ledger.save()
    return pushed


def mirror_state(store, staging: Path | None = None, country: str | None = None) -> None:
    """The sync ledger, catalogues, selections and access decisions, copied to the bucket (this
    country's by default; another country's staging folder when given)."""
    staging, country = staging or STAGING, country or COUNTRY
    for path in [
        staging / "sync-ledger.json",
        *sorted((staging / "catalogue").glob("*.json")),
        *sorted((staging / "selections").glob("*.json")),
        *sorted((staging / "access").glob("*.json")),
    ]:
        if path.exists():
            name = f"state/{country}/{path.relative_to(staging)}"
            store.put(name, path.read_bytes(), "application/json", replace=True)


def bulk_selection(approved_by: str, purpose: str, sources: list[str]) -> dict:
    """Every catalogued file of the given sources not yet held, as a selection recording who approved
    it; nothing is assumed: the approver is named on the command line."""
    if not approved_by.strip():
        raise ValueError("a bulk fetch needs the approver's name")
    ledger = Ledger(STAGING / "sync-ledger.json")
    items = sorted(
        item_id
        for item_id, record in ledger.data["items"].items()
        if record.get("source") in sources and not record.get("sha256") and record.get("url")
    )
    return {
        "purpose": purpose,
        "approved_by": approved_by,
        "approved_at": stamp(now()),
        "terms": "private-staging/rw/access/pol-01-2026-10-11.json",
        "items": items,
    }


def probe_selection(selection: dict, log=print) -> list[dict]:
    """The layout of every fetched file in a selection, written beside it."""
    ledger = Ledger(STAGING / "sync-ledger.json")
    out = []
    for item_id in selection["items"]:
        record = ledger.data["items"][item_id]
        pdf = STAGING / "sources" / record["source"] / f"{record['sha256']}.pdf"
        pages = gazette_layout.probe(pdf)
        summary = gazette_layout.summary(pages)
        layout_dir = STAGING / "layout"
        layout_dir.mkdir(parents=True, exist_ok=True)
        (layout_dir / f"{record['sha256']}.json").write_text(
            json.dumps({"item": item_id, "summary": summary, "pages": pages}, indent=1) + "\n"
        )
        log(f"{record['listed']['name']}: {json.dumps(summary)}")
        out.append({"item": item_id, **summary})
    return out


COLLECTION = STAGING / "collection"
RIGHTS_BASIS = (
    "Pilot sample, private review only: acquired under the operator's POL-01 acceptance of "
    "2026-10-11 (MINIJUST and RLRC publish without terms; robots allow). Publication of text waits "
    "for the copyright check of official texts under Law n° 055/2024."
)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _rlrc_number_key(number: str | None) -> str | None:
    """Normalise an instrument's leading number while preserving bis/ter/quater suffixes:
    '006/2021' -> '6', '006bis/2021' -> '6bis', '011/01' -> '11'."""
    match = re.match(r"\s*0*(\d+)\s*(bis|ter|quater)?\b", number or "", re.I)
    if not match:
        return None
    return f"{int(match.group(1))}{(match.group(2) or '').lower()}"


def rlrc_index() -> tuple[dict, str | None]:
    """RLRC's listing by (kind, number_key, year): whether each law is filed among the laws in force or
    the repealed ones, and under which subject; and when the listing was read."""
    path = STAGING / "catalogue" / "rlrc-laws.json"
    if not path.exists():
        return {}, None
    catalogue = json.loads(path.read_text())
    index: dict = {}
    for item in catalogue["files"]:
        parsed = item["parsed"]
        num_key = _rlrc_number_key(parsed.get("number"))
        if (
            parsed.get("kind")
            and num_key
            and parsed.get("year")
            and parsed.get("status") in ("in_force", "repealed")
        ):
            index.setdefault((parsed["kind"], num_key, parsed["year"]), []).append(item)
    return index, (catalogue.get("checked_at") or "")[:10] or None


def _subjects(folder: str) -> str:
    """'…/Laws_in_force/10._Business/10.16._Telecommunication/' -> 'Business › Telecommunication'."""
    tail = re.split(r"/(?:Laws_in_force|Repealed_laws)/", folder)[-1]
    names = [re.sub(r"^[\d.]+_*", "", part).replace("_", " ").strip() for part in tail.strip("/").split("/")]
    return " › ".join(name for name in names if name)


def rlrc_status(
    index: dict, checked: str | None, kind: str, number: str, year: str | None, title: str | None = None
) -> dict:
    """Legal status and subjects suggested from RLRC's listing, where it files this instrument."""
    num_key = _rlrc_number_key(number)
    if not (num_key and year):
        return {}
    found = index.get((kind, num_key, int(year)), [])
    if len(found) > 1 and title:
        matched = [
            item
            for item in found
            if _title_overlap(title, item.get("name") or item.get("title") or "") >= SAME_TITLE
        ]
        if matched:
            found = matched
    statuses = {item["parsed"]["status"] for item in found}
    if len(statuses) != 1:
        return {}  # not listed, or listed both ways: left for the reviewer
    subjects = {_subjects(item["folder"]) for item in found if _subjects(item["folder"])}
    if len(subjects) > 1:
        # Ambiguous collision across distinct RLRC subjects (e.g. two laws sharing a number/year):
        # keep status if unanimous, but never guess the wrong subject.
        subject = ""
    else:
        subject = next(iter(subjects), "")
    status = statuses.pop()
    item = found[0]
    where = "the laws in force" if status == "in_force" else "the repealed laws"
    return {
        "status.legal": status,
        "status.as_of": checked,
        "status.note": f"RLRC's Laws of Rwanda files it among {where}"
        + (f", under {item['parsed'].get('subject_code', '')} {subject}" if subject else "")
        + f" (listing read {checked}).",
        "classification.subjects": [subject] if subject else [],
    }


# What the listing says of an instrument's status: suggested to the reviewer, never filled in.
LISTED_STATUS = ("status.legal", "status.as_of", "status.note")


# What the review list needs of a document stays in the manifest; what only its own page needs (the
# details suggested from the text, the article check, the issue) goes in <id>.document.json, so the
# manifest of tens of thousands of documents stays small enough to load at once.
# The details each document keeps beside it (<id>.document.json), not in the manifest the workbench loads
# whole: the words and page of each suggested value (2026-10-30) would have made it 120 MB, not 45.
DETAILS = (
    "suggested",
    "suggested_legal",
    "suggested_inferred",
    "suggested_evidence",
    "alignment",
    "issue",
    "also_printed_as",
)


# Gazette issues that are one text with no number and none of the headings instruments open with, by file:
# what each is, as its first page prints it (owner, 2026-12-16: every fetched file into staging).
WHOLE_ISSUES: dict[str, dict] = {
    # Official Gazette n° 29bis of 16/07/2018
    "f65a97c6a6d7dfc843ed2f483114928bccb00197f6d8bcb3aabda54e511a42f1": {
        "kind": "guideline",
        "language": "en",
        "number": "public-private-partnership-2018",
        "title": "Public Private Partnership Guidelines",
    },
}

# RLRC files whose listed text is their first pages, its heading not one the openings know, with another
# text they do know printed after it: the last page of the listed text, by file. Found 2026-12-17, when the
# second text's pages were first read and the first, until then the whole file, reached no document.
LISTED_TEXT_ENDS: dict[str, int] = {
    # Ordinance 21/130 of 5/9/1949 (one page, French and Dutch side by side), then Ordinance 21/164
    "85a7f10ed2e24bf445d3b77413cc12e483688c85ea24cde114a479b87159aa73": 1,
}


def split_entry(document: dict) -> tuple[dict, dict]:
    """A document's manifest entry (with its page and flag counts) and its details."""
    entry = {k: v for k, v in document.items() if k not in DETAILS and k != "summary"}
    summary = document.get("summary")
    if summary:
        entry["page_count"] = summary["pages"]
        entry["flag_counts"] = summary["flags"]
    return entry, {k: document[k] for k in DETAILS if document.get(k) is not None}


def work_id(kind: str, number: str, year: str | None) -> str:
    """A work's id: its kind and number, and its year where the number does not carry one (an
    order's "N° 002/01" is numbered again every year)."""
    if year and not re.search(r"(?:19|20)\d\d", number):
        number = f"{number}-{year}"
    return f"rw-{kind.replace('_', '-')}-{_slug(number)}"


# What names the Gazette issue an RLRC extract reproduces: a running header ("Official Gazette n°
# Special of 17 June 2010", "J.O. n° special du 02/12/2003") or the masthead on its first page
# ("Umwaka wa 44 n° idasanzwe Year 44 n° special / yo kuwa 08 Ukuboza 2005 of 08 December 2005").
GAZETTE_LINE = re.compile(r"(?i)official gazette|journal officiel|igazeti ya leta|(?<!\w)J\.\s?O\.")
MASTHEAD = re.compile(r"(?i)\b(?:year|umwaka\s+wa)\s+\d+\s*n\s?[°º]")


def printed_issue_date(split: list[dict]) -> str | None:
    """The date of the Gazette issue an extract prints in its running header or on its masthead,
    in figures or with the month in words; the most often printed where they differ."""
    texts = [
        line["text"] for page in split for line in page["furniture"] if GAZETTE_LINE.search(line["text"])
    ]
    if split:
        first = [line["text"] for column in split[0]["columns"] for line in column["lines"][:2]]
        if first and MASTHEAD.search(first[0]):
            texts.append(" ".join(first[:2]))
    dates = Counter(
        date for text in texts if (date := parse_gazette(text).get("date") or rw_gazette.spoken_date(text))
    )
    return dates.most_common(1)[0][0] if dates else None


def constitution_date(issue: dict, entry: dict, listed_name: str, printed: str | None = None) -> str:
    """The date a constitution, or an amendment of it, is named by: that of the Gazette issue
    printing it, so that the Gazette's copy and RLRC's extract of the same issue share one id and
    one is kept. For RLRC's extract: the issue its header or masthead prints, then the date in
    RLRC's file name, then the date its heading prints. The heading comes last, because a text
    "as amended to date" is headed with the Constitution's own date (04 June 2003) rather than its
    printing's; RLRC's names can be wrong too ("…_OF_08_MARCH_2005" for the issue of 8 December
    2005), but only where written in words, which are not read."""
    # The name's leading section number ("1.1.1.22._") is not a date.
    named = parse_gazette(re.sub(r"^[\d.]+_+", "", listed_name)).get("date")
    return issue.get("date") or printed or named or entry.get("date") or ""


def work_key(work: str) -> str:
    """A work id as a citation finds it, however the number was printed: "rw-law-028-2023" and
    "rw-law-28-2023" alike, "rw-law-53bis-2013" and "rw-law-53-bis-2013" alike."""
    return re.sub(r"(?<![0-9a-z])0+(?=\d)", "", re.sub(r"(\d)(bis|ter)\b", r"\1-\2", work))


def _title_overlap(a: str, b: str) -> float:
    wa, wb = _title_words(a), _title_words(b)
    if not wa or not wb:
        return 0.0
    return len(wa & wb) / min(len(wa), len(wb))


def _by_number(whole: list[dict]):
    """How a citation's work is found among Rwanda's: by its kind, number and year, however printed.
    Where two distinct works collide on the same key (e.g. a shared order or law number), disambiguate
    by title words or leave unlinked rather than attaching unrelated instruments."""
    by_key: dict[str, dict[str, list[str]]] = {}
    for d in whole:
        bucket = by_key.setdefault(work_key(d["work"]), {})
        titles = bucket.setdefault(d["work"], [])
        if d.get("title"):
            titles.append(d["title"])

    def find(cite: dict, source: dict) -> list[str]:
        number = cite.get("number") or ""
        year = cite.get("year")
        if not year and not re.search(r"(?:19|20)\d\d", number):
            return []
        candidates = by_key.get(work_key(work_id(cite["instrument"], number, year))) or {}
        if not candidates:
            return []
        target_text = cite.get("target") or ""
        if len(candidates) == 1:
            return [next(iter(candidates))]
        scored = [
            (max((_title_overlap(target_text, t) for t in titles), default=0.0), work)
            for work, titles in candidates.items()
        ]
        scored.sort(reverse=True)
        if scored[0][0] >= SAME_TITLE and (len(scored) == 1 or scored[0][0] > scored[1][0]):
            return [scored[0][1]]
        return []

    return find


def link_works(documents: list[dict]) -> list[dict]:
    """Each document with its links ("relations") to the earlier instruments it repeals, amends or is
    made under, found in the collection by their citations, and to the later ones that repeal or
    amend it; the instruments made under it ("enables"); and whether it is current ("currency"):
    repealed by a later text in the collection (with the words of its provision that does, and their
    page), else as RLRC's listing files it, else unknown, with the latest law in its line, what has
    amended it, and any law it was made under that is since repealed. A citation of an instrument the
    collection lacks stays as printed, without a target (ingestion.linked.link)."""
    return linked.link(documents, _by_number, listing="RLRC's listing")


# Where the same document comes from several files, the one reviewed: the Official Gazette's
# printing before a copy, then the copy with fewer scanned pages and fewer high flags.
SOURCE_RANK = {"minijust-gazette": 0, "rlrc-laws": 1}


def one_per_file(ledger: dict, items: list[str]) -> list[str]:
    """One listing entry for each stored file: RLRC lists some files twice, under two names in two
    folders, and preparing both let whichever finished last name the file's documents (their
    title, link and sometimes id changed between runs). The entry kept is the Official Gazette's
    before RLRC's, then the first by address; entries not stored are kept as they are."""
    chosen: dict[str, str] = {}
    for item in items:
        record = ledger[item]
        sha = record.get("sha256")
        if not sha:
            chosen[item] = item
            continue
        rank = (SOURCE_RANK.get(record.get("source"), 9), record.get("url") or "", item)
        held = chosen.get(sha)
        if held is None or rank < (
            SOURCE_RANK.get(ledger[held].get("source"), 9),
            ledger[held].get("url") or "",
            held,
        ):
            chosen[sha] = item
    kept = set(chosen.values())
    return [item for item in items if item in kept]


SAME_TITLE = 0.3  # the share of their title's words two printings of one instrument have in common, at least
_TITLE_FORMS = re.compile(
    r"(?i)\b(?:law|loi|itegeko|regulations?|r[eè]glement|amabwiriza|order|arr[eê]t[eé]|iteka|decree|"
    r"d[eé]cret|ordinance|ordonnance|n[°º]?|of|du|ryo|ku|wa|kuwa|the|de|la|le|les|des|on|and|et|n0)\b"
)


def _title_words(title: str) -> set[str]:
    return set(re.findall(r"[a-zà-ÿ’']{4,}", _TITLE_FORMS.sub(" ", (title or "").lower())))


def _printing_dates(docs: list[dict]) -> set[str]:
    found = set()
    for d in docs:
        # Dated by the title its heading or listing gave it (2026-11-01: a printed title, "… du 30 juin
        # 1959", put in its place renamed shared-number ordinances by their files' fingerprints).
        for match in rw_gazette.DATE.finditer(d.get("heading_title") or d.get("title") or ""):
            day, month = int(match.group(1)), int(match.group(2))
            if 1 <= day <= 31 and 1 <= month <= 12:
                found.add(f"{match.group(3)}-{month:02d}-{day:02d}")
                break
    return found


def _same_instrument(one: list[dict], other: list[dict]) -> bool:
    """Two printings of a work are one instrument unless their dates differ or their titles share
    too few words (compared in a language both have, English first). The titles compared are those
    that date them: printed titles of one form ("Ordonnance n° 441/77 … rendant exécutoire … modifiant
    l'ordonnance n° 41/291 …", and n° 441/83 the same) made different instruments one (2026-11-01)."""
    first, second = _printing_dates(one), _printing_dates(other)
    if first and second and not first & second:
        return False
    titles = [
        {d.get("language"): d.get("heading_title") or d.get("title") for d in docs if not d.get("part")}
        for docs in (one, other)
    ]
    common = [lang for lang in ("en", "fr", "rw") if lang in titles[0] and lang in titles[1]]
    if not common:
        return True  # nothing to compare: the number and year decide, as before
    a, b = _title_words(titles[0][common[0]]), _title_words(titles[1][common[0]])
    return not (a and b) or len(a & b) / len(a | b) >= SAME_TITLE


def separate_instruments(documents: list[dict]) -> tuple[list[dict], dict[str, str]]:
    """Different instruments that came to share a work, and so its ids, from separate files: two laws
    printed with one number (a misprint, or an older number read short), told apart by their dates
    and titles. The instrument dated first keeps the work and its ids; each other one takes its date
    (or its file's fingerprint) after the work, and its documents name the files they were stored
    under (``stored_as``). All of them are marked as sharing the number (``shares_number_with``), for
    the reviewer to check the number as printed. The same instrument from two files (the Gazette
    and RLRC) stays one, and one_per_id keeps one of its copies. Returns the documents and each
    renamed document's stored name by its new id."""
    by_work: dict[str, list[dict]] = {}
    for document in documents:
        by_work.setdefault(document.get("work") or document["id"], []).append(document)
    out, renamed = [], {}
    for work, docs in by_work.items():
        printings: dict[str, list[dict]] = {}
        for document in docs:
            printings.setdefault(document.get("objects") or document["id"], []).append(document)
        clusters: list[list[str]] = []
        for key in printings:
            home = next((c for c in clusters if _same_instrument(printings[key], printings[c[0]])), None)
            if home is None:
                clusters.append([key])
            else:
                home.append(key)
        if len(clusters) < 2:
            out.extend(docs)
            continue

        def dated(cluster: list[str], printings: dict = printings) -> str:
            return min((d for key in cluster for d in _printing_dates(printings[key])), default="")

        clusters.sort(key=lambda c: (dated(c) or "9999", min(c)))
        names = [work]
        for cluster in clusters[1:]:
            name = f"{work}-{dated(cluster) or cluster[0].strip('/').rsplit('/', 1)[-1][:6]}"
            names.append(name if name not in names else f"{name}-{len(names)}")
        for name, cluster in zip(names, clusters, strict=True):
            for key in cluster:
                for document in printings[key]:
                    document = {**document, "shares_number_with": [n for n in names if n != name]}
                    if name != work and document["id"].startswith(f"{work}-"):
                        new_id = name + document["id"][len(work) :]
                        renamed[new_id] = document.get("stored_as") or document["id"]
                        document = {
                            **document,
                            "id": new_id,
                            "stored_as": renamed[new_id],
                            "work": name,
                            "versions": {
                                lang: name + v[len(work) :] if v.startswith(f"{work}-") else v
                                for lang, v in (document.get("versions") or {}).items()
                            },
                        }
                    out.append(document)
    return out, renamed


def one_per_id(documents: list[dict]) -> list[dict]:
    """The manifest's documents, one per id, the others it was found in recorded on it: the Official
    Gazette's before RLRC's, then the fewest scanned pages and high flags."""
    groups: dict[str, list[dict]] = {}
    for document in documents:
        groups.setdefault(document["id"], []).append(document)

    def rank(document: dict) -> tuple:
        source = (document.get("source_object") or "").split("/")[2:3]
        return (
            SOURCE_RANK.get(source[0] if source else "", 9),
            len(document.get("scanned_pages") or []),
            (document.get("flag_counts") or {}).get("high", 0),
            document.get("url") or "",
        )

    out = []
    for doc_id in sorted(groups):
        chosen, *others = sorted(groups[doc_id], key=rank)
        if others:
            chosen = {
                **chosen,
                "other_sources": [{k: d.get(k) for k in ("url", "source_object", "objects")} for d in others],
            }
        out.append(chosen)
    return out


class LocalCollection:
    """Review documents in a folder here (the samples): readings, provenance, the issue's PDF beside them."""

    def __init__(self, folder: Path | None = None):
        self.folder = folder or COLLECTION
        self.folder.mkdir(parents=True, exist_ok=True)

    def manifest(self) -> dict:
        path = self.folder / "manifest.json"
        return json.loads(path.read_text()) if path.exists() else new_manifest()

    def done(self, sha: str) -> bool:
        return False  # the samples are always read afresh

    def remove(self, doc_id: str) -> None:
        for suffix in (".reading.json", ".pdf", ".provenance.json", ".document.json"):
            (self.folder / f"{doc_id}{suffix}").unlink(missing_ok=True)

    def write(self, doc_id: str, reading: dict, provenance: dict, pdf: Path) -> None:
        import os
        import shutil

        (self.folder / f"{doc_id}.reading.json").write_text(
            json.dumps(reading, ensure_ascii=False, indent=1) + "\n"
        )
        target = self.folder / f"{doc_id}.pdf"
        if not target.exists():
            try:
                os.link(pdf, target)
            except OSError:
                shutil.copyfile(pdf, target)
        (self.folder / f"{doc_id}.provenance.json").write_text(
            json.dumps(provenance, ensure_ascii=False, indent=1) + "\n"
        )

    def finish_issue(
        self,
        sha: str,
        documents: list[dict],
        readings: dict | None = None,
        notices: list | None = None,
        left_out: list | None = None,
    ) -> None:
        pass

    def save_manifest(self, manifest: dict) -> None:
        light = []
        for document in link_works(manifest["documents"]):
            entry, details = split_entry(document)
            if details:
                (self.folder / f"{document['id']}.document.json").write_text(
                    json.dumps(details, ensure_ascii=False, indent=1) + "\n"
                )
            light.append(entry)
        manifest = {**manifest, "documents": light}
        (self.folder / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n")


class BucketCollection:
    """Review documents in the corpus bucket, under collections/<country>/: each document's reading
    and provenance, an index of each issue's documents (so a run resumes issue by issue), and the
    manifest assembled from those indexes. No PDF is copied: a document names its source object."""

    def __init__(self, store, prefix: str = f"collections/{COUNTRY}/"):
        self.store, self.prefix = store, prefix

    def manifest(self) -> dict:
        return new_manifest()

    def done(self, sha: str) -> bool:
        """Prepared by this version of the pipeline with the readings there are now: an index from an
        older pipeline is redone, and so is a scan prepared before its OCR or Layout Parser reading,
        and an issue whose OCR check reading has changed since (a later batch checked more pages)."""
        name = f"{self.prefix}issues/{sha}.json"
        if not self.store.exists(name):
            return False
        index = json.loads(self.store.get(name))
        if not isinstance(index, dict) or index.get("pipeline") != rw_gazette.PIPELINE:
            return False
        used = index.get("readings") or {}
        if used.get("ocr-check") != reading_fingerprint("ocr-check", sha, self.store):
            return False
        return all(
            used.get(folder) or not self.store.exists(f"readings/{COUNTRY}/{folder}/{sha}.json")
            for folder in ("ocr", "docai")
        )

    def remove(self, doc_id: str) -> None:
        pass  # a document read again is written over

    def write(self, doc_id: str, reading: dict, provenance: dict, pdf: Path) -> None:
        # Under the source file's own folder: the same law printed in a Gazette issue and held by
        # RLRC gives the same document id, and neither may overwrite the other.
        folder = f"{self.prefix}files/{provenance['sha256']}/"
        self.store.put(
            f"{folder}{doc_id}.reading.json",
            json.dumps(reading, ensure_ascii=False).encode(),
            "application/json",
            replace=True,
        )
        self.store.put(
            f"{folder}{doc_id}.provenance.json",
            json.dumps(provenance, ensure_ascii=False).encode(),
            "application/json",
            replace=True,
        )

    def finish_issue(
        self,
        sha: str,
        documents: list[dict],
        readings: dict | None = None,
        notices: list | None = None,
        left_out: list | None = None,
    ) -> None:
        light = []
        for document in documents:
            entry, details = split_entry(document)
            entry["objects"] = f"files/{sha}/"
            self.store.put(
                f"{self.prefix}files/{sha}/{document['id']}.document.json",
                json.dumps(details, ensure_ascii=False).encode(),
                "application/json",
                replace=True,
            )
            light.append(entry)
        index = {"pipeline": rw_gazette.PIPELINE, "readings": readings or {}, "documents": light}
        if notices:  # the Gazette's notices, recorded but not prepared for review (owner, 2026-10-29)
            index["notices"] = notices
        if left_out:  # the file's pages that are in no document, and why (accounting.Ledger.left_out)
            index["left_out"] = left_out
        self.store.put(
            f"{self.prefix}issues/{sha}.json",
            json.dumps(index, ensure_ascii=False).encode(),
            "application/json",
            replace=True,
        )

    def save_manifest(self, manifest: dict) -> None:
        documents, notices, left_out = [], [], {}
        for name in self.store.list(f"{self.prefix}issues/"):
            index = json.loads(self.store.get(name))
            documents += index["documents"] if isinstance(index, dict) else index  # older: a bare list
            notices += index.get("notices", []) if isinstance(index, dict) else []
            for page in index.get("left_out", []) if isinstance(index, dict) else []:
                sha = name.rsplit("/", 1)[-1].removesuffix(".json")
                left_out.setdefault(page["reason"], {}).setdefault(sha, []).append(page["page"])
        documents, renamed = separate_instruments(documents)
        for document in documents:
            stored = renamed.get(document["id"])
            if not stored:
                continue
            # The workbench reads a document by its id: a renamed one's files under its new name too.
            for suffix in (".reading.json", ".document.json", ".provenance.json"):
                source = f"{self.prefix}{document['objects']}{stored}{suffix}"
                target = f"{self.prefix}{document['objects']}{document['id']}{suffix}"
                if self.store.exists(source) and not self.store.exists(target):
                    self.store.put(target, self.store.get(source), "application/json", replace=True)
        # The id ledger keeps each recorded id on its text (ingestion.id_ledger; read only here).
        from ingestion import id_ledger

        chosen = id_ledger.apply(self.store, COUNTRY, self.prefix, one_per_id(documents), documents)
        manifest["documents"] = link_works(chosen)
        manifest["notices"] = notices
        # Every page that is in no document, by reason and file; each file's index says how many words.
        manifest["left_out"] = left_out
        self.store.put(
            f"{self.prefix}manifest.json",
            json.dumps(manifest, ensure_ascii=False).encode(),
            "application/json",
            replace=True,
        )


class AuditCollection:
    """A collection that writes nothing: each prepared file's account of where its lines went
    (ingestion.accounting), for the audit run (ingestion.prepare_job, PREPARE_MODE=audit)."""

    def __init__(self):
        self.reports: list[dict] = []

    def manifest(self) -> dict:
        return new_manifest()

    def done(self, sha: str) -> bool:
        return False

    def remove(self, doc_id: str) -> None:
        pass

    def write(self, doc_id: str, reading: dict, provenance: dict, pdf: Path) -> None:
        pass

    def finish_issue(
        self,
        sha: str,
        documents: list[dict],
        readings: dict | None = None,
        notices: list | None = None,
        left_out: list | None = None,
    ) -> None:
        for report in self.reports:
            if report["sha"] == sha:
                report["documents"] = len(documents)
                report["notices"] = sorted({n["kind"] for n in notices or []})
                # Each work's first draft of details, as the Details screen would build it from what was
                # prepared (workbench.details_audit): measured with the lines, nothing written.
                from schema.jurisdictions import registry
                from workbench import details_audit

                profiles = registry()
                report["details"] = [
                    details_audit.audit_work(document, {"jurisdiction": COUNTRY}, profiles)
                    for document in details_audit.works(documents)
                ]

    def save_manifest(self, manifest: dict) -> None:
        pass

    def account(self, sha: str, record: dict, report: dict) -> None:
        self.reports.append(
            {
                "sha": sha,
                "source": record["source"],
                "name": record["listed"]["name"],
                "url": record["url"],
                **report,
            }
        )


def new_manifest() -> dict:
    return {
        "collection": "rw",
        "jurisdiction": "rw",
        "description": "Rwanda: laws and orders from the Official Gazette and the RLRC's Laws of Rwanda",
        "rights_basis": RIGHTS_BASIS,
        "documents": [],
    }


def prepare_selection(
    selection: dict, log=print, collection=None, store=None, skip_done: bool = False, save: bool = True
) -> dict:
    """Each fetched gazette issue of a selection split into its instruments, and each instrument's
    language versions written as readings the workbench reviews, with the details read from the
    text and the check of its articles across the three languages: here (LocalCollection, the issue's
    PDF beside them) or in the corpus bucket (BucketCollection, read from and written to it)."""
    import tempfile

    ledger = Ledger(STAGING / "sync-ledger.json")
    collection = collection or LocalCollection()
    manifest = collection.manifest()
    scratch = tempfile.TemporaryDirectory(dir=STAGING)
    documents = {d["id"]: d for d in manifest["documents"]}
    summary = []
    for item_id in one_per_file(ledger.data["items"], list(selection["items"])):
        record = ledger.data["items"][item_id]
        if record["source"] not in ("minijust-gazette", "rlrc-laws") or not record.get("sha256"):
            continue
        sha = record["sha256"]
        if record.get("format", "pdf") != "pdf":
            log(f"not prepared (a Word document; not yet read by this pipeline): {record['listed']['name']}")
            continue
        if skip_done and collection.done(sha):
            continue
        # This issue is read afresh: what an earlier reading of it produced is replaced.
        for stale in [k for k, d in documents.items() if d.get("url") == record["url"]]:
            collection.remove(stale)
            del documents[stale]
        source_object = corpus_store.source_name(COUNTRY, record["source"], sha)
        pdf = STAGING / "sources" / record["source"] / f"{sha}.pdf"
        if pdf.exists():
            sidecar = json.loads(pdf.with_suffix(".json").read_text())
        elif store is not None and record.get("stored"):
            pdf = Path(scratch.name) / "issue.pdf"
            pdf.write_bytes(store.get(source_object))
            sidecar = json.loads(store.get(source_object[: -len(".pdf")] + ".json"))
        else:
            continue
        words = gazette_layout.text_layer(pdf)
        # Scanned pages our OCR has read: its words and their places, in place of the scan's own
        # text layer (often none, or someone else's OCR), laid out like any other page.
        ocr_pages: set[int] = set()
        ocr = stored_reading("ocr", sha, store)
        for number, page in (ocr or {}).get("pages", {}).items():
            if int(number) <= len(words):
                words[int(number) - 1] = gazette_layout.from_ocr(page, words[int(number) - 1])
                ocr_pages.add(int(number))
        layouts = [len(gazette_layout.columns(page)) for page in words]
        split = rw_gazette.split_issue(words, ruled_tables.document_tables(pdf, words, layouts))
        scanned = ruled_tables.image_pages(pdf)
        # Scanned pages the Layout Parser has read: its words checked against the OCR's, in the
        # OCR's layout; where they differ, its words are taken and the difference flagged.
        layout = stored_reading("docai", sha, store)
        if layout:
            readings = layout["pages"]
            if isinstance(readings, dict):  # its inline maths read as words (layout_parser.plain_maths)
                readings = {number: layout_parser.plain_maths_page(page) for number, page in readings.items()}
            split = [
                rw_gazette.correct_page(page, readings[str(page["page"])])
                if str(page["page"]) in readings
                else page
                for page in split
            ]
        split = rw_gazette.title_at_foot(split)
        # A page one of whose columns kept our OCR's words ("docai_part") still shows one_reading.
        read_pages = {page["page"] for page in split if page.get("read_by") == "docai"}
        one_reading = (ocr_pages & scanned) - read_pages
        scanned = scanned - read_pages - ocr_pages
        lost = accounting.lost_pages(words, split)
        roles = rw_gazette.annex_pages(split)
        cover_pages = {page["page"] for page in split if page["layout"] == "cover"}
        # A Gazette issue's front page (its masthead and contents, shared by its instruments) is the issue's
        # own front matter: recorded, and kept out of the instruments' text, where its contents would read
        # as their headings. An RLRC file's cover is its one text's own (below), as is a whole issue's.
        whole = WHOLE_ISSUES.get(sha)
        front_pages = cover_pages if record["source"] == "minijust-gazette" and not whole else set()
        for column in (column for page in split if whole for column in page["columns"]):
            column["language"] = column["language"] or whole["language"]  # a title page of few words
        streams = rw_gazette.streams(split, skip=set(roles) | front_pages)
        furniture = {page["page"]: [line["text"] for line in page["furniture"]] for page in split}

        def write_document(
            doc_id,
            reading,
            pages,
            record=record,
            sidecar=sidecar,
            pdf=pdf,
            sha=sha,
            source_object=source_object,
        ):
            """A review document: its reading, and how the issue it comes from was obtained."""
            collection.write(
                doc_id,
                reading,
                {
                    "url": record["url"],
                    "retrieved_at": sidecar["retrieved_at"],
                    "sha256": sha,
                    "bytes": sidecar["bytes"],
                    "issue": record["listed"]["name"],
                    "pages": pages,
                    "source_object": source_object,
                },
                pdf,
            )

        if record["source"] == "minijust-gazette":
            issue = parse_item("minijust-gazette", {"name": record["listed"]["name"], "url": record["url"]})
        else:
            # An RLRC file is an extract of the Gazette: its issue is in the running header.
            headers = Counter(
                text
                for texts in furniture.values()
                for text in texts
                if re.match(r"(?i)official gazette", text)
            )
            issue = parse_gazette(headers.most_common(1)[0][0]) if headers else {"parsed": False}
        # The issue an RLRC extract reproduces, as it prints it, names a constitution (constitution_date).
        printed = None if record["source"] == "minijust-gazette" else printed_issue_date(split)
        # A page turned to read its sideways text (gazette_layout.upright) is placed on its image turned back.
        sizes = {
            page["page"]: (page["width"], page["height"], words[page["page"] - 1].get("upright", 0))
            for page in split
        }
        found = rw_gazette.instruments(streams)
        ends = LISTED_TEXT_ENDS.get(sha)
        if record["source"] == "rlrc-laws" and (ends or not found):
            # An RLRC file is one text; where its heading is not one the openings know (an older
            # law, a treaty), the whole file is that text, named as RLRC lists it.
            listed = parse_item(record["source"], {**record["listed"], "url": record["url"]})
            as_listed = rw_gazette.whole_file(
                {k: [line for line in v if not ends or line["page"] <= ends] for k, v in streams.items()},
                kind=listed.get("kind") or "other",
                # Named by its year alone, many files would share one name: the file's own fingerprint
                # tells them apart.
                number=listed.get("number")
                or (f"{listed['year']}-{sha[:6]}" if listed.get("year") else sha[:12]),
                date=listed.get("date"),
                title=listing_title(record["listed"]["name"]),
            )
            for entry in as_listed:  # a number made from the file's fingerprint names nothing printed
                entry["number_made"] = not listed.get("number")
            found = as_listed + found
        if not found and whole:
            found = rw_gazette.whole_file(streams, whole["kind"], whole["number"], None, whole["title"])
            for entry in found:  # it prints no number of its own
                entry["number_made"] = True
        if found:  # a language whose heading was not recognised, found by the pages it shares (flagged)
            rw_gazette.cut_runons(streams, found)
            rw_gazette.fill_by_page(streams, found)
        if found and record["source"] == "rlrc-laws":
            # An RLRC file is one text: its cover (the title in each language, where it was adopted, the
            # order ratifying it, its Gazette) opens each language's version, marked as its cover page,
            # which is published with it (owner, 2026-10-29).
            for language in rw_gazette.LANGUAGES:
                firsts = [e["versions"][language] for e in found if language in e["versions"]]
                if firsts:
                    first = min(firsts, key=lambda v: v["start"])
                    before = streams[language][: first["start"]]
                    if before and all(line["page"] in cover_pages for line in before):
                        first["start"] = 0
                        first["pages"][0] = before[0]["page"]
        if found and record["source"] == "minijust-gazette":
            contents_before_first(streams, found)
        issue_notices = rw_gazette.notices(streams, found, record["listed"]["name"]) + [
            {"kind": "front_matter", "language": None, "start": 0, "end": 0, "pages": [page, page]}
            for page in sorted(front_pages)
        ]
        rlrc, rlrc_checked = rlrc_index()
        # Born-digital pages Google's OCR has read as a check on their text layer (owner, 2026-10-22):
        # pages read from the layer itself, never those our OCR or the Layout Parser read.
        raw_check = _stored_bytes("ocr-check", sha, store)
        check = json.loads(raw_check) if raw_check is not None else None
        check_fingerprint = hashlib.sha256(raw_check).hexdigest() if raw_check is not None else None
        check_pages = {
            page["page"]: page
            for page in (check or {}).get("pages", [])
            if page["page"] not in ocr_pages and page["page"] not in read_pages
        }
        taken: dict[str, str | None] = {}  # this issue's works, by the date of the instrument holding each
        assigned: dict[int, str] = {}  # each instrument's work, for its annexes
        for entry in found:
            lines = {lang: streams[lang][v["start"] : v["end"]] for lang, v in entry["versions"].items()}
            rw_gazette.lend_signatures(
                lines, {lang: v["pages"] for lang, v in entry["versions"].items()}, set(roles)
            )
            versions = {lang: rw_gazette.structure(lines[lang], lang) for lang in lines}
            check = rw_gazette.alignment(versions)
            rw_gazette.flag_differences(versions)
            text_checked = set().union(
                *(rw_gazette.check_text_layer(nodes, check_pages, sizes) for nodes in versions.values())
            )
            for language, nodes in versions.items():
                for node in nodes:  # the cover page's text, marked so it is published as the cover
                    if node.get("page") in cover_pages:
                        node["cover"] = True
                if entry["versions"][language].get("cut_by_page") and nodes:
                    nodes[-1].setdefault("flags", []).append(
                        {
                            "severity": "medium",
                            "kind": "version_cut_by_page",
                            "primary": "Ends where the next instrument begins in the other languages",
                        }
                    )
                if entry["versions"][language].get("by_page") and nodes:
                    nodes[0].setdefault("flags", []).append(
                        {
                            "severity": "medium",
                            "kind": "version_by_page",
                            "primary": entry["versions"][language]["title"][:200],
                            "others": {
                                lang: v["title"][:120]
                                for lang, v in entry["versions"].items()
                                if lang != language
                            },
                        }
                    )
                rw_gazette.flag_lost_pages(nodes, entry["versions"][language]["pages"], lost)
            if entry.get("title_from_listing"):
                for nodes in versions.values():
                    if nodes:
                        nodes[0].setdefault("flags", []).append(
                            {
                                "severity": "medium",
                                "kind": "title_from_listing",
                                "primary": entry["versions"][next(iter(entry["versions"]))]["title"],
                                "others": {},
                            }
                        )
            if entry.get("also_printed_as"):
                # The same law printed with two numbers (over its contents and over its body).
                for nodes in versions.values():
                    if nodes:
                        nodes[0].setdefault("flags", []).append(
                            {
                                "severity": "high",
                                "kind": "number_differs",
                                "primary": entry["number"],
                                "others": {"Printed over the contents": entry["also_printed_as"]},
                            }
                        )
            values, legal, inferred, evidence = rw_gazette.suggest(lines, entry, issue)
            if record["source"] == "rlrc-laws" and not entry.get("title_from_listing"):
                # The file's name names the text it holds: where its number or year is not the text's,
                # the reviewer is told (2026-10-29: 85 numbers and 37 years disagreed).
                named = parse_rlrc(record["listed"]["name"], unquote(record["url"]))
                differs = {}
                # Only where the name names this kind of instrument by its number: a name often names
                # another text (the law amended, the treaty an order ratifies, the Gazette's date).
                if named.get("kind") == entry["kind"] and named.get("number"):
                    if values.get("identity.number.value") and not rw_gazette.numbers_agree(
                        values["identity.number.value"], named["number"]
                    ):
                        differs["number in the file's name"] = named["number"]
                    if (
                        named.get("date")
                        and values.get("identity.year")
                        and named["date"][:4] != values["identity.year"]
                    ):
                        differs["year in the file's name"] = named["date"][:4]
                if differs:
                    for nodes in versions.values():
                        if nodes:
                            nodes[0].setdefault("flags", []).append(
                                {
                                    "severity": "medium",
                                    "kind": "file_name_disagrees",
                                    "primary": f"{values.get('identity.number.value', '')} ({values.get('identity.year', '')})",
                                    "others": differs,
                                }
                            )
            # The earlier instruments it repeals or amends; linked across the collection when the
            # manifest is assembled (link_works).
            cites = rw_gazette.cited(lines, entry)
            listing = rlrc_status(
                rlrc,
                rlrc_checked,
                entry["kind"],
                entry["number"],
                (entry.get("date") or "")[:4] or None,
                title=values.get("identity.title"),
            )
            # Its subjects are filled in; its status, as a legal fact, is suggested with the listing's words.
            values |= {k: v for k, v in listing.items() if v and k not in LISTED_STATUS}
            legal |= {
                k: {"value": listing[k], "page": None, "evidence": listing["status.note"]}
                for k in LISTED_STATUS
                if listing.get(k)
            }
            number = (
                constitution_date(issue, entry, record["listed"]["name"], printed)
                if entry["number"] == "constitution"
                else entry["number"]
            )
            work = work_id(entry["kind"], number, (entry.get("date") or issue.get("date") or "")[:4])
            if work in taken and taken[work] != entry.get("date"):
                # Two instruments of one issue printed with one number: the second takes its date,
                # as separate_instruments names one from another file, so neither replaces the other.
                work = f"{work}-{entry.get('date') or len(taken)}"
            taken.setdefault(work, entry.get("date"))
            assigned[id(entry)] = work
            for language, nodes in versions.items():
                doc_id = f"{work}-{language}"
                reading = rw_gazette.reading(
                    nodes,
                    furniture,
                    sha,
                    {
                        "alignment": check,
                        "scans_read_by_ocr": sorted(ocr_pages),
                        "scans_read_by_docai": sorted(read_pages),
                        "text_checked_by_ocr": sorted(text_checked),
                    },
                    sizes,
                    scanned,
                    one_reading,
                )
                write_document(doc_id, reading, entry["versions"][language]["pages"])
                documents[doc_id] = {
                    "id": doc_id,
                    "summary": reading["summary"],
                    "type": entry["kind"],
                    "title": document_title(entry, language, lines, values, nodes),
                    # The title its heading or file's listing gave it, which dates it among instruments
                    # sharing its number (separate_instruments), so its id stays as it was.
                    "heading_title": rw_gazette.sentence_case(entry["versions"][language]["title"]),
                    "year": int(values["identity.year"]) if values.get("identity.year") else None,
                    "jurisdiction": "rw",
                    "language": language,
                    "work": work,
                    "versions": {lang: f"{work}-{lang}" for lang in versions},
                    "url": record["url"],
                    "source_object": source_object,
                    "issue": {"name": record["listed"]["name"], **issue},
                    "pages": entry["versions"][language]["pages"],
                    "scanned_pages": sorted(
                        p
                        for p in scanned
                        if entry["versions"][language]["pages"][0]
                        <= p
                        <= entry["versions"][language]["pages"][1]
                    ),
                    "also_printed_as": entry.get("also_printed_as"),
                    **({"cites": cites} if cites else {}),
                    # Where RLRC's listing files it (in force, repealed), for its currency (link_works).
                    **({"listed": listing["status.legal"]} if listing.get("status.legal") else {}),
                    # Legal facts, each with the words (or the listing) that state it, and what is inferred
                    # rather than printed for its step, with the words it rests on: never filled in.
                    **({"suggested_legal": legal} if legal else {}),
                    **({"suggested_inferred": inferred} if inferred else {}),
                    "suggested": {
                        **values,
                        "publication.pages": "{}–{}".format(*entry["versions"][language]["pages"]),
                        "publication.url": record["url"],
                    },
                    "suggested_evidence": evidence,
                    "alignment": check,
                }
            summary.append(
                {
                    "work": work,
                    "languages": list(versions),
                    "articles": check["articles"],
                    "aligned": check["aligned"],
                }
            )
        written_annexes: set[int] = set()
        annex_languages: dict[int, set[str]] = {}
        for annex in rw_gazette.annexes(split, roles):
            parent = next(
                (e for e in found if annex["refers_to"] and e["number"] == annex["refers_to"]), None
            )
            parent = parent or next(
                (
                    e
                    for e in reversed(found)
                    if min(v["pages"][0] for v in e["versions"].values()) < annex["pages"][0]
                ),
                None,
            )
            if parent is None:
                # An annex whose instrument was not found: kept as its own document, flagged, so its
                # words reach a reviewer (before 2026-10-29 it was dropped, unseen).
                work = f"rw-annex-{sha[:12]}-{annex['annex']}"
                written_annexes.add(annex["annex"])
                annex_languages[annex["annex"]] = set(annex["versions"])
                for language, lines in annex["versions"].items():
                    doc_id = f"{work}-{language}"
                    nodes = rw_gazette.structure(lines, language, part="body")
                    rw_gazette.flag_lost_pages(nodes, [annex["pages"][0], annex["pages"][-1]], lost)
                    if nodes:
                        nodes[0].setdefault("flags", []).append(
                            {
                                "severity": "high",
                                "kind": "annex_without_instrument",
                                "primary": rw_gazette.shortened(annex["title"], 200),
                                "others": {"refers to": annex["refers_to"] or "not printed"},
                            }
                        )
                    reading = rw_gazette.reading(
                        nodes, furniture, sha, {"annex_of": None}, sizes, scanned, one_reading
                    )
                    title = annex_title(annex, language, nodes, None)
                    write_document(doc_id, reading, [annex["pages"][0], annex["pages"][-1]])
                    documents[doc_id] = {
                        "id": doc_id,
                        "summary": reading["summary"],
                        "type": "other",
                        "title": title,
                        "jurisdiction": "rw",
                        "language": language,
                        "work": work,
                        "versions": {lang: f"{work}-{lang}" for lang in annex["versions"]},
                        "url": record["url"],
                        "source_object": source_object,
                        "issue": {"name": record["listed"]["name"], **issue},
                        "pages": [annex["pages"][0], annex["pages"][-1]],
                        "scanned_pages": sorted(set(annex["pages"]) & scanned),
                    }
                continue
            written_annexes.add(annex["annex"])
            annex_languages[annex["annex"]] = set(annex["versions"])
            number = (
                constitution_date(issue, parent, record["listed"]["name"], printed)
                if parent["number"] == "constitution"
                else parent["number"]
            )
            work = assigned.get(id(parent)) or work_id(
                parent["kind"], number, (parent.get("date") or issue.get("date") or "")[:4]
            )
            part = f"annex-{annex['annex']}"
            for language, lines in annex["versions"].items():
                doc_id = f"{work}-{part}-{language}"
                nodes = rw_gazette.structure(lines, language, part="body")
                rw_gazette.flag_lost_pages(nodes, [annex["pages"][0], annex["pages"][-1]], lost)
                reading = rw_gazette.reading(
                    nodes, furniture, sha, {"annex_of": work}, sizes, scanned, one_reading
                )
                title = annex_title(annex, language, nodes, parent["kind"])
                write_document(doc_id, reading, [annex["pages"][0], annex["pages"][-1]])
                page_span = (
                    f"{annex['pages'][0]}"
                    if annex["pages"][0] == annex["pages"][-1]
                    else f"{annex['pages'][0]}–{annex['pages'][-1]}"
                )
                documents[doc_id] = {
                    "id": doc_id,
                    "summary": reading["summary"],
                    "type": parent["kind"],
                    "title": title,
                    "jurisdiction": "rw",
                    "language": language,
                    "work": work,
                    "part": part,
                    "component_role": "annex",
                    "component_key": part,
                    "component_order": int(annex["annex"]),
                    "component_title": title,
                    "component_pages": page_span,
                    "versions": {lang: f"{work}-{part}-{lang}" for lang in annex["versions"]},
                    "url": record["url"],
                    "source_object": source_object,
                    "issue": {"name": record["listed"]["name"], **issue},
                    "pages": [annex["pages"][0], annex["pages"][-1]],
                    "scanned_pages": sorted(set(annex["pages"]) & scanned),
                }
            summary.append(
                {
                    "work": work,
                    "annex": part,
                    "languages": list(annex["versions"]),
                    "pages": [annex["pages"][0], annex["pages"][-1]],
                }
            )
        account = accounting.rwanda_issue(  # where every line went
            split,
            roles,
            found,
            written_annexes,
            page_count=len(words),
            notices=issue_notices,
            front_pages=front_pages,
            lost=lost,
            annex_languages=annex_languages,
        )
        if hasattr(collection, "account"):  # an audit (AuditCollection)
            # With the pages printed sideways that were turned upright to be read (gazette_layout.upright).
            turned = [n for n, page in enumerate(words, 1) if page.get("upright")]
            collection.account(sha, record, {**account, "pages_turned": turned})
        collection.finish_issue(
            sha,
            [d for d in documents.values() if d.get("url") == record["url"]],
            {"ocr": bool(ocr), "docai": bool(layout), "ocr-check": check_fingerprint},
            notices=[
                {
                    "kind": n["kind"],
                    "language": n["language"],
                    "pages": n["pages"],
                    "issue": record["listed"]["name"],
                    "url": record["url"],
                    "source_object": source_object,
                }
                for n in issue_notices
            ],
            left_out=account["pages_left_out"],
        )
        if pdf.parent == Path(scratch.name):
            pdf.unlink(missing_ok=True)
        log(f"{record['listed']['name']}: {len(found)} instruments, {len(set(roles.values()))} annexes")
        by_reason: dict[str, list[int]] = {}
        for page in account["pages_left_out"]:
            by_reason.setdefault(page["reason"], []).append(page["page"])
        for reason, numbers in by_reason.items():
            log(f"Pages in no document ({reason}): {', '.join(map(str, numbers))}")
    scratch.cleanup()
    manifest["documents"] = sorted(documents.values(), key=lambda d: d["id"])
    enclosed = enclosed_works(manifest["documents"])
    for problem in enclosed:
        log(f"Check before approving: {problem}")
    if save:  # a cloud task prepares file by file and assembles the manifest once, at its end
        collection.save_manifest(manifest)
    return {"documents": len(manifest["documents"]), "instruments": summary, "enclosed": enclosed}


def enclosed_works(documents: list[dict]) -> list[str]:
    """Where one work's pages lie inside another's in the same file and language: one of them took the
    other's pages, as when two instruments numbered alike became one (findings 2026-11-16, item 44). A
    work's own parts (annexes) are inside it by design and are not reported."""
    by_place: dict[tuple, list[dict]] = {}
    for document in documents:
        pages = document.get("pages")
        if pages and document.get("source_object") and document.get("language"):
            by_place.setdefault((document["source_object"], document["language"]), []).append(document)
    found = []
    for (source, language), held in sorted(by_place.items()):
        for outer in held:
            for inner in held:
                if (
                    inner is not outer
                    and (inner.get("work") or inner["id"]) != (outer.get("work") or outer["id"])
                    and outer["pages"][0] <= inner["pages"][0]
                    and inner["pages"][1] <= outer["pages"][1]
                    and (outer["pages"] != inner["pages"] or outer["id"] < inner["id"])
                ):
                    found.append(
                        f"{outer['id']} (pages {outer['pages'][0]}-{outer['pages'][1]}) holds the pages of "
                        f"{inner['id']} ({inner['pages'][0]}-{inner['pages'][1]}) in {source}, {language}"
                    )
    return found


def document_title(entry: dict, language: str, lines: dict, values: dict, nodes: list[dict] = ()) -> str:
    """A document's title in its language: as its heading printed it, without a contents line's dot
    leaders. A text titled from its file's name ("1977_0_1.PDF" as "0 1") or with a fragment for a
    title ("(DUHAMIC – ADRI) » ……30", taken from a contents list) takes the title it prints in this
    language, else its details' title (2026-11-01). Written as it is cited, with the names this
    version's text (`nodes`) writes (2026-11-16: rw_gazette.cited_title)."""
    title = rw_gazette.clean_title(entry["versions"][language]["title"])
    if entry.get("title_from_listing") or not rw_gazette.is_title(title):
        printed = rw_gazette.printed_title(lines, (language,))
        if printed and rw_gazette.is_title(rw_gazette.clean_title(printed[0])):
            title = rw_gazette.clean_title(printed[0])
        elif not rw_gazette.is_title(title) and values.get("identity.title"):
            return values["identity.title"]
    treaty = values.get("identity.family") == "treaty"
    own = list(nodes)
    return rw_gazette.cited_title(title, rw_gazette.names_in(own, language), language, treaty, own)


def contents_before_first(streams: dict[str, list[dict]], found: list[dict]) -> None:
    """A Gazette instrument whose title begins at the foot of the front page (kept out of the
    instruments' text) goes on over the next page, above its contents: "ORGANIC LAW N° 13/2008 OF" on
    Gazette n° 11 of 01/06/2008's front page, the rest of its title and its contents on pages 2 to 4. No
    opening is read there, so before 2026-11-18 those pages were in no document. In each language they
    open the first instrument, which prints its title again over its body, where it prints no contents
    of its own and no notice stands between. A version reaches back only to a page where another
    language of the same instrument begins (as it is or so reaching back): in -i (2026-11-18) a
    Kinyarwanda order whose English and French begin on page 34 reached back to page 3 over pages no
    instrument was read in."""
    reach: dict[tuple[int, str], int] = {}  # (instrument, language): the page its version would begin
    for language in rw_gazette.LANGUAGES:
        firsts = [(k, e["versions"][language]) for k, e in enumerate(found) if language in e["versions"]]
        if not firsts:
            continue
        k, first = min(firsts, key=lambda kv: kv[1]["start"])
        before = streams.get(language, [])[: first["start"]]
        own = streams.get(language, [])[first["start"] : first["end"]]
        if (
            before
            and any(rw_gazette.CONTENTS.match(line["text"].strip()) for line in before)
            and not any(rw_gazette.CONTENTS.match(line["text"].strip()) for line in own)
            and not any(rw_gazette.notice_kind(line["text"]) for line in before)
        ):
            reach[(k, language)] = before[0]["page"]
    for (k, language), page in reach.items():
        others = [
            reach.get((k, other), version["pages"][0])
            for other, version in found[k]["versions"].items()
            if other != language
        ]
        if any(start <= page for start in others):
            version = found[k]["versions"][language]
            version["start"] = 0
            version["pages"][0] = page


def annex_title(annex: dict, language: str, nodes: list[dict], kind: str | None) -> str:
    """An annex's title in one language: its own heading (rw_gazette.annex_heading), written as its
    instrument's title is cited (a treaty's in English in title case), with the names its text writes."""
    heading = annex["headings"].get(language) or rw_gazette.shortened(annex["title"], 200)
    treaty = rw_gazette.FAMILY.get(kind or "") == "treaty"
    own = list(nodes)
    cited = rw_gazette.cited_title(heading, rw_gazette.names_in(own, language), language, treaty, own)
    # "ANNEX I:" is no "Annex i:": the numeral of an annex keeps its capitals (cited_title keeps two or more).
    cited = re.sub(
        r"(?i)^((?:annex(?:e|ure)?|appendix|schedule|umugereka)\s+)([ivxlc]{1,6})\b",
        lambda m: m.group(1) + m.group(2).upper(),
        cited,
    )
    return cited if rw_gazette.ANNEX_WORD.match(cited) else f"Annex: {cited}"


def listing_title(name: str) -> str:
    """A title from a source's file name: "10.4.3.1.__LOI_DU_19_FEVRIER_1964_RELATIVE_AU_SOINS_MEDICAUX
    -J.O._N0_5-1.3.1964.pdf" -> "LOI DU 19 FEVRIER 1964 RELATIVE AU SOINS MEDICAUX-J.O. N0 5-1.3.1964"."""
    title = re.sub(r"\.(pdf|docx?)$", "", name, flags=re.I)
    title = re.sub(r"^\d+(?:\.\d+)*\.?_*", "", title)  # RLRC's subject code
    return re.sub(r"\s+", " ", title.replace("_", " ")).strip()


def _stored_bytes(folder: str, sha: str, store=None) -> bytes | None:
    local = STAGING / folder / f"{sha}.json"
    if local.exists():
        return local.read_bytes()
    remote = f"readings/{COUNTRY}/{folder}/{sha}.json"
    if store is not None and store.exists(remote):
        return store.get(remote)
    return None


def stored_reading(folder: str, sha: str, store=None) -> dict | None:
    """A file's reading by one of the services (folder "ocr", "docai", or "ocr-check" for the OCR that
    checks born-digital pages), here or in the bucket."""
    raw = _stored_bytes(folder, sha, store)
    return json.loads(raw) if raw is not None else None


def reading_fingerprint(folder: str, sha: str, store=None) -> str | None:
    """The SHA-256 of a file's stored reading, or None: an issue's index records the OCR check reading
    it was prepared with, so a reading that grows (a later batch) prepares the issue again."""
    raw = _stored_bytes(folder, sha, store)
    return hashlib.sha256(raw).hexdigest() if raw is not None else None


def scanned_in_survey() -> dict[str, int]:
    """The ledger items whose file the survey found scanned pages in, with how many: one item per
    file (a file listed in several folders or by both sources is read once)."""
    found = {}
    for path in sorted((STAGING / "survey").glob("*.json")):
        row = json.loads(path.read_text())
        if row.get("scanned_pages"):
            found[row["item"]] = row["scanned_pages"]
    return found


WORKLIST = f"work/{COUNTRY}/scan-reading.json"


def scan_worklist(approval: dict) -> dict:
    """The files whose scanned pages the cloud job reads (scan_job): every file the survey found
    scans in, once each (a file in several folders or both sources is read once), largest first so
    that the job's tasks share the pages evenly, with the operator's approval of the budget."""
    ledger = Ledger(STAGING / "sync-ledger.json")
    files, seen = [], set()
    for item_id, pages in scanned_in_survey().items():
        record = ledger.data["items"].get(item_id, {})
        sha = record.get("sha256")
        if not sha or sha in seen or not record.get("stored") or record.get("format", "pdf") != "pdf":
            continue
        seen.add(sha)
        files.append(
            {
                "item": item_id,
                "source": record["source"],
                "sha256": sha,
                "name": record["listed"]["name"],
                "scanned_pages": pages,
            }
        )
    files.sort(key=lambda f: (-f["scanned_pages"], f["sha256"]))
    return {
        "made_at": stamp(now()),
        "approval": approval,
        "pages": sum(f["scanned_pages"] for f in files),
        "files": files,
    }


def scan_progress(store) -> dict:
    """How far the cloud reading has come: per reader, the work list's files and pages read so far."""
    worklist = json.loads(store.get(WORKLIST))
    out = {"files": len(worklist["files"]), "pages": worklist["pages"]}
    for kind, folder in (("ocr", "ocr"), ("layout", "docai")):
        done = {
            name.rsplit("/", 1)[-1][: -len(".json")] for name in store.list(f"readings/{COUNTRY}/{folder}/")
        }
        read = [f for f in worklist["files"] if f["sha256"] in done]
        out[kind] = {"files": len(read), "pages": sum(f["scanned_pages"] for f in read)}
    return out


CHECK_WORKLIST = f"work/{COUNTRY}/ocr-check.json"
CHECK_PROFILE = "oa-ocr-check-1"


def check_worklist(store, approval: dict) -> dict:
    """The born-digital pages whose text layer Google's OCR checks in the cloud (scan_job,
    SCAN_READER=check), with the operator's approval of the budget: of every issue read from its own
    text layer (an issue with an OCR or Layout Parser reading has its two readings), the pages of its
    documents not yet checked, largest first so that the job's tasks share the pages evenly."""
    from concurrent.futures import ThreadPoolExecutor

    manifest = json.loads(store.get(f"collections/{COUNTRY}/manifest.json"))
    wanted: dict[str, set[int]] = {}
    sources: dict[str, str] = {}
    for document in manifest["documents"]:
        if not document.get("objects"):
            continue
        sha = document["objects"].split("/")[1]
        first, last = (document.get("pages") or [0, -1])[:2]
        wanted.setdefault(sha, set()).update(range(first, last + 1))
        sources[sha] = document["source_object"]

    def checked(sha: str) -> tuple[str, set[int] | None]:
        index = json.loads(store.get(f"collections/{COUNTRY}/issues/{sha}.json"))
        used = index.get("readings") or {} if isinstance(index, dict) else {}
        if used.get("ocr") or used.get("docai"):
            return sha, None
        name = f"readings/{COUNTRY}/ocr-check/{sha}.json"
        pages = json.loads(store.get(name))["pages"] if store.exists(name) else []
        return sha, {page["page"] for page in pages}

    with ThreadPoolExecutor(16) as pool:
        done = dict(pool.map(checked, sorted(wanted)))
    files = [
        {"sha256": sha, "source_object": sources[sha], "pages": sorted(wanted[sha] - done[sha])}
        for sha in sorted(wanted)
        if done[sha] is not None and wanted[sha] - done[sha]
    ]
    files.sort(key=lambda f: (-len(f["pages"]), f["sha256"]))
    return {
        "made_at": stamp(now()),
        "approval": approval,
        "pages": sum(len(f["pages"]) for f in files),
        "files": files,
    }


def check_layers(store, worklist: list[dict], max_pages: int, log=print, reader=None) -> dict:
    """Born-digital pages checked by Google's OCR in the cloud: each file's listed pages not yet
    checked and not pictures (a scanned page has its own two readings), cut into one PDF inside this
    job's container, read, and merged by page into the file's stored check reading
    (readings/<country>/ocr-check/<sha256>.json), which keeps every page read before: a stored reading
    that cannot be read fails its file rather than be replaced. A file whose pages are all checked is
    skipped, so a stopped run is simply run again. No file is started that would take the pages read
    past `max_pages`; an expired sign-in or a refusal (billing, permission), or five failures in a row,
    stop the run."""
    import tempfile
    from io import BytesIO

    import google.api_core.exceptions
    from pypdf import PdfReader, PdfWriter

    from ingestion import readers

    if reader is None:
        reader = readers.DocOCRReader()
        reader.preflight()
    stopping = (
        google.api_core.exceptions.PermissionDenied,
        google.api_core.exceptions.Unauthenticated,
        google.api_core.exceptions.Forbidden,
    )
    pages_read = in_a_row = 0
    failed, stop, files_read = [], None, 0
    for item in worklist:
        sha, name = item["sha256"], f"readings/{COUNTRY}/ocr-check/{item['sha256']}.json"
        try:
            earlier = json.loads(store.get(name))["pages"] if store.exists(name) else []
            left = sorted(set(item["pages"]) - {page["page"] for page in earlier})
            if not left:
                continue
            if pages_read + len(left) > max_pages:
                stop = "budget"
                break
            with tempfile.TemporaryDirectory() as scratch:
                pdf = Path(scratch) / "file.pdf"
                pdf.write_bytes(store.get(item["source_object"]))
                pictures = ruled_tables.image_pages(pdf)
                source = PdfReader(str(pdf))
                left = [n for n in left if n not in pictures and 1 <= n <= len(source.pages)]
                if not left:
                    continue
                writer = PdfWriter()
                for number in left:
                    writer.add_page(source.pages[number - 1])
                buffer = BytesIO()
                writer.write(buffer)
                part = Path(scratch) / "pages.pdf"
                part.write_bytes(buffer.getvalue())
                reading = reader.read(part)
            if len(reading.pages) != len(left):
                raise ValueError(f"{len(reading.pages)} pages read of {len(left)}")
            pages = {page["page"]: page for page in earlier}
            pages.update(
                {number: {**page, "page": number} for number, page in zip(left, reading.pages, strict=True)}
            )
            kept = {
                "profile": CHECK_PROFILE,
                "purpose": "an independent reading of born-digital pages, checking their text layer",
                "processor": reader.version(),
                "read_at": stamp(now()),
                "pages": [pages[number] for number in sorted(pages)],
            }
            store.put(name, json.dumps(kept, ensure_ascii=False).encode(), "application/json", replace=True)
            pages_read += len(left)
            files_read += 1
            in_a_row = 0
            log(f"{sha[:12]}: {len(left)} pages checked ({pages_read} so far)")
        except stopping as error:
            stop = f"refused: {type(error).__name__}"
            break
        except Exception as error:  # noqa: BLE001 - one file's failure is noted; the run goes on
            failed.append({"sha256": sha, "error": f"{type(error).__name__}: {str(error)[:200]}"})
            log(f"{sha[:12]}: failed ({type(error).__name__})")
            in_a_row += 1
            if in_a_row >= 5:
                stop = "five failures in a row"
                break
    return {"files": files_read, "pages": pages_read, "failed": failed, "stopped": stop}


def read_scans(
    selection: dict | None = None,
    log=print,
    store=None,
    max_pages: int | None = None,
    files_at_once: int = 1,
    reader=None,
    kind: str = "layout",
    again: bool = False,
    worklist: list[dict] | None = None,
) -> dict:
    """Every scanned page of the selection's files (or, without a selection, of every file the survey
    found scans in) read by Document AI (billed): the pages are put in one PDF per file, read, and
    the reading kept per page in <kind>/<sha256>.json and in the corpus bucket (readings/rw/<kind>/).
    A file already read is not read again, unless `again` (a selection's files only: a reader
    improved since). In the cloud (scan_job) the files come as a `worklist` instead: each with its
    item, source, fingerprint, name and scanned pages, so no ledger or survey is needed there.

    Two readings, `kind`: "ocr" (Enterprise Document OCR: every word with its place, from which the
    page is laid out as a text layer would be) and "layout" (the Layout Parser: the words and
    structure that check the OCR's words; its folder is docai/).

    `max_pages` is the approved budget: no file is started that would take the pages read past it.
    Several files are read at once (each in short requests side by side). A failed file is noted
    and the run goes on; an expired sign-in, a refusal (billing, permission) or five failures in a
    row stop it, and a repeated run resumes."""
    import tempfile
    from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
    from io import BytesIO

    import google.api_core.exceptions
    from pypdf import PdfReader, PdfWriter

    from ingestion import readers

    folder = {"layout": "docai", "ocr": "ocr"}[kind]
    if reader is None:
        reader = readers.DocAIReader() if kind == "layout" else readers.DocOCRReader()
        reader.preflight()
    out_dir = STAGING / folder
    out_dir.mkdir(parents=True, exist_ok=True)
    if worklist is not None:
        records = {
            w["item"]: {
                "source": w["source"],
                "sha256": w["sha256"],
                "stored": True,
                "listed": {"name": w["name"]},
            }
            for w in worklist
        }
        expected = {w["item"]: w["scanned_pages"] for w in worklist}
    else:
        records = Ledger(STAGING / "sync-ledger.json").data["items"]
        expected = scanned_in_survey() if selection is None else dict.fromkeys(selection["items"], 0)
    already = set()
    if store is not None:
        already = {
            name.rsplit("/", 1)[-1][: -len(".json")] for name in store.list(f"readings/{COUNTRY}/{folder}/")
        }
    queue, seen = [], set()
    for item_id, pages in expected.items():
        record = records.get(item_id, {})
        sha = record.get("sha256")
        if not sha or sha in seen or record.get("format", "pdf") != "pdf":
            continue
        seen.add(sha)
        if not again and (sha in already or (out_dir / f"{sha}.json").exists()):
            continue
        queue.append((item_id, record, sha, pages))

    def read_one(record: dict, sha: str) -> int:
        with tempfile.TemporaryDirectory(dir=STAGING) as scratch:
            pdf = STAGING / "sources" / record["source"] / f"{sha}.pdf"
            if not pdf.exists():
                if store is None or not record.get("stored"):
                    return 0
                pdf = Path(scratch) / "file.pdf"
                pdf.write_bytes(store.get(corpus_store.source_name(COUNTRY, record["source"], sha)))
            scanned = sorted(ruled_tables.image_pages(pdf))
            if not scanned:
                return 0
            source = PdfReader(str(pdf))
            writer = PdfWriter()
            for number in scanned:
                writer.add_page(source.pages[number - 1])
            buffer = BytesIO()
            writer.write(buffer)
            part = Path(scratch) / "scanned.pdf"
            part.write_bytes(buffer.getvalue())
            reading = reader.read(part)
        kept = {
            "sha256": sha,
            "reader": kind,
            "version": reader.version(),
            "read_at": stamp(now()),
            "pages": {
                str(number): {k: v for k, v in page.items() if k != "page"}
                for number, page in zip(scanned, reading.pages, strict=True)
            },
            # The service's own layout, kept so a converter fix needs no new (billed) reading.
            **({"layout": reading.raw["layout"]} if getattr(reading, "raw", {}).get("layout") else {}),
        }
        target = out_dir / f"{sha}.json"
        target.write_text(json.dumps(kept, ensure_ascii=False) + "\n")
        if store is not None:
            store.put(
                f"readings/{COUNTRY}/{folder}/{sha}.json",
                target.read_bytes(),
                "application/json",
                replace=True,
            )
        return len(scanned)

    stopping = (
        google.api_core.exceptions.PermissionDenied,
        google.api_core.exceptions.Unauthenticated,
        google.api_core.exceptions.Forbidden,
    )
    pages_read = reserved = in_a_row = 0
    failed, stop = [], None
    with ThreadPoolExecutor(max_workers=max(files_at_once, 1)) as pool:
        running = {}
        while (queue and stop is None) or running:
            while queue and stop is None and len(running) < max(files_at_once, 1):
                item_id, record, sha, pages = queue[0]
                if max_pages is not None and reserved + pages > max_pages:
                    stop = f"stopped at the approved budget of {max_pages} pages"
                    break
                queue.pop(0)
                reserved += pages
                running[pool.submit(read_one, record, sha)] = (item_id, record, pages)
            if not running:
                break
            done, _ = wait(running, return_when=FIRST_COMPLETED)
            for future in done:
                item_id, record, pages = running.pop(future)
                name = record["listed"]["name"][:60]
                try:
                    read = future.result()
                except Exception as error:  # noqa: BLE001 - a failed file is noted; a refusal stops the run
                    reserved -= pages
                    if _signed_out(error):
                        stop = "stopped: the Google sign-in has expired; run `gcloud auth application-default login`"
                    elif isinstance(error, stopping):
                        stop = f"stopped: Document AI refused ({type(error).__name__}: {str(error)[:200]})"
                    else:
                        failed.append(
                            {"item": item_id, "error": f"{type(error).__name__}: {str(error)[:300]}"}
                        )
                        in_a_row += 1
                        log(f"failed {name}: {failed[-1]['error']}")
                        if in_a_row >= 5:
                            stop = "stopped: five files in a row failed"
                    continue
                in_a_row = 0
                reserved += read - pages
                pages_read += read
                log(f"{name}: {read} scanned pages read ({pages_read} in all)")
    if stop:
        log(stop)
    return {"pages_read": pages_read, "failed": failed, "left": len(queue), "stopped": stop}


def read_listed(
    store, kind: str, files: list[dict], max_pages: int, log=print, reader=None, group_size: int = 25
) -> dict:
    """The pages a work list names, and no others, read by one of the services and added to each file's
    stored reading (readings/rw/<ocr|docai>/<sha256>.json, its pages by number). read_scans reads whole
    files, skips a file already read in part, and takes a page for a scan only where pictures cover most
    of it: 507 pages with words were left unread so (the list of 2026-12-17). A page already stored is
    never read again or replaced; a stored reading that cannot be read fails its file. Each group of
    pages is saved before the next is read, so a run again resumes; no group is sent that would take the
    pages past `max_pages`."""
    import tempfile
    from io import BytesIO

    import google.api_core.exceptions
    from pypdf import PdfReader, PdfWriter

    from ingestion import readers

    if reader is None:
        reader = readers.DocAIReader() if kind == "layout" else readers.DocOCRReader()
        reader.preflight()
    stopping = (
        google.api_core.exceptions.PermissionDenied,
        google.api_core.exceptions.Unauthenticated,
        google.api_core.exceptions.Forbidden,
    )
    folder = {"layout": "docai", "ocr": "ocr"}[kind]
    sent = read = 0
    failed, stop = [], None
    for item in files:
        sha = item["sha256"]
        name = f"readings/{COUNTRY}/{folder}/{sha}.json"
        try:
            kept = (
                json.loads(store.get(name))
                if store.exists(name)
                else {"sha256": sha, "reader": kind, "version": reader.version(), "pages": {}}
            )
            if not isinstance(kept["pages"], dict):
                raise ValueError("a stored reading of another form")
            left = [n for n in item["pages"] if str(n) not in kept["pages"]]
            if not left:
                continue
            source = PdfReader(BytesIO(store.get(corpus_store.source_name(COUNTRY, item["source"], sha))))
            if not 1 <= min(left) <= max(left) <= len(source.pages):
                raise ValueError(f"a listed page is not in the file's {len(source.pages)}")
            for at in range(0, len(left), group_size):
                group = left[at : at + group_size]
                if sent + len(group) > max_pages:
                    stop = f"stopped at the approved budget of {max_pages} pages"
                    break
                sent += len(group)
                with tempfile.TemporaryDirectory() as scratch:
                    writer = PdfWriter()
                    for number in group:
                        writer.add_page(source.pages[number - 1])
                    part = Path(scratch) / "pages.pdf"
                    with part.open("wb") as out:
                        writer.write(out)
                    reading = reader.read(part)
                pages = {
                    str(number): {k: v for k, v in page.items() if k != "page"}
                    for number, page in zip(group, reading.pages, strict=True)
                }
                run = {"pages": group, "read_at": stamp(now()), "version": reader.version()}
                if (getattr(reading, "raw", None) or {}).get("layout"):
                    run["layout"] = reading.raw["layout"]
                kept["pages"].update(pages)
                kept["runs"] = [*kept.get("runs", []), run]
                kept.setdefault("read_at", run["read_at"])
                body = json.dumps(kept, ensure_ascii=False).encode()
                store.put(name, body, "application/json", replace=True)
                read += len(group)
                log(f"{sha[:12]}: {len(group)} listed pages read by {kind} ({read} in all)")
        except stopping as error:
            stop = f"stopped: Document AI refused ({type(error).__name__}: {str(error)[:200]})"
        except Exception as error:  # noqa: BLE001 - one file's failure is noted; what it read is kept
            failed.append({"sha256": sha, "error": f"{type(error).__name__}: {str(error)[:300]}"})
            log(f"{sha[:12]}: failed ({failed[-1]['error']})")
        if stop:
            log(stop)
            break
    return {"pages_read": read, "pages_sent": sent, "failed": failed, "stopped": stop}


def survey_file(pdf: Path) -> dict:
    """What one file holds, measured as the pipeline would read it (free: no OCR service)."""
    from pypdf import PdfReader

    words = gazette_layout.text_layer(pdf)
    layouts = [len(gazette_layout.columns(page)) for page in words]
    tables = ruled_tables.document_tables(pdf, words, layouts)
    split = rw_gazette.title_at_foot(rw_gazette.split_issue(words, tables))
    scanned = ruled_tables.image_pages(pdf)
    roles = rw_gazette.annex_pages(split)
    found = rw_gazette.instruments(rw_gazette.streams(split, skip=set(roles)))
    return {
        "pages": len(PdfReader(str(pdf)).pages),
        "scanned_pages": len(scanned),
        "text_pages": sum(1 for page in words if len(page["words"]) >= 20),
        "layouts": dict(Counter(page["layout"] for page in split)),
        "tables": sum(len(t) for t in tables.values()),
        "annex_pages": len(roles),
        "instruments": dict(Counter(entry["kind"] for entry in found)),
        "in_three_languages": sum(1 for entry in found if len(entry["versions"]) == 3),
    }


def survey(store=None, limit: int | None = None, log=print, sleep=time.sleep) -> dict:
    """Measure every stored file (read from the corpus bucket into a temporary file), keeping one
    result per file in survey/<sha256>.json, so the survey can be stopped and resumed; then sum."""
    import tempfile

    ledger = Ledger(STAGING / "sync-ledger.json")
    out_dir = STAGING / "survey"
    out_dir.mkdir(parents=True, exist_ok=True)
    done = 0
    for item_id, record in ledger.data["items"].items():
        sha = record.get("sha256")
        target = out_dir / f"{sha}.json"
        if not sha or target.exists() or record.get("format", "pdf") != "pdf":
            continue  # a Word document is not measured here: it has no pages to scan
        if limit is not None and done >= limit:
            break
        local = STAGING / "sources" / record["source"] / f"{sha}.pdf"
        if not local.exists() and not (record.get("stored") and store is not None):
            continue
        waits = 0
        while True:
            try:
                if local.exists():
                    result = survey_file(local)
                else:
                    with tempfile.TemporaryDirectory(dir=STAGING) as scratch:
                        pdf = Path(scratch) / "file.pdf"
                        pdf.write_bytes(store.get(corpus_store.source_name(COUNTRY, record["source"], sha)))
                        result = survey_file(pdf)
                break
            except Exception as error:  # noqa: BLE001 - the network waited out; a bad file noted
                if _signed_out(error):
                    raise FetchStopped(
                        "stopped: the Google sign-in has expired; run `gcloud auth application-default login`"
                    ) from error
                if _network_trouble(error) and not isinstance(
                    error, FileNotFoundError | subprocess.CalledProcessError
                ):
                    if waits == len(NETWORK_WAITS):
                        raise FetchStopped(
                            "stopped: the network has been unavailable for about an hour"
                        ) from error
                    log(f"network trouble ({type(error).__name__}); trying again in {NETWORK_WAITS[waits]} s")
                    sleep(NETWORK_WAITS[waits])
                    waits += 1
                    continue
                result = {"error": f"{type(error).__name__}: {str(error)[:200]}"}
                break
        parsed = parse_item(record["source"], {**record["listed"], "url": record["url"]})
        result |= {
            "item": item_id,
            "source": record["source"],
            "name": record["listed"]["name"],
            "year": (parsed.get("date") or "")[:4]
            or (str(parsed.get("year")) if parsed.get("year") else None),
            "bytes": record.get("bytes"),
        }
        target.write_text(json.dumps(result, ensure_ascii=False) + "\n")
        done += 1
        log(
            f"{done:5d} {record['listed']['name'][:60]}: {result.get('pages')} pages, {result.get('scanned_pages')} scanned"
        )
    return survey_summary()


def survey_summary(price_per_1000_pages: float = 10.0) -> dict:
    """The survey summed by source and year, with the Document AI pages it implies (the scanned
    ones) at the stated price per 1,000 pages (an assumption to confirm in billing)."""
    rows = [json.loads(p.read_text()) for p in sorted((STAGING / "survey").glob("*.json"))]
    total: dict = {}
    fields = ("pages", "scanned_pages", "text_pages", "tables", "annex_pages", "in_three_languages")
    for row in rows:
        if "error" in row:
            continue
        for key in (row["source"], f"{row['source']} {row.get('year') or 'undated'}", "all"):
            bucket = total.setdefault(key, {"files": 0, **{f: 0 for f in fields}, "instruments": Counter()})
            bucket["files"] += 1
            for field in fields:
                bucket[field] += row.get(field) or 0
            bucket["instruments"].update(row.get("instruments") or {})
    for bucket in total.values():
        bucket["instruments"] = dict(bucket["instruments"])
        bucket["document_ai_cost_usd"] = round(bucket["scanned_pages"] * price_per_1000_pages / 1000, 2)
    summary = {
        "files_surveyed": len(rows),
        "errors": sum(1 for row in rows if "error" in row),
        "price_per_1000_pages": price_per_1000_pages,
        "by": dict(sorted(total.items())),
    }
    (STAGING / "survey-summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1) + "\n")
    return summary


def status() -> list[dict]:
    ledger = Ledger(STAGING / "sync-ledger.json")
    rows = []
    for source_id, source in SOURCES.items():
        state = ledger.source(source_id)
        rows.append(
            {
                "source": source_id,
                "cadence": source["cadence"],
                "last_checked_at": state.get("last_checked_at"),
                "outcome": state.get("last_check_outcome"),
                "last_changed_at": state.get("last_changed_at"),
                "last_fetched_at": state.get("last_fetched_at"),
                "next_due": state.get("next_due"),
                "due": ledger.due(source_id, source["cadence"]),
                "counts": state.get("counts"),
            }
        )
    return rows


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ingestion.rwanda")
    sub = parser.add_subparsers(dest="command", required=True)
    cat = sub.add_parser("catalogue", help="read listing pages and update the sync ledger (no downloads)")
    cat.add_argument("--source", choices=[*SOURCES, "all"], default="all")
    cat.add_argument("--delay", type=float, default=4.0, help="seconds between requests (at least 4)")
    cat.add_argument("--max-pages", type=int, default=3000)
    cat.add_argument("--force", action="store_true", help="check even if not due")
    sub.add_parser("status", help="last check, last change and what is due, per source")
    again = sub.add_parser("reparse", help="read the stored catalogue's file names again (no network)")
    again.add_argument("--source", choices=[*SOURCES, "all"], default="all")
    fetch = sub.add_parser("fetch", help="fetch the files of an operator-approved selection")
    fetch.add_argument("--selection", required=True, type=Path)
    fetch.add_argument("--keep-going", action="store_true", help="record a file that fails and go on")
    fetch.add_argument("--to-bucket", action="store_true", help="store each file in the corpus bucket")
    fetch.add_argument("--no-local", action="store_true", help="keep no copy here (with --to-bucket)")
    sub.add_parser("push-held", help="upload files held here to the corpus bucket, and mirror the state")
    measure = sub.add_parser(
        "survey", help="measure every stored file (pages, scans, tables, instruments); free"
    )
    measure.add_argument("--limit", type=int)
    scans = sub.add_parser(
        "read-scans", help="read the scanned pages of fetched issues with Document AI (billed)"
    )
    scans.add_argument(
        "--selection", type=Path, help="these files (default: every file the survey found scans in)"
    )
    scans.add_argument("--max-pages", type=int, required=True, help="the approved budget, in pages")
    scans.add_argument("--files-at-once", type=int, default=4)
    scans.add_argument("--reader", choices=["ocr", "layout"], required=True)
    scans.add_argument("--again", action="store_true", help="read the selection's files again (billed)")
    sub.add_parser("scan-progress", help="how far the cloud job has read the work list")
    check = sub.add_parser(
        "check-worklist", help="write the cloud job's list of born-digital pages for Google's OCR to check"
    )
    check.add_argument("--approved-by", required=True)
    check.add_argument("--max-pages", type=int, required=True, help="the approved budget, in pages")
    check.add_argument("--basis", required=True, help="where and when the budget was approved")
    pages = sub.add_parser("check-pages", help="report works whose pages hold another work's, in one file")
    pages.add_argument("manifest", type=Path, help="a prepared collection's manifest.json")
    work = sub.add_parser("scan-worklist", help="write the cloud job's list of files with scanned pages")
    work.add_argument("--approved-by", required=True)
    work.add_argument(
        "--max-pages", type=int, required=True, help="the approved budget, in pages, per reader"
    )
    work.add_argument("--basis", required=True, help="where and when the budget was approved")
    bulk = sub.add_parser("bulk-selection", help="write a selection of every catalogued file not yet held")
    bulk.add_argument("--approved-by", required=True)
    bulk.add_argument("--purpose", required=True)
    bulk.add_argument("--source", choices=[*SOURCES, "all"], default="all")
    bulk.add_argument("--out", required=True, type=Path)
    probe = sub.add_parser(
        "probe", help="measure the layout of a fetched selection (text layer, columns, languages)"
    )
    probe.add_argument("--selection", required=True, type=Path)
    prepare = sub.add_parser(
        "prepare", help="split fetched gazette issues into instruments and write readings for review"
    )
    prepare.add_argument("--selection", type=Path, help="these files (samples: written here)")
    prepare.add_argument("--all", action="store_true", help="every file stored in the corpus bucket")
    prepare.add_argument("--to-bucket", action="store_true", help="write to collections/rw/ in the bucket")
    prepare.add_argument("--limit", type=int, help="at most this many issues (a trial)")
    args = parser.parse_args(argv)
    if args.command == "survey":
        summary = survey(
            corpus_store.open_store(), args.limit, log=lambda message: print(message, flush=True)
        )
        print(json.dumps(summary["by"].get("all", {}), ensure_ascii=False))
        return 0
    if args.command == "check-pages":
        found = enclosed_works(json.loads(args.manifest.read_text())["documents"])
        for problem in found:
            print(problem)
        print(f"{len(found)} works hold another's pages")
        return 1 if found else 0
    if args.command == "scan-progress":
        print(json.dumps(scan_progress(corpus_store.open_store())))
        return 0
    if args.command == "scan-worklist":
        approval = {"approved_by": args.approved_by, "max_pages": args.max_pages, "basis": args.basis}
        worklist = scan_worklist(approval)
        if worklist["pages"] > args.max_pages:
            parser.error(f"{worklist['pages']} scanned pages exceed the approved {args.max_pages}")
        corpus_store.open_store().put(
            WORKLIST, json.dumps(worklist, ensure_ascii=False).encode(), "application/json", replace=True
        )
        print(json.dumps({"files": len(worklist["files"]), "pages": worklist["pages"], "object": WORKLIST}))
        return 0
    if args.command == "check-worklist":
        approval = {"approved_by": args.approved_by, "max_pages": args.max_pages, "basis": args.basis}
        store = corpus_store.open_store()
        worklist = check_worklist(store, approval)
        if worklist["pages"] > args.max_pages:
            parser.error(f"{worklist['pages']} pages exceed the approved {args.max_pages}")
        store.put(
            CHECK_WORKLIST,
            json.dumps(worklist, ensure_ascii=False).encode(),
            "application/json",
            replace=True,
        )
        print(
            json.dumps(
                {"files": len(worklist["files"]), "pages": worklist["pages"], "object": CHECK_WORKLIST}
            )
        )
        return 0
    if args.command == "read-scans":
        if args.again and not args.selection:
            parser.error("--again reads a selection's files again, not the whole archive")
        result = read_scans(
            load_selection(args.selection) if args.selection else None,
            log=lambda message: print(message, flush=True),
            store=corpus_store.open_store(),
            max_pages=args.max_pages,
            files_at_once=args.files_at_once,
            kind=args.reader,
            again=args.again,
        )
        print(json.dumps(result))
        return 1 if result["stopped"] and "budget" not in result["stopped"] else 0
    if args.command == "push-held":
        store = corpus_store.open_store()
        print(json.dumps({"stored": push_held(store)}))
        mirror_state(store)
        return 0
    if args.command == "fetch":
        if args.no_local and not args.to_bucket:
            parser.error("--no-local needs --to-bucket")
        store = corpus_store.open_store() if args.to_bucket else None
        try:
            results = fetch_selection(
                load_selection(args.selection),
                keep_going=args.keep_going,
                store=store,
                keep_local=not args.no_local,
                log=lambda message: print(message, flush=True),
            )
        except FetchStopped as stop:
            print(stop)
            return 3
        finally:
            if store is not None:
                mirror_state(store)
        failed = [r for r in results if r.get("error")]
        print(
            json.dumps(
                {"files": len(results), "fetched": sum(r["fetched"] for r in results), "failed": len(failed)}
            )
        )
        return 0
    if args.command == "bulk-selection":
        chosen = list(SOURCES) if args.source == "all" else [args.source]
        selection = bulk_selection(args.approved_by, args.purpose, chosen)
        args.out.write_text(json.dumps(selection, ensure_ascii=False, indent=1) + "\n")
        print(json.dumps({"items": len(selection["items"]), "out": str(args.out)}))
        return 0
    if args.command == "probe":
        probe_selection(load_selection(args.selection))
        return 0
    if args.command == "prepare":
        if args.all == bool(args.selection):
            parser.error("give --selection or --all")
        # Files and readings not kept here are read from the bucket, whichever collection is written.
        store = corpus_store.open_store()
        if args.all:
            ledger = Ledger(STAGING / "sync-ledger.json")
            items = sorted(i for i, r in ledger.data["items"].items() if r.get("stored"))
            selection = {"items": items[: args.limit] if args.limit else items}
        else:
            selection = load_selection(args.selection)
        collection = BucketCollection(store) if args.to_bucket else LocalCollection()
        result = prepare_selection(
            selection,
            log=lambda m: print(m, flush=True),
            collection=collection,
            store=store,
            skip_done=args.to_bucket,
        )
        print(json.dumps({"documents": result["documents"], "instruments": len(result["instruments"])}))
        return 0
    if args.command == "reparse":
        for source_id in list(SOURCES) if args.source == "all" else [args.source]:
            if (STAGING / "catalogue" / f"{source_id}.json").exists():
                print(json.dumps(reparse(source_id)))
        return 0
    if args.command == "status":
        for row in status():
            print(json.dumps(row))
        return 0
    if args.delay < 4:
        parser.error("--delay must be at least 4 seconds")
    ledger = Ledger(STAGING / "sync-ledger.json")
    chosen = list(SOURCES) if args.source == "all" else [args.source]
    for source_id in chosen:
        if not args.force and not ledger.due(source_id, SOURCES[source_id]["cadence"]):
            print(f"{source_id}: not due until {ledger.source(source_id).get('next_due')}")
            continue
        summary = catalogue(source_id, args.delay, args.max_pages, log=lambda m: print(m, flush=True))
        print(json.dumps(summary))
        if not summary["complete"]:
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
