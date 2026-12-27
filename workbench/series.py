"""The series register, and each record's appearances in a series (M11b-02, stage 2).

A series is a gazette, journal or law report as a publication with an identity of its own. An appearance
says that a record was printed in one. Both are legal facts, so both are kept as legal status is: outside
the Details, a revision written once and one decision on that exact revision by another account
(docs/architecture/series-register-design-draft-3.md with 3.1; owner, D5 and D10, 2026-12-25).

- Anyone with the reviewer role proposes, agents included.
- A series is decided by an approver, never an agent and never the author of that revision.
- A tied appearance (the record's own Details publication, of which it copies nothing) is decided by
  another reviewer or approver. An extra one (a republication, with printed facts and perhaps a link of its
  own), any withdrawal, and a historic mark on an appearance with no printed date are decided by an approver.
- A decision is on the latest revision only and confirms it as written; what is in force is the latest
  revision checked, unless a later one was withdrawn. Rejecting a later proposal leaves it in force.

Linking needs no claim on the document and touches no Details, so no approval goes out of date. Nothing
here is public: a publishing run copies what is in force (stage 3).
"""

import hashlib
import json
import re
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

from fastapi import Body, FastAPI, HTTPException, Request
from sqlalchemy import func, insert, select, text
from sqlalchemy.exc import IntegrityError

from schema.jurisdictions import registry as places
from workbench import auth
from workbench import status as legal_status
from workbench.store import (
    SERIES_KINDS,
    Conflict,
    appearance_outcome,
    now,
    occurrence_decision,
    occurrence_revision,
    publication_status,
    series_decision,
    series_name,
    series_relation,
    series_revision,
)
from workbench.store import _aware as aware

SERIES_ID = re.compile(r"[a-z]{2}(-[a-z0-9]{1,40})+")
LANGUAGE = re.compile(r"[a-z]{2,3}(-[a-z0-9]{2,8})*")
PLACE = re.compile(r"[a-z]{2}(-[a-z0-9]{1,12})?")
PARTIAL_DATE = re.compile(r"\d{4}(-\d{2}(-\d{2})?)?")
URL = re.compile(r"https?://\S{3,1990}")
RELATIONS = ("succeeded_by", "split_into", "merged_into")
FACTS = ("name", "number", "second_number", "volume", "part", "issue", "date", "pages", "notice", "url")
DETAILS = ("kind", "name", "number", "volume", "part", "issue", "date", "place", "pages", "notice", "url")
ISSUE = ("number", "volume", "part", "issue", "date")  # what tells one issue of a series from another
LOCK = 0x6F61736572696573  # "oaseries": one decision on the register at a time (cycles are checked whole)
JSON_BODY = Body(...)


class Refused(Exception):
    """A rule of the register refuses this: the HTTP status and the words for the reviewer."""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


def _text(value, limit: int, what: str, required: bool = False) -> str | None:
    value = " ".join(str(value or "").split())
    if not value:
        if required:
            raise Refused(422, f"{what} is needed")
        return None
    if len(value) > limit:
        raise Refused(422, f"{what} is longer than {limit} characters")
    return value


def _day(value, what: str) -> str | None:
    value = str(value or "").strip()
    if not value:
        return None
    if not PARTIAL_DATE.fullmatch(value):
        raise Refused(422, f"{what} is a year, a month (2019-04) or a day (2019-04-30)")
    return value


def _url(value, what: str) -> str | None:
    value = str(value or "").strip()
    if not value:
        return None
    if not URL.fullmatch(value):
        raise Refused(422, f"{what} is an http:// or https:// address")
    return value


def slug(name: str) -> str:
    return "-".join(re.findall(r"[a-z0-9]+", name.casefold()))[:80].strip("-")


def fingerprint(kind: str | None, name: str | None) -> str:
    """What a tied appearance's check binds of the Details: the publication's printed name and its kind."""
    return hashlib.sha256(
        json.dumps([kind or "", " ".join((name or "").casefold().split())]).encode()
    ).hexdigest()


