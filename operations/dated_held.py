"""What the workbench approved for wording by date, found in the catalogue and staged (M9b; Q04.3, Q04.4).

The workbench's export (``workbench.dated.held_file``) names each provision by what the workbench holds:
the work, the language, the approved text's hash, the provision's locator, the hash of its bytes, and the
edition's publication day as its reviewers recorded it. This module finds the one public version and
anchor of the catalogue with exactly those bytes, builds the files ``operations.dated_reviews`` and
``operations.coverage`` stage, and stages them: all of it, or none. A provision the catalogue does not
hold with those bytes, or holds twice, is refused and named. Nothing staged is in use: a review answers
only after ``activate``, which checks every dependency again.

A review keeps its ID; each approved or withdrawn step is one revision. A mapping, once approved, keeps
its place among its provision's mappings whether or not it was later withdrawn in the workbench: the
catalogue's mappings are never edited. The workbench withdraws a mapping only after the reviews that rest
on it, and an export where an approved review still names a withdrawn one is refused whole.
"""

import argparse
import json
import sys

from sqlalchemy import text

from api.catalogue import SourceUnavailable
from operations.coverage import AttestationIn
from operations.coverage import stage as stage_coverage
from operations.dated_reviews import DatedReviewFile, Refused, _open, _service, activate, stage, too_early

PIN_NAMES = ("selected", "fallback", "translation", "previous")


class Finder:
    """A workbench pin as the catalogue's pin, read from the catalogue of one connection."""

    def __init__(self, service):
        self.service = service
        self._pages = {}
        self._found = {}

    def __call__(self, pin: dict) -> dict:
        key = tuple(pin[k] for k in ("work", "language", "content_hash", "locator", "span_hash"))
        if key not in self._found:
            self._found[key] = self._find(pin)
        version, anchor = self._found[key]
        return {
            "work": pin["work"], "language": pin["language"], "version": version,
            "content_hash": pin["content_hash"], "anchor": anchor, "locator": pin["locator"],
            "span_hash": pin["span_hash"], "published": pin["published"],
        }  # fmt: skip

    def _find(self, pin: dict) -> tuple[str, str]:
        from api.repositories import PublicUnavailable, ResultTooLarge

        where = f"{pin.get('label') or pin['locator']} of {pin.get('document') or pin['work']}"
        matches = []
        try:
            if pin["work"] not in self._pages:
                self._pages[pin["work"]] = self.service.versions(pin["work"])
            page = self._pages[pin["work"]]
            versions = {
                v.id
                for v in page.items
                if (v.content_hash, v.language) == (pin["content_hash"], pin["language"])
            }
            for node in page.structure:
                if node.version_id in versions and node.locator == pin["locator"]:
                    if self.service.anchor(node.id).span_hash == pin["span_hash"]:
                        matches.append((node.version_id, node.id))
        except (SourceUnavailable, PublicUnavailable, ResultTooLarge):
            matches = []
        if not matches:
            raise Refused(f"{where}: the catalogue holds no public provision with those bytes")
        if len(matches) > 1:
            # Two public versions with one text (Q04-T2): which one was reviewed is not for a guess.
            raise Refused(f"{where}: more than one public version has those bytes; stage this one by file")
        return matches[0]


