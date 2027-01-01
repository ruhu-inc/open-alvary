"""Whether two entries are one thing (GRF-10): two records of the collections, or two courts of the registers.

A suggestion is only that. The same words in two titles, or a name two courts share, brings a pair here;
nothing but a reviewed finding says what the two are to each other: the same, distinct, editions of one work,
one the successor of the other, or not settled. A finding is a revision written once by a reviewer and
decided by an approver with another account, as a series is (workbench.series).

- "The same" states its evidence, the period it holds for, and an answer to every fact that differs. It is
  refused where the two cannot be one: another place, another language's text, or courts that never sat at
  the same time.
- A finding holds both entries as its author saw them. When either has changed since, it is no longer in
  force and comes back to be looked at again.
- No ID is changed, and nothing public. The records found to be the same are listed for the collection's
  next preparation (``merges``), which is where a merge is made. Once made, the old ID answers with the kept
  record for readers, and version 1 has no way to take that back (SUB, M9-REVERSAL): so neither does this.
"""

import hashlib
import json
import re
import unicodedata
from collections import Counter
from functools import cache

from fastapi import Body, FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import String, cast, func, insert, select, text

from api import courts
from schema.jurisdictions import registry as places
from workbench import auth
from workbench import status as legal_status
from workbench.entered import Refused, _day, _text, _url
from workbench.store import (
    IDENTITY_FINDINGS,
    Conflict,
    citation_revision,
    dated_review_revision,
    finding_revision,
    identity_decision,
    identity_revision,
    legal_event_revision,
    now,
    occurrence_revision,
    proposition_revision,
    work_status_revision,
)
from workbench.store import _aware as aware

KINDS = ("record", "court")
METHODS = {
    "collection": "the collection marks them as likely duplicates",
    "title": "the same title, kind and date in one place",
    "name": "the same court name",
    "chosen": "chosen by a reviewer",
}
GROUP = 20  # a title more records than this share is a form's name, not a duplicate
LOCK = 0x6F616964656E7431  # "oaident1": one decision at a time, as chains are checked whole
JSON_BODY = Body(...)
# The facts compared, in the order shown. Two that both have a value and differ are in conflict.
FACTS = {
    "record": ("name", "language", "script", "place", "class", "number", "date", "court", "printed_in",
               "pages", "source"),
    "court": ("name", "place", "class", "level", "valid_from", "valid_until", "appeals_to", "source"),
}  # fmt: skip
NOT_IN_CONFLICT = {"source", "pages", "script"}  # differ between two copies of one thing


def folded(name: str | None) -> str:
    """A name with its case, accents and punctuation out of the way: to find a pair, never to decide one."""
    plain = unicodedata.normalize("NFKD", (name or "").casefold())
    plain = "".join(c for c in plain if not unicodedata.combining(c))
    return " ".join(re.findall(r"\w+", plain))


def script(words: str | None) -> str | None:
    """The script most of the letters are written in, as Unicode names it: Latin, Arabic, Ethiopic."""
    found = Counter(unicodedata.name(c, "").split(" ")[0] for c in words or "" if c.isalpha())
    return found.most_common(1)[0][0].capitalize() if found else None


def pair_id(kind: str, one: str, other: str) -> str:
    return hashlib.sha256(json.dumps([kind, *sorted((one, other))]).encode()).hexdigest()


