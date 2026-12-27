"""Publish the series register and each record's publications in a series (M11b-02, stage 3).

A publishing run calls ``publish`` after the records and texts are published. It copies, from what the
workbench has checked (workbench.series.export), into the catalogue:

- every series that has ever been checked (``corpus.source_series`` and its names and relations): never
  deleted, so an ID once public always resolves; listed only while it is in force and not a duplicate;
- every publication in force whose series is in force, whose record is public and not held, whose evidence
  is a published document or an outside link, and, where it is tied to the record's Details, whose
  publication there still has the name and kind that were checked (``corpus.source_publication``).

Anything else is skipped and counted, never an error.

The step has two parts (``Step``):

- ``safety``, first and in its own transaction: which records are held now, the lasting denial of what
  was told of a record before it was held and of a publication withdrawn in confidence, and the removal
  of their rows. It does not depend on the copy, on the recording switch or on the filter switch, and a
  failure of it fails the run.
- ``copy``, inside each catalogue write (api.store.Store.before_changes), before that write's changes are
  recorded: so a record first published with its publications is one change, told to those who follow
  the series. A failure of it is undone alone and reported: what is published stays, and the run goes on.
  ``finish`` is the same copy in a transaction of its own, for a run that wrote no record.

The change recorder (changes.record.publish) then compares each record's publications with those it last
recorded (changes.series).
"""

import hashlib
import json
from collections import Counter
from datetime import date
from urllib.parse import urlsplit

from sqlalchemy import text

KINDS = ("gazette", "gazette_supplement", "journal_officiel", "law_report", "court_record")
SERIES_COLUMNS = ("published_revision", "jurisdiction_id", "kind", "lifecycle", "publisher", "languages",
                  "numbering_note", "duplicate_of", "listed")  # fmt: skip
PUBLICATION_COLUMNS = ("published_revision", "work_id", "origin_work_id", "series_id", "tied", "historic",
                       "scope", "facts", "facts_hash")  # fmt: skip
TIED_FACTS = ("name", "number", "volume", "part", "issue", "pages", "notice")
SHOWN = 50


class Refused(Exception):
    pass


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def fingerprint(kind, name) -> str:
    """As workbench.series.fingerprint: the printed name and kind a tied publication's check binds."""
    return hashlib.sha256(
        json.dumps([kind or "", " ".join((name or "").casefold().split())]).encode()
    ).hexdigest()


def details_publication(record):
    """The publication a record's approved Details name: its first, or a gazette's own."""
    if record is None:
        return None
    if getattr(record, "publications", None):
        return record.publications[0]
    return getattr(getattr(record, "profile", None), "gazette", None)


def printed_date(when) -> str | None:
    """A publication's date to the precision it was printed with (2019, 2019-04 or 2019-04-30)."""
    if when is None or when.value is None:
        return None
    return when.value.isoformat()[: {"year": 4, "month": 7}.get(when.precision, 10)]


def before(printed: str | None, day: date) -> bool:
    """Whether a printed date, whatever its precision, is wholly before a day."""
    return bool(printed) and (printed + "-12-31"[len(printed) - 4 :])[:10] < day.isoformat()


def tables(conn) -> dict[str, str]:
    from changes.record import namespace

    ns = namespace(conn)
    corpus = ("source_series", "source_series_name", "source_series_relation", "source_publication")
    changes = (
        "change_event",
        "series_hold",
        "publication_state_occurrence",
        "series_denial",
        "series_window",
        "feed_state",
        "published_state",
    )
    return {name: ns.qualified(conn, "corpus", name) for name in corpus} | {
        name: ns.qualified(conn, "changes", name) for name in changes
    }


def _order(series: dict) -> list[str]:
    """Series IDs with every duplicate after the series it duplicates."""
    return sorted(series, key=lambda i: (bool(series[i]["duplicate_of"]), i))