def series_values(body: dict) -> tuple[dict, list[dict], list[dict]]:
    """A proposed series as its row, its names and its relations; Refused where it cannot be one."""
    jurisdiction = str(body.get("jurisdiction") or "").strip().lower()
    if not PLACE.fullmatch(jurisdiction) or jurisdiction not in places():
        raise Refused(422, "Choose the place the series belongs to")
    kind = body.get("kind")
    if kind not in SERIES_KINDS:
        raise Refused(
            422,
            "A series is a gazette, a gazette supplement, a journal officiel, a law report or a court record",
        )
    lifecycle = body.get("lifecycle") or "active"
    if lifecycle not in ("active", "ended"):
        raise Refused(422, "A series is active or ended")
    languages = [str(code).strip().lower() for code in body.get("languages") or [] if str(code).strip()]
    if not languages or len(set(languages)) != len(languages) or any(len(code) > 16 for code in languages):
        raise Refused(422, "Give the languages the series is printed in, each once")
    if any(not LANGUAGE.fullmatch(code) for code in languages):
        raise Refused(422, "A language is given by its code, such as en, fr or rw")
    names = []
    for given in body.get("names") or []:
        role = given.get("role") or "current"
        language = str(given.get("language") or "").strip().lower()
        if role not in ("current", "former") or not LANGUAGE.fullmatch(language) or len(language) > 16:
            raise Refused(422, "Each name has a language and is current or former")
        names.append(
            {
                "position": len(names) + 1,
                "language": language,
                "name": _text(given.get("name"), 300, "A name", required=True),
                "role": role,
                "used_from": _day(given.get("used_from"), "The first year a name was used"),
                "used_to": _day(given.get("used_to"), "The last year a name was used"),
            }
        )
    current = [n["language"] for n in names if n["role"] == "current"]
    if len(set(current)) != len(current):
        raise Refused(422, "A series has one current name in a language")
    if languages[0] not in current:
        raise Refused(422, "Give the series' current name in its first language")
    relations, seen = [], set()
    for given in body.get("relations") or []:
        other, relation = str(given.get("other_series") or "").strip(), given.get("kind")
        if relation not in RELATIONS or not SERIES_ID.fullmatch(other) or (other, relation) in seen:
            raise Refused(
                422, "Each relation names another series once: succeeded by, split into or merged into"
            )
        seen.add((other, relation))
        relations.append(
            {
                "other_series": other,
                "kind": relation,
                "effective": _day(given.get("effective"), "The day a relation took effect"),
                "evidence_url": _url(given.get("evidence_url"), "A relation's evidence"),
            }
        )
    duplicate = str(body.get("duplicate_of") or "").strip() or None
    if duplicate and not SERIES_ID.fullmatch(duplicate):
        raise Refused(422, "Choose the series this one duplicates")
    values = {
        "jurisdiction": jurisdiction,
        "kind": kind,
        "publisher": _text(body.get("publisher"), 300, "The publisher"),
        "languages": languages,
        "lifecycle": lifecycle,
        "duplicate_of": duplicate,
        "evidence_url": _url(body.get("evidence_url"), "The evidence"),
        "numbering_note": _text(body.get("numbering_note"), 2000, "The note on numbering") or "",
        "reason": _text(body.get("reason"), 2000, "The reason") or "",
    }
    return values, names, relations


def _aware(row) -> dict:
    out = dict(row._mapping)
    for key in ("created_at", "decided_at"):
        if out.get(key) is not None:
            out[key] = aware(out[key]).isoformat()
    out.pop("id", None)
    return out


def _history(db, revisions, decisions, key, ids) -> dict[str, list[dict]]:
    """Each ID's revisions, newest first, each with its decision if it has one."""
    ids = list(dict.fromkeys(ids))
    out: dict[str, list[dict]] = {i: [] for i in ids}
    if not ids:
        return out
    for at in range(0, len(ids), 1000):  # a database takes only so many values in one question
        some = ids[at : at + 1000]
        decided = {
            (row._mapping[key], row.revision): _aware(row)
            for row in db.execute(select(decisions).where(decisions.c[key].in_(some)))
        }
        rows = db.execute(
            select(revisions).where(revisions.c[key].in_(some)).order_by(revisions.c.revision.desc())
        )
        for row in rows:
            entry = _aware(row)
            entry["decision"] = decided.get((entry[key], entry["revision"]))
            out[entry[key]].append(entry)
    return out


def in_force(history: list[dict]) -> dict | None:
    """The revision in force: the latest one checked, unless a later one was withdrawn."""
    for revision in history:
        decision = (revision["decision"] or {}).get("decision")
        if decision == "checked":
            return revision
        if decision == "withdrawn":
            return None
    return None


def state(history: list[dict]) -> str:
    """Where the latest revision stands: proposed, checked, rejected or withdrawn."""
    return ((history[0]["decision"] or {}).get("decision") or "proposed") if history else "none"


def series_histories(db, ids) -> dict[str, list[dict]]:
    out = _history(db, series_revision, series_decision, "series_id", ids)
    wanted = [i for i, revisions in out.items() if revisions]
    if not wanted:
        return out
    names: dict[tuple, list] = {}
    for row in db.execute(
        select(series_name).where(series_name.c.series_id.in_(wanted)).order_by(series_name.c.position)
    ):
        names.setdefault((row.series_id, row.revision), []).append(_aware(row))
    relations: dict[tuple, list] = {}
    for row in db.execute(select(series_relation).where(series_relation.c.series_id.in_(wanted))):
        relations.setdefault((row.series_id, row.revision), []).append(_aware(row))
    for series_id, revisions in out.items():
        for revision in revisions:
            revision["names"] = names.get((series_id, revision["revision"]), [])
            revision["relations"] = relations.get((series_id, revision["revision"]), [])
    return out


def shown_name(revision: dict) -> str:
    """The series' current name in its first language."""
    first = (revision["languages"] or [""])[0]
    current = [n for n in revision["names"] if n["role"] == "current"]
    return next((n["name"] for n in current if n["language"] == first), current[0]["name"] if current else "")


def summary(series_id: str, history: list[dict], used: int = 0) -> dict:
    effective = in_force(history)
    latest = history[0]
    return {
        "series_id": series_id,
        "name": shown_name(effective or latest),
        "names": [n["name"] for n in (effective or latest)["names"]],
        "jurisdiction": latest["jurisdiction"],
        "kind": (effective or latest)["kind"],
        "lifecycle": (effective or latest)["lifecycle"],
        "duplicate_of": (effective or latest)["duplicate_of"],
        "state": state(history),
        "in_force": effective["revision"] if effective else None,
        "latest": latest["revision"],
        "author": latest["author"],
        "appearances": used,
    }


def _all_series(db) -> dict[str, list[dict]]:
    ids = db.execute(select(series_revision.c.series_id).distinct()).scalars().all()
    return series_histories(db, ids)


