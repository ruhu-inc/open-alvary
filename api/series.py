"""The series register as the public reads it (M11b-02, stage 4): where a record was published, and
the series themselves.

Publishing copies what reviewers checked into ``corpus.source_series`` (with its names and relations)
and ``corpus.source_publication`` (operations.series). Everything here is worked out when it is asked
for, from those rows and from what is public at that moment, so nothing is kept that a withdrawal would
have to reach:

- a record's ``publications`` are its appearances in series that are shown, never those of a record
  held back now (``changes.series_hold``);
- a series is public only while it is listed (checked, and itself the series, not another's duplicate),
  of a kind shown in this version, and at least one public record that is not held appears in it
  (owner, D6 and D7, 2026-12-25). An unknown, proposed, duplicate or empty series answers exactly as
  one that does not exist;
- a duplicate's appearances are shown under the series it duplicates;
- nothing is counted (owner, D13).
"""

from sqlalchemy import text

from changes.record import namespace
from rights.policy import decide
from schema.public import PublicationView, SeriesName, SeriesRef, SeriesRelation, SeriesView

# Gazettes and official journals first; law reports and court records wait (owner, D7).
PUBLIC_KINDS = ("gazette", "gazette_supplement", "journal_officiel")
PRINTED = ("name", "number", "second_number", "volume", "part", "issue", "date", "pages", "notice")
# A series is told public by the first of its records found public; they are read this many at a time,
# to the end. A list gives at most MAX_SERIES series, counted after the ones that are not public are
# left out: how many of those there are changes nothing a reader is given (W18).
CANDIDATES = 200
MAX_SERIES = 500
# An appearance of the whole record, or of one language edition of it. One scoped more narrowly (a single
# text) is not shown in this version.
SHOWN_SCOPE = "(p.scope IS NULL OR (p.scope - 'language') = '{}'::jsonb)"


def has_candidate(t: dict[str, str]) -> str:
    """Filter empty series in the initial query, before the list limit (W18).

    The register follows the catalogue gate columns of 0045. Use the same cheap
    checks as LegacyRepository.public_among. A positive answer still needs the
    live policy decision in has_public_record. The outer series is named s.
    """
    return (
        f"EXISTS (SELECT 1 FROM {t['source_series']} d"
        f" JOIN {t['source_publication']} p ON p.series_id = d.series_id"
        " JOIN sources ON sources.id = p.work_id AND sources.gate_identity"
        " JOIN rights ON rights.source_id = p.work_id AND rights.gate_public"
        f" WHERE (d.series_id = s.series_id OR d.duplicate_of = s.series_id) AND {SHOWN_SCOPE}"
        f" AND NOT EXISTS (SELECT 1 FROM {t['series_hold']} h"
        " WHERE h.work_id IN (p.work_id, p.origin_work_id)))"
    )


class SeriesUnavailable(LookupError):
    pass