def digest(facts: dict) -> str:
    return hashlib.sha256(json.dumps(facts, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


# --- the entries --------------------------------------------------------------------------------------


def _record(store, library, document_id: str) -> dict | None:
    if not library.has(document_id):
        return None
    listed = library.listed(document_id)
    work = listed.get("work") or document_id
    values = legal_status.details_values(store.latest_details(work))
    name = values.get("identity.title") or listed.get("title")
    issue = listed.get("issue") if isinstance(listed.get("issue"), dict) else {}
    span = listed.get("pages") or []
    date = listed.get("date") or values.get("identity.year") or listed.get("year")
    return {
        "id": document_id,
        "work": work,
        "name": name,
        "language": listed.get("language"),
        "script": script(name),
        "place": listed.get("jurisdiction"),
        "class": values.get("identity.type") or listed.get("type"),
        "number": values.get("identity.number") or listed.get("suit_no") or listed.get("number"),
        "date": str(date) if date else None,
        "court": listed.get("court"),
        "printed_in": issue.get("title") or issue.get("name") or issue.get("number"),
        "pages": f"{span[0]} to {span[1]}" if len(span) == 2 else None,
        "source": listed.get("url"),
    }


@cache
def _registers() -> list[courts.CourtRegister]:
    return courts.written()


def _courts() -> dict[str, dict]:
    """Every court listed in a register, by "<register>:<court>": the same ID may stand in two registers."""
    out = {}
    for register in _registers():
        sources = {s.id: s for s in register.sources}
        for court in register.courts:
            out[f"{register.jurisdiction}:{court.id}"] = {
                "id": f"{register.jurisdiction}:{court.id}",
                "work": None,
                "name": court.name,
                "place": court.jurisdiction or register.jurisdiction,
                "class": court.kind,
                "level": court.level,
                "valid_from": court.valid_from.isoformat() if court.valid_from else None,
                "valid_until": court.valid_until.isoformat() if court.valid_until else None,
                "appeals_to": ", ".join(court.appeals_to) or None,
                "source": str(sources[court.sources[0]].url),
            }
    return out


def entry(store, library, kind: str, entry_id: str) -> dict | None:
    return _record(store, library, entry_id) if kind == "record" else _courts().get(entry_id)


def conflicts(kind: str, one: dict, other: dict) -> list[str]:
    """The facts both state, and state differently. A name is compared as printed, not folded."""
    return [
        key
        for key in FACTS[kind]
        if key not in NOT_IN_CONFLICT and one.get(key) and other.get(key) and one[key] != other[key]
    ]


def impossible(kind: str, one: dict, other: dict) -> str | None:
    """Why the two cannot be the same entry whatever the evidence, or None."""
    if one["place"] != other["place"]:
        return "They belong to different places. The same name in two places is two entries"
    if kind == "record":
        if one["work"] == other["work"]:
            return "They are already texts of one work, not two records of it"
        if one["language"] != other["language"]:
            return "They are in different languages: a translation is a related edition, not the same text"
        return None
    if (one["valid_until"] and other["valid_from"] and one["valid_until"] <= other["valid_from"]) or (
        other["valid_until"] and one["valid_from"] and other["valid_until"] <= one["valid_from"]
    ):
        return "They never sat at the same time: record the later court as the successor"
    return None


def merged_into(library) -> dict[str, str]:
    """Every record already merged into another by its collection, and the record it is now."""
    return {old: d["id"] for d in library.documents() for old in d.get("merged_ids") or ()}


# --- what suggests a pair ------------------------------------------------------------------------------


def suggestions(library) -> dict[tuple[str, str, str], str]:
    """Pairs worth a look: (kind, one, other) -> what brought it. Two texts of one work are not a pair.
    Worked out once for a library, whose collections are read once at the start."""
    if (known := getattr(library, "_identity_pairs", None)) is not None:
        return known
    documents = {d["id"]: d for d in library.documents()}
    found: dict[tuple[str, str, str], str] = {}

    def add(kind: str, a: str, b: str, method: str) -> None:
        found.setdefault((kind, *sorted((a, b))), method)

    titles: dict[tuple, list[str]] = {}
    for document in documents.values():
        for other in document.get("likely_duplicates") or ():
            if other in documents and other != document["id"]:
                add("record", document["id"], other, "collection")
        name, date = folded(document.get("title")), document.get("date") or document.get("year")
        if len(name.split()) >= 2 and date:
            key = (
                document.get("jurisdiction"),
                document.get("type"),
                document.get("language"),
                name,
                str(date),
            )
            titles.setdefault(key, []).append(document["id"])
    for members in titles.values():
        if 2 <= len(members) <= GROUP:
            for n, one in enumerate(members):
                for other in members[n + 1 :]:
                    if (documents[one].get("work") or one) != (documents[other].get("work") or other):
                        add("record", one, other, "title")
    names: dict[str, list[str]] = {}
    for court_id, court in _courts().items():
        names.setdefault(folded(court["name"]), []).append(court_id)
    for members in names.values():
        for n, one in enumerate(members):
            for other in members[n + 1 :]:
                add("court", one, other, "name")
    library._identity_pairs = found
    return found


# --- the findings --------------------------------------------------------------------------------------


def histories(db, pairs=None) -> dict[str, list[dict]]:
    """Each pair's revisions, the latest first, each with its decision."""
    query = select(identity_revision).order_by(identity_revision.c.revision.desc())
    decided = select(identity_decision)
    if pairs is not None:
        query = query.where(identity_revision.c.pair_id.in_(pairs))
        decided = decided.where(identity_decision.c.pair_id.in_(pairs))
    said = {(d["pair_id"], d["revision"]): dict(d) for d in db.execute(decided).mappings()}
    out: dict[str, list[dict]] = {}
    for row in db.execute(query).mappings():
        row = dict(row)
        decision = said.get((row["pair_id"], row["revision"]))
        row["created_at"] = aware(row["created_at"])
        row["decision"] = decision and {**decision, "decided_at": aware(decision["decided_at"])}
        out.setdefault(row["pair_id"], []).append(row)
    return out


def standing(history: list[dict]) -> dict | None:
    """The finding last checked, unless it was withdrawn after: a proposal rejected later leaves it."""
    for revision in history:
        decision = (revision["decision"] or {}).get("decision")
        if decision == "withdrawn":
            return None
        if decision == "checked":
            return revision
    return None


def compared(store, library, kind: str, one: str, other: str) -> dict:
    """Both entries as they are now, what differs, and the fingerprint a finding is written against."""
    entries = [entry(store, library, kind, i) for i in (one, other)]
    missing = [i for i, found in zip((one, other), entries, strict=True) if found is None]
    if missing:
        return {
            "entries": entries,
            "missing": missing,
            "conflicts": [],
            "impossible": None,
            "facts_sha256": None,
        }
    return {
        "entries": entries,
        "missing": [],
        "conflicts": conflicts(kind, *entries),
        "impossible": impossible(kind, *entries),
        "facts_sha256": digest({"entries": entries}),
    }


def state(history: list[dict], current_sha256: str | None, merged: bool) -> str:
    """Where a pair stands: merged | proposed | changed | suggested | rejected | withdrawn | checked."""
    if merged:
        return "merged"
    if not history:
        return "suggested"
    head = history[0]
    if head["facts_sha256"] != current_sha256:
        return "changed"  # either entry is not as the finding saw it: to be looked at again
    if head["decision"] is None:
        return "proposed"
    kept = standing(history)
    if kept is None:
        return head["decision"]["decision"]
    return "checked" if kept["facts_sha256"] == current_sha256 else "changed"


def _lock(db) -> None:
    if db.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": LOCK})


def _ordered(kind: str, a: str, b: str) -> tuple[str, str]:
    if kind not in KINDS:
        raise Refused(422, "Compare two records, or two courts")
    one, other = sorted((str(a or "").strip(), str(b or "").strip()))
    if not one or one == other:
        raise Refused(422, "Choose two different entries")
    return one, other


def _not_merged(library, one: str, other: str) -> None:
    into = merged_into(library)
    if into.get(one) == other or into.get(other) == one:
        raise Refused(
            409,
            "These two are already merged: the old ID answers with the kept record. A merge cannot be taken "
            "back yet, as readers and their systems have been told of it",
        )


def propose(store, library, who: dict, kind: str, a: str, b: str, body: dict) -> dict:
    one, other = _ordered(kind, a, b)
    finding = body.get("finding")
    if finding not in IDENTITY_FINDINGS:
        raise Refused(422, "Say what the two are to each other")
    if kind == "court" and finding == "related_edition":
        raise Refused(422, "Only records have editions")
    _not_merged(library, one, other)
    now_ = compared(store, library, kind, one, other)
    if now_["missing"]:
        raise Refused(404, f"There is no {kind} {now_['missing'][0]}")
    if body.get("facts_sha256") != now_["facts_sha256"]:
        raise Conflict("One of the two has changed since you opened this comparison: read it again")
    first = str(body.get("first") or "") or None
    if finding in ("same", "successor"):
        if first not in (one, other):
            raise Refused(
                422, "Choose which ID stays" if finding == "same" else "Choose which of the two came first"
            )
    else:
        first = None
    reason = _text(body.get("reason"), 4000, "The reason", required=True)
    evidence = _url(body.get("evidence_url"), "The evidence")
    began, ended = (
        _day(body.get("period_from"), "The start of the period"),
        _day(body.get("period_to"), "The end of the period"),
    )
    if began and ended and ended < began:
        raise Refused(422, "The period ends before it starts")
    if finding == "same":
        if now_["impossible"]:
            raise Refused(422, now_["impossible"])
        if not evidence:
            raise Refused(422, "Give the address that shows the two are the same")
        if not began:
            raise Refused(422, "Give the year, or the date, for which the evidence shows they are the same")
    if sorted(body.get("conflicts") or []) != sorted(now_["conflicts"]):
        raise Refused(422, "Your reason must answer every fact that differs: confirm that it does")
    method = suggestions(library).get((kind, one, other), "chosen")
    pair = pair_id(kind, one, other)
    with store.engine.begin() as db:
        _lock(db)
        head = db.scalar(
            select(func.max(identity_revision.c.revision)).where(identity_revision.c.pair_id == pair)
        )
        if body.get("expected_revision") != head:
            raise Conflict("Someone has written on this pair since you opened it: read it again")
        db.execute(
            insert(identity_revision).values(
                pair_id=pair, revision=(head or 0) + 1, kind=kind, one=one, other=other, finding=finding,
                first=first, method=method, period_from=began, period_to=ended, evidence_url=evidence,
                reason=reason, conflicts=now_["conflicts"], facts=now_["entries"],
                facts_sha256=now_["facts_sha256"], expected_head=head, author=who["email"], created_at=now(),
            )
        )  # fmt: skip
        store._audit(db, who["email"], "identity_proposed", None, None,
                     {"kind": kind, "pair": [one, other], "finding": finding})  # fmt: skip
    return {"pair_id": pair, "revision": (head or 0) + 1}


def _agrees(head: dict, others: list[dict]) -> None:
    """Refuses a finding that the others in force contradict: every record has one place to end up."""
    kept = {(r["kind"], ({r["one"], r["other"]} - {r["first"]}).pop()): r["first"]
            for r in others if r["finding"] == "same"}  # fmt: skip
    apart = {(r["kind"], r["one"], r["other"]) for r in others if r["finding"] not in ("same", "unresolved")}
    kind = head["kind"]
    if head["finding"] == "same":
        stays = head["first"]
        goes = ({head["one"], head["other"]} - {stays}).pop()
        if (kind, stays) in kept:
            raise Refused(409, f"{stays} is itself the same as {kept[kind, stays]}: compare with that one")
        if (kind, goes) in kept:
            raise Refused(409, f"{goes} is already found to be the same as {kept[kind, goes]}")
        if any(k == kind and to == goes for (k, _), to in kept.items()):
            raise Refused(409, f"Another entry is kept as {goes}: change that finding first")
        for (k, copy), to in kept.items():
            if k == kind and to == stays and (kind, *sorted((copy, goes))) in apart:
                raise Refused(
                    409, f"{goes} is found to be different from {copy}, which is the same as {stays}"
                )
    elif head["finding"] != "unresolved":
        ends = [kept.get((kind, i), i) for i in (head["one"], head["other"])]
        if ends[0] == ends[1]:
            raise Refused(409, f"Both are found to be the same as {ends[0]}: change those findings first")


def decide(store, library, who: dict, kind: str, a: str, b: str, body: dict) -> dict:
    one, other = _ordered(kind, a, b)
    decision, reason = body.get("decision"), _text(body.get("reason"), 2000, "The reason") or ""
    if decision not in ("checked", "rejected", "withdrawn"):
        raise Refused(422, "decision must be checked, rejected or withdrawn")
    operator = who["operator"]
    if "approver" not in operator["roles"] or operator.get("agent"):
        raise Refused(403, "This is decided by an approver")
    _not_merged(library, one, other)
    pair = pair_id(kind, one, other)
    now_ = compared(store, library, kind, one, other)
    with store.engine.begin() as db:
        _lock(db)
        every = histories(db)
        history = every.pop(pair, None)
        if not history:
            raise Refused(404, "Nothing is proposed for these two")
        head = history[0]
        if body.get("revision") != head["revision"]:
            raise Conflict(f"This pair is at revision {head['revision']}: read it again before deciding")
        revision = head["revision"]
        if decision == "withdrawn":
            if head["decision"] is None:
                raise Refused(409, "A finding is proposed here: decide it first")
            if standing(history) is None:
                raise Refused(409, "No finding on these two is in force")
            # A withdrawal is a revision of its own, so what was decided before it stays as it was.
            revision += 1
            source = standing(history)
            columns = {c.name for c in identity_revision.columns} - {"id", "revision", "expected_head"}
            db.execute(insert(identity_revision).values(
                {k: source[k] for k in columns}
                | {"revision": revision, "expected_head": revision - 1, "author": who["email"],
                   "created_at": now()}))  # fmt: skip
        elif head["decision"]:
            raise Refused(409, "This revision is already decided: to change the finding, propose it again")
        elif head["author"] == who["email"]:
            raise Refused(403, "This is decided by an account other than the one that proposed it")
        if decision != "checked" and not reason:
            raise Refused(422, "Say why")
        if decision == "checked":
            if head["facts_sha256"] != now_["facts_sha256"]:
                raise Refused(409, "One of the two has changed since this was proposed: propose it again")
            _agrees(head, [r for r in (standing(h) for h in every.values()) if r])
        db.execute(
            insert(identity_decision).values(
                pair_id=pair, revision=revision, decision=decision, reason=reason,
                decided_by=who["email"], decided_at=now(),
            )
        )  # fmt: skip
        store._audit(db, who["email"], f"identity_{decision}", None, None,
                     {"kind": kind, "pair": [one, other], "revision": revision})  # fmt: skip
    return {"pair_id": pair, "revision": revision, "decision": decision}


# --- what a merge would touch --------------------------------------------------------------------------


def affected(store, library, record: dict) -> dict:
    """What names this record now, so what a merge would send to the kept one: counted, each once."""
    ids = {record["id"], record["work"]}

    def held(table, key, *columns, json_column=None, names=()) -> int:
        """How many of a table's assertions name the record: in a column, or by a name in its JSON."""
        found = set()
        with store.engine.connect() as db:
            for column in columns:
                found |= set(db.scalars(select(table.c[key]).where(table.c[column].in_(ids)).distinct()))
            if json_column:
                for i in ids:
                    near = cast(table.c[json_column], String).contains(i, autoescape=True)
                    for row in db.execute(select(table.c[key], table.c[json_column]).where(near)):
                        value = json.loads(row[1]) if isinstance(row[1], str) else row[1]
                        put_in = ((value or {}).get("change") or {}).get("put_in_by") or {}
                        if any((value or {}).get(name) in ids for name in names) or put_in.get("work") in ids:
                            found.add(row[0])
        return len(found)

    return {
        "citations": held(citation_revision, "citation_id", json_column="citation", names=("cited_work",)),
        "citations_made": held(citation_revision, "citation_id", "work"),
        "changes": held(legal_event_revision, "event_id", "work", json_column="event",
                        names=("affected_work", "asserting_work")),
        "case_law": held(finding_revision, "finding_id", "work")
        + held(proposition_revision, "proposition_id", "work"),
        "dated_texts": held(dated_review_revision, "dated_review_id", "work"),
        "statuses": held(work_status_revision, "work", "work"),
        "publications": held(occurrence_revision, "occurrence_id", "origin_work"),
        "texts": sum((d.get("work") or d["id"]) == record["work"] for d in library.documents()),
    }  # fmt: skip


# --- what leaves the workbench -------------------------------------------------------------------------


class Finding(BaseModel):
    """One pair's finding as it is exported: whole or not at all, the unsettled ones among them."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: str
    pair: tuple[str, str]
    names: tuple[str | None, str | None]  # as printed, in their own script
    finding: str
    first: str | None
    period: tuple[str | None, str | None]  # None: not known, never "always"
    evidence_url: str | None
    reason: str = Field(min_length=1)
    conflicts: tuple[str, ...]
    in_force: bool  # false: either entry has changed since, so it must be looked at again
    revision: int = Field(ge=1)
    decided_by: str = Field(min_length=1)


def export(store, library) -> list[dict]:
    """Every finding last checked, sorted: the same whatever order the decisions were made in."""
    with store.engine.connect() as db:
        every = histories(db)
    out = []
    for history in every.values():
        found = standing(history)
        if found is None:
            continue
        current = compared(store, library, found["kind"], found["one"], found["other"])
        out.append(
            Finding(
                kind=found["kind"], pair=(found["one"], found["other"]),
                names=tuple(e["name"] for e in found["facts"]), finding=found["finding"], first=found["first"],
                period=(found["period_from"], found["period_to"]), evidence_url=found["evidence_url"],
                reason=found["reason"], conflicts=tuple(found["conflicts"]),
                in_force=found["facts_sha256"] == current["facts_sha256"], revision=found["revision"],
                decided_by=found["decision"]["decided_by"],
            ).model_dump(mode="json")
        )  # fmt: skip
    return sorted(out, key=lambda f: (f["kind"], f["pair"]))


def merges(store, library, jurisdiction: str) -> list[dict]:
    """The records of a place to merge when its collection is next prepared, in the form that step reads
    (ingestion.nicn.fold_copies): only findings in force, and none already merged."""
    done = merged_into(library)
    out = []
    for found in export(store, library):
        if found["kind"] != "record" or found["finding"] != "same" or not found["in_force"]:
            continue
        old = ({*found["pair"]} - {found["first"]}).pop()
        if old not in done and library.listed(old).get("jurisdiction") == jurisdiction:
            out.append({"kept": found["first"], "merged": old, "decided_by": found["decided_by"]})
    return out


def waiting(store, library) -> list[dict]:
    """Every pair suggested, proposed or decided, with where it stands: the ones to act on first."""
    pairs = {(pair_id(*key), *key): method for key, method in suggestions(library).items()}
    with store.engine.connect() as db:
        every = histories(db)
    for pair, history in every.items():
        head = history[0]
        pairs[pair, head["kind"], head["one"], head["other"]] = head["method"]
    done, court = merged_into(library), _courts()
    out = []
    for (pair, kind, one, other), method in pairs.items():
        history = every.get(pair, [])
        if kind == "record" and not history:  # its Details are read only once someone has worked on it
            shown = [library.listed(i).get("title") for i in (one, other)]
            place, sha = library.listed(one).get("jurisdiction"), None
        else:
            seen = compared(store, library, kind, one, other) if kind == "record" else None
            found = seen["entries"] if seen else [court.get(one), court.get(other)]
            before = history[0]["facts"] if history else [{}, {}]
            shown = [(e or b).get("name") for e, b in zip(found, before, strict=True)]
            place = (found[0] or before[0]).get("place")
            sha = seen["facts_sha256"] if seen else digest({"entries": found}) if all(found) else None
        head = history[0] if history else None
        found = standing(history)
        out.append({
            "kind": kind, "one": one, "other": other, "names": shown, "place": place, "method": method,
            "state": state(history, sha, done.get(one) == other or done.get(other) == one),
            "finding": (found or head or {}).get("finding"),
            "since": head["created_at"] if head else None,
        })  # fmt: skip
    order = ("proposed", "changed", "suggested", "checked", "merged", "rejected", "withdrawn")
    return sorted(
        out, key=lambda p: (order.index(p["state"]), p["kind"], p["place"] or "", p["one"], p["other"])
    )


def install(app: FastAPI, store, library) -> None:
    def refuse(error: Exception) -> HTTPException:
        return HTTPException(error.code if isinstance(error, Refused) else 409, str(error))

    def may(who: dict) -> dict:
        operator = who["operator"]
        return {
            "propose": "reviewer" in operator["roles"],
            "decide": "approver" in operator["roles"] and not operator.get("agent"),
            "email": who["email"],
        }

    @app.get("/api/identity")
    def identity_list(request: Request, state: str = "", kind: str = "", offset: int = 0, limit: int = 50):
        who = auth.current(request, store)
        every = waiting(store, library)
        chosen = [p for p in every if (not state or p["state"] == state) and (not kind or p["kind"] == kind)]
        offset, limit = max(offset, 0), min(max(limit, 1), 200)
        return {
            "pairs": chosen[offset : offset + limit],
            "total": len(chosen),
            "counts": dict(Counter(p["state"] for p in every)),
            "methods": METHODS,
            "may": may(who),
        }

    @app.get("/api/identity/{kind}")
    def identity_pair(request: Request, kind: str, a: str, b: str):
        who = auth.current(request, store)
        try:
            one, other = _ordered(kind, a, b)
        except Refused as error:
            raise refuse(error) from error
        pair = pair_id(kind, one, other)
        with store.engine.connect() as db:
            history = histories(db, [pair]).get(pair, [])
        now_ = compared(store, library, kind, one, other)
        if now_["missing"] and not history:
            raise HTTPException(404, f"There is no {kind} {now_['missing'][0]}")
        done = merged_into(library)
        merged = done.get(one) == other or done.get(other) == one
        people = {r["author"] for r in history} | {
            r["decision"]["decided_by"] for r in history if r["decision"]
        }
        found = standing(history)
        return {
            "kind": kind, "one": one, "other": other, **now_,
            # An entry that has gone is shown as the last finding saw it.
            "entries": [e or b for e, b in zip(now_["entries"], history[0]["facts"] if history else (None, None), strict=True)],
            "state": state(history, now_["facts_sha256"], merged),
            "method": history[0]["method"] if history else suggestions(library).get((kind, one, other), "chosen"),
            "methods": METHODS,
            "facts": list(FACTS[kind]),
            "findings": [f for f in IDENTITY_FINDINGS if kind == "record" or f != "related_edition"],
            "affected": [affected(store, library, e) if e and kind == "record" else None for e in now_["entries"]],
            "history": history,
            "in_force": found["revision"] if found else None,
            "places": {code: place.name for code, place in places().items()},
            "names_of": store.names(people),
            "may": may(who),
        }  # fmt: skip

    @app.post("/api/identity/{kind}")
    def identity_propose(request: Request, kind: str, a: str, b: str, body: dict = JSON_BODY):
        who = auth.current(request, store, write=True, role="reviewer")
        try:
            return propose(store, library, who, kind, a, b, body)
        except (Refused, Conflict) as error:
            raise refuse(error) from error

    @app.post("/api/identity/{kind}/decision")
    def identity_decide(request: Request, kind: str, a: str, b: str, body: dict = JSON_BODY):
        who = auth.current(request, store, write=True)
        try:
            return decide(store, library, who, kind, a, b, body)
        except (Refused, Conflict) as error:
            raise refuse(error) from error
