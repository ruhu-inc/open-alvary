"""Prepare the whole corpus for review in the cloud: one Cloud Run job, many tasks.

Each task takes every n-th stored file (CLOUD_RUN_TASK_INDEX of CLOUD_RUN_TASK_COUNT), reads it from
the corpus bucket with its readings (the text layer here, Google's OCR and the Layout Parser for
scanned pages), splits it into its instruments and their language versions, and writes the review
documents to collections/<country>/ in the bucket, with an index per file. A file already prepared
by this version of the pipeline is skipped, so an execution that stops is simply run again; each
task assembles the manifest from the indexes when it ends, the last to end seeing them all.

PREPARE_COUNTRY chooses the collection and must be named (ingestion.registry: a country not enabled
for "prepare" is refused, in every mode): rw prepares Rwanda's Gazette and RLRC files;
ng prepares Nigeria's stored files of the sources named in PREPARE_SOURCES into collections/ng/: by
default the National Industrial Court's judgment pages (nicn-judgments, read by ingestion.nicn: web
pages, no OCR); a PDF source's files (nass-acts, nln-repository, supreme-court …) once the scan-reader
job has read them with the Layout Parser, checked by the OCR (ingestion.ng_documents), the rest
waiting.

PREPARE_MODE=details writes no document either: each work's first draft of details is measured
(workbench.details_audit) into work/<country>/audit/details/<execution>/.

PREPARE_MODE=audit writes no document: each file is prepared as usual into a collection that keeps,
instead, where every printed line went (ingestion.accounting), and each task writes its files'
accounts to work/<country>/audit/lines/<execution>/task-NNN-of-NNN.json; `python -m
ingestion.accounting summary <folder>` sums them once downloaded (owner, 2026-10-29: measure before
fixing).

A preparation always goes into a new folder (PREPARE_COLLECTIONS): the job refuses a folder that a
country's live marker names (state/<country>/live.json, written by Terraform from the folders the
workbench and the publisher read) and a folder whose <country>/manifest.json already exists, so the
collection reviewers see is never written over (docs/architecture/multi-country-ingestion-design.md,
4.2). PREPARE_REBUILD_MANIFEST=1 writes no document: it rebuilds only the manifest of a folder that is
not live, from its indexes, in one task.

PREPARE_FILES=<bucket path> prepares only the files that JSON list of sha256s names. It is how files are
added to a collection without touching what is live: the live folder is copied to a new one, without its
manifest.json; only the new files are prepared there; the manifest is built from every index. Every
document already live keeps its text, byte for byte (owner, 2026-12-16: every fetched file into staging).

The sync ledger and the catalogues come from the bucket (state/<country>/, written by mirror_state
on the operator's machine). The PDF's text layer is read by pdftotext inside this container, which
is the sandbox (ALVARY_TEXT_LAYER=direct); nothing here holds a key.
"""

import json
import os
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from ingestion import corpus_store, registry, rwanda


def collections() -> str:
    """Where the collections are written or read (PREPARE_COLLECTIONS): the folder the workbench reads
    ("collections-next" since 2026-10-30, as staging.tfvars names it), or another for a new copy prepared
    beside it, compared before the workbench is switched to it (workbench.impact)."""
    place = os.environ.get("PREPARE_COLLECTIONS", "collections").strip("/")
    if not place or "/" in place or not place.replace("-", "").isalnum():
        raise SystemExit(f"PREPARE_COLLECTIONS must be a plain name, not {place!r}")
    return place


def share(items: list[str], task: int, tasks: int) -> list[str]:
    return [item for k, item in enumerate(items) if k % tasks == task]


def only_files(store, items: dict, stored: list[str]) -> list[str]:
    """The files to prepare: all of them, or only those PREPARE_FILES names (the bucket path of a JSON
    list of sha256s). A listed file that is not stored, or not of the chosen sources, is refused before
    anything is written."""
    name = os.environ.get("PREPARE_FILES")
    if not name:
        return stored
    wanted = set(json.loads(store.get(name)))
    chosen = [i for i in stored if items[i].get("sha256") in wanted]
    unknown = sorted(wanted - {items[i]["sha256"] for i in chosen})
    if unknown:
        raise SystemExit(f"{name} lists {len(unknown)} file(s) not stored or not read here: {unknown[:5]}")
    return chosen