def _used(db) -> dict[str, int]:
    """How many publications stand in each series now: by the latest revision of each."""
    latest = (
        select(
            occurrence_revision.c.occurrence_id, func.max(occurrence_revision.c.revision).label("revision")
        )
        .group_by(occurrence_revision.c.occurrence_id)
        .subquery()
    )
    return dict(
        db.execute(
            select(occurrence_revision.c.series_id, func.count())
            .join(
                latest,
                (latest.c.occurrence_id == occurrence_revision.c.occurrence_id)
                & (latest.c.revision == occurrence_revision.c.revision),
            )
            .group_by(occurrence_revision.c.series_id)
        ).all()
    )


def _lock(db) -> None:
    if db.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": LOCK})


def _loops(start: str, edges: dict[str, set[str]]) -> bool:
    """Whether following the relations and duplicates from a series comes back to it."""
    seen, todo = set(), list(edges.get(start, ()))
    while todo:
        at = todo.pop()
        if at == start:
            return True
        if at not in seen:
            seen.add(at)
            todo += edges.get(at, ())
    return False


def propose_series(store, who: dict, body: dict, series_id: str | None = None) -> dict:
    values, names, relations = series_values(body)
    with store.engine.begin() as db:
        _lock(db)
        if series_id is None:
            series_id = str(body.get("series_id") or "").strip().lower() or (
                f"{values['jurisdiction']}-{slug(next(n['name'] for n in names if n['role'] == 'current'))}"
            )
            if not SERIES_ID.fullmatch(series_id) or len(series_id) > 120:
                raise Refused(
                    422, "A series ID is the place, then words in small letters and numbers joined by hyphens"
                )
            if not series_id.startswith(values["jurisdiction"] + "-"):
                raise Refused(422, "A series ID begins with its place")
        head = (
            db.scalar(
                select(func.max(series_revision.c.revision)).where(series_revision.c.series_id == series_id)
            )
            or 0
        )
        expected = body.get("expected_revision")
        if expected is None:
            if head:
                raise Refused(409, f"There is already a series with the ID {series_id}")
        elif int(expected) != head or not head:
            raise Conflict(f"the series {series_id} is at revision {head}, not {expected}")
        if head:
            first = db.execute(
                select(series_revision.c.jurisdiction).where(
                    series_revision.c.series_id == series_id, series_revision.c.revision == 1
                )
            ).scalar()
            if first != values["jurisdiction"]:
                raise Refused(422, "A series keeps the place it was made for")
        others = {values["duplicate_of"], *(r["other_series"] for r in relations)} - {None}
        if series_id in others:
            raise Refused(422, "A series is not related to itself")
        known = set(
            db.execute(
                select(series_revision.c.series_id).where(series_revision.c.series_id.in_(others))
            ).scalars()
        )
        if others - known:
            raise Refused(422, f"No series has the ID {sorted(others - known)[0]}")
        db.execute(
            insert(series_revision).values(
                series_id=series_id, revision=head + 1, expected_head=head or None, author=who["email"],
                created_at=now(), **values,
            )
        )  # fmt: skip
        for row in names:
            db.execute(insert(series_name).values(series_id=series_id, revision=head + 1, **row))
        for row in relations:
            db.execute(insert(series_relation).values(series_id=series_id, revision=head + 1, **row))
        store._audit(
            db, who["email"], "series_proposed", None, None, {"series": series_id, "revision": head + 1}
        )
    return {"series_id": series_id, "revision": head + 1}


def _issue(head: dict, details: dict) -> tuple:
    """Which issue an appearance names, as printed: empty where it gives nothing that tells one from another."""
    facts = details if head["kind"] == "tied" else head["facts"] or {}
    named = tuple(" ".join(str(facts.get(k) or "").casefold().split()) for k in ISSUE)
    return named if any(named) else ()


def duplicate_move(store, db, series_id: str, real: str) -> dict:
    """What marking a series as a duplicate does to the publications recorded in it. Each keeps its ID and
    goes to the real series. One in force whose record already has that same issue there is withdrawn
    instead: it is the same publication, recorded twice. One still waiting moves and goes on waiting."""
    ids = db.scalars(
        select(occurrence_revision.c.occurrence_id)
        .where(occurrence_revision.c.series_id.in_((series_id, real)))
        .distinct()
    ).all()
    histories = _history(db, occurrence_revision, occurrence_decision, "occurrence_id", ids)
    standing = {o: in_force(h) for o, h in histories.items()}
    details: dict[str, dict] = {}

    def issue(row: dict) -> tuple:
        work = row["origin_work"]
        if row["kind"] == "tied" and work not in details:
            details[work] = details_publication(store, work)
        return _issue(row, details.get(work, {}))

    there = {(r["origin_work"], issue(r)) for r in standing.values() if r and r["series_id"] == real}
    move, twice, waiting = [], [], []
    for occurrence_id, history in sorted(histories.items()):
        head, stands = history[0], standing[occurrence_id]
        if stands and stands["series_id"] == series_id:
            named = issue(stands)
            again = bool(named) and (stands["origin_work"], named) in there
            (twice if again else move).append((stands, head["revision"]))
            if not again:
                there.add((stands["origin_work"], named))
        if not head["decision"] and head["series_id"] == series_id:
            waiting.append((head, head["revision"]))
    return {"move": move, "twice": twice, "waiting": waiting}


