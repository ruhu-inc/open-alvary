"""Reviewed legal events and changes, from the review workbench to the public corpus, every publishing run
(legal-status plan, Phase 2B, 2026-12-07: sections 4.1 and 9.7).

Each event the workbench holds as reviewed is published as it stands:

- as a legal event (corpus.legal_event, through operations.events, which announces it in the change log),
  except an insertion, whose new provision is not in the published text: force answers read these;
- and, when it records what a later law does to the words of the law (its "change"), as a change
  (corpus.legal_change): what every read of an affected provision is qualified with.

Whether a published text includes a change (``in_texts``) is keyed by version id: the workbench keeps
the answer per edition (workbench.inclusion), and the caller gives each event's reviewed answers for the
versions publishing served for that edition (``answers``). A text's hash never names the edition, so an
answer kept only by hash, as before 19 December 2026, is not published: it reads as not checked.

A change may be to a law with no public record (owner, 2027-01-01). It is then published for the earlier Act
that put the changed words in, whose record tells it, and names the law changed as cited; it is no legal
event, and waits where no such Act is public. Such a name is first compared with the records that may not be
named: one that may be the same is held for a person.

Works are named by their published ids (operations.publish's aliases). A work that is not public waits
for its record. A work whose names a reviewer withheld, or that a privacy review holds, publishes no
event and no change, and loses those it had. An event that no longer fits the published text (its
provision is gone, or the law it supersedes was never published) is held back and reported, never dropped
in silence and never allowed to stop the run (EDT-04); a change already public for it is taken down and
reported. Reading the workbench's events can fail (a missing grant): the caller then leaves the published
events and changes as they are and says so.
"""

from contextlib import nullcontext
from datetime import date, datetime

from sqlalchemy import text

from operations import events as legal_events

FORCE_FREE = {"inserted"}  # effects whose event is not published as a legal event
PREFIX = {"sec": "s.", "art": "art.", "reg": "reg.", "rule": "r."}


def as_cited(locator: str) -> str:
    """A section's locator as it is cited ("sec_39A__subsec_2" is "s. 39A(2)"), where no public text of its
    law can say."""
    first, *rest = locator.split("__")
    kind, _, number = first.partition("_")
    inner = "".join(f"({part.rpartition('_')[2]})" for part in rest)
    return f"{PREFIX[kind]} {number.upper()}{inner}"[:80] if kind in PREFIX else locator[:80]


def reviewed(revisions: list[dict]) -> dict[str, dict]:
    """Each event's latest revision, where that is reviewed: {event_id: revision}."""
    latest: dict[str, dict] = {}
    for row in revisions:
        held = latest.get(row["event_id"])
        if held is None or row["revision"] > held["revision"]:
            latest[row["event_id"]] = row
    return {k: v for k, v in latest.items() if v["status"] == "reviewed"}


def _day(value) -> date | None:
    if value in (None, ""):
        return None
    return value if isinstance(value, date) else date.fromisoformat(str(value))


def change_row(
    event_id: str, head: dict, event: dict, reviewer: str, amending_public: bool, in_texts: dict | None = None
) -> dict:
    """The corpus.legal_change row for a reviewed event with a change (its fields already aliased);
    ``in_texts``: its answers by version id."""
    change = event["change"]
    evidence = event.get("evidence") or {}
    amending = event.get("asserting_work")
    put_in = change.get("put_in_by")
    when = head["created_at"]
    return {
        "event_id": event_id,
        "affected_work": event["affected_work"],
        "effect": change["effect"],
        "scope": "explicit_nodes" if change["effect"] == "inserted" else event.get("scope") or "whole",
        "locators": list(event.get("locators") or []),
        "inserted": list(change.get("inserted") or []),
        "insert_after": change.get("insert_after"),
        "amending_work": amending if amending and amending_public else None,
        "amending_citation": change.get("asserting_citation"),
        "amending_provision": change.get("asserting_provision"),
        "amending_locator": evidence.get("locator") if amending else None,
        "date_from": _day(event.get("date_from")),
        "date_to": _day(event.get("date_to")),
        "precision": event.get("precision") or ("day" if event.get("date_from") else "unknown"),
        "conditions": event.get("conditions"),
        "in_texts": dict(in_texts or {}),
        "evidence_url": evidence.get("url"),
        "evidence_quote": evidence.get("quote"),
        "amending_words": change.get("amending_words"),
        "note": change.get("note"),
        "reviewed_by": reviewer,
        "reviewed_at": when if isinstance(when, datetime) else datetime.fromisoformat(str(when)),
        "supersedes_event_id": event.get("supersedes"),
        # The law changed is named as cited only where it has no public record of its own.
        "affected_citation": None if event["affected_work"] else change.get("affected_citation"),
        "affected_provision": change.get("affected_provision"),
        "put_in_by_work": put_in["work"] if put_in else None,
        "put_in_by_locator": put_in["locator"] if put_in else None,
        "put_in_by_provision": put_in["provision"] if put_in else None,
    }


