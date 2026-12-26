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
from datetime import UTC, datetime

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


def honoured(t: dict[str, str], series: str = "ANY(:series)") -> str:
    """SQL, true for a change ``e`` with a route to one of ``:series`` that may still be told. Every
    route has the appearances it rests on, so those rows say both that the route exists and whether it
    stands. Asked of one change at a time, each part an index lookup: a set-based form of the same test
    was nine times slower on a page of 2,000 (stage 1 scale proof, 2026-12-25)."""
    return (
        f"(NOT EXISTS (SELECT 1 FROM {t['series_hold']} h WHERE h.work_id = e.work_id)"
        f" AND EXISTS (SELECT 1 FROM {t['change_event_series_support']} s WHERE s.event_id = e.event_id"
        f" AND s.event_revision = e.event_revision AND s.series_id = {series}"
        # A record's hold denies by the record; a withdrawal in confidence by the appearance, under
        # whichever ID the change was recorded: a record merged since keeps its own (KW-SR-02).
        f" AND NOT EXISTS (SELECT 1 FROM {t['series_denial']} d WHERE d.work_id = e.work_id"
        " AND d.occurrence_id IS NULL AND e.publication_revision <= d.through_revision)"
        f" AND NOT EXISTS (SELECT 1 FROM {t['series_denial']} d WHERE d.occurrence_id = s.occurrence_id"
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
    of_route = ", ".join(f"r.{column.strip()}" for column in POSITION.split(","))
    return (
        # A route that may no longer be told is left out before the page is cut, so that how many there
        # are changes neither where a page ends nor whether another is offered (W09).
        f"WITH routed AS (SELECT DISTINCT {POSITION} FROM unnest(CAST(:series AS text[])) wanted(series_id)"
        f" CROSS JOIN LATERAL (SELECT {of_route} FROM {t['change_event_series']} r"
        f" JOIN {t['change_event']} e ON e.event_id = r.event_id AND e.event_revision = r.event_revision"
        f" WHERE r.series_id = wanted.series_id AND ({of_route}) > (:r, CAST(:e AS uuid), :v)"
        f" AND r.publication_revision <= :h AND {honoured(t, 'r.series_id')}"
        f" ORDER BY {of_route} LIMIT :budget) one),"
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


# --- reading by series (stage 5) -------------------------------------------------------------------------
#
# A duplicate's ID is the series it duplicates, both ways (owner, D14): a filter on either selects the
# routes recorded under both, and a change says the real series. ``families`` does the first, ``told``
# the second. ``public`` is what may be named: the same rule as the series routes (api.series), read from
# live catalogue rights on this connection.

FOLLOWING = (
    "You will hear about changes to records that Open Alvary holds and has linked to this series, from"
    " {since}. Not every issue is held, and not every record is linked yet. The first historic link to a"
    " record already public when recording began sends no alert. Changes to a whole place's coverage are not included."
)
NOT_BEGUN = "the day recording by series begins"
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December")  # fmt: skip


def following(since) -> str:
    """The fixed words shown wherever a series can be followed (design, section 4), with the day recording
    by series began."""
    day = f"{since.day} {MONTHS[since.month - 1]} {since.year}" if since else NOT_BEGUN
    return FOLLOWING.format(since=day)


def _reading(conn) -> dict[str, str] | None:
    ns = namespace(conn)
    t = tables(conn)
    for name in ("source_series", "source_series_name", "source_publication"):
        t[name] = ns.qualified(conn, "corpus", name)
    if conn.scalar(text("SELECT to_regclass(:t)"), {"t": t["change_event_series"]}) is None:
        return None
    return t


def families(conn, ids) -> dict[str, tuple[str, tuple[str, ...]]]:
    """For each ID: the series it is (itself, or the one it duplicates) and every ID recorded for that
    series. An ID that is not known is its own."""
    ids = sorted(set(ids))
    t = _reading(conn) if ids else None
    if t is None:
        return {i: (i, (i,)) for i in ids}
    real = {i: i for i in ids} | dict(
        conn.execute(
            text(
                f"SELECT series_id, coalesce(duplicate_of, series_id) FROM {t['source_series']}"
                " WHERE series_id = ANY(:ids)"
            ),
            {"ids": ids},
        ).all()
    )
    members: dict[str, set[str]] = {r: {r} for r in real.values()}
    for series_id, of in conn.execute(
        text(f"SELECT series_id, duplicate_of FROM {t['source_series']} WHERE duplicate_of = ANY(:ids)"),
        {"ids": sorted(members)},
    ):
        members[of].add(series_id)
    return {i: (real[i], tuple(sorted(members[real[i]]))) for i in ids}


def public(conn, ids=None, *, jurisdiction: str | None = None) -> dict[str, dict]:
    """The series among ``ids`` (or of a place) that are public now, by ID: listed, of a kind shown, and
    with a public record that is not held. One that is unknown, not checked, a duplicate or without such
    a record is absent, with nothing to tell them apart. Nothing is counted (owner, D6, D7, D13)."""
    from api.repositories import LegacyRepository
    from api.series import PUBLIC_KINDS, Series, has_candidate, shown_name

    t = _reading(conn)
    if t is None or (ids is not None and not ids):
        return {}
    rows = conn.execute(
        text(
            f"SELECT s.series_id, s.kind, s.languages, s.jurisdiction_id FROM {t['source_series']} s"
            " WHERE s.listed AND s.kind = ANY(:kinds) AND "
            + ("s.series_id = ANY(:ids)" if ids is not None else "s.jurisdiction_id = :place")
            + f" AND {has_candidate(t)} ORDER BY s.series_id"
        ),
        {"kinds": list(PUBLIC_KINDS)}
        | ({"ids": sorted(set(ids))} if ids is not None else {"place": jurisdiction}),
    ).mappings()
    # The recorder can lag a rights change. Ask the same live question as detail.
    reader = Series(LegacyRepository(conn), datetime.now(UTC))
    found = {r["series_id"]: dict(r) for r in rows if reader.has_public_record(r["series_id"])}
    names: dict[str, list] = {}
    for row in conn.execute(
        text(
            f"SELECT series_id, language, name, role FROM {t['source_series_name']} WHERE series_id = ANY(:s)"
            " ORDER BY series_id, position"
        ),
        {"s": sorted(found)},
    ).mappings():
        names.setdefault(row["series_id"], []).append(row)
    return {
        s: {"id": s, "name": shown_name(names.get(s, ()), r["languages"]), "kind": r["kind"],
            "jurisdiction_id": r["jurisdiction_id"]}
        for s, r in found.items()
    }  # fmt: skip


def told(conn, events) -> dict[tuple, dict]:
    """For each change (event ID, revision): the series its routes may still be told for, under the ID
    each series has now. ``any``: every such series, for matching; ``current``: those the record was in
    when the change was recorded, which a change may name. The one test (``honoured``) decides."""
    keys = {(e["event_id"], e["event_revision"]) for e in events}
    t = _reading(conn) if keys else None
    found = {key: {"any": set(), "current": set()} for key in keys}
    if t is None:
        return found
    rows = conn.execute(
        text(
            "SELECT r.event_id, r.event_revision, r.role, coalesce(d.duplicate_of, r.series_id) AS series_id"
            f" FROM {t['change_event_series']} r JOIN {t['change_event']} e ON e.event_id = r.event_id"
            f" AND e.event_revision = r.event_revision LEFT JOIN {t['source_series']} d"
            " ON d.series_id = r.series_id WHERE r.event_id = ANY(:ids) AND " + honoured(t, "r.series_id")
        ),
        {"ids": sorted({k[0] for k in keys}, key=str)},
    )
    for row in rows.mappings():
        key = (row["event_id"], row["event_revision"])
        if key in found:
            found[key]["any"].add(row["series_id"])
            if row["role"] == "current":
                found[key]["current"].add(row["series_id"])
    return found


def stands(conn, event: dict, filters: dict, reasons: dict | None = None) -> bool:
    """Whether what a monitor matched may still be told to it: always, unless it matched by a series,
    and then only while the change's route to one of those series is honoured. A notice that goes to
    everyone has no route and always stands. Asked again at each inbox read, digest and webhook send.

    ``reasons``: what the match was recorded with (the inbox item's match_reasons): the dimensions it
    matched and the series followed then. The match is judged by those, not by the monitor's filters
    today: a monitor that has since stopped following the series is still told nothing that the series
    alone brought it (W07). Without them, the monitor's filters as saved are asked."""
    if notice(event):
        return True
    matched = (reasons or {}).get("matched")
    if matched is not None and "collection" not in matched:
        return True
    followed = (reasons or {}).get("collection") or (filters or {}).get("collection") or ()
    if not followed:
        return matched is None  # matched by a series that nothing names any more: not told
    wanted = {real for real, _ in families(conn, followed).values()}
    return bool(told(conn, [event])[(event["event_id"], event["event_revision"])]["any"] & wanted)


def notice(event: dict) -> bool:
    """A withdrawal that names nothing and reaches every reader (changes.feed._notice has the same test)."""
    if event["event_type"] != "withdrawal":
        return False
    reason = ((event.get("payload") or {}).get("withdrawal") or {}).get("reason_code")
    if reason == "merged":
        return False
    return event.get("version_id") is None or reason not in DISCLOSED_REASONS


def windows(conn) -> dict:
    """When recording by series began, and the periods since in which it was not recorded (a gap) or the
    filter was switched off."""
    t = _reading(conn)
    found = {"start": None, "recording_gap": [], "filter_off": []}
    if t is None:
        return found
    for row in conn.execute(text(f"SELECT * FROM {t['series_window']} ORDER BY window_id")).mappings():
        if row["kind"] == "start":
            found["start"] = dict(row)
        else:
            found[row["kind"]].append(dict(row))
    return found


def note_serving(conn, reached: int) -> None:
    """Keep the record of when the filter was off (CHANGES_COLLECTION_FILTER): the matcher opens a period
    at the position it has reached when it first finds the filter off, and closes it when it is on
    again. Monitors that follow a series match nothing inside it, and nothing is sent for it later."""
    t = _reading(conn)
    if t is None:
        return
    open_id = conn.scalar(
        text(f"SELECT window_id FROM {t['series_window']} WHERE kind = 'filter_off' AND to_revision IS NULL")
    )
    if not serving() and open_id is None:
        conn.execute(
            text(
                f"INSERT INTO {t['series_window']} (kind, from_revision, from_at, reason) VALUES"
                " ('filter_off', :r, statement_timestamp(), 'the collection filter was switched off')"
                " ON CONFLICT (kind) WHERE to_revision IS NULL DO NOTHING"
            ),
            {"r": reached},
        )
    elif serving() and open_id is not None:
        conn.execute(
            text(
                f"UPDATE {t['series_window']} SET to_revision = greatest(:r, from_revision),"
                " to_at = statement_timestamp() WHERE window_id = :w AND to_revision IS NULL"
            ),
            {"r": reached, "w": open_id},
        )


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
    from api.series import PUBLIC_KINDS, SHOWN_SCOPE

    rows = conn.execute(
        text(
            "SELECT p.work_id, p.occurrence_id, coalesce(s.duplicate_of, p.series_id) AS series_id, p.facts_hash,"
            f" p.historic, p.published_revision, p.origin_work_id FROM {t['source_publication']} p"
            # An appearance scoped more narrowly than a language edition is shown nowhere in this
            # version, so it supplies no route and causes no change either (W10).
            f" JOIN {t['source_series']} s USING (series_id)"
            f" JOIN {t['source_series']} real ON real.series_id = coalesce(s.duplicate_of, s.series_id)"
            f" WHERE real.listed AND real.kind = ANY(:shown) AND {SHOWN_SCOPE}"
            f" AND NOT EXISTS (SELECT 1 FROM {t['series_hold']} h WHERE h.work_id IN (p.work_id, p.origin_work_id))"
            + ("" if works is None else " AND p.work_id = ANY(:w)")
        ),
        {"shown": list(PUBLIC_KINDS)} | ({} if works is None else {"w": sorted(works)}),
    )
    found: dict[str, dict] = {}
    for row in rows.mappings():
        found.setdefault(row["work_id"], {})[row["occurrence_id"]] = dict(row)
    return found


def _set_hash(now: dict) -> str:
    return digest(sorted((o, f["series_id"], f["facts_hash"]) for o, f in now.items()))


# What is kept of each publication of a record, and compared to tell whether anything of it differs.
KEPT = ("series_id", "facts_hash", "historic", "published_revision")


def _save(conn, t, work: str, now: dict | None, revision: int, *, before_start: bool | None = None) -> None:
    """Keep a record's publications as now recorded. What it had before stays, marked as no longer there:
    taken away and added again is then known not to be new. ``now`` None: they are as recorded, and only
    the moment they were compared is kept."""
    if now is None:
        conn.execute(
            text(
                f"UPDATE {t['publication_state']} SET updated_at = statement_timestamp() WHERE work_id = :w"
            ),
            {"w": work},
        )
        return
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
    # The filter switched off or on again is noted by the first write that finds it so, at the position
    # the log had reached, and not only by the matcher's next pass: what is written after the switch is
    # on the right side of it (W08).
    note_serving(conn, reached)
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
    if start is None or gap is not None:
        # The first write with recording on, or the first after a gap: nothing of this write is routed,
        # and the start or the gap's end is put at this write's own position (``write``), so that every
        # change left unrouted is inside what is declared (W11).
        return {"t": t, "routes": [], "saves": {}, "reached": reached, "seen": None,
                "boundary": "start" if start is None else gap}  # fmt: skip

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
    # A series found since to be another's duplicate is that series: what was recorded under its ID is
    # read as the real one, so resolving a duplicate is not a move and is not news.
    kept = sorted({f["series_id"] for found in recorded.values() for f in found.values()})
    resolved = dict(
        conn.execute(
            text(
                f"SELECT series_id, duplicate_of FROM {t['source_series']} WHERE series_id = ANY(:s)"
                " AND duplicate_of IS NOT NULL"
            ),
            {"s": kept},
        ).all()
    )
    for found in recorded.values():
        for facts in found.values():
            facts["series_id"] = resolved.get(facts["series_id"], facts["series_id"])
    denials: dict[str, list] = {}
    for row in conn.execute(
        text(
            f"SELECT work_id, occurrence_id, reason, recorded_at FROM {t['series_denial']} WHERE work_id = ANY(:w)"
        ),
        {"w": works},
    ).mappings():
        denials.setdefault(row["work_id"], []).append(row)

    routes, saves, shown = [], {}, {}
    # The changes of each record, grouped once: a run compares tens of thousands of records (W19).
    of_work: dict[str, list] = {}
    for event in rec.events:
        of_work.setdefault(event["work_id"], []).append(event)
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

        events = of_work.get(work, [])
        # Kept as it is where nothing of it differs (a replay, a record edited elsewhere): only the
        # moment of the comparison is written, not each publication again.
        same = (
            state is not None
            and set(before) == set(current)
            and all(all(before[o][k] == current[o][k] for k in KEPT) for o in current)
        )
        saves[work], shown[work] = None if same else current, current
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
            # Of the publications taken away or moved, those that may be told: each is a cause of this
            # correction, kept on the route even where another publication keeps the record in the
            # series, so that a cause denied later is not told by the one that stays (W05).
            left = {o: before[o] for o in told_gone | told_altered} if mine else {}
            routes += _routes(
                event, current, "current", caused=(told_added | told_altered) if mine else set(), causes=left
            )
            if mine:
                stays = {f["series_id"] for f in current.values()}
                routes += _routes(event, {o: f for o, f in left.items() if f["series_id"] not in stays}, "left",
                                  caused=set(left))  # fmt: skip
    # What the recorder adds after this (links, provisions, memberships, findings, references) is
    # routed by ``write``, from here on in its list.
    return {"t": t, "routes": routes, "saves": saves, "shown": shown, "reached": reached,
            "seen": len(rec.events), "boundary": None}  # fmt: skip


def _later(rec, planned: dict) -> list[dict]:
    """The routes of the changes the recorder added after ``plan``: a link, a provision's change, a
    membership, a finding or a reviewed reference, each on a record that may be outside the write's own
    (W14, AG-WHOLE-02). Each goes to the series its record is in now. Nothing is routed for a record
    that is held, not public, or being withdrawn for a reason that is not told."""
    late = [e for e in rec.events[planned["seen"] :] if e.get("work_id")]
    if not late:
        return []
    conn, t = rec.conn, planned["t"]
    sets = dict(planned["shown"])
    need = sorted({e["work_id"] for e in late} - set(sets))
    if need:
        held = set(
            conn.scalars(text(f"SELECT work_id FROM {t['series_hold']} WHERE work_id = ANY(:w)"), {"w": need})
        )
        public = set(
            conn.scalars(
                text(f"SELECT work_id FROM {t['published_state']} WHERE work_id = ANY(:w) AND visible"),
                {"w": need},
            )
        )
        found = _sets(conn, t, need)
        for work in need:
            if work in public and work not in held and work not in rec.hushed:
                sets[work] = found.get(work, {})
    routes = []
    for event in late:
        routes += _routes(event, sets.get(event["work_id"], {}), "current", caused=set())
    return routes


def _routes(event: dict, publications: dict, role: str, *, caused: set, causes=None) -> list[dict]:
    """A change's routes to the series of these publications, each with the publications it rests on.
    ``causes``: publications that are the change's news and no longer among these; each is kept, as a
    cause, on the route to its series where the record is still in it."""
    by_series: dict[str, list] = {}
    for occurrence_id, facts in sorted(publications.items()):
        by_series.setdefault(facts["series_id"], []).append(
            {
                "occurrence_id": occurrence_id,
                "occurrence_revision": facts["published_revision"],
                "caused": occurrence_id in caused,
            }  # fmt: skip
        )
    for occurrence_id, facts in sorted((causes or {}).items()):
        support = by_series.get(facts["series_id"])
        if support is not None and all(s["occurrence_id"] != occurrence_id for s in support):
            support.append(
                {
                    "occurrence_id": occurrence_id,
                    "occurrence_revision": facts["published_revision"],
                    "caused": True,
                }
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
    if planned["boundary"] is not None:
        at = revision or planned["reached"]
        if planned["boundary"] == "start":
            conn.execute(
                text(
                    f"INSERT INTO {t['series_window']} (kind, from_revision, from_at) VALUES"
                    " ('start', :r, statement_timestamp())"
                ),
                {"r": at},
            )
        else:
            conn.execute(
                text(
                    f"UPDATE {t['series_window']} SET to_revision = greatest(:r, from_revision),"
                    " to_at = statement_timestamp() WHERE window_id = :g"
                ),
                {"r": at, "g": planned["boundary"]},
            )
        _baseline(conn, t, at, at_start=planned["boundary"] == "start")
        return
    routes = [*planned["routes"], *_later(rec, planned)] if revision is not None else []
    for route in routes:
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