def _series_row(series_id: str, one: dict, known: dict) -> dict:
    real = one["duplicate_of"] if one["duplicate_of"] in known else None
    return {
        "published_revision": one["revision"],
        "jurisdiction_id": one["jurisdiction"],
        "kind": one["kind"],
        "lifecycle": one["lifecycle"],
        "publisher": one["publisher"] or None,
        "languages": list(one["languages"]),
        "numbering_note": one["numbering_note"] or None,
        "duplicate_of": real,
        # Listed while it is in force and is itself the series, not another's duplicate.
        "listed": bool(one["checked"] and not one["duplicate_of"]),
    }


def _copy_series(conn, t: dict, series: dict, write: bool) -> dict:
    report = {"added": 0, "updated": 0, "unchanged": 0}
    held = {row.series_id: row for row in conn.execute(text(f"SELECT * FROM {t['source_series']}"))}
    names: dict[str, list] = {}
    for row in conn.execute(text(f"SELECT * FROM {t['source_series_name']} ORDER BY series_id, position")):
        names.setdefault(row.series_id, []).append(
            {k: getattr(row, k) for k in ("position", "language", "name", "role", "used_from", "used_to")}
        )
    relations: dict[str, list] = {}
    for row in conn.execute(text(f"SELECT * FROM {t['source_series_relation']}")):
        relations.setdefault(row.series_id, []).append((row.other_series_id, row.kind, row.effective))
    listed = {i for i, one in series.items() if one["checked"] and not one["duplicate_of"]}
    for series_id in _order(series):
        one = series[series_id]
        row = _series_row(series_id, one, series)
        # A relation to a series that is not listed is left out: its name is not public.
        wanted = sorted((r["other_series"], r["kind"], r["effective"]) for r in one["relations"]
                        if r["other_series"] in listed)  # fmt: skip
        was = held.get(series_id)
        same = (
            was is not None
            and all(
                (list(v) if isinstance((v := getattr(was, k)), list) else v) == row[k] for k in SERIES_COLUMNS
            )
            and names.get(series_id, []) == one["names"]
            and sorted(relations.get(series_id, [])) == wanted
        )
        report["unchanged" if same else "added" if was is None else "updated"] += 1
        if same or not write:
            continue
        conn.execute(
            text(
                f"INSERT INTO {t['source_series']} (series_id, {', '.join(SERIES_COLUMNS)}) VALUES (:series_id,"
                f" {', '.join(':' + c for c in SERIES_COLUMNS)}) ON CONFLICT (series_id) DO UPDATE SET "
                + ", ".join(f"{c} = EXCLUDED.{c}" for c in SERIES_COLUMNS)
                + ", updated_at = statement_timestamp()"
            ),
            row | {"series_id": series_id},
        )
        conn.execute(text(f"DELETE FROM {t['source_series_name']} WHERE series_id = :s"), {"s": series_id})
        for name in one["names"]:
            conn.execute(
                text(
                    f"INSERT INTO {t['source_series_name']} (series_id, position, language, name, role, used_from,"
                    " used_to) VALUES (:series_id, :position, :language, :name, :role, :used_from, :used_to)"
                ),
                name | {"series_id": series_id},
            )
    if write:
        # Relations last: each names another series, which must be there first.
        for series_id in series:
            wanted = sorted((r["other_series"], r["kind"], r["effective"]) for r in series[series_id]["relations"]
                            if r["other_series"] in listed)  # fmt: skip
            if sorted(relations.get(series_id, [])) == wanted:
                continue
            conn.execute(
                text(f"DELETE FROM {t['source_series_relation']} WHERE series_id = :s"), {"s": series_id}
            )
            for other, kind, effective in wanted:
                conn.execute(
                    text(
                        f"INSERT INTO {t['source_series_relation']} (series_id, other_series_id, kind, effective)"
                        " VALUES (:s, :o, :k, :e)"
                    ),
                    {"s": series_id, "o": other, "k": kind, "e": effective},
                )
    return report


def host(url: str | None) -> str:
    return (urlsplit(url or "").hostname or "").lower().removeprefix("www.")


def mirrored(url: str | None, mirrors) -> bool:
    """Whether an address is at a retrieval mirror: a site a collection was fetched from that is not the
    official source. Such an address is never published as where a record can be read officially."""
    at = host(url)
    return bool(at) and any(at == m or at.endswith("." + m) for m in mirrors)


