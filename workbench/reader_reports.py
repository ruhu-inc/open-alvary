"""The workbench's Reader reports section (owner, 2026-12-05): what readers of the public website pointed at
on a record (api.reports), for reviewers and admins to check against the official copy and close.

Reports live beside the traffic counts in the accounts schema and are read through the Access section's
limited connection, which never sees the day's network code; without that connection the section is off.
A report is grouped with the others on the same spot (the same words, part or whole record, and reason).
The section finds the page of the review document where a report's words are, and says when they are no
longer in the reviewed text (likely fixed already). Closing a spot marks its reports fixed, nothing wrong
or spam, with who closed them; nothing public changes because of a report. "Fixed" is a statement about what
readers have, so it needs a destination: the document in the reported language, whose present approval is the
one the public site itself answers with now, at a part that is there. Where that leaves more than one text it
may be, or a report that came after the approval, the person closing it chooses the text. The audit trail keeps
which it was, and whether it was chosen.
"""

from collections import Counter
from datetime import UTC, datetime

from fastapi import FastAPI, HTTPException, Request
from sqlalchemy import text

from accounts.access_admin import AccessAdmin
from api.reports import page_anchor
from workbench import auth, content, outcome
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


# What a reader said of the whole record that is said of its text: only a text answers it (R08, F11).
OF_THE_TEXT = frozenset({"text_missing", "different_law"})


def spot_of(row: dict) -> tuple:
    names = ("scope", "text_id", "language", "anchor", "quote")
    return (*(row[name] or "" for name in names), row["reason"])


def _primary(language: str | None) -> str:
    return (language or "").split("-")[0].casefold()


def opens_at(anchor: str | None, sent: list[dict]) -> str | None:
    """The part of the text readers now have that a report's place opens: itself, else the nearest part
    around it that is still there. None is the whole text."""
    there = set()
    for answer in sent:
        named: Counter = Counter()
        for node in answer.get("nodes") or []:
            name = page_anchor(node)
            named[name] += 1  # the second part of one name is "…-2" on the page
            there.add(name if named[name] == 1 else f"{name}-{named[name]}")
    while anchor and anchor not in there:
        anchor = anchor.rpartition("-")[0]
    return anchor or None


def answered_by(spot: dict, sent: list[dict]) -> tuple[list[dict], str]:
    """The texts readers now have that may be the corrected one, and why it is not known to be one of them.
    One text and no reason: it is that one. ``sent`` is every text the site sends of the work, whatever its
    document waits for (D09), each with the approval it is of (``approval``), whether that is the document's
    present one and nothing waits (``current``), when that was signed (``signed``) and when the words it has were
    first approved (``words_since``).

    It is the very text reported where that is still sent (KT-AP-01), signed since the report (APP-01); else
    the one that took its place in the language reported (R07, F12). Where only a person can tell which text
    has the correction, they choose it (V18, APP-02, APP-03)."""
    same = [a for a in sent if a["text"].get("id") == spot["text_id"]] if spot["text_id"] else []
    if not same and any(spot["text_id"] == one["id"] for a in sent for one in a["texts"]):
        return (
            [],
            "Readers are still sent the text it was reported on, and no document here is where it is from.",
        )
    said = _primary(spot["language"]) or _primary(same[0]["text"].get("language") if same else None)
    if same:
        now = [a for a in same if a["current"]]
        if not now:
            return [], (
                f"Readers are still sent the text it was reported on, from approval {same[0]['approval']}."
            )
        if spot["received_at"] >= now[0]["signed"]:
            return [], (
                f"The report came after approval {now[0]['approval']}, on the very text it approved: nothing in it "
                "has changed since."
            )
        if spot["received_at"] >= now[0]["words_since"]:
            return now, (
                f"Approval {now[0]['approval']} was signed since, on the very words readers had. Choose it if what "
                "was wrong was not in the words."
            )
        return now, ""
    found = [a for a in sent if not said or _primary(a["text"].get("language")) == said]
    if not found:
        return [], (
            f"This was reported on the {said.upper()} text, and readers are sent none in that language: "
            "nothing shows that they have the correction."
        )
    now = [a for a in found if a["current"]]
    if not now:
        return (
            [],
            f"Readers are still sent a text from before the correction, of approval {found[0]['approval']}.",
        )
    if spot["text_id"] and not said:
        return now, (
            "The text it was reported on is no longer sent, and the report does not say its language. "
            "Choose the text that has the correction."
        )
    if len(now) > 1:
        return (
            now,
            f"Readers are sent {len(now)} texts it may be about. Choose the one that has the correction.",
        )
    if not spot["text_id"] and len(found) > 1:
        return now, (
            "Readers are also sent a text from before the last approval, and the report does not say which it "
            "is about. Choose this one if the other needs no correction."
        )
    if not spot["text_id"] and spot["received_at"] >= now[0]["signed"]:
        return now, (
            f"The report came after approval {now[0]['approval']} was signed. Choose the text if readers were "
            "sent it only since."
        )
    return now, ""


