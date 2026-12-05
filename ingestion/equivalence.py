"""Proof that a change alters no prepared output and no review state (docs/architecture/
multi-country-ingestion-design.md, 4.1). Read-only: it writes only the files it is told to.

    python -m ingestion.equivalence pin rw --out pin-rw.json        # the inputs a comparison rests on
    python -m ingestion.equivalence verify-pin pin-rw.json          # exit 1 if any input changed since
    python -m ingestion.equivalence digest gs://open-alvary-corpus/collections-equiv-base/rw/ --out base.json
    python -m ingestion.equivalence compare base.json changed.json [--pages]
    python -m ingestion.equivalence review-state --out before.json  # on a COPY of the review database
    python -m ingestion.equivalence compare before.json after.json

How it is used, at two levels:

- During development, on a sample: prepare the sample with the base commit and with the changed commit
  into two folders (Rwanda locally, `python -m ingestion.rwanda prepare --selection`, in the sealed
  container; Nigeria as a trial in the cloud, PREPARE_LIMIT), then `compare` the two folders.
- At a phase gate, on the whole collection: `pin` the inputs; deploy the base commit and prepare into a new
  folder (collections-equiv-base); deploy the changed commit and prepare into another
  (collections-equiv-changed); `verify-pin`; `compare` the two folders. Never compare against the live
  folder: it was prepared by older code (design 4.1). Then `review-state` on a copy of the review
  database with the workbench pointed at each folder, and `compare` the two states.

An A/A run (the same commit twice, PYTHONHASHSEED different, into two folders) comes first: any
difference there is nondeterminism to remove before a comparison can mean anything.

A digest names each object of a prepared folder by its path under the folder and its MD5 as the store
holds it (base64, as Cloud Storage reports it), so two folders in the bucket are compared without
downloading them; `--pages` fetches only readings that differ, to name the pages whose reading
fingerprint (workbench.content.reading_sha256) changed.
"""

import argparse
import base64
import hashlib
import json
import sys
from pathlib import Path

DIGEST = "equivalence-digest-1"
PIN = "equivalence-pin-1"
STATE = "equivalence-review-state-1"


# --- where a folder is ---------------------------------------------------------------------------


def _place(place: str):
    """(store or None, prefix or local path) for gs://bucket/prefix/, az://…, or a local folder."""
    if place.startswith(("gs://", "az://")):
        from ingestion import corpus_store

        bucket, prefix = corpus_store.split(place)
        return corpus_store.open_store(bucket), prefix.rstrip("/") + "/"
    return None, Path(place)


def _md5(data: bytes) -> str:
    return base64.b64encode(hashlib.md5(data).digest()).decode()  # noqa: S324 - an integrity name, as GCS's


def objects(place: str) -> dict[str, str]:
    """Every object under a place, by its path below it, with its MD5 (base64)."""
    store, where = _place(place)
    if store is None:
        return {
            str(path.relative_to(where)): _md5(path.read_bytes())
            for path in sorted(where.rglob("*"))
            if path.is_file()
        }
    found = store.describe(where)
    missing = sorted(name for name, meta in found.items() if not meta.get("md5"))
    if missing:
        raise SystemExit(f"{len(missing)} objects have no MD5 (composite?): {missing[:3]}")
    return {name[len(where) :]: meta["md5"] for name, meta in sorted(found.items())}


def read(place: str, relative: str) -> bytes:
    store, where = _place(place)
    return (where / relative).read_bytes() if store is None else store.get(f"{where}{relative}")


# --- digests of prepared folders ------------------------------------------------------------------


def digest(place: str) -> dict:
    """A prepared folder's objects and the ids its manifest lists."""
    found = objects(place)
    ids: list[str] = []
    if "manifest.json" in found:
        manifest = json.loads(read(place, "manifest.json"))
        ids = sorted(d["id"] for d in manifest.get("documents", []))
    return {"kind": DIGEST, "place": place, "objects": found, "manifest_ids": ids}


def _pages_differing(a_place: str, b_place: str, relative: str) -> list[int]:
    from workbench import content

    a, b = (json.loads(read(p, relative)) for p in (a_place, b_place))
    a_pages = {p["page"]: content.reading_sha256(p) for p in a.get("pages", [])}
    b_pages = {p["page"]: content.reading_sha256(p) for p in b.get("pages", [])}
    return sorted(n for n in a_pages.keys() | b_pages.keys() if a_pages.get(n) != b_pages.get(n))


def compare_digests(a: dict, b: dict, pages: bool = False) -> dict:
    left, right = a["objects"], b["objects"]
    differing = sorted(k for k in left.keys() & right.keys() if left[k] != right[k])
    out = {
        "same": False,
        "ids_only_in_a": sorted(set(a["manifest_ids"]) - set(b["manifest_ids"])),
        "ids_only_in_b": sorted(set(b["manifest_ids"]) - set(a["manifest_ids"])),
        "objects_only_in_a": sorted(left.keys() - right.keys()),
        "objects_only_in_b": sorted(right.keys() - left.keys()),
        "objects_differing": differing,
    }
    if pages:
        out["pages_differing"] = {
            k: _pages_differing(a["place"], b["place"], k) for k in differing if k.endswith(".reading.json")
        }
    out["same"] = not any(out[k] for k in out if k != "same")
    return out


# --- pinned inputs --------------------------------------------------------------------------------


