"""The id ledger: which text each published or reviewed id denotes, so that an id keeps its text for good
(docs/architecture/multi-country-ingestion-design.md, 5.1; Phase 1, owner 2026-12-06).

    python -m ingestion.id_ledger record rw gs://open-alvary-corpus/collections-2026-11-16-n/rw/
                                           # the ids of a folder going live, into state/<country>/ids.json
    python -m ingestion.id_ledger record gh --empty    # a new country's first, empty ledger
    python -m ingestion.id_ledger show rw

Why: a collection's ids come from what its reader finds (an instrument's printed number, a judgment's
suit number and date), and where two documents come to one id, rules decide which keeps it (the
earliest dated, the lowest record, the Official Gazette's copy, the first in a listing). A reader fixed
later, or a file newly fetched, could then hand a reviewed id to a different text, and the review
history keyed by that id would silently describe another text (2026-12-05: 46 Rwandan ids moved when
the annex fix changed where texts end). The ledger records, for each id, the text it denotes by its
binding: the source file's fingerprint, the document's language and its first printed page (and part,
for an annex), unique for every live document but 11 of 45,092.

Who writes it, and when: only `record`, run when a folder goes live (after workbench.admin impact
--gate passes), under a compare-and-swap, so a concurrent writer is refused rather than overwritten.
A preparation only reads it (`apply`): it never writes ids that no reviewer may ever see (A/A runs,
equivalence copies), and two preparations at once cannot contend for it.

What a preparation does with it (`apply`, just before a manifest is written, after the collection's
own rules chose its ids): a document whose binding the ledger knows under another id takes that id
back; a document holding an id whose ledger text it is not (another file, another language, no
overlapping pages) moves aside under a suffix; where the collection's rules chose another copy of a
ledger id's text, the ledger's copy is kept and the other named beside it; an id whose text is not in
this preparation is reported as held. Files are copied to the new names, as the collections' own
renames do. Each change is listed in the manifest ("id_ledger") for the switch's impact report.
"""

import argparse
import json
import re
import sys
from datetime import UTC, datetime

SUFFIXES = (".reading.json", ".document.json", ".provenance.json")
LEDGER = "state/{country}/ids.json"
VERSION = "id-ledger-1"


def name_for(country: str) -> str:
    return LEDGER.format(country=country)


# --- a document's binding -------------------------------------------------------------------------


def sha_of(document: dict) -> str | None:
    """The source file's fingerprint: from sources/<country>/<source>/<sha256>.<ext>, else files/<sha256>/."""
    for field in ("source_object", "objects"):
        found = re.search(r"([0-9a-f]{64})", document.get(field) or "")
        if found:
            return found.group(1)
    return None


def first_page(document: dict) -> int | None:
    pages = document.get("pages") or []
    return int(pages[0]) if pages else None


def last_page(document: dict) -> int | None:
    pages = document.get("pages") or []
    return int(pages[-1]) if pages else None


def binding(document: dict) -> dict:
    return {
        "sha": sha_of(document),
        "language": document.get("language"),
        "first_page": first_page(document),
        "last_page": last_page(document),
        "part": document.get("part"),
        "work": document.get("work"),
    }


def key(bound: dict) -> tuple:
    return (bound.get("sha"), bound.get("language"), bound.get("first_page"), bound.get("part"))


def overlaps(a: dict, b: dict) -> bool:
    """Whether two bindings of one file and language share a page (or neither has pages: one per file)."""
    if a.get("sha") != b.get("sha") or a.get("language") != b.get("language"):
        return False
    if a.get("first_page") is None or b.get("first_page") is None:
        return a.get("first_page") is None and b.get("first_page") is None
    a_last = a.get("last_page") or a["first_page"]
    b_last = b.get("last_page") or b["first_page"]
    return a["first_page"] <= b_last and b["first_page"] <= a_last


# --- the plan ---------------------------------------------------------------------------------------