def _move_duplicate(store, db, who: dict, head: dict) -> dict:
    """The move, in the transaction of the decision it goes with. The one who proposed the duplicate is
    the author of each new revision and the approver decides it, as for any other change."""
    real = head["duplicate_of"]
    plan = duplicate_move(store, db, head["series_id"], real)
    latest: dict[str, int] = {}
    reason = f"{head['series_id']} is a duplicate of {real}"

    def write(row: dict, at: int, decision: str | None) -> None:
        occurrence_id = row["occurrence_id"]
        at = latest.get(occurrence_id, at)
        latest[occurrence_id] = at + 1
        copied = {k: row[k] for k in ("occurrence_id", "origin_work", "kind", "scope", "facts",
                                      "tie_fingerprint", "evidence", "historic", "historic_reason")}  # fmt: skip
        db.execute(
            insert(occurrence_revision).values(
                **copied, series_id=row["series_id"] if decision == "withdrawn" else real, revision=at + 1,
                expected_head=at, reason=reason, author=head["author"] if decision else row["author"],
                created_at=now(),
            )
        )  # fmt: skip
        if decision:
            db.execute(
                insert(occurrence_decision).values(
                    occurrence_id=occurrence_id, revision=at + 1, decision=decision, confidential=False,
                    reason=reason, decided_by=who["email"], decided_at=now(),
                )
            )  # fmt: skip

    for row, at in plan["move"]:
        write(row, at, "checked")
    for row, at in plan["twice"]:
        write(row, at, "withdrawn")
    for row, at in plan["waiting"]:
        write(row, at, None)
    return {name: len(rows) for name, rows in plan.items()}


def decide_series(store, who: dict, series_id: str, body: dict) -> dict:
    decision, reason = body.get("decision"), _text(body.get("reason"), 2000, "The reason") or ""
    if decision not in ("checked", "rejected", "withdrawn"):
        raise Refused(422, "decision must be checked, rejected or withdrawn")
    operator = who["operator"]
    if "approver" not in operator["roles"] or operator.get("agent"):
        raise Refused(403, "A series is decided by an approver")
    with store.engine.begin() as db:
        _lock(db)
        every = _all_series(db)
        history = every.get(series_id)
        if not history:
            raise Refused(404, "No such series")
        head = history[0]
        if int(body.get("revision", -1)) != head["revision"]:
            raise Conflict(
                f"the series {series_id} is at revision {head['revision']}: read it again before deciding"
            )
        if head["decision"]:
            raise Refused(409, "This revision is already decided: to change the series, propose it again")
        if head["author"] == who["email"]:
            raise Refused(
                403, "A series is decided by an account other than the one that wrote this revision"
            )
        if decision != "checked" and not reason:
            raise Refused(422, "Say why")
        if decision == "withdrawn" and not in_force(history):
            raise Refused(409, "Only a series in force can be withdrawn: reject this proposal instead")
        if decision == "checked":
            if not head["evidence_url"]:
                raise Refused(
                    422, "A checked series has the address where its existence and name were checked"
                )
            standing = {i: in_force(h) for i, h in every.items() if i != series_id}
            edges = {
                i: {r["other_series"] for r in revision["relations"]} | ({revision["duplicate_of"]} - {None})
                for i, revision in standing.items()
                if revision
            }
            edges[series_id] = {r["other_series"] for r in head["relations"]} | (
                {head["duplicate_of"]} - {None}
            )
            if _loops(series_id, edges):
                raise Refused(409, "These relations come back to the series itself")
            if head["duplicate_of"]:
                real = standing.get(head["duplicate_of"])
                if not real:
                    raise Refused(409, "The series this one duplicates is not checked yet")
                if real["duplicate_of"]:
                    raise Refused(409, f"That series is itself a duplicate: choose {real['duplicate_of']}")
                if any(revision and revision["duplicate_of"] == series_id for revision in standing.values()):
                    raise Refused(
                        409, "Other series are recorded as duplicates of this one: change them first"
                    )
        db.execute(
            insert(series_decision).values(
                series_id=series_id, revision=head["revision"], decision=decision, reason=reason,
                decided_by=who["email"], decided_at=now(),
            )
        )  # fmt: skip
        said = {"series": series_id, "revision": head["revision"]}
        if decision == "checked" and head["duplicate_of"]:
            said["moved"] = _move_duplicate(store, db, who, head)
        store._audit(db, who["email"], f"series_{decision}", None, None, said)
    return {
        "series_id": series_id,
        "revision": head["revision"],
        "decision": decision,
        "moved": said.get("moved"),
    }


def details_publication(store, work: str) -> dict:
    """The record's own publication as its Details have it, and whether an appearance may be tied to it."""
    values = legal_status.details_values(store.latest_details(work))
    out = {key: values.get(f"publication.{key}") or None for key in DETAILS}
    out["tie_allowed"] = out["kind"] in SERIES_KINDS and bool(out["name"])
    out["fingerprint"] = fingerprint(out["kind"], out["name"])
    return out


def facts_values(kind: str, body: dict) -> dict:
    given = body.get("facts") or {}
    if kind == "tied":  # everything else is read from the Details, which have no field for this one
        second = _text(given.get("second_number"), 100, "The second number")
        return {"second_number": second} if second else {}
    out = {
        "name": _text(given.get("name"), 300, "The name as printed", required=True),
        "date": _day(given.get("date"), "The date"),
        "url": _url(given.get("url"), "The link"),
    }
    for key in ("number", "second_number", "volume", "part", "pages", "notice"):
        out[key] = _text(given.get(key), 200, key.replace("_", " ").capitalize())
    issue = given.get("issue") or None
    if issue not in (None, "ordinary", "extraordinary", "special", "supplement"):
        raise Refused(422, "An issue is ordinary, extraordinary, special or a supplement")
    out["issue"] = issue
    return {key: value for key, value in out.items() if value is not None}


def document_pages(library, act_id: str) -> int | None:
    """The collection's page bound, independent of the reviewer's evidence."""
    try:
        count = library.act(act_id).get("page_count")
        return count if type(count) is int else len(library.reading(act_id)["pages"])
    except Exception:  # unavailable original or reading: a page cannot be verified
        return None


