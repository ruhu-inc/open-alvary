"""Changes by the series their record was published in (M11b-02): how the log is read by series.

Stage 1 of the series register: the tables exist (migration 0087) and this is the one query that reads
them. Nothing writes a route yet, and nothing serves this.

A change has a row in ``change_event_series`` for each series its record was in when it was recorded
(``current``) or was moved out of by it (``left``). Reading by series walks that table's index in feed
order, one series at a time and no further than a page needs, joins the notices that go to every reader
whatever they filter by, and only then fetches the changes themselves: a change routed to two of the
series asked for is one position, not two, before the page is cut.

``honoured`` is the one test of whether a route may still be told (design 3.1, section 3): the record is
not held back now, and at least one appearance the route rests on has not since been denied. The feed,
the matcher, each send, each inbox read and each digest are to use this and nothing else.
"""

import os

from sqlalchemy import text

from changes.record import DISCLOSED_REASONS, corrected_summary, digest, namespace

TABLES = (
    "change_event",
    "change_event_series",
    "change_event_series_support",
    "series_hold",
    "series_denial",
    "series_window",
)
POSITION = "publication_revision, event_id, event_revision"
# A withdrawal that names nothing reaches every reader (changes.feed.Filters.sql has the same words).
NOTICE = (
    "e.event_type = 'withdrawal' AND ((e.version_id IS NULL"
    " AND coalesce(e.payload #>> '{withdrawal,reason_code}', '') <> 'merged')"
    " OR coalesce(e.payload #>> '{withdrawal,reason_code}', '') <> ALL(:disclosed))"
)


def tables(conn) -> dict[str, str]:
    ns = namespace(conn)
    return {name: ns.qualified(conn, "changes", name) for name in TABLES}


def honoured(t: dict[str, str]) -> str:
    """SQL, true for a change ``e`` with a route to one of ``:series`` that may still be told. Every
    route has the appearances it rests on, so those rows say both that the route exists and whether it
    stands. Asked of one change at a time, each part an index lookup: a set-based form of the same test
    was nine times slower on a page of 2,000 (stage 1 scale proof, 2026-12-25)."""
    return (
        f"(NOT EXISTS (SELECT 1 FROM {t['series_hold']} h WHERE h.work_id = e.work_id)"
        f" AND EXISTS (SELECT 1 FROM {t['change_event_series_support']} s WHERE s.event_id = e.event_id"
        " AND s.event_revision = e.event_revision AND s.series_id = ANY(:series)"
        f" AND NOT EXISTS (SELECT 1 FROM {t['series_denial']} d WHERE d.work_id = e.work_id"
        " AND (d.occurrence_id IS NULL OR d.occurrence_id = s.occurrence_id)"
        " AND e.publication_revision <= d.through_revision)))"
    )


def page_sql(t: dict[str, str]) -> str:
    """One page of the log for ``:series``, after position (:r, :e, :v) and up to revision :h, at most
    :budget positions: the changes routed to any of the series, and the notices for everyone. Each row
    says whether it is a notice and whether its route is honoured; a routed change that is not honoured
    is a position passed, never a change served.

    Each series is walked in its own index order, for one page at most, so a read costs a page for each
    series asked for however long the log is. (Asked as one merged walk of all the series, PostgreSQL
    read every route of each of them and sorted: stage 1 scale proof, 2026-12-25.) A change routed to
    two of the series is one position before the page is cut. The page is complete to its last position:
    a series or the notices with more than a page to give has given a page of positions up to there."""
    after = f"({POSITION}) > (:r, CAST(:e AS uuid), :v) AND publication_revision <= :h"
    return (
        f"WITH routed AS (SELECT DISTINCT {POSITION} FROM unnest(CAST(:series AS text[])) wanted(series_id)"
        f" CROSS JOIN LATERAL (SELECT {POSITION} FROM {t['change_event_series']} r"
        f" WHERE r.series_id = wanted.series_id AND {after} ORDER BY {POSITION} LIMIT :budget) one),"
        f" notices AS (SELECT {POSITION} FROM {t['change_event']} e WHERE {after} AND {NOTICE}"
        f" ORDER BY {POSITION} LIMIT :budget),"
        f" page AS (SELECT {POSITION} FROM routed UNION SELECT {POSITION} FROM notices"
        f" ORDER BY {POSITION} LIMIT :budget)"
        f" SELECT e.*, ({NOTICE}) AS series_notice, {honoured(t)} AS series_honoured"
        # Each change of the page is fetched by its key: asked as a plain join, a small log is read whole.
        f" FROM page p CROSS JOIN LATERAL (SELECT * FROM {t['change_event']} one"
        " WHERE one.event_id = p.event_id AND one.event_revision = p.event_revision OFFSET 0) e"
        " ORDER BY e.publication_revision, e.event_id, e.event_revision"
    )


