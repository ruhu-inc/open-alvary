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

from sqlalchemy import text

from changes.record import DISCLOSED_REASONS, namespace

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