def evidence_values(body: dict, act_id: str, pages: int | None = None, *, at: datetime | None = None) -> dict:
    """The evidence of an appearance: a page of this document, or a link and the day it was checked.
    ``pages``: how many pages the document has, where that is known; a page past its end is refused
    (W10). The day a link was checked is a day that has come."""
    given = body.get("evidence") or {}
    if given.get("url"):
        checked = str(given.get("checked_on") or "")
        try:
            day = date.fromisoformat(checked)
        except ValueError:
            raise Refused(422, "Give the day the link was checked") from None
        # UTC+14 is the first local calendar to reach the next day.
        if day > ((at or now()).astimezone(UTC) + timedelta(hours=14)).date():
            raise Refused(422, "The day the link was checked is not a day to come")
        capture = given.get("capture")
        if (
            not isinstance(capture, str)
            or not capture.strip()
            or "\x00" in capture
            or len(capture.encode()) > 65536
        ):
            raise Refused(422, "Save the passage showing the publication as plain text, up to 64 KiB")
        return {
            "url": _url(given["url"], "The evidence"),
            "checked_on": checked,
            "capture": capture,
            "capture_sha256": hashlib.sha256(capture.encode()).hexdigest(),
        }
    try:
        page = int(str(given.get("page") or 0))
    except (TypeError, ValueError):
        page = 0
    if page < 1:
        raise Refused(
            422,
            "Give the page of this document that shows the appearance, or a link and the day it was checked",
        )
    if pages is not None and page > pages:
        raise Refused(422, f"This document has {pages} pages: give the page that shows the appearance")
    return {"document": act_id, "page": page}


def appearance_state(history: list[dict], series: dict[str, list[dict]], details: dict) -> str:
    """What the reviewer is told of an appearance, the latest revision first in mind."""
    head = history[0]
    decided = (head["decision"] or {}).get("decision")
    if decided:
        return decided
    known = series.get(head["series_id"]) or []
    if not in_force(known):
        return "series_rejected" if state(known) in ("rejected", "withdrawn") else "waiting_series"
    if head["kind"] == "tied" and head["tie_fingerprint"] != details["fingerprint"]:
        return "details_changed"
    return "waiting_check"


def _printed_date(head: dict, details: dict) -> str | None:
    return details["date"] if head["kind"] == "tied" else (head["facts"] or {}).get("date")


def needs_approver(head: dict, details: dict, decision: str) -> bool:
    return (
        decision == "withdrawn"
        or head["kind"] == "extra"
        or (head["historic"] and not _printed_date(head, details))
    )


def propose_appearance(
    store, who: dict, work: str, act_id: str, body: dict, pages: int | None = None, *, raw_hash=None
) -> dict:
    if "reviewer" not in who["operator"]["roles"]:
        raise Refused(403, "This needs the reviewer role")
    details = details_publication(store, work)
    series_id = str(body.get("series_id") or "").strip()
    historic = bool(body.get("historic"))
    with store.engine.begin() as db:
        occurrence_id = body.get("occurrence_id")
        if occurrence_id:
            history = _history(
                db, occurrence_revision, occurrence_decision, "occurrence_id", [occurrence_id]
            )[occurrence_id]
            if not history or history[-1]["origin_work"] != work:
                raise Refused(404, "No such appearance on this record")
            head, kind = history[0]["revision"], history[-1]["kind"]
            if int(body.get("expected_revision", -1)) != head:
                raise Conflict(f"the appearance is at revision {head}: read it again")
        else:
            occurrence_id, head, kind = f"occ_{uuid4()}", 0, body.get("kind")
            if kind not in ("tied", "extra"):
                raise Refused(422, "An appearance is the record's own publication or a republication")
        if kind == "tied" and not details["tie_allowed"]:
            raise Refused(
                422,
                "The Details' publication is not a gazette, journal or law report by name: record a republication,"
                " or correct the Details first",
            )
        if not db.scalar(
            select(series_revision.c.id).where(series_revision.c.series_id == series_id).limit(1)
        ):
            raise Refused(422, "Choose a series from the register, or propose it first")
        if real := (in_force(series_histories(db, [series_id])[series_id]) or {}).get("duplicate_of"):
            raise Refused(422, f"That series is a duplicate: choose {real}")
        evidence = evidence_values(body, act_id, pages)
        if raw_hash and "page" in evidence:
            evidence["raw_hash"] = raw_hash
        try:
            db.execute(
                insert(occurrence_revision).values(
                    occurrence_id=occurrence_id, revision=head + 1, expected_head=head or None,
                    origin_work=work, series_id=series_id, kind=kind,
                    scope=body.get("scope") if isinstance(body.get("scope"), dict) else None,
                    facts=facts_values(kind, body),
                    tie_fingerprint=details["fingerprint"] if kind == "tied" else None,
                    evidence=evidence, historic=historic,
                    historic_reason=_text(body.get("historic_reason"), 2000, "The reason it is historic") or "",
                    reason=_text(body.get("reason"), 2000, "The reason") or "",
                    author=who["email"], created_at=now(),
                )
            )  # fmt: skip
        except IntegrityError as error:  # the one-tie index: a record has one appearance tied to its Details
            raise Refused(
                409, "This record already has an appearance tied to its Details: change that one"
            ) from error
        store._audit(db, who["email"], "appearance_proposed", act_id, None,
                     {"occurrence": occurrence_id, "revision": head + 1, "series": series_id})  # fmt: skip
    return {"occurrence_id": occurrence_id, "revision": head + 1}


