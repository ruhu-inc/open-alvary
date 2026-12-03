"""Dry-run-first migration & repair tool for the Two-Level Work vs. Component architecture.

Strictly read-only in `--dry-run` mode: never runs `create_all`, never creates tables, and never
mutates any database unless `--apply` is explicitly passed. Surgical restoration replaces ONLY
overwritten Work identity/page/expression-title fields while preserving all later status research.

Usage:
    python -m operations.migrate_components --db-url sqlite:///private-staging/workbench.db
    python -m operations.migrate_components --db-url "$ALVARY_REVIEW_DATABASE_URL" --apply
"""

from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path

from sqlalchemy import create_engine, func, inspect, select
from sqlalchemy.engine import Engine

from workbench import content
from workbench.store import Store, approval, component_detail_revision, connect, detail_revision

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

_NICN_DUP_RE = re.compile(r"^(ng-nicn-.+-\d{4}-\d\d-\d\d)-r(\d+)$")
_IDENTITY_FIELDS = ("identity.title", "identity.full_title", "identity.number.printed", "publication.pages")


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
    """Return every Work identity field overwritten with an Annex / Annexe / Umugereka prefix."""
    found: list[str] = []
    for key in ("identity.title", "identity.full_title", "identity.number.printed"):
        if content.is_annex_title_prefix(details.get(key)):
            found.append(key)
    for row in details.get("expressions") or []:
        if isinstance(row, dict) and content.is_annex_title_prefix(row.get("title")):
            found.append(f"expressions.{row.get('language') or '?'}.title")
    return found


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

    # 2. Detect overwritten Level 1 Work identity fields (Short title, Full title, Number, expressions[].title).
    restoration_plan: list[dict] = []
    if "detail_revision" in tables:
        with engine.connect() as db:
            work_ids = sorted(
                {row[0] for row in db.execute(select(detail_revision.c.act_id).distinct()).all()}
            )
        for work_id in work_ids:
            history = _read_detail_history(engine, work_id)
            if not history:
                continue
            latest = history[0]
            det = latest.get("details") or {}
            bad_fields = _overwritten_fields(det)
            if not bad_fields:
                continue
            clean_prior = next(
                (rev for rev in history[1:] if not _overwritten_fields(rev.get("details") or {})),
                None,
            )
            restoration_plan.append(
                {
                    "work_id": work_id,
                    "in_known_14": work_id in KNOWN_OVERWRITTEN_RW_WORKS,
                    "current_revision": latest["revision"],
                    "overwritten_fields": bad_fields,
                    "overwritten_title": det.get("identity.title") or "",
                    "overwritten_full_title": det.get("identity.full_title") or "",
                    "overwritten_pages": det.get("publication.pages") or "",
                    "restore_from_revision": clean_prior["revision"] if clean_prior else None,
                    "restored_title": (clean_prior["details"].get("identity.title") if clean_prior else None),
                    "restored_pages": (
                        clean_prior["details"].get("publication.pages") if clean_prior else None
                    ),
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


def apply_migration(store: Store, report: dict, *, actor: str = "migration-cli") -> dict:
    """Surgically restore ONLY overwritten identity/page/expression-title fields from clean prior
    revisions while preserving all later edits (such as status.legal, status.as_of, relations)."""
    restored = []
    for item in report["overwritten_works"]:
        work_id = item["work_id"]
        prior_rev = item["restore_from_revision"]
        if not prior_rev:
            continue
        history = store.detail_history(work_id)
        latest = history[0]
        clean = next(r for r in history if r["revision"] == prior_rev)
        merged_details = dict(latest["details"])
        clean_details = clean["details"]
        # Restore only identity/page fields; preserve all later status research & relations!
        for field in _IDENTITY_FIELDS:
            if field in clean_details:
                merged_details[field] = clean_details[field]
        if isinstance(merged_details.get("expressions"), list) and isinstance(
            clean_details.get("expressions"), list
        ):
            clean_by_lang = {
                row.get("language"): row.get("title")
                for row in clean_details["expressions"]
                if isinstance(row, dict) and row.get("language") and row.get("title")
            }
            merged_details["expressions"] = [
                (
                    {**row, "title": clean_by_lang[row["language"]]}
                    if isinstance(row, dict)
                    and row.get("language") in clean_by_lang
                    and content.is_annex_title_prefix(row.get("title"))
                    else row
                )
                for row in merged_details["expressions"]
            ]
        new_rev = store.save_details(
            work_id,
            latest["revision"],
            actor,
            details=merged_details,
            absent=latest["absent"],
            status=latest["status"],
            comment=(
                f"Surgically restored Main Law Work identity/pages from revision {prior_rev} "
                "(reversing Annex overwrite while preserving later status research)."
            ),
        )
        restored.append({"work_id": work_id, "new_revision": new_rev, "from_revision": prior_rev})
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
        default="private-staging",
        help="Directory to scan for manifest.json files (default: private-staging).",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply surgical restorations to the database (default is strictly read-only --dry-run).",
    )
    args = parser.parse_args(argv)

    # Strictly read-only engine for --dry-run (never calls connect()/create_all()).
    engine = create_engine(args.db_url, future=True)
    docs = _load_manifest_docs(Path(args.collections_root))
    report = analyze_migration(engine, docs)
    output: dict = {"mode": "apply" if args.apply else "dry-run", "db_url": args.db_url, **report}
    if args.apply:
        store = Store(connect(args.db_url))
        output["applied"] = apply_migration(store, report)
    print(json.dumps(output, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
