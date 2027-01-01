"""The whole-corpus structure check (G3 and G4 of docs/architecture/structure-rules-new-jurisdictions-plan.md).

Before a release that touches structure rules, every document of the live collections is built twice, once
by the live code (the baseline image: the live commit plus this module only) and once by the candidate, and
the two are compared. Nothing is written to the database: it reads the collections, each document's latest
pages, Details and approval, as publishing reads them.

    python -m workbench.admin structure-check run --out <file or gs://bucket/folder/> [--shard K/N]
    python -m workbench.admin structure-check compare <before> <after> --new-rules ug-act-1 …

Each row is one document: its text and structure as publishing would build them (the reviewer's latest
pages over the reading, the kind its confirmed Details give, `publication.as_confirmed`), the full sorted list
of its issues as (level, code, page, unit), and, for a document whose approval stands, whether publishing's
own check passes (no errors, and the four values the approval binds equal to what is built).

`compare` stops a release (exit 1) on any difference outside the documents the new rules ids now read, and on
any approval that publishes before and not after, beyond the out-of-date list given. It also lists, for each
new (jurisdiction, type) key, the approved documents whose confirmed type, or its alias, is that type (G4)."""

import hashlib
import json
import os
import sys
import traceback
from collections import Counter
from collections.abc import Iterable, Iterator
from pathlib import Path

from workbench import content, publication, structure
from workbench.review import covers

COMPARED = ("rules", "profile", "text_sha256", "structure_sha256", "issues")
CHUNK = 100


def issue_order(issue) -> tuple:
    """Issues sort by level, code, page and unit; an issue of no page or unit comes first."""
    level, code, page, unit = issue
    return level, code, -1 if page is None else page, -1 if unit is None else unit


def shard_of(act_id: str, count: int) -> int:
    """A stable shard for a document (Python's own hash changes from run to run)."""
    return int.from_bytes(hashlib.sha256(act_id.encode()).digest()[:8], "big") % count


def row(store, library, act_id: str, prefetched: dict) -> dict:
    """One document as publishing would build it."""
    act = library.act(act_id)
    record = prefetched["record"]
    out = {
        "id": act_id,
        "jurisdiction": act.get("jurisdiction"),
        "filed_type": structure.rules_key(act)[1],
        "confirmed_type": ((record or {}).get("details") or {}).get("identity.type")
        if (record or {}).get("status") == "confirmed"
        else None,
    }
    try:
        reading = library.reading(act_id)
        final = content.final_pages(reading, prefetched["latest"])
        typed = publication.as_confirmed(act, store, record=record)
        built = publication.build(typed, final, reading)
    except Exception as error:  # noqa: BLE001 - a document that cannot be built is a finding, not a stop
        return {**out, "failed": f"{type(error).__name__}: {error}"}
    kinds = Counter(node.kind for node in built.structure.nodes)
    head = (prefetched["approvals"] or [None])[0]
    details_sha = content.details_sha256(record, prefetched["component_record"])
    approved = covers(head, content.content_sha256(final), details_sha, record)
    out |= {
        "built_type": structure.rules_key(typed)[1],
        "rules": built.rules_id,
        "profile": built.profile_id,
        "text_sha256": built.text_sha256,
        "structure_sha256": built.structure_sha256,
        "counts": dict(sorted(kinds.items())),
        "issues": sorted(([i.level, i.code, i.page, i.unit] for i in built.issues), key=issue_order),
        "approved": approved,
    }
    if approved:
        bound = (
            head.get("text_sha256"),
            head.get("structure_sha256"),
            head.get("serialization_profile"),
            head.get("structure_rules"),
        )
        made = (built.text_sha256, built.structure_sha256, built.profile_id, built.rules_id)
        # As operations/publish.py: a held text is never published; then errors; then the four values.
        if act.get("text_held"):
            out["publishes"] = "held"
        else:
            out["publishes"] = (
                "errors"
                if built.errors
                else ("ok" if structure.approval_covers(bound, made) else "not_covered")
            )
    return out