def decide_appearance(store, who: dict, work: str, act_id: str, occurrence_id: str, body: dict) -> dict:
    decision, reason = body.get("decision"), _text(body.get("reason"), 2000, "The reason") or ""
    if decision not in ("checked", "rejected", "withdrawn"):
        raise Refused(422, "decision must be checked, rejected or withdrawn")
    confidential = bool(body.get("confidential"))
    if confidential and decision != "withdrawn":
        raise Refused(422, "Only a withdrawal is made in confidence")
    operator = who["operator"]
    if operator.get("agent") or not {"reviewer", "approver"} & set(operator["roles"]):
        raise Refused(403, "An appearance is decided by a reviewer or an approver, not an agent")
    details = details_publication(store, work)
    with store.engine.begin() as db:
        _lock(db)
        history = _history(db, occurrence_revision, occurrence_decision, "occurrence_id", [occurrence_id])[
            occurrence_id
        ]
        if not history or history[-1]["origin_work"] != work:
            raise Refused(404, "No such appearance on this record")
        head = history[0]
        if int(body.get("revision", -1)) != head["revision"]:
            raise Conflict(f"the appearance is at revision {head['revision']}: read it again before deciding")
        if head["decision"]:
            raise Refused(409, "This revision is already decided: to change the appearance, propose it again")
        if head["author"] == who["email"]:
            raise Refused(
                403, "An appearance is decided by an account other than the one that wrote this revision"
            )
        if needs_approver(head, details, decision) and "approver" not in operator["roles"]:
            raise Refused(
                403,
                "A republication, a withdrawal, and a historic mark with no printed date are decided by an approver",
            )
        if decision != "checked" and not reason:
            raise Refused(422, "Say why")
        if decision == "withdrawn" and not in_force(history):
            raise Refused(409, "Only an appearance in force can be withdrawn: reject this proposal instead")
        if decision == "checked":
            if head["evidence"].get("url") and not _saved_capture(head["evidence"], head["created_at"]):
                raise Refused(409, "Propose this publication again with a saved passage from the link")
            known = in_force(series_histories(db, [head["series_id"]])[head["series_id"]])
            if not known:
                raise Refused(409, "Its series is not checked yet: the appearance waits for it")
            if known["duplicate_of"]:
                raise Refused(
                    409, f"Its series is a duplicate: propose it again with {known['duplicate_of']}"
                )
            if head["kind"] == "tied" and head["tie_fingerprint"] != details["fingerprint"]:
                raise Refused(
                    409,
                    "The Details' publication has changed since this was proposed: propose the appearance again",
                )
            if head["kind"] == "tied" and not details["tie_allowed"]:
                raise Refused(409, "The Details' publication is no longer a series by name")
            if head["historic"] and not _printed_date(head, details) and not head["historic_reason"]:
                raise Refused(
                    422, "A historic mark with no printed date needs the reason it is known to be older"
                )
        db.execute(
            insert(occurrence_decision).values(
                occurrence_id=occurrence_id, revision=head["revision"], decision=decision,
                confidential=confidential, reason=reason, decided_by=who["email"], decided_at=now(),
            )
        )  # fmt: skip
        store._audit(db, who["email"], f"appearance_{decision}", act_id, None,
                     {"occurrence": occurrence_id, "revision": head["revision"], "confidential": confidential})  # fmt: skip
    return {"occurrence_id": occurrence_id, "revision": head["revision"], "decision": decision}


def recording_state(store, work: str) -> dict:
    """Whether a historic mark on this record's publications will be honoured, as far as the workbench can
    tell: when recording by series began (the last run's summary) against when this record's details were
    first public. A help to the reviewer; publishing judges it against its own record of the start."""
    told = next(
        (
            found
            for run in store.publication_runs(20)
            if (found := ((run.get("summary") or {}).get("series") or {}).get("recording"))
        ),
        None,
    )
    with store.engine.connect() as db:
        since = db.scalar(
            select(func.min(publication_status.c.details_since)).where(
                publication_status.c.work == work, publication_status.c.details == "public"
            )
        )
    start = aware(datetime.fromisoformat(told["start_at"])) if told and told.get("start_at") else None
    return {
        "on": bool(told and told.get("on")),
        "start_at": start.isoformat() if start else None,
        "public_since": aware(since).isoformat() if since else None,
        # None before recording has begun: every publication checked by then is taken as it stands.
        "historic_honoured": None if start is None else bool(since and aware(since) < start),
    }


def appearances(store, work: str) -> dict:
    details = details_publication(store, work)
    with store.engine.connect() as db:
        ids = db.execute(
            select(occurrence_revision.c.occurrence_id).where(occurrence_revision.c.origin_work == work).distinct()
        ).scalars().all()  # fmt: skip
        histories = _history(db, occurrence_revision, occurrence_decision, "occurrence_id", ids)
        series = series_histories(db, {h[0]["series_id"] for h in histories.values()} | {
            (in_force(h) or h[0])["series_id"] for h in histories.values()})  # fmt: skip
        outcomes = {
            row.occurrence_id: row
            for row in db.execute(
                select(appearance_outcome).where(appearance_outcome.c.occurrence_id.in_(ids))
            )
        }
    listed = []
    for occurrence_id, history in histories.items():
        head = history[0]
        effective = in_force(history)
        known = series.get(head["series_id"]) or []
        told = outcomes.get(occurrence_id)
        listed.append(
            {
                "occurrence_id": occurrence_id,
                "kind": head["kind"],
                "state": appearance_state(history, series, details),
                "needs_approver": needs_approver(head, details, "checked"),
                "latest": head,
                "in_force": effective["revision"] if effective else None,
                # Of the revision in force only: a later one has not been to publishing yet.
                "publishing": {"outcome": told.outcome, "at": aware(told.at).isoformat()}
                if told and told.outcome and effective and told.revision == effective["revision"]
                else None,
                "series": summary(head["series_id"], known) if known else None,
                "history": history,
            }
        )
    listed.sort(key=lambda a: (a["kind"] != "tied", a["history"][-1]["created_at"]))
    people = {r["author"] for a in listed for r in a["history"]} | {
        r["decision"]["decided_by"] for a in listed for r in a["history"] if r["decision"]}  # fmt: skip
    return {
        "work": work,
        "details": details,
        "appearances": listed,
        "names": store.names(people),
        "recording": recording_state(store, work),
    }


