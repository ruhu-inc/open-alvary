"""Dry-run-first migration & repair tool for the Two-Level Work vs. Component architecture.

Strictly read-only by default: never runs `create_all`, never creates tables, and never mutates
any database unless `--apply` is passed (only on the owner's word). Restoring sets back only the
Work identity fields an annex's Details page overwrote (titles, number, language titles, pages) and
only while they still hold the overwritten value; every later edit is kept. The report names the
approvals a restore would make stale.

Usage:
    python -m operations.migrate_components --db-url sqlite:///copy.db --collections-root live/
    python -m operations.migrate_components --db-url "$ALVARY_REVIEW_DATABASE_URL" \\
        --collections-root live/ --apply --actor owner@example.org
"""

from __future__ import annotations

import argparse
import json
import os
import re
from itertools import pairwise
from pathlib import Path

from sqlalchemy import create_engine, func, inspect, make_url, select
from sqlalchemy.engine import Engine

from workbench import content
from workbench.store import Conflict, Store, approval, component_detail_revision, connect, detail_revision

# 14 Rwandan works (42 parent-law docs) observed overwritten to "Annex to Law..." on 2026-12-02.
KNOWN_OVERWRITTEN_RW_WORKS = (
    "rw-law-001-2024",
    "rw-law-001bis-2021",
    "rw-law-003bis-2021",
    "rw-law-003ter-2021",
    "rw-law-015-2024",
    "rw-law-016-2024",
    "rw-law-019-2024",
    "rw-law-031-2024",
    "rw-law-031-2025",
    "rw-law-033-2021",
    "rw-law-033-2025",
    "rw-law-035-2021",
    "rw-law-048-2024",
    "rw-law-049-2026",
)

# Works whose history would restore values the owner chose not to put back (2026-12-06): every value
# before the annex save is the French text's ("Loi n° …"), so reviewers enter the main law's Details
# from the printed page instead, as for the works with no clean history. Their fields are reported as
# left for a person and `--apply` never sets them back.
LEFT_FOR_REVIEWERS = (
    "rw-law-022-2026-2026-05-11",
    "rw-law-031-2024",
    "rw-law-031-2025",
)

_NICN_DUP_RE = re.compile(r"^(ng-nicn-.+-\d{4}-\d\d-\d\d)-r(\d+)$")
_TITLE_FIELDS = ("identity.title", "identity.full_title", "identity.number.printed")
_PAGES = "publication.pages"


def _load_manifest_docs(collections_root: Path | None) -> list[dict]:
    if not collections_root or not collections_root.exists():
        return []
    docs: list[dict] = []
    for manifest_path in sorted(collections_root.rglob("manifest.json")):
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        for doc in data.get("documents") or []:
            if isinstance(doc, dict) and doc.get("id"):
                docs.append(doc)
    return docs


def find_duplicate_nicn_docs(docs: list[dict]) -> list[dict]:
    """Identify candidate duplicate `-r<id>` NICN manifest entries sharing (suit_no, date) with a
    canonical doc (report-only; verify text equality before suppressing)."""
    all_ids = {d["id"] for d in docs}
    duplicates = []
    for doc in docs:
        doc_id = doc["id"]
        match = _NICN_DUP_RE.match(doc_id)
        if match and match.group(1) in all_ids:
            duplicates.append(
                {
                    "duplicate_id": doc_id,
                    "canonical_id": match.group(1),
                    "record_id": int(match.group(2)),
                    "title": doc.get("title", ""),
                }
            )
    duplicates.sort(key=lambda r: (r["canonical_id"], r["record_id"]))
    return duplicates


def _overwritten_fields(details: dict) -> list[str]:
    """Every Work identity field in `details` that reads as an annex's title: it starts Annex / Annexe /
    Umugereka, or names the annex in brackets."""
    return [
        field
        for field, value in _identity_values(details).items()
        if field != _PAGES and content.is_annex_title(value)
    ]


def _identity_values(details: dict) -> dict[str, object]:
    """The Work identity fields an annex's Details page could overwrite, each language's title as
    `expressions.<language>.title`."""
    values: dict[str, object] = {field: details.get(field) for field in (*_TITLE_FIELDS, _PAGES)}
    for row in details.get("expressions") or []:
        if isinstance(row, dict) and row.get("language"):
            values[f"expressions.{row['language']}.title"] = row.get("title")
    return values


def _pages_key(value: object) -> str:
    return re.sub(r"\s*[-–—]\s*", "–", str(value).strip()) if value else ""