def install(app: FastAPI, store: Store, library, admin: AccessAdmin | None, review) -> None:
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
                    "text_id": row["text_id"],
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

    def standing(source_id: str, document: dict, part: str) -> dict:
        """What readers have of one document: the texts the site sends of it, and in ``words`` why nothing
        shows that they have it as it is now approved. ``unsure``: the site could not say what it sends."""
        approvals = store.approvals(document["id"])
        head = approvals[0] if approvals else {}
        status = store.publication_statuses().get(document["id"])
        public = outcome.public(status)
        out = {"document": document, "head": head.get("revision"), "signed": head.get("created_at")}
        out |= {"sent": [], "words": None, "unsure": None}
        if not review.approved(document):
            waits = outcome.approval(head or None, False, False)["words"]
            out["words"] = f"{waits}. Readers do not have the correction yet."
        elif public[part] != head["revision"]:
            out["words"] = f"Approval {head['revision']} is not public yet. Public now: {public['words']}."
        # A document that waits may still have a text that readers are sent (D09).
        if out["words"] and not (
            public["text"] and ((status or {}).get("publication_evidence") or {}).get("versions")
        ):
            return out
        texts = {row["revision"]: row["text_sha256"] for row in approvals if row["text_sha256"]}
        sent: list[dict] = []
        now = outcome.served(source_id, status, texts, sent=sent)
        # Only the public site can say what readers have now: what an earlier run left is no proof (C19).
        if now["state"] not in ("served", "details", "gone"):
            out["unsure"] = f"{now['words']}. {now.get('why', '')}".strip()
        if now["state"] != "served" and not (part == "record" and now["state"] == "details"):
            out["words"] = out["words"] or f"{now['words']}. {now.get('why', '')}".strip()
        for answer in sent:
            digest = texts[answer["approval"]]
            same_words = [row["created_at"] for row in approvals if row["text_sha256"] == digest]
            out["sent"].append(
                answer
                | {
                    "document": document["id"],
                    "current": not out["words"] and answer["approval"] == out["head"],
                    "signed": out["signed"],
                    "words_since": min(same_words),
                }
            )
        return out

    def destination(source_id: str, spot: dict, first: str | None) -> dict:
        """Whether readers have the correction, which is what "fixed" says of a spot: the text and the approval
        it is (``text``, ``approval``), or the ones a person may choose from (``choices``). ``first`` is the
        document the words were found in."""
        documents = sorted(documents_of(source_id), key=lambda d: d["id"] != first)
        if not documents:
            return {"verified": False, "words": "No review document is published as this record."}
        # Words are fixed by a public text; the title, status and other details by a public record.
        part = "record" if spot["scope"] == "record" and spot["reason"] not in OF_THE_TEXT else "text"
        said = _primary(spot["language"])
        there = [standing(source_id, document, part) for document in documents]
        ready = [one for one in there if not one["words"]]

        def shown(answer: dict) -> dict:
            at = opens_at(spot["anchor"], [answer])
            moved = "" if at == (spot["anchor"] or None) else (
                " The part reported is no longer in it, so the link opens "
                + ("the part around it." if at else "the whole text.")
            )  # fmt: skip
            return {
                "document": answer["document"],
                "approval": answer["approval"],
                "text": answer["text"]["id"],
                "language": answer["text"]["language"],
                "words": f"Approval {answer['approval']} is public, confirmed by the public site.{moved}",
                "href": outcome.address(source_id, at, answer["text"]),
            }

        if part == "record" and ready:
            one = ready[0]
            out = {
                "document": one["document"]["id"],
                "approval": one["head"],
                "text": one["document"]["id"],
                "language": None,
                "href": outcome.address(source_id),
            }
            if spot["received_at"] >= one["signed"]:
                why = (
                    f"The report came after approval {one['head']} was signed. Confirm it if readers were sent "
                    "the corrected details only since."
                )
                choice = out | {"words": "The details as they are now"}
                return {"verified": False, "document": out["document"], "words": why, "choices": [choice]}
            words = f"Approval {one['head']} is public, confirmed by the public site."
            return out | {"verified": True, "words": words}
        unsure = next((one for one in there if one["unsure"]), None)
        if part == "text" and ready and unsure:  # what it was reported on may be the one that did not answer
            words = (
                f"{unsure['unsure']} Until every text of this record is checked, nothing shows it is fixed."
            )
            return {"verified": False, "document": unsure["document"]["id"], "words": words}
        found, why = answered_by(spot, [a for one in there for a in one["sent"]]) if ready else ([], "")
        if found and not why:
            return shown(found[0]) | {"verified": True}
        if found:
            return {"verified": False, "words": why, "choices": [shown(answer) for answer in found]}
        # The document in the language reported says best what it waits for.
        own = [one for one in there if not said or _primary(one["document"].get("language")) in ("", said)]
        waits = next((one for one in own if one["words"]), None)
        if waits is None and ready:
            return {"verified": False, "document": (own or ready)[0]["document"]["id"], "words": why}
        waits = waits or there[0]
        words = waits["words"]
        if not own:
            others = ", ".join(sorted({_primary(d.get("language")).upper() for d in documents}))
            words = (
                f"This was reported on the {said.upper()} text, and only {others} is here: nothing shows that "
                "readers have the correction in that language."
            )
        out = {"verified": False, "document": waits["document"]["id"], "approval": waits["head"]}
        return out | {"words": words}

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
            dated = spot | {"received_at": datetime.fromisoformat(spot["last"])}
            spot["destination"] = destination(source_id, dated, spot["where"]["document"])
            if not spot["quote"]:  # no words to find it by: the document whose text answers it
                spot["where"]["document"] = spot["destination"].get("document") or spot["where"]["document"]
        return record

    @app.post("/api/reader-reports/close")
    def close(request: Request, body: dict):
        who = operator(request, write=True)
        ids, state, chosen, of = (body.get(name) for name in ("ids", "state", "text", "approval"))
        if state not in CLOSED:
            raise HTTPException(422, "state must be fixed, nothing_wrong or spam")
        if not isinstance(ids, list) or not 1 <= len(ids) <= 1000 or not all(isinstance(i, int) for i in ids):
            raise HTTPException(422, "ids must list the reports to close")
        if chosen is not None and (not isinstance(chosen, str) or type(of) is not int):
            raise HTTPException(422, "text and approval must name the text that has the correction")
        # What the page showed: the reports, and the texts it gave to choose from (none: one, and no choice).
        offered = body.get("offered", [])
        if state == "fixed" and not (
            isinstance(offered, list)
            and all(
                isinstance(o, list) and len(o) == 2 and isinstance(o[0], str) and type(o[1]) is int
                for o in offered
            )
        ):
            raise HTTPException(422, "offered must list the texts the page gave to choose from")
        went, asked = None, False
        if state == "fixed":
            named = [row for row in open_rows() if row["id"] in set(ids)]
            if len({(row["source_id"], spot_of(row)) for row in named}) > 1:
                raise HTTPException(422, "Close one place at a time as fixed.")
            if named:
                spot = named[0] | {"received_at": max(row["received_at"] for row in named)}
                where = locate(spot, documents_of(spot["source_id"]))
                now = destination(spot["source_id"], spot, where["document"])
                asked = bool(now.get("choices"))
                may_be = [now] if now["verified"] else now.get("choices") or []
                choices = sorted([one["text"], one["approval"]] for one in now.get("choices") or [])
                # Only the very text and approval the person was shown, never the one that is left (D08).
                went = next((one for one in may_be if (one["text"], one["approval"]) == (chosen, of)), None)
                if went is None or choices != sorted(offered):  # another question than they were asked (E09)
                    changed = may_be and (chosen is not None or now["verified"])
                    why = "What readers have changed while this page was open. Look again, then close it."
                    raise HTTPException(409, f"Not closed as fixed. {why if changed else now['words']}")
        with admin.accounts.engine.begin() as connection:
            shut = connection.scalars(
                text(
                    f"UPDATE {table(connection)} SET state = :state, closed_by = :who, closed_at = :at"
                    " WHERE id = ANY(:ids) AND state = 'open' RETURNING id"
                ),
                {"state": state, "who": who["email"], "at": datetime.now(UTC), "ids": ids},
            ).all()
            if state == "fixed" and shut and len(shut) != len(set(ids)):
                # Another person closed some of them since: nothing here closes, and nothing is recorded (E10).
                raise HTTPException(
                    409, "Not closed as fixed. Some of these reports are closed already. Look again."
                )
            if shut:
                # Written before the closing stands: where it cannot be, the reports stay open (D11).
                store.audit(
                    who["email"],
                    "reader_reports_closed",
                    (went or {}).get("document"),
                    None,
                    {
                        "ids": sorted(shut),
                        "state": state,
                        "text": (went or {}).get("text"),
                        "approval": (went or {}).get("approval"),
                        "chosen": asked,
                        "destination": (went or {}).get("href"),
                    },
                )
        return {"closed": len(shut)}