def unlinked(event: dict, title: str | None) -> dict:
    """The event for a law with no public record: the law by its name, its sections as cited."""
    change = dict(event["change"])
    change["affected_citation"] = (change.get("affected_citation") or title or "")[:300] or None
    named = [*(event.get("locators") or []), *filter(None, [change.pop("insert_after", None)])]
    if named and not change.get("affected_provision"):
        change["affected_provision"] = ", ".join(as_cited(x) for x in named)[:80]
    return {**event, "affected_work": None, "locators": [], "change": change}


COLUMNS = (
    "event_id", "affected_work", "effect", "scope", "locators", "inserted", "insert_after", "amending_work",
    "amending_citation", "amending_provision", "amending_locator", "date_from", "date_to", "precision",
    "conditions", "in_texts", "evidence_url", "evidence_quote", "note", "reviewed_by", "reviewed_at",
    "supersedes_event_id", "amending_words", "affected_citation", "affected_provision", "put_in_by_work",
    "put_in_by_locator", "put_in_by_provision",
)  # fmt: skip


def _table(conn) -> str | None:
    from changes.record import namespace

    table = namespace(conn).qualified(conn, "corpus", "legal_change")
    return table if conn.scalar(text("SELECT to_regclass(:t)"), {"t": table}) is not None else None


def _same(held, row: dict) -> bool:
    """Whether a published row already says what the row given says (times compared as instants)."""
    import json

    def norm(v):
        if isinstance(v, datetime):
            return v.timestamp()
        if isinstance(v, (list, tuple)):
            return [norm(x) for x in v]
        return json.loads(json.dumps(v, sort_keys=True, default=str))

    return all(norm(getattr(held, k)) == norm(row[k]) for k in COLUMNS if k != "event_id")


