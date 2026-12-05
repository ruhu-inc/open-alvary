"""The workbench's Reader reports section (owner, 2026-12-05): what readers of the public website pointed at
on a record (api.reports), for reviewers and admins to check against the official copy and close.

Reports live beside the traffic counts in the accounts schema and are read through the Access section's
limited connection, which never sees the day's network code; without that connection the section is off.
A report is grouped with the others on the same spot (the same words, part or whole record, and reason).
The section finds the page of the review document where a report's words are, and says when they are no
longer in the reviewed text (likely fixed already). Closing a spot marks its reports fixed, nothing wrong
or spam, with who closed them; nothing public changes because of a report.
"""

from datetime import UTC, datetime

from fastapi import FastAPI, HTTPException, Request
from sqlalchemy import text

from accounts.access_admin import AccessAdmin
from workbench import auth, content
from workbench.privileged import refuse
from workbench.store import Store

ROLES = frozenset({"reviewer", "admin"})
CLOSED = frozenset({"fixed", "nothing_wrong", "spam"})
RECORD_LIMIT = 200
REASONS = {
    "text_missing": "The text is missing",
    "different_law": "The text is for a different law",
    "status_wrong": "Dates or legal status are wrong",
    "details_wrong": "The title or other details are wrong",
    "words_wrong": "Words or numbers are wrong",
    "missing_here": "Something is missing here",
    "layout_broken": "The layout is broken here",
}


def words(value: str) -> str:
    return " ".join(value.split()).casefold()


def may_see(operator: dict) -> bool:
    return bool(set(operator["roles"]) & ROLES)


def spot_of(row: dict) -> tuple:
    return (row["scope"], row["language"] or "", row["anchor"] or "", row["quote"] or "", row["reason"])