def pin(country: str, store=None) -> dict:
    """The inputs a preparation reads, by MD5: the ledger and catalogues (state/<country>/), the stored
    originals (sources/<country>/) and the readings (readings/<country>/), which grow in place."""
    if store is None:
        from ingestion import corpus_store

        store = corpus_store.open_store()
    found = {}
    for prefix in (f"state/{country}/", f"sources/{country}/", f"readings/{country}/"):
        found[prefix] = {name: meta.get("md5") for name, meta in sorted(store.describe(prefix).items())}
    return {"kind": PIN, "country": country, "inputs": found}


def verify_pin(pinned: dict, store=None) -> dict:
    now = pin(pinned["country"], store)
    changed = {}
    for prefix, then in pinned["inputs"].items():
        after = now["inputs"].get(prefix, {})
        diff = {
            "added": sorted(after.keys() - then.keys()),
            "removed": sorted(then.keys() - after.keys()),
            "changed": sorted(k for k in then.keys() & after.keys() if then[k] != after[k]),
        }
        if any(diff.values()):
            changed[prefix] = diff
    return {"unchanged": not changed, "changed": changed}


# --- review state on a copy of the review database ------------------------------------------------


def review_state(store, library, profiles) -> dict:
    """For every document with review work, what review rests on: each checked page's reading
    fingerprint, the approved content and details, approval and readiness, and the text and structure
    publishing builds. Equal before and after a change means the change touched no review work."""
    from workbench import content, impact, publication
    from workbench.review import Review

    review = Review(store, library, profiles)
    work = impact.reviewed(store)
    out: dict = {}
    for act_id in sorted(work["pages"] | work["approvals"]):
        if not library.has(act_id):
            out[act_id] = {"missing": True}
            continue
        latest = store.latest_pages(act_id)
        state = review.state(library.act(act_id), text=True)
        reading = state["reading"]
        built = state["text"] or publication.build(
            publication.as_confirmed(library.act(act_id), store), state["final"], reading
        )
        out[act_id] = {
            "pages": {
                str(p["page"]): content.reading_sha256(p) for p in reading["pages"] if p["page"] in latest
            },
            "content_sha256": state["content_sha256"],
            "details_sha256": state["details_sha256"],
            "approved": bool(state["approved"]),
            "ready": bool(state["readiness"].get("ready")),
            "text_sha256": built.text_sha256,
            "structure_sha256": built.structure_sha256,
        }
    return {"kind": STATE, "documents": out}


def compare_states(a: dict, b: dict) -> dict:
    left, right = a["documents"], b["documents"]
    differing = {}
    for act_id in sorted(left.keys() & right.keys()):
        fields = sorted(
            k
            for k in left[act_id].keys() | right[act_id].keys()
            if left[act_id].get(k) != right[act_id].get(k)
        )
        if fields:
            differing[act_id] = fields
    out = {
        "only_in_a": sorted(left.keys() - right.keys()),
        "only_in_b": sorted(right.keys() - left.keys()),
        "differing": differing,
    }
    return {"same": not any(out.values()), **out}


# --- the command ----------------------------------------------------------------------------------


def _load(where: str) -> dict:
    path = Path(where)
    if path.suffix == ".json" and path.exists():
        return json.loads(path.read_text())
    return digest(where)


def _write(found: dict, out: Path | None) -> None:
    body = json.dumps(found, ensure_ascii=False, indent=1, sort_keys=True)
    if out:
        out.write_text(body + "\n")
    else:
        print(body)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m ingestion.equivalence",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("pin", help="the inputs a preparation reads, by MD5")
    p.add_argument("country")
    p.add_argument("--out", type=Path)
    v = sub.add_parser("verify-pin", help="exit 1 if any pinned input changed")
    v.add_argument("pin", type=Path)
    d = sub.add_parser("digest", help="a prepared folder's objects and manifest ids")
    d.add_argument("place", help="gs://<bucket>/<folder>/<country>/ or a local folder")
    d.add_argument("--out", type=Path)
    c = sub.add_parser(
        "compare", help="two digests (files or places) or two review states; exit 1 if any differ"
    )
    c.add_argument("a")
    c.add_argument("b")
    c.add_argument("--pages", action="store_true", help="name the pages of differing readings")
    s = sub.add_parser("review-state", help="review state on a COPY of the review database")
    s.add_argument("--out", type=Path)
    args = parser.parse_args(argv)

    if args.command == "pin":
        _write(pin(args.country), args.out)
        return 0
    if args.command == "verify-pin":
        found = verify_pin(json.loads(args.pin.read_text()))
        _write(found, None)
        return 0 if found["unchanged"] else 1
    if args.command == "digest":
        _write(digest(args.place), args.out)
        return 0
    if args.command == "compare":
        a, b = _load(args.a), _load(args.b)
        if a.get("kind") != b.get("kind"):
            parser.error("compare two digests or two review states, not one of each")
        found = compare_states(a, b) if a.get("kind") == STATE else compare_digests(a, b, pages=args.pages)
        _write(found, None)
        return 0 if found["same"] else 1
    if args.command == "review-state":
        from ingestion import settings
        from schema.jurisdictions import registry
        from workbench.content import Library
        from workbench.store import Store, engine_from_environment

        settings.load()
        _write(review_state(Store(engine_from_environment()), Library(), registry()), args.out)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