def listed_only() -> str:
    name = os.environ.get("PREPARE_FILES")
    return f", of those {name} lists" if name else ""


def fetch_state(store, staging: Path, country: str = rwanda.COUNTRY) -> None:
    """The ledger and catalogues the pipeline reads, from the bucket into this task's folder."""
    prefix = f"state/{country}/"
    for name in [f"{prefix}sync-ledger.json", *store.list(f"{prefix}catalogue/")]:
        if name.endswith(".json"):
            target = staging / name[len(prefix) :]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(store.get(name))


def last_to_finish(store, country: str, task: int, tasks: int) -> bool:
    """Whether every task of this run has finished preparing: each marks its end, and a task that finds
    every mark builds the manifest from every file's index. Before 2026-10-31 each task built it at its
    end, and one that began before the last indexes were written could write after the others, its
    manifest missing them (154 Nigerian documents in corpus-preparer-z9tzn). A run whose task failed for
    good builds none: run the job again with one task, which finds every file done and builds it."""
    run = os.environ.get("CLOUD_RUN_EXECUTION")
    if not run or tasks <= 1:
        return True
    prefix = f"work/{country}/runs/{run}/"
    store.put(f"{prefix}task-{task + 1:03d}-of-{tasks:03d}.done", b"{}", "application/json", replace=True)
    if len([name for name in store.list(prefix) if name.endswith(".done")]) < tasks:
        return False
    # Two tasks finishing together can both find every mark: only the one that creates the lock (an
    # object written only if absent) builds the manifest (design 4.2).
    return store.put(f"{prefix}manifest.lock", b"{}", "application/json", replace=False) is not False


def live_folders(store) -> dict[str, list[str]]:
    """Each folder a country's live marker names (state/<country>/live.json, written by Terraform), with
    the countries it is live for."""
    out: dict[str, list[str]] = {}
    for country in sorted(registry.COUNTRIES):
        name = f"state/{country}/live.json"
        if store.exists(name):
            folder = json.loads(store.get(name)).get("folder")
            if folder:
                out.setdefault(folder, []).append(country)
    return out


def check_destination(store, country: str, place: str, rebuild: bool = False) -> None:
    """Refuse to prepare into a live folder, or into one already prepared for this country (its manifest
    exists) unless only its manifest is rebuilt: a preparation always goes into a new folder."""
    live = live_folders(store).get(place)
    if live:
        raise SystemExit(
            f"{place} is live for {', '.join(live)} (state/<country>/live.json): prepare into a new folder "
            "(PREPARE_COLLECTIONS=collections-<date>) and switch to it after workbench.admin impact --gate"
        )
    if not rebuild and store.exists(f"{place}/{country}/manifest.json"):
        raise SystemExit(
            f"{place}/{country}/ is already prepared (its manifest.json exists): prepare into a new folder "
            "(PREPARE_COLLECTIONS=collections-<date>), or set PREPARE_REBUILD_MANIFEST=1 to rebuild only "
            "its manifest"
        )