def _component_pages(docs: list[dict]) -> dict[str, set[str]]:
    """For each work, the pages its annexes and opinions occupy as their Details would give them,
    leaving out any that a main text of the work also gives (one page holding both, say), since those
    pages are no sign of an overwrite."""
    pages: dict[str, set[str]] = {}
    main: dict[str, set[str]] = {}
    for doc in docs:
        defaults = content.component_defaults(doc)
        if defaults.get("component_pages"):
            into = main if defaults["component_role"] == "main" else pages
            into.setdefault(doc.get("work") or doc["id"], set()).add(_pages_key(defaults["component_pages"]))
    return {work: found - main.get(work, set()) for work, found in pages.items()}


def _is_bad(field: str, value: object, annex_pages: set[str]) -> bool:
    if field == _PAGES:
        return bool(value) and _pages_key(value) in annex_pages
    return content.is_annex_title(value)


def find_overwrites(history: list[dict], annex_pages: set[str]) -> dict[str, dict]:
    """Each Work identity field a save overwrote with an annex's value, oldest save first in
    `history`: {field: {"before", "bad", "revision"}}. A save overwrote a field when it gave it an
    annex title, or the pages of one of the work's annexes or opinions; a save that overwrote a title
    also overwrote any pages it changed, since an annex's Details page sends its own pages with it."""
    found: dict[str, dict] = {}
    for prev, rev in pairwise(history):
        before, after = _identity_values(prev["details"] or {}), _identity_values(rev["details"] or {})
        changed = {f for f in before.keys() | after.keys() if before.get(f) != after.get(f)}
        bad = {
            f
            for f in changed
            if _is_bad(f, after.get(f), annex_pages) and not _is_bad(f, before.get(f), annex_pages)
        }
        if bad - {_PAGES} and _PAGES in changed:
            bad.add(_PAGES)
        for field in bad:
            if field in found and found[field]["bad"] == before.get(field):
                found[field].update(bad=after.get(field), revision=rev["revision"])  # overwritten again
            else:
                found[field] = {
                    "before": before.get(field),
                    "bad": after.get(field),
                    "revision": rev["revision"],
                }
    return found


def plan_restore(history: list[dict], annex_pages: set[str]) -> dict:
    """What restoring a work would change, newest save first in `history`: a field goes back to its
    value before the overwrite only while it still holds an annex's value, either the one that
    overwrote it or another annex's put there by a later save. A field someone has corrected since (it
    no longer holds an annex's value) is left alone, and one with no clean earlier value, or whose
    pages cannot be told apart from a correction, is left for a person."""
    latest = history[0]
    now = _identity_values(latest["details"] or {})
    found = find_overwrites(list(reversed(history)), annex_pages)
    titles_still_bad = any(
        _is_bad(field, value, annex_pages) for field, value in now.items() if field != _PAGES
    )
    restore, corrected, manual = {}, [], []
    for field, hit in sorted(found.items()):
        value = now.get(field)
        if value != hit["bad"] and not _is_bad(field, value, annex_pages):
            if field == _PAGES and titles_still_bad:
                # Pages that are no annex's own, while a title still reads as an annex's: perhaps a
                # correction, perhaps another overwrite. Neither kept as corrected nor set back.
                manual.append(field)
            else:
                corrected.append(field)
        elif hit["before"] in (None, "") or _is_bad(field, hit["before"], annex_pages):
            manual.append(field)
        else:
            restore[field] = hit["before"]
    # An overwritten title or pages with no clean save before it (the work's first save was already an
    # annex's): there is nothing to set back, so a person enters the main law's values.
    manual += [f for f in _overwritten_fields(latest["details"] or {}) if f not in found and f not in manual]
    if _PAGES not in found and _is_bad(_PAGES, now.get(_PAGES), annex_pages):
        manual.append(_PAGES)
    return {
        "restore": restore,
        "corrected_since": corrected,
        "manual": manual,
        "overwritten_in": sorted({hit["revision"] for hit in found.values()}),
    }


def _work_plan(history: list[dict], annex_pages: set[str], work_id: str) -> dict:
    """`plan_restore`, with a work the owner left for reviewers setting nothing back: what it would have
    restored is left for a person instead."""
    plan = plan_restore(history, annex_pages)
    if work_id in LEFT_FOR_REVIEWERS and plan["restore"]:
        plan["manual"] = sorted({*plan["manual"], *plan["restore"]})
        plan["restore"] = {}
    return plan


def restored_details(details: dict, restore: dict[str, object]) -> dict:
    """`details` with only the fields in `restore` set back; every other field is kept as it is."""
    merged = dict(details)
    titles: dict[str, object] = {}
    for field, value in restore.items():
        if field.startswith("expressions."):
            titles[field.split(".")[1]] = value
        else:
            merged[field] = value
    if titles and isinstance(merged.get("expressions"), list):
        merged["expressions"] = [
            {**row, "title": titles[row["language"]]}
            if isinstance(row, dict) and row.get("language") in titles
            else row
            for row in merged["expressions"]
        ]
    return merged