class Series:
    """Read once per request, on the request's own connection."""

    def __init__(self, repository, now):
        self.repository, self.conn, self.now = repository, repository.connection, now
        self.t: dict[str, str] | None = None
        self._public: dict[str, bool] = {}
        if self.conn.dialect.name != "postgresql":
            return
        ns = namespace(self.conn)
        t = {
            name: ns.qualified(self.conn, "corpus", name)
            for name in (
                "source_series",
                "source_series_name",
                "source_series_relation",
                "source_publication",
            )
        } | {"series_hold": ns.qualified(self.conn, "changes", "series_hold")}
        if self.conn.scalar(text("SELECT to_regclass(:t)"), {"t": t["source_publication"]}) is not None:
            self.t = t

    # --- one record ---------------------------------------------------------------------------------

    def publications(self, work_id: str) -> tuple[PublicationView, ...]:
        """A public record's appearances in the series that are shown, oldest first; those with no date
        printed last."""
        if self.t is None:
            return ()
        t = self.t
        rows = list(
            self.conn.execute(
                text(
                    "SELECT p.occurrence_id, p.tied, p.scope, p.facts, s.series_id, s.kind, s.languages"
                    f" FROM {t['source_publication']} p JOIN {t['source_series']} d ON d.series_id = p.series_id"
                    f" JOIN {t['source_series']} s ON s.series_id = coalesce(d.duplicate_of, d.series_id)"
                    f" WHERE p.work_id = :w AND s.listed AND s.kind = ANY(:kinds) AND {SHOWN_SCOPE}"
                    f" AND NOT EXISTS (SELECT 1 FROM {t['series_hold']} h WHERE h.work_id IN (p.work_id, p.origin_work_id))"
                ),
                {"w": work_id, "kinds": list(PUBLIC_KINDS)},
            ).mappings()
        )
        if not rows:
            return ()
        names = self._names({row["series_id"] for row in rows})
        rows.sort(
            key=lambda r: (not r["facts"].get("date"), r["facts"].get("date") or "", r["occurrence_id"])
        )
        return tuple(
            PublicationView(
                series=SeriesRef(
                    id=row["series_id"],
                    name=shown_name(names.get(row["series_id"], ()), row["languages"]),
                    kind=row["kind"],
                ),
                **{key: row["facts"][key] for key in PRINTED if row["facts"].get(key)},
                language=(row["scope"] or {}).get("language"),
                # A link belongs to a republication alone: the record's own official link is its Details'.
                url=None if row["tied"] else row["facts"].get("url"),
            )
            for row in rows
        )

    # --- the series ---------------------------------------------------------------------------------

    def _names(self, series_ids) -> dict[str, list[dict]]:
        found: dict[str, list[dict]] = {}
        for row in self.conn.execute(
            text(
                f"SELECT series_id, language, name, role, used_from, used_to FROM {self.t['source_series_name']}"
                " WHERE series_id = ANY(:s) ORDER BY series_id, position"
            ),
            {"s": sorted(series_ids)},
        ).mappings():
            found.setdefault(row["series_id"], []).append(dict(row))
        return found

    def has_public_record(self, series_id: str) -> bool:
        """Whether a record that is public now, and not held, appears in the series or in a duplicate of
        it. The copy keeps no row of a record that is not public, so the first one read nearly always
        answers; the rest are read only where a record left public view since the last publishing run."""
        if series_id not in self._public:
            t, after, found = self.t, "", False
            while not found:
                works = self.conn.scalars(
                    text(
                        f"SELECT DISTINCT p.work_id FROM {t['source_publication']} p"
                        f" JOIN {t['source_series']} d ON d.series_id = p.series_id"
                        f" WHERE coalesce(d.duplicate_of, d.series_id) = :s AND {SHOWN_SCOPE}"
                        f" AND NOT EXISTS (SELECT 1 FROM {t['series_hold']} h WHERE h.work_id IN (p.work_id, p.origin_work_id))"
                        " AND p.work_id > :after ORDER BY p.work_id LIMIT :n"
                    ),
                    {"s": series_id, "n": CANDIDATES, "after": after},
                ).all()
                # Apply the catalogue gate in one query before reading any payload.
                candidates = self.repository.public_among(works)
                found = any(self._record_public(work) for work in works if work in candidates)
                if len(works) < CANDIDATES:
                    break
                after = works[-1]
            self._public[series_id] = found
        return self._public[series_id]

    def records(self, series_id: str, limit: int, offset: int) -> tuple[dict[str, dict], bool]:
        """One page of the public records that appear in a series or in a duplicate of it, the latest
        printed date first, each with what that latest appearance printed, and whether there are more:
        never how many (owner, D13)."""
        if self.t is None:
            return {}, False
        t = self.t
        rows = (
            self.conn.execute(
                text(
                    "SELECT work_id, facts FROM ("
                    f"SELECT DISTINCT ON (p.work_id) p.work_id, p.facts FROM {t['source_publication']} p"
                    f" JOIN {t['source_series']} d ON d.series_id = p.series_id"
                    " JOIN sources ON sources.id = p.work_id AND sources.gate_identity"
                    " JOIN rights ON rights.source_id = p.work_id AND rights.gate_public"
                    f" WHERE coalesce(d.duplicate_of, d.series_id) = :s AND {SHOWN_SCOPE}"
                    f" AND NOT EXISTS (SELECT 1 FROM {t['series_hold']} h WHERE h.work_id IN (p.work_id, p.origin_work_id))"
                    " ORDER BY p.work_id, p.facts->>'date' DESC NULLS LAST, p.occurrence_id"
                    ") latest ORDER BY facts->>'date' DESC NULLS LAST, work_id LIMIT :n OFFSET :o"
                ),
                {"s": series_id, "n": limit + 1, "o": offset},
            )
            .mappings()
            .all()
        )
        shown = {r["work_id"]: {k: r["facts"][k] for k in PRINTED if r["facts"].get(k)} for r in rows[:limit]}
        return shown, len(rows) > limit

    def _record_public(self, work_id: str) -> bool:
        pair = self.repository.source(work_id)
        return pair is not None and decide(pair[1], now=self.now).metadata

    def _rows(self, where: str, params: dict) -> list[dict]:
        shown: list[dict] = []
        after = ""
        while len(shown) < MAX_SERIES:
            rows = (
                self.conn.execute(
                    text(
                        f"SELECT * FROM {self.t['source_series']} s WHERE s.listed AND s.kind = ANY(:kinds)"
                        f" AND {where} AND s.series_id > :after_series AND {has_candidate(self.t)}"
                        " ORDER BY s.series_id LIMIT :n"
                    ),
                    params | {"kinds": list(PUBLIC_KINDS), "n": MAX_SERIES, "after_series": after},
                )
                .mappings()
                .all()
            )
            shown += [dict(row) for row in rows if self.has_public_record(row["series_id"])]
            if len(rows) < MAX_SERIES:
                break
            after = rows[-1]["series_id"]
        return shown[:MAX_SERIES]

    def _views(self, rows: list[dict]) -> tuple[SeriesView, ...]:
        if not rows:
            return ()
        ids = [row["series_id"] for row in rows]
        related: dict[str, list[dict]] = {}
        for row in self.conn.execute(
            text(
                "SELECT r.series_id, r.kind AS relation, r.effective, o.series_id AS other, o.kind, o.languages"
                f" FROM {self.t['source_series_relation']} r JOIN {self.t['source_series']} o"
                " ON o.series_id = r.other_series_id WHERE r.series_id = ANY(:s) AND o.listed"
                " AND o.kind = ANY(:kinds) ORDER BY r.series_id, r.effective NULLS LAST, r.other_series_id, r.kind"
            ),
            {"s": ids, "kinds": list(PUBLIC_KINDS)},
        ).mappings():
            # A relation is told only to a series that is itself public: its name is not public otherwise.
            if self.has_public_record(row["other"]):
                related.setdefault(row["series_id"], []).append(dict(row))
        names = self._names({*ids, *(r["other"] for found in related.values() for r in found)})
        return tuple(
            SeriesView(
                id=row["series_id"],
                name=shown_name(names.get(row["series_id"], ()), row["languages"]),
                kind=row["kind"],
                jurisdiction_id=row["jurisdiction_id"],
                lifecycle=row["lifecycle"],
                publisher=row["publisher"],
                languages=tuple(row["languages"]),
                names=tuple(
                    SeriesName(**{k: v for k, v in name.items() if k != "series_id"})
                    for name in names.get(row["series_id"], ())
                ),
                relations=tuple(
                    SeriesRelation(
                        kind=r["relation"],
                        effective=r["effective"],
                        series=SeriesRef(
                            id=r["other"],
                            name=shown_name(names.get(r["other"], ()), r["languages"]),
                            kind=r["kind"],
                        ),
                    )
                    for r in related.get(row["series_id"], ())
                ),
            )
            for row in rows
        )

    def of(self, jurisdiction: str) -> tuple[SeriesView, ...]:
        """A place's public series, in ID order."""
        if self.t is None:
            return ()
        return self._views(self._rows("s.jurisdiction_id = :j", {"j": jurisdiction}))

    def one(self, series_id: str) -> SeriesView:
        found = self._views(self._rows("s.series_id = :s", {"s": series_id})) if self.t is not None else ()
        if not found:
            raise SeriesUnavailable("Series not available")
        return found[0]


def shown_name(names, languages) -> str:
    """The name a series goes by now, in its first language; failing that, any name it has."""
    current = [n for n in names if n["role"] == "current"]
    for language in languages or ():
        for name in current:
            if name["language"] == language:
                return name["name"]
    return (current or list(names) or [{"name": ""}])[0]["name"]