def publish(
    engine,
    heads: dict[str, dict],
    names: dict[str, str],
    aliases: dict[str, str],
    held: set[str],
    *,
    dry_run: bool = False,
    connection=None,
    answers: dict[str, dict[str, str]] | None = None,
    titles: dict[str, str] | None = None,
    unnamed: set[str] = frozenset(),
) -> dict:
    """Publish the reviewed events and their changes. ``heads``: each reviewed event's latest revision
    (``reviewed``); ``names``: reviewers' names by email; ``aliases``: workbench work id → published id;
    ``held``: published work ids that publish no events or changes (withheld names, privacy holds);
    ``answers``: each event's reviewed "in this text?" answers by version id (workbench.inclusion);
    ``titles``: the workbench's titles by published id, which name a law not public yet; ``unnamed``:
    published ids that are not even named, those held apart."""
    from changes.record import current
    from workbench import law_links

    if connection is None and not dry_run and heads:
        from operations.activation_postgres import installed

        if installed(engine):
            raise legal_events.Refused("Legal changes require protected publication on this catalogue")
    report: dict = {"events": {"added": 0, "unchanged": 0}, "changes": {"added": 0, "updated": 0,
                    "unchanged": 0, "removed": 0}, "waiting": 0, "held": 0, "quarantined": []}  # fmt: skip

    def alias(work):
        return aliases.get(work, work) if work else work

    items = []
    for event_id, head in sorted(heads.items()):
        event = dict(head["event"])
        event["affected_work"] = alias(event.get("affected_work"))
        event["asserting_work"] = alias(event.get("asserting_work"))
        if put_in := (event.get("change") or {}).get("put_in_by"):
            event["change"] = {**event["change"], "put_in_by": {**put_in, "work": alias(put_in["work"])}}
        items.append((event_id, head, event))
    works = {e["affected_work"] for _, _, e in items if e["affected_work"]}
    amending = {e["asserting_work"] for _, _, e in items if e.get("asserting_work")}
    putting = {p["work"] for _, _, e in items if (p := (e.get("change") or {}).get("put_in_by"))}
    titles, unnamed = titles or {}, set(unnamed) | held
    with engine.connect() if connection is None else nullcontext(connection) as conn:
        public = set(current(conn, works | amending | putting)) if works | amending | putting else set()
        secret = _names_of(conn, unnamed, titles)
        table = _table(conn)
        locators: dict[str, set[str]] = {}
        for work in (works | putting) & public - held:
            try:
                locators[work] = legal_events._locators(conn, work)
            except Exception:  # noqa: BLE001 - a work with no public text: provisions are not checked
                if connection is not None:
                    raise
                locators[work] = set()
        # The pairs of laws with a change between them before this run, for the links to look at again.
        before = _pairs(conn, table) if table is not None else set()
    if table is None:
        report["changes_table"] = "missing: the public migration 0061 has not run"
    # Events that supersede one another in a circle have no order: they are held back, and only they.
    refused = legal_events.in_a_circle({i: ev.get("supersedes") for i, _, ev in items})
    report["quarantined"] += [
        {"event_id": i, "work": ev["affected_work"], "reason": "it and the event it supersedes replace each other"}
        for i, _, ev in items
        if i in refused
    ]  # fmt: skip
    items = [item for item in items if item[0] not in refused]
    # Events first, in supersession order, each on its own: one that no longer fits is held back alone.
    order = {e.id: e for e in legal_events.superseding_order(
        [_Ordered(i, ev.get("supersedes")) for i, _, ev in items])}  # fmt: skip
    by_id = {i: (h, e) for i, h, e in items}
    published_rows: dict[str, dict] = {}
    eligible: list[tuple] = []
    for event_id in order:
        head, event = by_id[event_id]
        work = event["affected_work"]
        put_in = (event.get("change") or {}).get("put_in_by")
        if put_in and (put_in["work"] not in public or put_in["work"] in unnamed):
            # The earlier Act is not public: the law changed tells the change, and does not name that Act.
            event = {**event, "change": {k: v for k, v in event["change"].items() if k != "put_in_by"}}
            put_in = None
        if (not work or work not in public) and not put_in:
            report["waiting"] += 1
            continue
        if not work or work not in public:
            if work in unnamed or event.get("asserting_work") in held:
                report["held"] += 1
                continue
            event = unlinked(event, titles.get(work))
            name = event["change"]["affected_citation"]
            if not name:
                report["waiting"] += 1
                continue
            bases = {law_links.base(n) for n in (name, titles.get(work) or "")} - {""}
            if bases & secret:
                report["quarantined"].append({"event_id": event_id, "work": put_in["work"],
                    "reason": "the law it names may be a record that may not be named: a person checks it"})  # fmt: skip
                refused.add(event_id)
                continue
            work = None
        if work in held or event.get("asserting_work") in held:
            report["held"] += 1
            continue
        if event.get("supersedes") in refused:
            report["quarantined"].append({"event_id": event_id, "work": work,
                                          "reason": "it supersedes an event held back"})  # fmt: skip
            refused.add(event_id)
            continue
        reviewer = names.get((head["author"] or "").lower()) or head["author"]
        change = event.get("change") or {}
        effect = change.get("effect")
        missing = [x for x in [*(event.get("locators") or []), *([change["insert_after"]] if effect == "inserted"
                   else [])] if locators.get(work) and x not in locators[work]]  # fmt: skip
        if put_in and locators.get(put_in["work"]) and put_in["locator"] not in locators[put_in["work"]]:
            report["quarantined"].append({"event_id": event_id, "work": put_in["work"],
                                          "reason": f"no public text of it has {put_in['locator']}"})  # fmt: skip
            refused.add(event_id)
            continue
        if missing:
            report["quarantined"].append({"event_id": event_id, "work": work,
                                          "reason": f"no public text of it has {', '.join(missing)}"})  # fmt: skip
            refused.add(event_id)
            continue
        if effect:
            published_rows[event_id] = change_row(
                event_id, head, event, reviewer, event.get("asserting_work") in public,
                (answers or {}).get(event_id),
            )  # fmt: skip
        eligible.append((event_id, head, event, reviewer, effect, work))
    # The changes first, so the change log's announcement of each event can name the amending law by its
    # citation (changes.record); then the events, one by one: a change whose event is refused is taken down.
    if table is not None:
        _write_changes(
            engine, table, published_rows, report, dry_run, remove_others=False, connection=connection
        )
    for event_id, head, event, reviewer, effect, work in eligible:
        if effect in FORCE_FREE or not work or (event.get("change") or {}).get("affected_provision"):
            continue  # its provision is in no text published here
        published = {k: v for k, v in event.items() if k != "change"}
        file = {"events": [{**published, "id": event_id, "review_state": "reviewed", "reviewed_by": reviewer,
                            "reviewed_at": head["created_at"].isoformat()}]}  # fmt: skip
        try:
            done = legal_events.publish(
                engine, legal_events.EventFile.model_validate(file), dry_run=dry_run, connection=connection
            )
        except (legal_events.Refused, ValueError) as error:
            report["quarantined"].append({"event_id": event_id, "work": work, "reason": str(error)[:300]})
            published_rows.pop(event_id, None)
            continue
        report["events"]["added"] += done["events_added"]
        report["events"]["unchanged"] += done["unchanged"]
    if table is not None:
        _write_changes(
            engine,
            table,
            published_rows,
            report,
            dry_run,
            remove_others=True,
            write=False,
            connection=connection,
        )
    report["links_to_recheck"] = _links_to_recheck(
        engine, connection, before, {_pair(row) for row in published_rows.values()}
    )
    return report