def complete(service, held: dict) -> tuple[DatedReviewFile, tuple[AttestationIn, ...]]:
    """The workbench's export as the files to stage, every pin found in the catalogue."""
    find = Finder(service)
    # A mapping's revision is its place among the mappings ever approved for its provision and language.
    numbers, mappings, counts = {}, [], {}
    first = [m for m in held.get("mappings", ()) if m["review_state"] == "approved"]
    for m in sorted(first, key=lambda m: (m["approved_at"], m["id"])):
        work = m["to_pin"]["work"]
        key = (work, m["component"], m["language"])
        counts[key] = numbers[m["id"]] = counts.get(key, 0) + 1
        mappings.append(
            {
                "work": work, "component": m["component"], "language": m["language"],
                "revision": numbers[m["id"]], "from_pin": find(m["from_pin"]), "to_pin": find(m["to_pin"]),
                "reviewed_by": m["reviewed_by"], "approved_by": m["approved_by"],
            }
        )  # fmt: skip
    gone = {m["id"] for m in held.get("mappings", ()) if m["review_state"] == "withdrawn"}
    last = {}
    for r in held.get("reviews", ()):
        if r["revision"] >= last.get(r["id"], r)["revision"]:
            last[r["id"]] = r
    for r in last.values():
        if r["review_state"] == "approved" and r.get("mapping") in gone:
            raise Refused(f"{r['id']} rests on mapping {r['mapping']}, which was withdrawn: withdraw it too")
    reviews = []
    for r in held.get("reviews", ()):
        if r.get("mapping") and r["mapping"] not in numbers:
            raise Refused(f"{r['id']} names mapping {r['mapping']}, which is not among the approved ones")
        absent = r.get("absent_change")
        reviews.append(
            {
                **{k: r[k] for k in ("id", "revision", "review_state", "component", "reference", "starts_on",
                                     "end_state", "reviewed_through", "authority", "programme", "review_due",
                                     "kind", "result", "reviewed_by", "reviewer_role", "approved_by",
                                     "approver_role", "approved_at")},
                **{k: r[k] for k in ("supersedes", "ends_on") if r.get(k)},
                "mapping_revision": numbers[r["mapping"]] if r.get("mapping") else None,
                **{k: find(r[k]) for k in PIN_NAMES if r.get(k)},
                "requires": [find(p) for p in r.get("requires") or ()],
                **({"absent_change": {"amendment": find(absent["amendment"]),
                                      "effective": absent["effective"]}} if absent else {}),
                "reviewed_at": r["proposed_at"],
            }
        )  # fmt: skip
    coverage = tuple(
        AttestationIn.model_validate(
            {
                **{k: c[k] for k in ("id", "revision", "review_state", "work", "programme", "cutoff",
                                     "review_due", "inventory", "reviewed_by", "approved_by", "approved_at")},
                **{k: c[k] for k in ("state", "language", "since", "exclusions") if c.get(k)},
                "evidence_work": c["evidence"]["work"],
                "reviewed_at": c["proposed_at"],
            }
        )
        for c in held.get("coverage", ())
    )  # fmt: skip
    return DatedReviewFile.model_validate({"mappings": mappings, "reviews": reviews}), coverage


def in_time(conn, t: dict, file: DatedReviewFile) -> tuple[DatedReviewFile, list[str]]:
    """The file without the reviews that start before a text they rest on, and why each was held back. One
    such review, approved before the workbench asked, does not keep the sound ones out (KT-AP-05). A
    revision recorded already stays: it is only found again."""
    recorded = set(conn.execute(text(f"SELECT review_id, revision FROM {t['dated_review']}")).tuples())
    from_: dict[str, int] = {}
    why = []
    for r in file.reviews:
        if r.review_state == "approved" and (r.id, r.revision) not in recorded:
            if early := too_early(r.review()):
                from_[r.id] = min(from_.get(r.id, r.revision), r.revision)
                why.append(f"{r.id}: {early}")
    kept = tuple(r for r in file.reviews if r.revision < from_.get(r.id, r.revision + 1))
    return file.model_copy(update={"reviews": kept}), why


def stage_held(engine, held: dict) -> dict:
    """Find, then stage: the mappings and reviews in one transaction, the coverage statements in another.
    A rerun changes nothing: a revision already held with the same content is left."""
    with engine.connect() as conn:
        t = _open(conn, write=False)
        file, coverage = complete(_service(conn), held)
        file, held_back = in_time(conn, t, file)
    report = stage(engine, file)
    report |= {f"coverage_{k}": v for k, v in stage_coverage(engine, coverage).items()}
    return report | ({"held_back": held_back} if held_back else {})


def main(argv=None) -> int:
    """``python -m operations.dated_held stage FILE``: stage the workbench's export of approved dated
    reviews, mappings and coverage statements. ``activate ID... --by NAME`` then puts reviews in use."""
    parser = argparse.ArgumentParser(description=main.__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    staging = commands.add_parser("stage")
    staging.add_argument("file")
    using = commands.add_parser("activate")
    using.add_argument("ids", nargs="+")
    using.add_argument("--by", required=True)
    args = parser.parse_args(argv)
    from api.store import engine_for

    try:
        if args.command == "stage":
            with open(args.file, encoding="utf-8") as handle:
                report = stage_held(engine_for(), json.load(handle))
        else:
            report = activate(engine_for(), args.ids, by=args.by)
    except Refused as error:
        print(f"Refused: {error}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