def plan(ledger: dict, final: list[dict], pool: list[dict] | None = None) -> dict:
    """What a preparation's documents must become to keep the ledger's ids on their texts: the copies
    to use instead (where the collection's rules chose another file for a ledger id), the renames
    (old id -> new id, and why), the ledger ids whose text is not here (held), and binding changes of
    ids that keep their text (span changes, for the impact report). `final` is the collection's
    documents as its rules left them; `pool` every candidate before one was chosen per id."""
    entries = ledger.get("documents") or {}
    by_key: dict[tuple, list[str]] = {}
    for doc_id, bound in entries.items():
        by_key.setdefault(key(bound), []).append(doc_id)
    docs = list(final)
    replaced: list[dict] = []
    # 1. Where the rules chose another copy for a ledger id, keep the ledger's copy (its file).
    by_id = {d["id"]: d for d in docs}
    for doc_id, bound in sorted(entries.items()):
        chosen = by_id.get(doc_id)
        if not chosen or sha_of(chosen) == bound.get("sha"):
            continue
        alternative = next(
            (
                d
                for d in pool or []
                if d.get("id") == doc_id
                and sha_of(d) == bound.get("sha")
                and d.get("language") == bound.get("language")
            ),
            None,
        )
        if alternative is not None:
            kept = {**alternative}
            others = [
                o for o in alternative.get("other_sources") or [] if o.get("objects") != chosen.get("objects")
            ]
            kept["other_sources"] = [
                *others,
                {k: chosen.get(k) for k in ("url", "source_object", "objects")},
            ]
            docs[docs.index(chosen)] = kept
            by_id[doc_id] = kept
            replaced.append({"id": doc_id, "kept_file": bound.get("sha"), "instead_of": sha_of(chosen)})
    # 2. Each document's ledger id, by its binding; holders of an id that is not theirs.
    # A ledger text the reader now splits in two (a merged text fixed) is claimed by two documents: one
    # by its first page, the other holding the id over pages inside it. Neither is renamed: each keeps
    # the id its preparation gave it, and the split is reported for the owner to look at.
    own = {d["id"] for d in docs if d["id"] in entries and overlaps(entries[d["id"]], binding(d))}
    wanted: dict[int, str] = {}
    span_changes: list[dict] = []
    split_ids: set[str] = set()
    for position, doc in enumerate(docs):
        bound = binding(doc)
        known = [i for i in by_key.get(key(bound), []) if i in entries]
        if len(known) == 1 and known[0] != doc["id"] and known[0] in own:
            split_ids.add(known[0])
            known = []
        if len(known) == 1 and known[0] != doc["id"]:
            wanted[position] = known[0]
            continue
        entry = entries.get(doc["id"])
        if entry is None or (len(known) == 1 and known[0] == doc["id"]):
            continue
        if overlaps(entry, bound):  # the same file and language: the same text, its span changed
            if (entry.get("first_page"), entry.get("last_page")) != (bound["first_page"], bound["last_page"]):
                span_changes.append(
                    {
                        "id": doc["id"],
                        "ledger_pages": [entry.get("first_page"), entry.get("last_page")],
                        "pages": [bound["first_page"], bound["last_page"]],
                    }
                )
            continue
        wanted[position] = ""  # holds an id that is another text's: moves aside
    # 3. Resolve: the ledger's ids to their texts; displaced and wrong holders aside under a suffix.
    taken = {d["id"] for i, d in enumerate(docs) if i not in wanted}
    taken |= {t for t in wanted.values() if t}
    renames: list[dict] = []
    for position in sorted(wanted, key=lambda p: (wanted[p] == "", docs[p]["id"])):
        doc, target = docs[position], wanted[position]
        if not target:
            target = _aside(doc, taken | set(entries))
            why = "held an id the ledger gives to another text"
        else:
            why = "the ledger gives this text that id"
        taken.add(target)
        renames.append({"from": doc["id"], "to": target, "why": why, "objects": doc.get("objects")})
    final_ids = ({d["id"] for i, d in enumerate(docs) if i not in wanted}) | {r["to"] for r in renames}
    # An id folded into another (the court's second upload of one judgment, ingestion.nicn.fold_copies) is
    # merged, not held: its text is public under the id that kept it.
    moved = {r["from"]: r["to"] for r in renames}
    into = {m: moved.get(d["id"], d["id"]) for d in docs for m in d.get("merged_ids") or ()}
    merged = [{"id": i, "into": into[i]} for i in sorted(set(entries) - final_ids) if i in into]
    held = sorted(set(entries) - final_ids - set(into))
    splits = []
    for doc_id in sorted(split_ids):
        entry = entries[doc_id]
        halves = [
            d
            for d in docs
            if overlaps(entry, binding(d)) and (d["id"] == doc_id or key(binding(d)) == key(entry))
        ]
        splits.append(
            {
                "id": doc_id,
                "ledger_pages": [entry.get("first_page"), entry.get("last_page")],
                "here": sorted(
                    ({"id": d["id"], "pages": [first_page(d), last_page(d)]} for d in halves),
                    key=lambda h: (h["pages"][0] or 0, h["id"]),
                ),
            }
        )
    return {
        "documents": docs,
        "replaced": replaced,
        "renames": renames,
        "held": held,
        "merged": merged,
        "span_changes": span_changes,
        "splits": splits,
    }