def prepare_nigeria(store, task: int, tasks: int) -> dict:
    """Nigeria's stored files of the chosen sources, each task its share, into collections/ng/: the
    National Industrial Court's pages by their reader (ingestion.nicn); the PDF sources' files whose
    Layout Parser reading has arrived (ingestion.ng_documents), the rest waiting. A source with no
    reader here is refused."""
    from ingestion import ng_documents, ng_web, nicn

    sources = [s for s in os.environ.get("PREPARE_SOURCES", nicn.SOURCE).split(",") if s]
    unready = sorted(set(sources) - {nicn.SOURCE} - ng_documents.PDF_SOURCES - ng_web.SOURCES)
    if unready:
        raise SystemExit(f"no review-document reader yet for {', '.join(unready)}")
    items = json.loads(store.get("state/ng/sync-ledger.json"))["items"]
    # Each stored file once, before the files are shared out, the first by address (rwanda.one_per_file):
    # a file listed twice took the link and listing of whichever a task reached first, and its id too where
    # the two listings give different types (10 files on 2026-11-03, 4 differing between two runs).
    stored = rwanda.one_per_file(
        items, sorted(i for i, r in items.items() if r.get("stored") and r.get("source") in sources)
    )
    mine = share(only_files(store, items, stored), task, tasks)
    if os.environ.get("PREPARE_LIMIT"):  # a trial: the first few of this task's share
        mine = mine[: int(os.environ["PREPARE_LIMIT"])]
    print(
        f"task {task + 1} of {tasks}: {len(mine)} of {len(stored)} stored files{listed_only()} ({', '.join(sources)})",
        flush=True,
    )

    def log(message: str) -> None:
        print(message, flush=True)

    pages = [i for i in mine if items[i]["source"] == nicn.SOURCE]
    web = [i for i in mine if items[i].get("sha256") in ng_web.FILES]
    pdfs = [i for i in mine if items[i]["source"] != nicn.SOURCE and i not in web]
    counts: dict = {"files": len(mine)}
    prefix = f"{collections()}/ng/"
    if pages:
        collection = nicn.BucketCollection(store, prefix=prefix)
        counts[nicn.SOURCE] = nicn.prepare_items(items, pages, nicn.bucket_fetch(store), collection, log=log)
    if pdfs:
        collection = nicn.BucketCollection(store, prefix=prefix, pipeline=ng_documents.PIPELINE)
        counts["pdf"] = ng_documents.prepare_pdfs(store, items, pdfs, collection, log=log)
    if web:
        collection = nicn.BucketCollection(store, prefix=prefix, pipeline=ng_web.PIPELINE)
        counts["web"] = ng_web.prepare(store, items, web, collection, log=log)
    if last_to_finish(store, "ng", task, tasks):
        nicn.BucketCollection(store, prefix=prefix).save_manifest()
    return counts


def prepare_ghana(store, task: int, tasks: int) -> dict:
    """Ghana's stored PDFs, each task its share, into collections()/gh/ (ingestion.countries.gh.documents):
    a file whose Layout Parser reading has arrived is prepared, the rest wait. Web pages (the Judicial
    Service's Constitution pages) have no reader here and are left out."""
    from ingestion.countries.gh import SOURCES
    from ingestion.countries.gh import documents as gh_documents

    pdf_sources = sorted(s for s in SOURCES if s != "judicial-constitution")
    sources = [s for s in os.environ.get("PREPARE_SOURCES", ",".join(pdf_sources)).split(",") if s]
    unready = sorted(set(sources) - set(pdf_sources))
    if unready:
        raise SystemExit(f"no review-document reader yet for {', '.join(unready)}")
    items = json.loads(store.get("state/gh/sync-ledger.json"))["items"]
    # Each stored file once, before the files are shared out (rwanda.one_per_file), as for Nigeria.
    stored = rwanda.one_per_file(
        items, sorted(i for i, r in items.items() if r.get("stored") and r.get("source") in sources)
    )
    mine = share(only_files(store, items, stored), task, tasks)
    if os.environ.get("PREPARE_LIMIT"):  # a trial: the first few of this task's share
        mine = mine[: int(os.environ["PREPARE_LIMIT"])]
    print(f"task {task + 1} of {tasks}: {len(mine)} of {len(stored)} stored files{listed_only()}", flush=True)

    def log(message: str) -> None:
        print(message, flush=True)

    collection = gh_documents.BucketCollection(store, prefix=f"{collections()}/gh/")
    counts: dict = {
        "files": len(mine),
        "pdf": gh_documents.prepare_pdfs(store, items, mine, collection, log=log),
    }
    if last_to_finish(store, "gh", task, tasks):
        counts["manifest"] = collection.save_manifest(log=log)
    return counts