def _languages(versions) -> set[str]:
    """The languages of a record's readable texts."""
    return {(facts or {}).get("language") for facts in versions.values()}


def _eligible(export, public, held, approved, place, start, existing, mirrors=(), texts=None):
    """Each publication in force as the row to publish, kept as it is published now, or skipped and why.
    ``texts``: the verified version IDs of each document, or None if the caller supplied no evidence map."""
    rows, kept, skipped = {}, set(), Counter()
    examples: dict[str, list[str]] = {}

    def skip(why: str, occurrence_id: str) -> None:
        skipped[why] += 1
        examples.setdefault(why, []).append(occurrence_id)

    for a in export["appearances"]:
        occurrence_id = a["occurrence_id"]
        origin, work = place(a["origin_work"])
        series = export["series"].get(a["series_id"])
        if series is None or not series["checked"]:
            skip("series_not_in_force", occurrence_id)
            continue
        if origin in held or work in held:
            skipped["record_held"] += 1  # counted, never named
            continue
        if work not in public:
            skip("record_not_public", occurrence_id)
            continue
        evidence = a["evidence"] or {}
        if evidence.get("url") and not evidence.get("capture_sha256"):
            skip("evidence_capture_missing", occurrence_id)
            continue
        # A page of the record's own document is evidence a reader can see only while a text of it is public.
        if not evidence.get("url"):
            page, count = evidence.get("page"), a.get("page_count")
            if not (
                type(page) is int and type(count) is int and 1 <= page <= count and public[work]["versions"]
            ):
                skip("evidence_not_published", occurrence_id)
                continue
        # An appearance of one language edition, by a page of it: that edition is the text to be public,
        # not any other (KW-SR-04).
        language = (a["scope"] or {}).get("language")
        if not evidence.get("url") and language and language not in _languages(public[work]["versions"]):
            skip("evidence_not_published", occurrence_id)
            continue
        # And it is a page of a document of this very record whose text this run publishes: a public
        # text of another document of the record shows nothing of this one's page (W10). Where the run
        # did not read the document as approved (an edit waits), what is public stays.
        if not evidence.get("url") and texts is not None:
            verified = texts.get(evidence.get("document"))
            if verified is None and occurrence_id in existing:
                kept.add(occurrence_id)
                continue
            versions = public[work]["versions"]
            if not any(
                vid in versions
                and (not language or (versions[vid] or {}).get("language") == language)
                and (
                    not evidence.get("raw_hash")
                    or (versions[vid] or {}).get("raw_hash") == evidence["raw_hash"]
                )
                for vid in verified or ()
            ):
                skip("evidence_not_published", occurrence_id)
                continue
        tied = a["kind"] == "tied"
        if tied:
            if origin not in approved:
                # Its Details were not read as approved in this run (an edit waits): what is public stays.
                if occurrence_id in existing:
                    kept.add(occurrence_id)
                else:
                    skip("details_not_approved", occurrence_id)
                continue
            printed = details_publication(approved[origin])
            if (
                printed is None
                or printed.kind not in KINDS
                or fingerprint(printed.kind, printed.name) != a["tie_fingerprint"]
            ):
                skip("tie_no_longer_stands", occurrence_id)
                continue
            facts = {k: getattr(printed, k) for k in TIED_FACTS} | {
                "date": printed_date(printed.when),
                "second_number": (a["facts"] or {}).get("second_number"),
            }
        else:
            facts = dict(a["facts"] or {})
            if mirrored(facts.get("url"), mirrors):
                facts.pop("url")
                skipped["link_at_a_retrieval_mirror"] += 1  # the publication is shown, without its link
        facts = {k: v for k, v in facts.items() if v not in (None, "")}
        # A historic mark stands only for a printed date before recording began, or, with none printed, for
        # the reason an approver checked it with. Whether the record itself was public then is the
        # recorder's to judge (changes.series).
        historic = bool(a["historic"]) and (
            start is None
            or (before(facts["date"], start) if facts.get("date") else bool(a["historic_reason"]))
        )
        rows[occurrence_id] = {
            "published_revision": a["revision"],
            "work_id": work,
            "origin_work_id": origin,
            "series_id": a["series_id"],
            "tied": tied,
            "historic": historic,
            "scope": a["scope"],
            "facts": facts,
            "facts_hash": digest([tied, a["scope"], facts]),  # which series it is in is compared apart
        }
    return rows, kept, skipped, dict(sorted(examples.items()))