def _aside(document: dict, taken: set[str]) -> str:
    """A new id for a document that must leave an id: the id with its file's fingerprint after it."""
    sha = (sha_of(document) or "x" * 8)[:8]
    base = document["id"]
    language = document.get("language")
    if language and base.endswith(f"-{language}"):  # a language version keeps its language last
        stem = base[: -len(language) - 1]
        candidate, n = f"{stem}-{sha}-{language}", 2
        while candidate in taken:
            candidate, n = f"{stem}-{sha}-{n}-{language}", n + 1
        return candidate
    candidate, n = f"{base}-{sha}", 2
    while candidate in taken:
        candidate, n = f"{base}-{sha}-{n}", n + 1
    return candidate


# --- applying it in a preparation ---------------------------------------------------------------------


def load(store, country: str) -> tuple[dict | None, str | None]:
    reader = getattr(store, "get_versioned", None)
    if reader is None:  # a store without versions (tests, a local folder)
        name = name_for(country)
        return (json.loads(store.get(name)), None) if store.exists(name) else (None, None)
    body, version = reader(name_for(country))
    return (json.loads(body), version) if body else (None, None)


def apply(
    store, country: str, prefix: str, final: list[dict], pool: list[dict] | None = None, log=print
) -> list[dict]:
    """The collection's documents with the ledger's ids kept on their texts (plan), their files copied
    to their new names, each renamed document saying what it was ("id_ledger"). Without a ledger (not
    yet recorded for the country) nothing changes. The ledger is read only."""
    ledger, _ = load(store, country)
    if not ledger:
        log(f"no id ledger for {country} ({name_for(country)}): ids as the collection's rules chose them")
        return final
    found = plan(ledger, final, pool)
    docs = found["documents"]
    payloads: dict[str, bytes] = {}
    for rename in found["renames"]:  # read every file first: two renames in one folder may swap names
        for suffix in SUFFIXES:
            for source_id in (
                rename["from"],
                next((d.get("stored_as") for d in docs if d["id"] == rename["from"]), None),
            ):
                name = f"{prefix}{rename['objects'] or ''}{source_id}{suffix}" if source_id else None
                if name and store.exists(name):
                    payloads[f"{prefix}{rename['objects'] or ''}{rename['to']}{suffix}"] = store.get(name)
                    break
    # One id, one text: a plan that would give an id to two documents is a fault, never a manifest.
    after = {r["from"]: r["to"] for r in found["renames"]}
    seen: dict[str, int] = {}
    for doc in docs:
        new_id = after.get(doc["id"], doc["id"])
        seen[new_id] = seen.get(new_id, 0) + 1
    twice = sorted(i for i, n in seen.items() if n > 1)
    if twice:
        raise RuntimeError(
            f"id ledger {country}: the plan gives one id to two texts: {', '.join(twice[:10])}"
        )
    for name, data in payloads.items():
        store.put(name, data, "application/json", replace=True)
    to = {r["from"]: r for r in found["renames"]}
    out = []
    for doc in docs:
        rename = to.get(doc["id"])
        if rename is None:
            out.append(doc)
            continue
        language = doc.get("language")
        work = doc.get("work")
        new = rename["to"]
        if work and language and new.endswith(f"-{language}"):
            entry = (ledger.get("documents") or {}).get(new) or {}
            work = entry.get("work") or new[: -len(language) - 1]
        out.append(
            {**doc, "id": new, "work": work, "id_ledger": {"was": rename["from"], "why": rename["why"]}}
        )
    renamed = {r["from"]: r["to"] for r in found["renames"]}
    for doc in out:  # language versions name each other by id
        if isinstance(doc.get("versions"), dict):
            doc["versions"] = {lang: renamed.get(v, v) for lang, v in doc["versions"].items()}
    log(
        f"id ledger {country}: {len(found['renames'])} renamed, {len(found['replaced'])} copies kept, "
        f"{len(found['held'])} held, {len(found.get('merged', []))} merged, {len(found['span_changes'])} spans changed, "
        f"{len(found['splits'])} split"
    )
    for split in found["splits"]:
        log(f"id ledger {country}: split {json.dumps(split, ensure_ascii=False)}")
    return out


def summary(found: dict) -> dict:
    return {k: found[k] for k in ("replaced", "renames", "held", "merged", "span_changes", "splits")}


# --- recording a folder that goes live -----------------------------------------------------------------