def page_params(series: list[str], position: tuple, high: int, budget: int) -> dict:
    return {
        "series": sorted(set(series)),
        "r": position[0],
        "e": str(position[1]),
        "v": position[2],
        "h": high,
        "budget": budget,
        "disclosed": list(DISCLOSED_REASONS),
    }


def page(conn, series: list[str], position: tuple, high: int, budget: int) -> list[dict]:
    """The rows of page_sql, in feed order. Fewer than ``budget`` rows means the log is read to ``high``."""
    params = page_params(series, position, high, budget)
    rows = conn.execute(text(page_sql(tables(conn))), params)
    return [dict(row) for row in rows.mappings()]


# --- recording (stage 3) --------------------------------------------------------------------------------
#
# changes.record.publish calls ``plan`` once it has compared the records a write concerns, and ``write``
# once their changes are in the log. Between them, each record's publications as the catalogue has them
# (corpus.source_publication) are compared with those last recorded (publication_state):
#
# - every change of a record is routed to the series the record is in, with the publications each route
#   rests on (change_event_series, change_event_series_support);
# - a publication added, corrected, moved or taken away is said as a correction of the record naming
#   ``publications``, joined to the record's own correction in that write where there is one;
# - nothing is said of a record held now, of a publication withdrawn in confidence, of what a record gained
#   while it was held or by a merge, or of a historic publication of a record public before recording began.

RECORDER = ("change_event", "published_state", "change_event_series", "change_event_series_support",
            "publication_state", "publication_state_occurrence", "series_window", "series_hold",
            "series_denial")  # fmt: skip
PUBLICATIONS = "publications"


def recording() -> bool:
    """Whether changes are routed to series (CHANGES_COLLECTION_RECORDING). On: the first publishing run
    that finds the tables writes the start, which never moves. Turned off only for a faulty writer, which
    declares a gap for as long as it is off."""
    return os.getenv("CHANGES_COLLECTION_RECORDING", "on").strip().lower() != "off"


def serving() -> bool:
    """Whether series are served (CHANGES_COLLECTION_FILTER). Off hides the series routes; recording goes
    on, and a record still says where it was published."""
    return os.getenv("CHANGES_COLLECTION_FILTER", "on").strip().lower() != "off"


def _recorder_tables(conn) -> dict[str, str] | None:
    ns = namespace(conn)
    t = {name: ns.qualified(conn, "changes", name) for name in RECORDER}
    for name in ("source_publication", "source_series"):
        t[name] = ns.qualified(conn, "corpus", name)
    if conn.scalar(text("SELECT to_regclass(:t)"), {"t": t["change_event_series"]}) is None:
        return None
    return t


def _sets(conn, t, works=None) -> dict[str, dict]:
    """Each record's publications as the catalogue has them: {work: {occurrence: facts}}. A duplicate
    series is the series it duplicates."""
    rows = conn.execute(
        text(
            "SELECT p.work_id, p.occurrence_id, coalesce(s.duplicate_of, p.series_id) AS series_id, p.facts_hash,"
            f" p.historic, p.published_revision, p.origin_work_id FROM {t['source_publication']} p"
            f" JOIN {t['source_series']} s USING (series_id)"
            + ("" if works is None else " WHERE p.work_id = ANY(:w)")
        ),
        {} if works is None else {"w": sorted(works)},
    )
    found: dict[str, dict] = {}
    for row in rows.mappings():
        found.setdefault(row["work_id"], {})[row["occurrence_id"]] = dict(row)
    return found


def _set_hash(now: dict) -> str:
    return digest(sorted((o, f["series_id"], f["facts_hash"]) for o, f in now.items()))


def _save(conn, t, work: str, now: dict, revision: int, *, before_start: bool | None = None) -> None:
    """Keep a record's publications as now recorded. What it had before stays, marked as no longer there:
    taken away and added again is then known not to be new."""
    conn.execute(
        text(
            f"INSERT INTO {t['publication_state']} (work_id, public_before_start, set_hash) VALUES (:w, :b, :h)"
            " ON CONFLICT (work_id) DO UPDATE SET set_hash = EXCLUDED.set_hash, updated_at = statement_timestamp()"
        ),
        {"w": work, "b": bool(before_start), "h": _set_hash(now)},
    )
    conn.execute(
        text(
            f"UPDATE {t['publication_state_occurrence']} SET present = false WHERE work_id = :w AND present"
        ),
        {"w": work},
    )
    for occurrence_id, facts in now.items():
        conn.execute(
            text(
                f"INSERT INTO {t['publication_state_occurrence']} (work_id, occurrence_id, series_id, facts_hash,"
                " historic, published_revision, present, first_seen_revision) VALUES (:w, :o, :s, :h, :c, :p, true, :r)"
                " ON CONFLICT (work_id, occurrence_id) DO UPDATE SET series_id = EXCLUDED.series_id,"
                " facts_hash = EXCLUDED.facts_hash, historic = EXCLUDED.historic,"
                " published_revision = EXCLUDED.published_revision, present = true"
            ),
            {"w": work, "o": occurrence_id, "s": facts["series_id"], "h": facts["facts_hash"],
             "c": facts["historic"], "p": facts["published_revision"], "r": max(revision, 1)},
        )  # fmt: skip