def register(store, jurisdiction: str | None, query: str | None) -> list[dict]:
    with store.engine.connect() as db:
        every = _all_series(db)
        used = _used(db)
    wanted = " ".join((query or "").casefold().split())
    out = []
    for series_id, history in every.items():
        if jurisdiction and history[0]["jurisdiction"] != jurisdiction:
            continue
        # Every name the series has had, in any revision, finds it: an old spelling still does.
        names = {n["name"].casefold() for revision in history for n in revision["names"]}
        if wanted and wanted not in series_id and not any(wanted in name for name in names):
            continue
        out.append(summary(series_id, history, used.get(series_id, 0)))
    return sorted(out, key=lambda s: (s["jurisdiction"], s["name"].casefold()))


def unlinked(store, jurisdiction: str | None, limit: int = 200) -> dict:
    """Records whose details are public and which have no appearance in force: the list linking works from,
    for one place or all, with how many each place has."""
    with store.engine.connect() as db:
        rows = db.execute(
            select(
                publication_status.c.work,
                func.min(publication_status.c.document_id).label("document_id"),
                func.min(publication_status.c.jurisdiction).label("jurisdiction"),
            )
            .where(publication_status.c.details == "public")
            .group_by(publication_status.c.work)
            .order_by(publication_status.c.work)
        ).all()
        ids = db.scalars(select(occurrence_revision.c.occurrence_id).distinct()).all()
        histories = _history(db, occurrence_revision, occurrence_decision, "occurrence_id", ids)
        linked = {h[0]["origin_work"] for h in histories.values() if in_force(h)}
    public = Counter(row.jurisdiction for row in rows)
    without = Counter(row.jurisdiction for row in rows if row.work not in linked)
    here = [row for row in rows if not jurisdiction or row.jurisdiction == jurisdiction]
    left = [row for row in here if row.work not in linked]
    return {
        "public": len(here),
        "unlinked": len(left),
        "places": [{"code": c, "public": n, "unlinked": without[c]} for c, n in sorted(public.items())],
        "records": [
            {"work": r.work, "document_id": r.document_id, "jurisdiction": r.jurisdiction}
            for r in left[:limit]
        ],
    }


def _saved_capture(evidence: dict, created_at: str) -> bool:
    # A date that was impossible at submission stays invalid as the clock advances.
    try:
        checked = evidence_values({"evidence": evidence}, "", at=datetime.fromisoformat(created_at))
    except (Refused, ValueError):
        return False
    return checked["capture_sha256"] == evidence.get("capture_sha256")


def _export_evidence(evidence: dict, created_at: str) -> dict:
    # Keep the passage in the private review history. Publishing needs only
    # proof that the reviewer can still retrieve the exact text that was saved.
    if not evidence.get("url"):
        return evidence
    return {
        "url": evidence["url"],
        "checked_on": evidence.get("checked_on"),
        "capture_sha256": evidence.get("capture_sha256") if _saved_capture(evidence, created_at) else None,
    }


def export(store) -> dict:
    """What a publishing run copies (operations.series): every series that has ever been checked, as its
    revision in force or, withdrawn since, as it last stood; every publication in force; and every
    withdrawal in confidence, by the revision that decided it, which publishing must hide before anything
    else. A withdrawal in confidence is never undone by what was decided after it: an appearance checked
    again, or proposed again and rejected, still has what was told of it before cut off (KW-SR-01, W04)."""
    with store.engine.connect() as db:
        every = _all_series(db)
        ids = db.execute(select(occurrence_revision.c.occurrence_id).distinct()).scalars().all()
        histories = _history(db, occurrence_revision, occurrence_decision, "occurrence_id", ids)
    series = {}
    for series_id, history in every.items():
        effective = in_force(history)
        stood = effective or next(
            (r for r in history if (r["decision"] or {}).get("decision") == "checked"), None
        )
        if stood is None:
            continue  # never checked: nothing of it is public, not even its ID
        series[series_id] = {
            "revision": stood["revision"],
            "checked": effective is not None,
            **{k: stood[k] for k in ("jurisdiction", "kind", "lifecycle", "publisher", "languages",
                                     "numbering_note", "duplicate_of")},
            "names": [{k: n[k] for k in ("position", "language", "name", "role", "used_from", "used_to")}
                      for n in stood["names"]],
            "relations": [{k: r[k] for k in ("other_series", "kind", "effective")} for r in stood["relations"]],
        }  # fmt: skip
    appearances, confidential = [], []
    for occurrence_id, history in histories.items():
        effective = in_force(history)
        origin = history[-1]["origin_work"]
        confidential += [
            {"occurrence_id": occurrence_id, "origin_work": origin, "revision": r["revision"]}
            for r in reversed(history)
            if (r["decision"] or {}).get("decision") == "withdrawn" and r["decision"]["confidential"]
        ]
        if effective:
            appearances.append(
                {
                    "occurrence_id": occurrence_id,
                    "origin_work": origin,
                    "evidence": _export_evidence(effective["evidence"], effective["created_at"]),
                    **{k: effective[k] for k in ("revision", "series_id", "kind", "scope", "facts",
                                                 "tie_fingerprint", "historic", "historic_reason")},
                }
            )  # fmt: skip
    return {"series": series, "appearances": appearances, "confidential": confidential}