def begin_hold(conn, t: dict, work: str, reason: str, reached: int, formerly=()) -> bool:
    """Hold a record's publications back: nothing of them is shown from now on, and what was told of
    them up to ``reached`` is told no more. ``formerly``: the IDs merged into it, whose changes were
    recorded under their own ID. True where the hold is new. A publishing run does this for every record
    it finds held (Step.safety); an operator's confidential withdrawal does it at once (changes.admin)."""
    new = conn.execute(
        text(
            f"INSERT INTO {t['series_hold']} (work_id, reason, since_revision) VALUES (:w, :r, :n)"
            " ON CONFLICT (work_id) DO NOTHING"
        ),
        {"w": work, "r": reason, "n": reached},
    ).rowcount
    if new:
        for denied in sorted({work, *formerly}):
            conn.execute(
                text(
                    f"INSERT INTO {t['series_denial']} (work_id, through_revision, reason)"
                    " VALUES (:w, :n, 'held')"
                ),
                {"w": denied, "n": reached},
            )
        # A former record may now appear on a different work. Deny just its
        # appearances there, including earlier routes that no longer have a live copy.
        # No workbench withdrawal revision is consumed by an operator's hold.
        conn.execute(
            text(
                f"INSERT INTO {t['series_denial']} (work_id, occurrence_id, through_revision, reason)"
                " SELECT work_id, occurrence_id, :n, 'confidential_withdrawal' FROM ("
                f" SELECT work_id, occurrence_id FROM {t['source_publication']}"
                " WHERE origin_work_id = :w AND work_id <> :w UNION"
                f" SELECT a.work_id, a.occurrence_id FROM {t['publication_state_occurrence']} a"
                f" JOIN {t['publication_state_occurrence']} b USING (occurrence_id)"
                " WHERE b.work_id = :w AND a.work_id <> :w) AS moved"
            ),
            {"w": work, "n": reached},
        )
    return bool(new)