def prepare_one_file(store, country: str, task: int, tasks: int) -> dict:
    """A collection of one-document files (ingestion.countries.one_file: South Africa, Uganda, Tanzania's
    banking regulators, OHADA, Rwanda's regulators), each task its share, into collections()/<country>/:
    a file whose Layout Parser reading has arrived is prepared, the rest wait."""
    from ingestion.countries import one_file

    rules = one_file.COLLECTIONS[country]
    items = json.loads(store.get(f"state/{country}/sync-ledger.json"))["items"]
    wanted = rules.sources
    chosen = sorted(
        i
        for i, r in items.items()
        if one_file.stored_text(r) and (wanted is None or r.get("source") in wanted)
    )
    stored = rwanda.one_per_file(items, chosen)
    mine = share(only_files(store, items, stored), task, tasks)
    if os.environ.get("PREPARE_LIMIT"):  # a trial: the first few of this task's share
        mine = mine[: int(os.environ["PREPARE_LIMIT"])]
    print(f"task {task + 1} of {tasks}: {len(mine)} of {len(stored)} stored files{listed_only()}", flush=True)

    def log(message: str) -> None:
        print(message, flush=True)

    collection = one_file.BucketCollection(store, rules, prefix=f"{collections()}/{country}/")
    counts: dict = {"files": len(mine), "pdf": one_file.prepare_pdfs(store, items, mine, collection, log=log)}
    if last_to_finish(store, country, task, tasks):
        counts["manifest"] = collection.save_manifest(log=log)
    return counts


def write_audit(store, country: str, task: int, tasks: int, payload: dict, kind: str = "lines") -> str:
    """One task's accounts (kind "lines", or "details": workbench.details_audit), in the bucket beside
    the country's other work."""
    run = os.environ.get("CLOUD_RUN_EXECUTION") or datetime.now(UTC).strftime("%Y-%m-%dT%H%M%SZ")
    name = f"work/{country}/audit/{kind}/{run}/task-{task + 1:03d}-of-{tasks:03d}.json"
    store.put(name, json.dumps(payload, ensure_ascii=False).encode(), "application/json", replace=True)
    return name


def audit_nigeria(store, task: int, tasks: int) -> dict:
    """Nigeria's stored files of the chosen sources, each task its share, accounted for and nothing
    written: a court page by its words (ingestion.nicn), a PDF read by the Layout Parser by its pages
    and lines (ingestion.ng_documents); a PDF not yet read is listed as waiting."""
    from ingestion import accounting, ng_documents, nicn

    sources = [s for s in os.environ.get("PREPARE_SOURCES", nicn.SOURCE).split(",") if s]
    items = json.loads(store.get("state/ng/sync-ledger.json"))["items"]
    stored = sorted(i for i, r in items.items() if r.get("stored") and r.get("source") in sources)
    mine = share(stored, task, tasks)
    if os.environ.get("PREPARE_LIMIT"):
        mine = mine[: int(os.environ["PREPARE_LIMIT"])]
    reports, failed, waiting = [], [], []
    for item_id in mine:
        record = items[item_id]
        sha = record.get("sha256")
        try:
            if record["source"] == nicn.SOURCE:
                raw = store.get(f"sources/ng/{nicn.SOURCE}/{sha}.html")
                report = accounting.nicn_page(raw, nicn.read(raw))
            else:
                layout, check = f"readings/ng/docai/{sha}.json", f"readings/ng/ocr/{sha}.json"
                if not str(record.get("stored", "")).endswith(".pdf") or not store.exists(layout):
                    waiting.append(item_id)
                    continue
                docai = json.loads(store.get(layout))
                ocr = json.loads(store.get(check)) if store.exists(check) else None
                error = None
                try:
                    reading = ng_documents.cloud_reading(docai, ocr)
                except Exception as problem:  # noqa: BLE001 - the check's failure is itself measured
                    error = f"{type(problem).__name__}: {str(problem)[:200]}"
                    reading = ng_documents.cloud_reading(docai, None)
                parts = [part for _, part in ng_documents.documents(reading, record)]
                report = accounting.ng_pdf(reading, parts, ocr_check_error=error)
            reports.append(
                {
                    "sha": sha,
                    "item": item_id,
                    "source": record["source"],
                    "name": (record.get("listed") or {}).get("title") or item_id,
                    "url": record.get("url"),
                    **report,
                }
            )
        except Exception as error:  # noqa: BLE001 - noted, the rest go on
            failed.append({"item": item_id, "error": f"{type(error).__name__}: {str(error)[:300]}"})
    return {"country": "ng", "sources": sources, "reports": reports, "failed": failed, "waiting": waiting}