def run(store, library, shard: tuple[int, int] = (0, 1)) -> Iterator[dict]:
    """Every document of the library in this shard, in id order."""
    index, count = shard
    ids = sorted(d["id"] for d in library.documents() if shard_of(d["id"], count) == index)
    components = store.latest_component_details_all()
    for start in range(0, len(ids), CHUNK):
        chunk = ids[start : start + CHUNK]
        works = {act_id: library.listed(act_id).get("work") or act_id for act_id in chunk}
        pages = store.latest_pages_for(chunk)
        details = store.latest_details_for(works.values())
        approvals = store.latest_approvals_for(chunk)
        for act_id in chunk:
            prefetched = {
                "latest": pages.get(act_id, {}),
                "record": details.get(works[act_id]),
                "component_record": components.get(act_id),
                "approvals": approvals.get(act_id, []),
            }
            yield row(store, library, act_id, prefetched)


def write(rows: Iterable[dict], out: str, shard: tuple[int, int]) -> tuple[str, int]:
    """The rows as JSON lines, in a file, or in a folder of a bucket as part-K-of-N.jsonl."""
    index, count = shard
    lines = [json.dumps(r, ensure_ascii=False, sort_keys=True) for r in rows]
    data = ("\n".join(lines) + "\n").encode() if lines else b""
    if out.startswith(("gs://", "az://")):
        from ingestion.corpus_store import open_store, split

        address, prefix = split(out)
        name = f"{prefix.rstrip('/')}/part-{index:03d}-of-{count:03d}.jsonl".lstrip("/")
        if not open_store(address).put(name, data, "application/x-ndjson"):
            raise FileExistsError(f"{address}/{name} is already there: a check's output is never replaced")
        return f"{address}/{name}", len(lines)
    path = Path(out)
    if count > 1 or out.endswith("/") or path.is_dir():
        path = path / f"part-{index:03d}-of-{count:03d}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "xb") as handle:  # never replaced
        handle.write(data)
    return str(path), len(lines)


def load(place: str) -> dict[str, dict]:
    """A check's rows by document id, from one file or a folder of part files."""
    path = Path(place)
    files = sorted(path.glob("part-*.jsonl")) if path.is_dir() else [path]
    if not files:
        raise FileNotFoundError(f"No part-*.jsonl in {place}")
    rows: dict[str, dict] = {}
    for file in files:
        for line in file.read_text().splitlines():
            if line.strip():
                found = json.loads(line)
                if found["id"] in rows:
                    raise ValueError(f"{found['id']} appears twice in {place}")
                rows[found["id"]] = found
    return rows


def compare(before: dict[str, dict], after: dict[str, dict], new_rules=(), out_of_date=()) -> dict:
    """What the candidate changes. Only the documents the new rules ids read may change; an approval that
    publishes before must publish after, unless it is on the out-of-date list of the time."""
    new_rules, out_of_date = set(new_rules), set(out_of_date)
    found: dict[str, list] = {"unexpected": [], "expected": [], "lapses": [], "failed": []}
    # A document the new rules ids read may change (a new key's documents); no other may.
    for act_id in sorted(set(before) | set(after)):
        old, new = before.get(act_id), after.get(act_id)
        if old is None or new is None:
            found["unexpected"].append(
                {"id": act_id, "why": "only in the " + ("after" if old is None else "before")}
            )
            continue
        if "failed" in new:  # listed; it blocks only where it differs from before, as any field does
            found["failed"].append({"id": act_id, "before": old.get("failed"), "after": new["failed"]})
        fields = [f for f in (*COMPARED, "failed") if old.get(f) != new.get(f)]
        if fields:
            entry = {"id": act_id, "fields": fields, "rules": [old.get("rules"), new.get("rules")]}
            if "issues" in fields:
                was = {tuple(x) for x in old.get("issues") or []}
                now = {tuple(x) for x in new.get("issues") or []}
                entry["issues_gone"] = sorted(was - now, key=issue_order)
                entry["issues_new"] = sorted(now - was, key=issue_order)
            found["expected" if new.get("rules") in new_rules else "unexpected"].append(entry)
        if old.get("publishes") == "ok" and new.get("publishes") != "ok":
            lapse = {
                "id": act_id,
                "after": new.get("publishes") or "not approved",
                "listed": act_id in out_of_date,
            }
            found["lapses"].append(lapse)
    blocking = found["unexpected"] + [x for x in found["lapses"] if not x["listed"]]
    return {
        "passes": not blocking,
        "summary": {
            "documents": len(after),
            "approved_publishing_before": sum(r.get("publishes") == "ok" for r in before.values()),
            "approved_publishing_after": sum(r.get("publishes") == "ok" for r in after.values()),
            **{key: len(rows) for key, rows in found.items()},
        },
        **found,
    }