def _names_of(conn, works: set[str], titles: dict[str, str]) -> set[str]:
    """The names, chapter and year aside, of records that may not be named (workbench.law_links.base)."""
    from api.store import tables
    from workbench.law_links import base

    if not works:
        return set()
    sources = tables["sources"]
    found = [titles.get(w) for w in works]
    for row in conn.execute(sources.select().where(sources.c.id.in_(sorted(works)))):
        found += [row.payload.get("title"), row.payload.get("citation")]
    return {base(name) for name in found if name} - {""}


def _pair(row) -> tuple[str | None, str | None]:
    return (row["amending_work"], row["affected_work"])


def _pairs(conn, table) -> set[tuple[str | None, str]]:
    found = conn.execute(text(f"SELECT DISTINCT amending_work, affected_work FROM {table}"))
    return {(r.amending_work, r.affected_work) for r in found}


def _links_to_recheck(engine, connection, before: set, after: set) -> list[dict]:
    """One event, two views (GRF-11): the checked links between two records whose every reviewed change
    left the corpus in this run. A link is a reviewed fact of its own (it comes from the reviewed details)
    and stays public; the run names it so that a person looks at it again, once, when what stood behind it
    has gone. No link is taken down or changed here."""
    lost = sorted((newer, older) for newer, older in before - after if newer and older)
    if not lost:
        return []
    from api.store import tables

    links = tables["amendments"]
    found = []
    with engine.connect() if connection is None else nullcontext(connection) as conn:
        for newer, older in lost:
            rows = conn.execute(
                links.select()
                .where(links.c.source_id == newer, links.c.target_source_id == older)
                .order_by(links.c.id)
            )
            for row in rows:
                if row.payload.get("verified") and row.payload.get("kind") in ("amends", "repeals"):
                    found.append({"link": row.id, "source": newer, "target": older,
                                  "reason": "no reviewed change is left behind it"})  # fmt: skip
    return found


class _Ordered:
    """What operations.events.superseding_order needs of an event: its id and what it supersedes."""

    def __init__(self, id_, supersedes):
        self.id, self.supersedes = id_, supersedes


def _write_changes(
    engine,
    table,
    rows: dict[str, dict],
    report: dict,
    dry_run: bool,
    *,
    remove_others: bool,
    write: bool = True,
    connection=None,
) -> None:
    """Write corpus.legal_change: new rows added and edited ones (an answer for another text) updated; with
    ``remove_others``, rows no longer published (held back, a work now held) removed. Each counted."""
    import json

    with (
        engine.connect() if connection is None else nullcontext(connection) as conn,
        conn.begin() if connection is None else conn.begin_nested() as transaction,
    ):
        if not dry_run:
            from changes.record import fence_catalogue

            fence_catalogue(conn)  # before any row lock; held already inside activation (AG-M7S4-03)
        held_rows = {r.event_id: r for r in conn.execute(text(f"SELECT * FROM {table}"))}
        for event_id, row in rows.items() if write else ():
            values = {**row, "in_texts": json.dumps(row["in_texts"], sort_keys=True)}
            old = held_rows.get(event_id)
            if old is not None and _same(old, row):
                report["changes"]["unchanged"] += 1
                continue
            columns = ", ".join(COLUMNS)
            marks = ", ".join(f"CAST(:{c} AS jsonb)" if c == "in_texts" else f":{c}" for c in COLUMNS)
            updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in COLUMNS if c != "event_id")
            conn.execute(
                text(f"INSERT INTO {table} ({columns}) VALUES ({marks})"
                     f" ON CONFLICT (event_id) DO UPDATE SET {updates}, recorded_at = statement_timestamp()"),
                values,
            )  # fmt: skip
            report["changes"]["updated" if old is not None else "added"] += 1
        gone = [i for i in held_rows if i not in rows] if remove_others else []
        if gone:
            conn.execute(text(f"DELETE FROM {table} WHERE event_id = ANY(:ids)"), {"ids": gone})
            report["changes"]["removed"] += len(gone)
        if dry_run:
            transaction.rollback()