def audit_rwanda(store, ledger: dict, mine: list[str]) -> dict:
    """Rwanda's files, each prepared into an AuditCollection: nothing written, every line accounted
    for. A file prepared without an account (a Word document, a file not in the bucket) is listed."""
    collection = rwanda.AuditCollection()
    failed = []
    for item in mine:
        try:
            rwanda.prepare_selection(
                {"items": [item]},
                log=lambda message: None,
                collection=collection,
                store=store,
                skip_done=False,
                save=False,
            )
        except Exception as error:  # noqa: BLE001 - noted, the rest go on
            failed.append({"item": item, "error": f"{type(error).__name__}: {str(error)[:300]}"})
    reported = {report["sha"] for report in collection.reports}
    unreported = [
        {"item": item, "source": ledger[item].get("source"), "format": ledger[item].get("format", "pdf")}
        for item in mine
        if ledger[item].get("sha256") not in reported and item not in {f["item"] for f in failed}
    ]
    return {"country": "rw", "reports": collection.reports, "failed": failed, "not_reported": unreported}


def record_environment(store, country: str, task: int) -> None:
    """What a run's output may depend on beyond the code and its inputs, kept beside the run (design
    4.1): poppler's version (unpinned in the image), Python's, the hash seed and the run's settings. The
    first task writes it; an equivalence comparison reads both runs'."""
    run = os.environ.get("CLOUD_RUN_EXECUTION")
    if not run or task != 0:
        return
    import platform
    import subprocess

    try:
        found = subprocess.run(["pdftotext", "-v"], capture_output=True, text=True, timeout=30)
        poppler = (found.stderr or found.stdout).strip().splitlines()[0]
    except (OSError, subprocess.SubprocessError, IndexError):
        poppler = None
    environment = {
        "run": run,
        "country": country,
        "pdftotext": poppler,
        "python": platform.python_version(),
        "pythonhashseed": os.environ.get("PYTHONHASHSEED"),
        "settings": {k: v for k, v in sorted(os.environ.items()) if k.startswith("PREPARE_")},
        "image": os.environ.get("K_REVISION") or os.environ.get("CLOUD_RUN_JOB"),
        "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    store.put(
        f"work/{country}/runs/{run}/environment.json",
        json.dumps(environment, ensure_ascii=False).encode(),
        "application/json",
        replace=True,
    )


def one_file_collections() -> frozenset[str]:
    from ingestion.countries import one_file

    return frozenset(one_file.COLLECTIONS)


def rebuild_manifest(store, country: str) -> dict:
    """The manifest of a folder that is not live, rebuilt from its indexes; no document is written."""
    prefix = f"{collections()}/{country}/"
    if country == "ng":
        from ingestion import nicn

        nicn.BucketCollection(store, prefix=prefix).save_manifest()
    elif country == "gh":
        from ingestion.countries.gh import documents as gh_documents

        gh_documents.BucketCollection(store, prefix=prefix).save_manifest()
    elif country == "rw":
        rwanda.BucketCollection(store, prefix=prefix).save_manifest(rwanda.new_manifest())
    elif country in one_file_collections():
        from ingestion.countries import one_file

        one_file.BucketCollection(store, one_file.COLLECTIONS[country], prefix=prefix).save_manifest()
    else:
        raise SystemExit(f"no manifest builder for {country}")
    return {"rebuilt": f"{prefix}manifest.json"}