def switches(rows: dict[str, dict], keys: Iterable[tuple[str, str]]) -> list[dict]:
    """G4: for each new (jurisdiction, type) key, the approved documents whose confirmed type, or its alias,
    is that type in that jurisdiction: a new key moves them to new rules, and their approvals with them."""
    found = []
    for jurisdiction, kind in keys:
        for r in sorted(rows.values(), key=lambda r: r["id"]):
            confirmed = r.get("confirmed_type")
            if (
                r.get("approved")
                and r.get("jurisdiction") == jurisdiction
                and confirmed
                and kind in (confirmed, publication.RULES_KIND.get(confirmed))
            ):
                found.append({"key": f"{jurisdiction}/{kind}", "id": r["id"], "confirmed_type": confirmed})
    return found


def shard_from(text: str | None) -> tuple[int, int]:
    """'K/N' as given, else Cloud Run's task index and count, else the whole library."""
    if text:
        index, _, count = text.partition("/")
        shard = int(index), int(count)
    else:
        shard = int(os.environ.get("CLOUD_RUN_TASK_INDEX", 0)), int(os.environ.get("CLOUD_RUN_TASK_COUNT", 1))
    if not (shard[1] >= 1 and 0 <= shard[0] < shard[1]):
        raise ValueError(f"Not a shard: {shard[0]}/{shard[1]}")
    return shard


def main(store, args) -> int:
    if args.check == "run":
        shard = shard_from(args.shard)
        library = content.Library()
        counts = Counter()

        def counted(rows):
            for r in rows:
                counts["documents"] += 1
                counts["failed"] += "failed" in r
                counts["approved"] += bool(r.get("approved"))
                if "publishes" in r:
                    counts[f"publishes_{r['publishes']}"] += 1
                yield r

        try:
            where, written = write(counted(run(store, library, shard)), args.out, shard)
        except Exception:
            traceback.print_exc()
            return 1
        print(json.dumps({"shard": f"{shard[0]}/{shard[1]}", "written": where, "rows": written, **counts}))
        return 0
    if args.check in ("golden-fetch", "golden"):
        from workbench import structure_golden

        if args.check == "golden-fetch":
            print(json.dumps(structure_golden.fetch(load(args.baseline), Path(args.to))))
            return 0
        where, written = write(structure_golden.build(Path(args.corpus)), args.out, (0, 1))
        print(json.dumps({"written": where, "rows": written}))
        return 0
    before, after = load(args.before), load(args.after)
    out_of_date = set()
    if args.out_of_date:
        import csv

        with open(args.out_of_date, newline="") as handle:
            out_of_date = {r.get("doc_id") or r.get("id") for r in csv.DictReader(handle)}
    found = compare(before, after, args.new_rules, out_of_date)
    print(json.dumps({"passes": found["passes"], **found["summary"]}, ensure_ascii=False))
    for key in ("unexpected", "failed", "lapses", "expected"):
        for entry in found[key]:
            print(json.dumps({key: entry}, ensure_ascii=False))
    keys = [tuple(k.split("/", 1)) for k in args.new_key]
    for entry in switches(after, keys):
        print(json.dumps({"switch": entry}, ensure_ascii=False))
    if not found["passes"]:
        print(
            "The structure check refuses this release: see the unexpected, failed and lapses rows.",
            file=sys.stderr,
        )
        return 1
    return 0