def _read_existing_component_details(engine: Engine) -> dict[str, dict]:
    if "component_detail_revision" not in inspect(engine).get_table_names():
        return {}
    sub = (
        select(
            component_detail_revision.c.act_id,
            func.max(component_detail_revision.c.revision).label("rev"),
        )
        .group_by(component_detail_revision.c.act_id)
        .subquery()
    )
    query = select(component_detail_revision).join(
        sub,
        (component_detail_revision.c.act_id == sub.c.act_id)
        & (component_detail_revision.c.revision == sub.c.rev),
    )
    with engine.connect() as db:
        return {row.act_id: dict(row._mapping) for row in db.execute(query)}


def _read_detail_history(engine: Engine, work_id: str) -> list[dict]:
    query = (
        select(detail_revision)
        .where(detail_revision.c.act_id == work_id)
        .order_by(detail_revision.c.revision.desc())
    )
    with engine.connect() as db:
        return [dict(row._mapping) for row in db.execute(query)]


def analyze_migration(
    engine_or_store: Engine | Store,
    docs: list[dict] | None = None,
) -> dict:
    """Strictly read-only inspection of DB and manifests (never creates tables or mutates rows)."""
    engine = engine_or_store.engine if isinstance(engine_or_store, Store) else engine_or_store
    docs = docs or []
    by_id = {d["id"]: d for d in docs}
    existing_comp = _read_existing_component_details(engine)

    # 1. Backfill candidates (-annex-* and multi-opinion components) + verify 0 hash drift on approved docs.
    backfill_candidates: list[dict] = []
    for doc in docs:
        defaults = content.component_defaults(doc)
        if defaults["component_role"] != "main":
            backfill_candidates.append(
                {
                    "act_id": doc["id"],
                    "work": doc.get("work") or doc["id"],
                    "component_role": defaults["component_role"],
                    "component_key": defaults["component_key"],
                    "component_order": defaults["component_order"],
                    "component_title": defaults["component_title"],
                    "component_pages": defaults["component_pages"],
                    "official_copy_url": defaults["official_copy_url"],
                    "already_saved": doc["id"] in existing_comp,
                }
            )

    # Verify zero hash drift for every currently approved document.
    hash_drift: list[dict] = []
    tables = set(inspect(engine).get_table_names())
    latest_approvals: dict[str, dict] = {}
    if "approval" in tables:
        with engine.connect() as db:
            rows = db.execute(select(approval).order_by(approval.c.act_id, approval.c.revision.desc())).all()
        for row in rows:
            if row.act_id not in latest_approvals:
                latest_approvals[row.act_id] = dict(row._mapping)

    if "detail_revision" in tables:
        for act_id, head in latest_approvals.items():
            if head["decision"] != "approved" or not head.get("details_sha256"):
                continue
            doc = by_id.get(act_id) or {"id": act_id}
            work_id = doc.get("work") or act_id
            hist = _read_detail_history(engine, work_id)
            if not hist:
                continue
            rec = hist[0]
            legacy_sha = content.details_sha256(rec, None)
            comp_rec = existing_comp.get(act_id)
            new_sha = content.details_sha256(rec, comp_rec)
            if legacy_sha == head["details_sha256"] and new_sha != legacy_sha:
                hash_drift.append({"act_id": act_id, "legacy_sha": legacy_sha, "new_sha": new_sha})

    # 2. Work identity fields an annex's Details page overwrote (titles, numbers, language titles, pages).
    restoration_plan: list[dict] = []
    annex_pages = _component_pages(docs)
    if "detail_revision" in tables:
        with engine.connect() as db:
            work_ids = sorted(
                {row[0] for row in db.execute(select(detail_revision.c.act_id).distinct()).all()}
            )
        for work_id in work_ids:
            history = _read_detail_history(engine, work_id)
            if not history:
                continue
            plan = _work_plan(history, annex_pages.get(work_id, set()), work_id)
            if not (plan["restore"] or plan["corrected_since"] or plan["manual"]):
                continue
            latest = history[0]
            det = latest.get("details") or {}
            new_details = restored_details(det, plan["restore"])
            # Approvals that bind the work's Details as they stand now go stale when it is restored,
            # and what is public of those documents then stays as it was until they are approved again.
            stale = []
            for act_id, head in latest_approvals.items():
                doc = by_id.get(act_id) or {"id": act_id}
                if (doc.get("work") or act_id) != work_id or head["decision"] != "approved":
                    continue
                comp = existing_comp.get(act_id)
                if plan["restore"] and head.get("details_sha256") == content.details_sha256(latest, comp):
                    if (
                        content.details_sha256({**latest, "details": new_details}, comp)
                        != head["details_sha256"]
                    ):
                        stale.append(act_id)
            restoration_plan.append(
                {
                    "work_id": work_id,
                    "in_known_14": work_id in KNOWN_OVERWRITTEN_RW_WORKS,
                    "left_for_reviewers_by_owner": work_id in LEFT_FOR_REVIEWERS,
                    "current_revision": latest["revision"],
                    "overwritten_in_revisions": plan["overwritten_in"],
                    "overwritten_fields": sorted(
                        [*plan["restore"], *plan["corrected_since"], *plan["manual"]]
                    ),
                    "restore": {
                        f: {"now": _identity_values(det).get(f), "back_to": v}
                        for f, v in plan["restore"].items()
                    },
                    "corrected_since": plan["corrected_since"],
                    "left_for_a_person": plan["manual"],
                    "restore_from_revision": (plan["overwritten_in"][0] - 1)
                    if plan["overwritten_in"]
                    else None,
                    "restored_title": new_details.get("identity.title"),
                    "restored_pages": new_details.get("publication.pages"),
                    "approvals_made_stale": sorted(stale),
                }
            )

    nicn_duplicates = find_duplicate_nicn_docs(docs)

    return {
        "backfill_candidates_count": len(backfill_candidates),
        "backfill_candidates": backfill_candidates,
        "approved_hash_drift_count": len(hash_drift),
        "approved_hash_drift": hash_drift,
        "overwritten_works_count": len(restoration_plan),
        "overwritten_works": restoration_plan,
        "known_14_works_tracked": list(KNOWN_OVERWRITTEN_RW_WORKS),
        "nicn_duplicates_count": len(nicn_duplicates),
        "nicn_duplicates": nicn_duplicates,
    }