def record(
    store,
    country: str,
    manifest: dict | None,
    by: str,
    place: str | None = None,
    accept: tuple[str, ...] = (),
) -> dict:
    """The ids of a manifest going live, added to the ledger under a compare-and-swap: a new id with its
    binding; an id the ledger holds for the same file and language with its pages brought up to date;
    an id the ledger holds for another text is left as the ledger has it and reported (the switch's gate
    should have refused that), unless the owner accepts that id's new text by name (`accept`: a reader's
    deliberate correction of what an id denotes). With no manifest, an empty ledger (a new country's
    first)."""
    ledger, version = load(store, country)
    ledger = ledger or {"version": VERSION, "country": country, "documents": {}, "recorded": []}
    entries = ledger["documents"]
    added = updated = 0
    conflicts = []
    at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    for doc in (manifest or {}).get("documents", []):
        bound = binding(doc)
        held = entries.get(doc["id"])
        if held is None:
            entries[doc["id"]] = {**bound, "first_recorded": at}
            added += 1
        elif overlaps(held, bound):
            if any(held.get(k) != bound[k] for k in ("first_page", "last_page", "part", "work")):
                entries[doc["id"]] = {**held, **bound}
                updated += 1
            if "merged_into" in entries[doc["id"]]:  # a merge undone: the id is its own work again
                entries[doc["id"]] = {
                    k: v for k, v in entries[doc["id"]].items() if k not in ("merged_into", "merged_at")
                }
                updated += 1
        elif doc["id"] in accept:
            entries[doc["id"]] = {**bound, "first_recorded": held.get("first_recorded"), "rebound": at}
            updated += 1
        else:
            conflicts.append({"id": doc["id"], "ledger": held, "here": bound})
    merged = 0
    for doc in (manifest or {}).get("documents", []):
        for merged_id in doc.get("merged_ids") or ():
            # A merged id keeps its binding, so its text can never go to another id; it now points to the
            # id that kept it. An id never recorded (never live) has nothing to point.
            entry = entries.get(merged_id)
            if entry is not None and entry.get("merged_into") != doc["id"]:
                entries[merged_id] = {**entry, "merged_into": doc["id"], "merged_at": at}
                merged += 1
    ledger["recorded"].append(
        {
            "at": at,
            "by": by,
            "place": place,
            "added": added,
            "updated": updated,
            "merged": merged,
            "conflicts": len(conflicts),
        }
    )
    body = json.dumps(ledger, ensure_ascii=False, sort_keys=True).encode()
    writer = getattr(store, "put_if", None)
    if writer is None:
        store.put(name_for(country), body, "application/json", replace=True)
    elif not writer(name_for(country), body, "application/json", version):
        raise RuntimeError(f"{name_for(country)} was written by someone else since it was read: run again")
    return {
        "country": country,
        "ids": len(entries),
        "added": added,
        "updated": updated,
        "merged": merged,
        "conflicts": conflicts,
    }


def main(argv=None) -> int:
    from ingestion import corpus_store

    parser = argparse.ArgumentParser(
        prog="python -m ingestion.id_ledger", description=__doc__.split("\n\n")[0]
    )
    sub = parser.add_subparsers(dest="command", required=True)
    rec = sub.add_parser("record", help="add a live folder's ids to the ledger (compare-and-swap)")
    rec.add_argument("country")
    rec.add_argument("place", nargs="?", help="gs://<bucket>/<folder>/<country>/ going live")
    rec.add_argument("--empty", action="store_true", help="a new country's first, empty ledger")
    rec.add_argument("--by", required=True, help="who records it (the owner's name)")
    rec.add_argument(
        "--accept",
        action="append",
        default=[],
        metavar="ID",
        help="an id whose new text the owner accepts (repeat)",
    )
    show = sub.add_parser("show")
    show.add_argument("country")
    args = parser.parse_args(argv)
    store = corpus_store.open_store()
    if args.command == "show":
        ledger, version = load(store, args.country)
        print(
            json.dumps(
                {
                    "version": version,
                    "ids": len((ledger or {}).get("documents", {})),
                    "recorded": (ledger or {}).get("recorded", []),
                },
                indent=1,
            )
        )
        return 0
    if args.empty == bool(args.place):
        parser.error("give the live folder's place, or --empty")
    manifest = None
    if args.place:
        bucket, prefix = corpus_store.split(args.place)
        manifest = json.loads(corpus_store.open_store(bucket).get(f"{prefix.rstrip('/')}/manifest.json"))
    found = record(store, args.country, manifest, args.by, args.place, tuple(args.accept))
    print(
        json.dumps(
            {**found, "conflicts": found["conflicts"][:20], "conflict_count": len(found["conflicts"])},
            indent=1,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