def _baseline(conn, t, reached: int, *, at_start: bool) -> None:
    """Take every public record's publications as they stand, saying nothing. At the start, every record
    then public is marked so, for good; after a gap, a record first seen was published in the gap."""
    sets = _sets(conn, t)
    public = set(conn.scalars(text(f"SELECT work_id FROM {t['published_state']} WHERE visible")))
    known = set(conn.scalars(text(f"SELECT work_id FROM {t['publication_state']}")))
    # A record held now waits: what is kept of it stays as it was before the hold.
    held = set(conn.scalars(text(f"SELECT work_id FROM {t['series_hold']}")))
    for work in sorted((public | known) - held):
        _save(conn, t, work, sets.get(work, {}) if work in public else {}, reached, before_start=at_start)


def plan(rec, scope: set[str], now: dict, previous: dict) -> dict | None:
    """Compare the publications of the records in ``scope`` and add to ``rec.events`` what is to be said of
    them. Returns what ``write`` needs, or None where nothing is recorded by this write."""
    conn = rec.conn
    t = _recorder_tables(conn)
    if t is None:
        return None
    start = conn.execute(text(f"SELECT from_revision FROM {t['series_window']} WHERE kind = 'start'")).first()
    gap = conn.scalar(
        text(
            f"SELECT window_id FROM {t['series_window']} WHERE kind = 'recording_gap' AND to_revision IS NULL"
        )
    )
    reached = conn.scalar(text(f"SELECT coalesce(max(publication_revision), 0) FROM {t['change_event']}"))
    if not recording():
        if start is not None and gap is None:
            # The emergency stop: from here, changes are not routed, and that is said (change-coverage).
            conn.execute(
                text(
                    f"INSERT INTO {t['series_window']} (kind, from_revision, from_at, reason) VALUES"
                    " ('recording_gap', :r, statement_timestamp(), 'recording turned off')"
                ),
                {"r": reached},
            )
        return None
    if start is None:
        # The first write with recording on: the start, written once and never moved, even when there is
        # nothing yet to record.
        conn.execute(
            text(
                f"INSERT INTO {t['series_window']} (kind, from_revision, from_at) VALUES"
                " ('start', :r, statement_timestamp())"
            ),
            {"r": reached},
        )
        _baseline(conn, t, reached, at_start=True)
        return None
    if gap is not None:
        conn.execute(
            text(
                f"UPDATE {t['series_window']} SET to_revision = :r, to_at = statement_timestamp()"
                " WHERE window_id = :g"
            ),
            {"r": reached, "g": gap},
        )
        _baseline(conn, t, reached, at_start=False)
        return None

    works = sorted(scope)
    held = set(
        conn.scalars(text(f"SELECT work_id FROM {t['series_hold']} WHERE work_id = ANY(:w)"), {"w": works})
    )
    sets = _sets(conn, t, works)
    states = {
        row["work_id"]: row
        for row in conn.execute(
            text(
                f"SELECT work_id, public_before_start, updated_at FROM {t['publication_state']}"
                " WHERE work_id = ANY(:w)"
            ),
            {"w": works},
        ).mappings()
    }
    recorded: dict[str, dict] = {}
    for row in conn.execute(
        text(f"SELECT * FROM {t['publication_state_occurrence']} WHERE work_id = ANY(:w)"), {"w": works}
    ).mappings():
        recorded.setdefault(row["work_id"], {})[row["occurrence_id"]] = dict(row)
    denials: dict[str, list] = {}
    for row in conn.execute(
        text(
            f"SELECT work_id, occurrence_id, reason, recorded_at FROM {t['series_denial']} WHERE work_id = ANY(:w)"
        ),
        {"w": works},
    ).mappings():
        denials.setdefault(row["work_id"], []).append(row)

    routes, saves = [], {}
    for work in works:
        if work in held or work in rec.hushed:
            continue  # nothing is said of it, and what is kept of it waits for its next comparison
        state = states.get(work)
        public = work in now
        was_public = bool((previous.get(work) or {}).get("visible"))
        if state is None and not public:
            continue
        current = sets.get(work, {}) if public else {}
        before = {o: f for o, f in recorded.get(work, {}).items() if f["present"]}
        seen = set(recorded.get(work, {}))
        since = state["updated_at"] if state else None

        def newer(reason, occurrence=None, _work=work, _since=since):
            return any(
                d["reason"] == reason
                and (occurrence is None or d["occurrence_id"] == occurrence)
                and (_since is None or d["recorded_at"] > _since)
                for d in denials.get(_work, ())
            )

        events = [e for e in rec.events if e["work_id"] == work]
        saves[work] = current
        if not public:
            # Gone: a merge's withdrawal is told to those who follow the series the record was in. Any
            # other whole-record withdrawal goes to everyone as it always has, and has no route.
            if work in rec.merged and work not in rec.confidential:
                for event in events:
                    if event["event_type"] == "withdrawal":
                        routes += _routes(event, before, "left", caused=set())
            continue
        after_hold = newer("held")
        first = not was_public  # published by this write: its publications are part of that news
        added = set(current) - set(before)
        gone = set(before) - set(current)
        altered = {o for o in set(current) & set(before)
                   if (current[o]["series_id"], current[o]["facts_hash"]) != (before[o]["series_id"], before[o]["facts_hash"])}  # fmt: skip
        told_added = {
            o for o in added
            if not after_hold
            and not first
            and current[o]["origin_work_id"] == work  # what a merge brings is not news of the kept record
            and not (current[o]["historic"] and state is not None and state["public_before_start"] and o not in seen)
        }  # fmt: skip
        told_gone = {o for o in gone if not after_hold and not newer("confidential_withdrawal", o)}
        told_altered = set() if after_hold else altered
        carrier = None
        if told_added or told_gone or told_altered:
            carrier = next((e for e in events if e["event_type"] == "metadata_corrected"), None)
            title = now[work]["projection"].get("title")
            if carrier is None:
                carrier = rec.add(
                    "metadata_corrected",
                    f"{work}:pub:{_set_hash(current)[:16]}",
                    work,
                    now[work],
                    changed=[PUBLICATIONS],
                    summary=corrected_summary(title, [PUBLICATIONS]),
                )
                events.append(carrier)
            else:
                fields = sorted({*carrier["payload"]["changed_fields"], PUBLICATIONS})
                carrier["payload"]["changed_fields"] = fields
                carrier["payload"]["summary"] = corrected_summary(title, fields)
        for event in events:
            mine = event is carrier
            routes += _routes(
                event, current, "current", caused=(told_added | told_altered) if mine else set()
            )
            if mine:
                # The series it left: of the publications taken away or moved, those that may be told.
                left = {o: before[o] for o in told_gone | told_altered}
                stays = {f["series_id"] for f in current.values()}
                routes += _routes(event, {o: f for o, f in left.items() if f["series_id"] not in stays}, "left",
                                  caused=set(left))  # fmt: skip
    return {"t": t, "routes": routes, "saves": saves, "reached": reached}