def apply_migration(store: Store, report: dict, *, actor: str, docs: list[dict] | None = None) -> dict:
    """Set back only the fields an annex overwrote and that still hold the overwritten value, each
    work planned again from its history at the moment of writing; every later edit (status research,
    relations, a corrected title or pages) is kept. A save made since the report raises Conflict."""
    annex_pages = _component_pages(docs or [])
    restored = []
    for item in report["overwritten_works"]:
        work_id = item["work_id"]
        history = store.detail_history(work_id)
        if history[0]["revision"] != item["current_revision"]:
            raise Conflict(
                f"{work_id}'s details are at revision {history[0]['revision']}, not the report's "
                f"{item['current_revision']}: run the dry run again and have it read before applying"
            )
        plan = _work_plan(history, annex_pages.get(work_id, set()), work_id)
        if not plan["restore"]:
            continue
        latest = history[0]
        new_rev = store.save_details(
            work_id,
            item["current_revision"],
            actor,
            details=restored_details(latest["details"], plan["restore"]),
            absent=latest["absent"],
            status=latest["status"],
            comment=(
                "Restored the work's "
                + ", ".join(sorted(plan["restore"]))
                + f" from before revision {', '.join(map(str, plan['overwritten_in']))}, where an annex's"
                " Details page overwrote them; later edits are kept."
            ),
        )
        restored.append({"work_id": work_id, "new_revision": new_rev, "fields": sorted(plan["restore"])})
    return {"restored_works": restored}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Two-Level Work vs. Component migration & repair tool.")
    parser.add_argument(
        "--db-url",
        default=os.environ.get("ALVARY_REVIEW_DATABASE_URL", "sqlite:///private-staging/workbench.db"),
        help="Workbench SQLAlchemy database URL (default: ALVARY_REVIEW_DATABASE_URL or sqlite:///private-staging/workbench.db).",
    )
    parser.add_argument(
        "--collections-root",
        required=True,
        help="Directory holding the live collections' manifest.json files (for example a download of "
        "collections-2026-11-16-n/rw and collections-2026-11-06/ng); old local manifests miss annexes.",
    )
    parser.add_argument(
        "--actor",
        help="The email the restoring saves are recorded under (required with --apply): the person "
        "who approved running it.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply surgical restorations to the database (default is strictly read-only --dry-run).",
    )
    args = parser.parse_args(argv)
    if args.apply and not args.actor:
        parser.error("--apply needs --actor, the email the restoring saves are recorded under")

    # Strictly read-only engine for --dry-run (never calls connect()/create_all()).
    engine = create_engine(args.db_url, future=True)
    docs = _load_manifest_docs(Path(args.collections_root))
    report = analyze_migration(engine, docs)
    # The URL is printed without its password: the output goes to logs (Cloud Logging, for a job).
    shown_url = make_url(args.db_url).render_as_string(hide_password=True)
    output: dict = {"mode": "apply" if args.apply else "dry-run", "db_url": shown_url, **report}
    if args.apply:
        store = Store(connect(args.db_url))
        output["applied"] = apply_migration(store, report, actor=args.actor, docs=docs)
    print(json.dumps(output, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