def install(app: FastAPI, store: Store, library, admin: AccessAdmin | None) -> None:
    def operator(request: Request, *, write: bool = False) -> dict:
        if admin is None:
            refuse(404, "reader_reports_off", "Reader reports are not set up on this workbench.")
        found = auth.current(request, store, write=write)
        if not may_see(found["operator"]):
            raise HTTPException(403, "This needs the reviewer or admin role")
        return found

    def table(connection) -> str:
        return admin.accounts.namespace.qualified(connection, "accounts", "reader_report")

    def open_rows(source_id: str | None = None) -> list[dict]:
        with admin.accounts.engine.connect() as connection:
            where = "state = 'open'" + (" AND source_id = :s" if source_id else "")
            return [
                dict(row)
                for row in connection.execute(
                    text(
                        "SELECT id, received_at, source_id, text_id, language, scope, anchor, quote, reason,"
                        f" changed_by, nth_on_record FROM {table(connection)} WHERE {where}"
                        " ORDER BY received_at"
                    ),
                    {"s": source_id},
                ).mappings()
            ]

    def documents_of(source_id: str) -> list[dict]:
        """The review documents published as this record: those of the work, the main text first."""
        found = [d for d in library.documents() if (d.get("work") or d["id"]) == source_id]
        return sorted(found, key=lambda d: (d.get("component_role") not in (None, "main"), d["id"]))

    def title_of(source_id: str, documents: list[dict]) -> str:
        return documents[0].get("title") or source_id if documents else source_id

    def spots(rows: list[dict]) -> list[dict]:
        grouped: dict[tuple, dict] = {}
        for row in rows:
            spot = grouped.setdefault(
                spot_of(row),
                {
                    "scope": row["scope"],
                    "language": row["language"],
                    "anchor": row["anchor"],
                    "quote": row["quote"],
                    "reason": row["reason"],
                    "reason_label": REASONS.get(row["reason"], row["reason"]),
                    "ids": [],
                    "reports": 0,
                    "networks": 0,
                    "changed_by": [],
                    "last": None,
                },
            )
            spot["ids"].append(row["id"])
            spot["reports"] += 1
            spot["networks"] += row["nth_on_record"] == 1
            if row["changed_by"] and row["changed_by"] not in spot["changed_by"]:
                spot["changed_by"].append(row["changed_by"])
            spot["last"] = row["received_at"].isoformat()
        return sorted(grouped.values(), key=lambda s: (-s["networks"], -s["reports"], s["last"] or ""))

    def summary(source_id: str, rows: list[dict]) -> dict:
        documents = documents_of(source_id)
        return {
            "source_id": source_id,
            "title": title_of(source_id, documents),
            "reports": len(rows),
            "networks": sum(row["nth_on_record"] == 1 for row in rows),
            "burst": any(row["nth_on_record"] >= 5 for row in rows),
            "last": max(row["received_at"] for row in rows).isoformat(),
            "spots": spots(rows),
            "documents": [d["id"] for d in documents],
        }

    def locate(spot: dict, documents: list[dict]) -> dict:
        """Where a spot is in the review documents: the document and page holding its words, and whether
        they are still there. A spot with no words opens the document of its language."""
        same_language = [
            d for d in documents if not spot["language"] or d.get("language") == spot["language"]
        ]
        candidates = same_language or documents
        if not spot["quote"]:
            return {"document": candidates[0]["id"] if candidates else None, "page": None, "found": None}
        wanted = words(spot["quote"])
        for document in candidates:
            try:
                pages = content.final_pages(
                    library.reading(document["id"]), store.latest_pages(document["id"])
                )
            except KeyError:
                continue
            for page in pages:
                if wanted in words(content.plain_text([page])):
                    return {"document": document["id"], "page": page["page"], "found": True}
        return {"document": candidates[0]["id"] if candidates else None, "page": None, "found": False}

    @app.get("/api/reader-reports")
    def listed(request: Request):
        operator(request)
        by_source: dict[str, list[dict]] = {}
        for row in open_rows():
            by_source.setdefault(row["source_id"], []).append(row)
        records = [summary(source_id, rows) for source_id, rows in by_source.items()]
        records.sort(key=lambda r: (-r["networks"], -r["reports"], r["last"]))
        return {"records": records[:RECORD_LIMIT], "more": max(0, len(records) - RECORD_LIMIT)}

    @app.get("/api/reader-reports/counts")
    def counts(request: Request):
        """Open reports by review document, for the badge on the Documents list."""
        operator(request)
        by_source: dict[str, int] = {}
        for row in open_rows():
            by_source[row["source_id"]] = by_source.get(row["source_id"], 0) + 1
        found = {}
        for document in library.documents():
            work = document.get("work") or document["id"]
            if work in by_source:
                found[document["id"]] = by_source[work]
        return {"documents": found}

    @app.get("/api/reader-reports/{source_id}")
    def one(request: Request, source_id: str):
        operator(request)
        rows = open_rows(source_id)
        if not rows:
            raise HTTPException(404, "No open reports on this record")
        record = summary(source_id, rows)
        documents = documents_of(source_id)
        for spot in record["spots"]:
            spot["where"] = locate(spot, documents)
        return record

    @app.post("/api/reader-reports/close")
    def close(request: Request, body: dict):
        who = operator(request, write=True)
        ids, state = body.get("ids"), body.get("state")
        if state not in CLOSED:
            raise HTTPException(422, "state must be fixed, nothing_wrong or spam")
        if not isinstance(ids, list) or not 1 <= len(ids) <= 1000 or not all(isinstance(i, int) for i in ids):
            raise HTTPException(422, "ids must list the reports to close")
        with admin.accounts.engine.begin() as connection:
            closed = connection.execute(
                text(
                    f"UPDATE {table(connection)} SET state = :state, closed_by = :who, closed_at = :at"
                    " WHERE id = ANY(:ids) AND state = 'open'"
                ),
                {"state": state, "who": who["email"], "at": datetime.now(UTC), "ids": ids},
            ).rowcount
        return {"closed": closed}