def _routes(event: dict, publications: dict, role: str, *, caused: set) -> list[dict]:
    """A change's routes to the series of these publications, each with the publications it rests on."""
    by_series: dict[str, list] = {}
    for occurrence_id, facts in sorted(publications.items()):
        by_series.setdefault(facts["series_id"], []).append(
            {
                "occurrence_id": occurrence_id,
                "occurrence_revision": facts["published_revision"],
                "caused": occurrence_id in caused,
            }  # fmt: skip
        )
    return [
        {"event": event, "series_id": s, "role": role, "support": support} for s, support in by_series.items()
    ]


def write(rec, planned: dict | None, revision: int | None) -> None:
    """Write the routes of the changes just logged under ``revision`` (None where the write logged none),
    and keep each compared record's publications."""
    if planned is None:
        return
    conn, t = rec.conn, planned["t"]
    for route in planned["routes"] if revision is not None else ():
        key = {
            "e": route["event"]["event_id"],
            "v": route["event"]["event_revision"],
            "s": route["series_id"],
        }
        conn.execute(
            text(
                f"INSERT INTO {t['change_event_series']} (event_id, event_revision, series_id, role,"
                " publication_revision) VALUES (:e, :v, :s, :role, :r)"
            ),
            key | {"role": route["role"], "r": revision},
        )
        for support in route["support"]:
            conn.execute(
                text(
                    f"INSERT INTO {t['change_event_series_support']} (event_id, event_revision, series_id,"
                    " occurrence_id, occurrence_revision, caused) VALUES (:e, :v, :s, :occurrence_id,"
                    " :occurrence_revision, :caused)"
                ),
                key | support,
            )
    for work, now in planned["saves"].items():
        _save(conn, t, work, now, revision or planned["reached"])