class Step:
    """One publishing run's series step. ``export``: workbench.series.export, or None where it could not
    be read (then only holds are kept); ``approved``: each published work's record as approved, where this
    run read it; ``aliases``: workbench work -> published work; ``merges``: a merged work -> the work it
    went into; ``held``: published works that show no publication, and why (names_withheld, privacy_hold);
    ``mirrors``: the hosts of the collections' retrieval mirrors, whose addresses are never published;
    ``texts``: each document with its verified version IDs, filled by the text pass: a page of a
    document is evidence only while that document's text is published (None: not said, nothing asked);
    ``scope``: in a bounded run (S2 M7), the works of its plan, the only ones it read. ``approved`` and
    what the readings add to ``held`` then cover those works alone, so the step leaves every other
    record as it is: it ends no hold outside them (AG-WHOLE-03) and copies nothing for them."""

    def __init__(self, export: dict | None, *, approved: dict, aliases: dict, merges: dict, held: dict,
                 mirrors=(), scope=None, texts=None):  # fmt: skip
        self.texts = texts
        self.scope = None if scope is None else frozenset(scope)
        self.mirrors = frozenset(m for m in mirrors if m)
        self.export = export or {"series": {}, "appearances": [], "confidential": []}
        self.read = export is not None
        self.approved, self.aliases, self.merges, self.held = approved, aliases, merges, dict(held)
        self.report: dict = {} if self.read else {"not_read": True}
        # Each appearance the closing copy looked at, by the revision read and what became of it, for the
        # workbench to say on the record. None: one of a record held back, which is not named.
        self.outcomes: dict[str, tuple[int, str | None]] = {}
        self.ended: set[str] = set()
        self._indexed: tuple[dict, dict] | None = None

    def _index(self) -> tuple[dict, dict]:
        """The register's appearances by the record each is shown on, and by ID; made once for a run."""
        if self._indexed is None:
            by_work: dict[str, list] = {}
            for a in self.export["appearances"]:
                by_work.setdefault(self.place(a["origin_work"])[1], []).append(a)
            self._indexed = (by_work, {a["occurrence_id"]: a for a in self.export["appearances"]})
        return self._indexed

    def place(self, raw: str) -> tuple[str, str]:
        """A workbench work as its published record, and the record it is shown on after any merge."""
        origin = work = self.aliases.get(raw, raw)
        seen = set()
        while work in self.merges and work not in seen:
            seen.add(work)
            work = self.merges[work]
        return origin, work

    @staticmethod
    def ready(conn) -> dict | None:
        if conn.dialect.name != "postgresql":
            return None
        t = tables(conn)
        return (
            t
            if conn.scalar(text("SELECT to_regclass(:t)"), {"t": t["source_publication"]}) is not None
            else None
        )

    def safety(self, engine) -> None:
        from api.store import check_legacy_authority
        from changes.record import publish as record

        held = self.held.copy()
        if engine.dialect.name != "postgresql":
            return
        with engine.connect() as conn, conn.begin():
            t = self.ready(conn)
            if t is None:
                self.report["tables"] = "missing: the public migration 0087 has not run"
                return
            check_legacy_authority(conn, write=True)
            conn.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('open-alvary:catalogue', 0))"))
            reached = conn.scalar(
                text(f"SELECT coalesce(max(publication_revision), 0) FROM {t['change_event']}")
            )
            was = {r.work_id for r in conn.execute(text(f"SELECT work_id FROM {t['series_hold']}"))}
            # The operator takes this same lock. A newer operator block must survive even
            # when the run read its inputs before the withdrawal (including merged origins).
            if candidates := sorted(was - held.keys()):
                from api.store import tables as catalogue
                from changes.record import namespace

                privacy = namespace(conn).qualified(conn, "corpus", "privacy_hold")
                rights = catalogue["rights"].name
                blocked = conn.scalars(
                    text(
                        f"SELECT work_id FROM {privacy} WHERE work_id = ANY(:ids)"
                        f" UNION SELECT source_id FROM {rights} WHERE source_id = ANY(:ids)"
                        " AND CAST(payload AS jsonb) ->> 'privacy_status' = 'blocked'"
                    ),
                    {"ids": candidates},
                )
                held.update(dict.fromkeys(blocked, "privacy_hold"))
            # A hold ends only for a record this run read: a bounded run knows nothing of the others.
            began = sorted(set(held) - was)
            ended = sorted(w for w in was - set(held) if self.scope is None or w in self.scope)
            # Each withdrawal in confidence is applied once, by the decision that made it (W04).
            applied = {
                tuple(row)
                for row in conn.execute(
                    text(
                        f"SELECT occurrence_id, occurrence_revision FROM {t['series_denial']}"
                        " WHERE occurrence_id IS NOT NULL"
                    )
                )
            }
            hidden = [
                (c["occurrence_id"], c["revision"], self.place(c["origin_work"])[1])
                for c in self.export["confidential"]
                if (c["occurrence_id"], c["revision"]) not in applied
            ]
            touched = set()
            formerly: dict[str, set] = {}
            for old in self.merges:
                formerly.setdefault(self.place(old)[1], set()).add(old)
            for work in began:
                begin_hold(conn, t, work, held[work], reached, formerly.get(work, ()))
            for work in ended:
                conn.execute(text(f"DELETE FROM {t['series_hold']} WHERE work_id = :w"), {"w": work})
            if held:
                touched |= set(
                    conn.scalars(
                        text(
                            f"DELETE FROM {t['source_publication']} WHERE work_id = ANY(:w)"
                            " OR origin_work_id = ANY(:w) RETURNING work_id"
                        ),
                        {"w": sorted(held)},
                    )
                )
            for occurrence_id, revision, work in hidden:
                # Taken out even where it stands again: the copy that follows puts it back as new.
                shown_on = conn.scalar(
                    text(f"DELETE FROM {t['source_publication']} WHERE occurrence_id = :o RETURNING work_id"),
                    {"o": occurrence_id},
                )
                conn.execute(
                    text(
                        f"INSERT INTO {t['series_denial']} (work_id, occurrence_id, occurrence_revision,"
                        " through_revision, reason) VALUES (:w, :o, :v, :n, 'confidential_withdrawal')"
                    ),
                    {"w": shown_on or work, "o": occurrence_id, "v": revision, "n": reached},
                )
                touched.add(shown_on or work)
            if touched:
                record(conn, sorted(touched))
            # A record no longer held is compared again by the copy that follows, once its rows are back.
            self.ended |= set(ended)
            before = self.report.get("safety") or {}
            self.report["safety"] = {
                "held": len(held),
                "holds_begun": len(began) + before.get("holds_begun", 0),
                "holds_ended": len(ended) + before.get("holds_ended", 0),
                "withdrawn_in_confidence": len(hidden) + before.get("withdrawn_in_confidence", 0),
            }

    def withdrawn_since(self, export: dict, engine) -> None:
        """The register read again before the run ends: a withdrawal in confidence decided while the run
        was going is applied now, not by the next run, and its appearance is not copied (W03)."""
        known = {(c["occurrence_id"], c["revision"]) for c in self.export["confidential"]}
        late = [c for c in export["confidential"] if (c["occurrence_id"], c["revision"]) not in known]
        if not late:
            return
        # An ID can already stand again under new facts. None of those revisions
        # authorised the snapshot this run copied. A fresh run can check the replacement.
        gone = {c["occurrence_id"] for c in late}
        self.export = self.export | {
            "confidential": [*self.export["confidential"], *late],
            "appearances": [a for a in self.export["appearances"] if a["occurrence_id"] not in gone],
        }
        self._indexed = None
        self.safety(engine)

    def copy(self, conn, written=(), *, write: bool = True, only=None) -> set[str]:
        """Copy inside the caller's transaction; returns the records whose publications changed, for the
        recorder. ``written``: the records the caller's write concerns, whose public state is read from
        the catalogue as that write leaves it; every other record's is as the change log last recorded
        it. ``only``: the records a bounded save holds locked; nothing is written for any other record
        or for a series, and none is returned: ``finish`` copies those under the catalogue lock
        (KW-M7-01, AG-WHOLE-05). Never raises: a failure is undone to where the copy began, and reported."""
        if not self.read:
            return set()
        try:
            with conn.begin_nested():
                return self._copy(conn, set(written), write, None if only is None else set(only))
        except Exception as error:  # noqa: BLE001 - what is published stays, and the run goes on
            self.report["failed"] = f"{type(error).__name__}: {error}"[:500]
            return set()

    @staticmethod
    def _public(conn, t, works: set[str], written: set[str]) -> dict[str, dict]:
        """Which of these records are public, and each one's readable texts. One query for the records
        this write did not touch (a run copies inside every write, and a country has tens of thousands)."""
        from changes.record import _version_facts, current

        rest = sorted(works - written)
        if rest and conn.scalar(text(f"SELECT baselined FROM {t['feed_state']}")):
            kept = conn.execute(
                text(
                    f"SELECT work_id, readable_versions FROM {t['published_state']}"
                    " WHERE visible AND work_id = ANY(:w)"
                ),
                {"w": rest},
            ).all()
            # Each readable text with its language, read once for them all.
            ids, facts = sorted({v for row in kept for v in row.readable_versions or ()}), {}
            for at in range(0, len(ids), 5000):
                facts |= _version_facts(conn, ids[at : at + 5000])
            found = {
                row.work_id: {"versions": {v: facts.get(v) for v in row.readable_versions or ()}}
                for row in kept
            }
        else:
            found = current(conn, rest) if rest else {}
        return found | (current(conn, works & written) if works & written else {})

    def _copy(self, conn, written: set[str], write: bool, only: set[str] | None = None) -> set[str]:

        t = self.ready(conn)
        if t is None:
            self.report["tables"] = "missing: the public migration 0087 has not run"
            return set()
        export = self.export
        start = conn.scalar(text(f"SELECT from_at FROM {t['series_window']} WHERE kind = 'start'"))
        # A per-record save never changes the series dictionary. Reconcile it and
        # count untouched publications once, when the run finishes under the fence.
        bounded_save = only is not None
        series = {} if bounded_save else _copy_series(conn, t, export["series"], write)
        # A bounded run copies for the works of its plan alone: of any other record it read neither the
        # approval nor whether its names are withheld (AG-WHOLE-03).
        if self.scope is not None:
            only = set(self.scope) if only is None else only & self.scope
        beyond = 0
        if only is None:
            existing = {
                row.occurrence_id: row
                for row in conn.execute(text(f"SELECT * FROM {t['source_publication']}"))
            }
        else:
            # A save of a few locked records reads and compares their appearances alone, not the table:
            # those shown on them now, and those the register places on them (W19).
            by_work, by_occurrence = self._index()
            existing = {
                row.occurrence_id: row
                for row in conn.execute(
                    text(f"SELECT * FROM {t['source_publication']} WHERE work_id = ANY(:w)"),
                    {"w": sorted(only)},
                )
            }
            mine = {
                a["occurrence_id"]: a
                for a in (
                    *(a for work in only for a in by_work.get(work, ())),
                    *(by_occurrence[o] for o in existing if o in by_occurrence),
                )
            }
            elsewhere = sorted(set(mine) - set(existing))
            if elsewhere:
                existing |= {
                    row.occurrence_id: row
                    for row in conn.execute(
                        text(f"SELECT * FROM {t['source_publication']} WHERE occurrence_id = ANY(:o)"),
                        {"o": elsewhere},
                    )
                }
            export = export | {"appearances": list(mine.values())}
            # Every publication it did not read is as it was: counted so, for the run's report.
            if not bounded_save:
                beyond = conn.scalar(
                    text(
                        f"SELECT count(*) FROM {t['source_publication']}"
                        " WHERE NOT (work_id = ANY(:w) OR occurrence_id = ANY(:o))"
                    ),
                    {"w": sorted(only), "o": sorted(mine)},
                )
        places = {self.place(a["origin_work"]) for a in export["appearances"]}
        works = {work for _, work in places}
        # A confidential withdrawal may have landed since the run read the register.
        live = conn.scalars(
            text(f"SELECT work_id FROM {t['series_hold']} WHERE work_id = ANY(:w)"),
            {"w": sorted(works | {origin for origin, _ in places})},
        )
        held = set(self.held).union(live)
        public = self._public(conn, t, works, written)
        if self.texts is not None:
            # Bind a reviewed page to the source file as well as to the exact
            # versions approved for this document. A replacement needs a new check.
            from sqlalchemy import select

            from api.store import tables as catalogue

            ids = {
                vid
                for a in export["appearances"]
                if a["evidence"].get("raw_hash")
                for vid in self.texts.get(a["evidence"]["document"], ())
            }
            if ids:
                v = catalogue["versions"].c
                hashes = dict(
                    conn.execute(select(v.id, v.payload["raw_hash"].as_string()).where(v.id.in_(ids))).all()
                )
                for record in public.values():
                    for vid, facts in record["versions"].items():
                        if facts and vid in hashes:
                            facts["raw_hash"] = hashes[vid]
        rows, kept, skipped, examples = _eligible(
            export, public, held, self.approved, self.place, start.date() if start else None, existing,
            self.mirrors, self.texts,
        )  # fmt: skip
        counts = {"added": 0, "updated": 0, "unchanged": len(kept) + beyond, "removed": 0}
        changed = set(self.ended) if only is None else set(self.ended) & only
        for occurrence_id, row in sorted(rows.items()):
            was_row = existing.get(occurrence_id)
            if was_row is not None and all(getattr(was_row, k) == row[k] for k in PUBLICATION_COLUMNS):
                counts["unchanged"] += 1
                continue
            if only is not None and not {row["work_id"], *((was_row.work_id,) if was_row else ())} <= only:
                continue  # a record this save has not locked: left to finish
            counts["added" if was_row is None else "updated"] += 1
            changed |= {row["work_id"]} | ({was_row.work_id} if was_row is not None else set())
            if write:
                conn.execute(
                    text(
                        f"INSERT INTO {t['source_publication']} (occurrence_id, {', '.join(PUBLICATION_COLUMNS)})"
                        " VALUES (:occurrence_id, :published_revision, :work_id, :origin_work_id, :series_id,"
                        " :tied, :historic, CAST(:scope AS jsonb), CAST(:facts AS jsonb), :facts_hash)"
                        " ON CONFLICT (occurrence_id) DO UPDATE SET "
                        + ", ".join(f"{c} = EXCLUDED.{c}" for c in PUBLICATION_COLUMNS)
                        + ", updated_at = statement_timestamp()"
                    ),
                    row
                    | {
                        "occurrence_id": occurrence_id,
                        "scope": json.dumps(row["scope"]) if row["scope"] is not None else None,
                        "facts": json.dumps(row["facts"], ensure_ascii=False),
                    },
                )
        for occurrence_id in sorted(set(existing) - set(rows) - kept):
            if only is not None and existing[occurrence_id].work_id not in only:
                continue
            counts["removed"] += 1
            changed.add(existing[occurrence_id].work_id)
            if write:
                conn.execute(
                    text(f"DELETE FROM {t['source_publication']} WHERE occurrence_id = :o"),
                    {"o": occurrence_id},
                )
        # The last copy of the run is the one reported: earlier ones in the same run did part of its work.
        for key, value in (("series", series), ("publications", counts)):
            if not value:
                continue
            before = self.report.get(key) or {}
            self.report[key] = {
                k: value[k] if k == "unchanged" else before.get(k, 0) + value[k] for k in value
            }
        if not bounded_save:
            left_out = {o: why for why, ids in examples.items() for o in ids}
            self.outcomes = {
                a["occurrence_id"]: (
                    a["revision"],
                    "published" if a["occurrence_id"] in rows
                    else "waiting" if a["occurrence_id"] in kept
                    else left_out.get(a["occurrence_id"]),
                )
                for a in export["appearances"]
            }  # fmt: skip
        self.report["skipped"] = dict(sorted(skipped.items()))
        self.report.pop("skipped_examples", None)
        if examples:
            self.report["skipped_examples"] = {why: ids[:SHOWN] for why, ids in examples.items()}
        self.report.pop("failed", None)
        return changed

    def finish(self, engine, *, dry_run: bool = False) -> dict:
        """The copy in a transaction of its own, with its changes recorded: for what no catalogue write of
        the run carried (a run that wrote no record, a series changed alone)."""
        from api.store import check_legacy_authority
        from changes.record import publish as record

        if engine.dialect.name != "postgresql" or not self.read:
            return self.report
        with engine.connect() as conn, conn.begin():
            if not dry_run:
                check_legacy_authority(conn, write=True)
                conn.execute(
                    text("SELECT pg_advisory_xact_lock(hashtextextended('open-alvary:catalogue', 0))")
                )
            changed = self.copy(conn, (), write=not dry_run)
            if not dry_run:
                # Recorded even when nothing changed: the run that turns recording on writes its start.
                if said := record(conn, sorted(changed)):
                    self.report["announced"] = self.report.get("announced", 0) + said
        return self.report

    def window(self, engine) -> dict:
        """When recording by series began and whether it is on, for the run's summary: the workbench reads
        it there to say whether a historic mark will be honoured. A help to reviewers, never the guard:
        the recorder judges each record against its own start (changes.series)."""
        from changes.series import recording

        if engine.dialect.name != "postgresql":
            return self.report
        with engine.connect() as conn:
            t = self.ready(conn)
            if t is None:
                return self.report
            start = conn.execute(
                text(f"SELECT from_revision, from_at FROM {t['series_window']} WHERE kind = 'start'")
            ).first()
            gap = conn.scalar(
                text(
                    f"SELECT from_at FROM {t['series_window']} WHERE kind = 'recording_gap'"
                    " AND to_revision IS NULL"
                )
            )
        self.report["recording"] = {
            "on": recording(),
            "start_at": start.from_at.isoformat() if start else None,
            "start_revision": start.from_revision if start else None,
            "gap_since": gap.isoformat() if gap else None,
        }
        return self.report