def main() -> int:
    os.environ.setdefault("ALVARY_TEXT_LAYER", "direct")
    task = int(os.environ.get("CLOUD_RUN_TASK_INDEX", "0"))
    tasks = int(os.environ.get("CLOUD_RUN_TASK_COUNT", "1"))
    # Named and enabled, in every mode: an unknown country never falls through to Rwanda's preparation.
    country = registry.require(os.environ.get("PREPARE_COUNTRY"), "prepare")
    store = corpus_store.open_store()
    mode = os.environ.get("PREPARE_MODE") or "prepare"
    if mode not in ("prepare", "audit", "details"):
        raise SystemExit(f"PREPARE_MODE is prepare, audit or details, not {mode!r}")
    if mode == "prepare":
        rebuild = os.environ.get("PREPARE_REBUILD_MANIFEST") == "1"
        check_destination(store, country, collections(), rebuild=rebuild)
        record_environment(store, country, task)
        if rebuild:
            if tasks > 1:
                raise SystemExit("PREPARE_REBUILD_MANIFEST runs in one task")
            print(json.dumps(rebuild_manifest(store, country)), flush=True)
            return 0
    if mode == "details":  # each work's first draft of details, measured
        from workbench import details_audit

        limit = int(os.environ["PREPARE_LIMIT"]) if os.environ.get("PREPARE_LIMIT") else None
        payload = details_audit.audit_collection(store, country, task, tasks, limit, collections())
        name = write_audit(store, country, task, tasks, payload, kind="details")
        print(json.dumps({"audit": name, "works": len(payload["reports"]), "failed": len(payload["failed"])}))
        return 0
    audit = mode == "audit"
    if country == "ng":
        if audit:
            payload = audit_nigeria(store, task, tasks)
            name = write_audit(store, "ng", task, tasks, payload)
            print(
                json.dumps(
                    {"audit": name, "files": len(payload["reports"]), "failed": len(payload["failed"])}
                )
            )
            return 0
        print(json.dumps(prepare_nigeria(store, task, tasks)), flush=True)
        return 0
    if country == "gh":
        if audit:
            raise SystemExit("no line audit for gh yet")
        print(json.dumps(prepare_ghana(store, task, tasks)), flush=True)
        return 0
    if country in one_file_collections():
        if audit:
            raise SystemExit(f"no line audit for {country} yet")
        print(json.dumps(prepare_one_file(store, country, task, tasks)), flush=True)
        return 0
    if country != "rw":  # every country has its own branch: none falls through to Rwanda's preparation
        raise SystemExit(f"no preparation for {country} in this job")
    with tempfile.TemporaryDirectory() as scratch:
        rwanda.STAGING = Path(scratch)
        fetch_state(store, rwanda.STAGING)
        ledger = json.loads((rwanda.STAGING / "sync-ledger.json").read_text())["items"]
        # Each stored file once, before the files are shared out: a file listed twice must not be
        # prepared by two tasks at once (rwanda.one_per_file).
        items = rwanda.one_per_file(ledger, sorted(i for i, record in ledger.items() if record.get("stored")))
        items = only_files(store, ledger, items)
        mine = share(items, task, tasks)
        if os.environ.get("PREPARE_LIMIT"):  # a trial: the first few of this task's share
            mine = mine[: int(os.environ["PREPARE_LIMIT"])]
        print(f"task {task + 1} of {tasks}: {len(mine)} of {len(items)} stored files", flush=True)
        if audit:
            payload = audit_rwanda(store, ledger, mine)
            name = write_audit(store, "rw", task, tasks, payload)
            print(
                json.dumps(
                    {"audit": name, "files": len(payload["reports"]), "failed": len(payload["failed"])}
                )
            )
            return 0
        collection = rwanda.BucketCollection(store, prefix=f"{collections()}/{rwanda.COUNTRY}/")
        failed, instruments = [], 0
        # File by file: a file that cannot be prepared is noted and the task goes on.
        for item in mine:
            try:
                result = rwanda.prepare_selection(
                    {"items": [item]},
                    log=lambda message: print(message, flush=True),
                    collection=collection,
                    store=store,
                    skip_done=True,
                    save=False,
                )
                instruments += len(result["instruments"])
            except Exception as error:  # noqa: BLE001 - noted and left for a later run
                failed.append(item)
                print(f"failed {item}: {type(error).__name__}: {str(error)[:300]}", flush=True)
        if last_to_finish(store, rwanda.COUNTRY, task, tasks):
            collection.save_manifest(rwanda.new_manifest())
    print(json.dumps({"files": len(mine), "instruments": instruments, "failed": len(failed)}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