def install(app: FastAPI, store, library, review) -> None:
    def refuse(error: Exception):
        if isinstance(error, Refused):
            return HTTPException(error.code, str(error))
        return HTTPException(409, str(error))

    def document(act_id: str) -> tuple[dict, str]:
        try:
            act = library.act(act_id)
        except KeyError as error:
            raise HTTPException(404, "No such document") from error
        return act, review.details_key(act)

    def may(who: dict) -> dict:
        roles = set(who["operator"]["roles"])
        return {
            "propose": "reviewer" in roles,
            "decide_series": "approver" in roles and not who["operator"].get("agent"),
            "decide": bool({"reviewer", "approver"} & roles) and not who["operator"].get("agent"),
            "approver": "approver" in roles and not who["operator"].get("agent"),
            "email": who["email"],
        }

    @app.get("/api/series")
    def series_list(request: Request, jurisdiction: str | None = None, q: str | None = None):
        who = auth.current(request, store)
        return {
            "series": register(store, jurisdiction, q),
            "kinds": list(SERIES_KINDS),
            "relations": list(RELATIONS),
            "places": [
                {"code": code, "name": place.name}
                for code, place in sorted(places().items(), key=lambda entry: entry[1].name)
            ],
            "may": may(who),
        }

    @app.get("/api/series-unlinked")
    def series_unlinked(request: Request, jurisdiction: str | None = None):
        auth.current(request, store)
        found = unlinked(store, jurisdiction)
        for record in found["records"]:
            try:
                record["title"] = library.act(record["document_id"]).get("title")
            except KeyError:  # a document of an earlier collection: its ID still says which it is
                record["title"] = None
        return found

    @app.get("/api/series/{series_id}")
    def series_one(request: Request, series_id: str):
        who = auth.current(request, store)
        with store.engine.connect() as db:
            history = series_histories(db, [series_id])[series_id]
            if not history:
                raise HTTPException(404, "No such series")
            used = _used(db).get(series_id, 0)
            # What checking the proposal would do to the publications recorded here, before it is checked.
            real = history[0]["duplicate_of"] if not history[0]["decision"] else None
            move = duplicate_move(store, db, series_id, real) if real else None
            duplicates = [
                i for i, h in _all_series(db).items() if (in_force(h) or {}).get("duplicate_of") == series_id
            ]
        people = {r["author"] for r in history} | {
            r["decision"]["decided_by"] for r in history if r["decision"]
        }
        return {
            **summary(series_id, history, used),
            "history": history,
            "duplicates": duplicates,
            "move": {name: len(rows) for name, rows in move.items()} if move is not None else None,
            "names_of": store.names(people),
            "kinds": list(SERIES_KINDS),
            "relations_allowed": list(RELATIONS),
            "may": may(who),
        }

    @app.post("/api/series")
    def series_propose(request: Request, body: dict = JSON_BODY):
        who = auth.current(request, store, write=True, role="reviewer")
        try:
            return propose_series(store, who, {**body, "expected_revision": None})
        except (Refused, Conflict) as error:
            raise refuse(error) from error

    @app.post("/api/series/{series_id}")
    def series_revise(request: Request, series_id: str, body: dict = JSON_BODY):
        who = auth.current(request, store, write=True, role="reviewer")
        try:
            return propose_series(
                store, who, {**body, "expected_revision": int(body.get("expected_revision", -1))}, series_id
            )
        except (Refused, Conflict) as error:
            raise refuse(error) from error

    @app.post("/api/series/{series_id}/decision")
    def series_decide(request: Request, series_id: str, body: dict = JSON_BODY):
        who = auth.current(request, store, write=True)
        try:
            return decide_series(store, who, series_id, body)
        except (Refused, Conflict) as error:
            raise refuse(error) from error

    @app.get("/api/documents/{act_id}/publications")
    def publications(request: Request, act_id: str):
        who = auth.current(request, store)
        act, work = document(act_id)
        return {**appearances(store, work), "jurisdiction": act.get("jurisdiction"), "may": may(who)}

    @app.post("/api/documents/{act_id}/publications")
    def publication_propose(request: Request, act_id: str, body: dict = JSON_BODY):
        who = auth.current(request, store, write=True)
        _, work = document(act_id)
        count = document_pages(library, act_id) if not (body.get("evidence") or {}).get("url") else None
        try:
            if not (body.get("evidence") or {}).get("url") and count is None:
                raise Refused(422, "The page count is unavailable. Give a checked link and save the passage.")
            return propose_appearance(
                store, who, work, act_id, body, count, raw_hash=library.provenance(act_id).get("sha256")
            )
        except (Refused, Conflict) as error:
            raise refuse(error) from error

    @app.post("/api/documents/{act_id}/publications/{occurrence_id}/decision")
    def publication_decide(request: Request, act_id: str, occurrence_id: str, body: dict = JSON_BODY):
        who = auth.current(request, store, write=True)
        _, work = document(act_id)
        try:
            return decide_appearance(store, who, work, act_id, occurrence_id, body)
        except (Refused, Conflict) as error:
            raise refuse(error) from error
