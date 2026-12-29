"""Stored dated reviews (S4 M9b, Q04.4): staged as immutable revisions, activated after every dependency
is checked again, and read back as the reviews api.dated_reading chooses from.

A review says which printed edition holds one provision's words over an interval, for one language. One
account records it and another approves it. A correction is a new revision of the same review; a review
may also replace another (``supersedes``). Staging writes rows and changes nothing that is read.
Activation is the only step that puts a revision in use: it verifies every pin against the catalogue as
it is now and refuses a set in which two reviews in use would answer the same provision, language and
day. No fixture, hash match or report made in memory is an approval: only these rows are.
"""

import json
from dataclasses import asdict
from datetime import UTC, date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import text

from api.catalogue import SourceUnavailable
from api.dated_reading import Pin, Review
from operations.events import in_a_circle

UUID4 = "[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
REVIEW_ID = rf"^dtr_{UUID4}$"
HASH = r"^[0-9a-f]{64}$"
TABLES = ("component_mapping", "dated_review", "dated_review_active")


class Refused(ValueError):
    pass


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PinIn(Record):
    """One provision of one printed edition, by its bytes."""

    work: str = Field(min_length=1, max_length=160)
    language: str = Field(min_length=2, max_length=35)
    version: str = Field(min_length=1, max_length=160)
    content_hash: str = Field(pattern=HASH)
    anchor: str = Field(min_length=1, max_length=300)
    locator: str = Field(min_length=1, max_length=300)
    span_hash: str = Field(pattern=HASH)
    published: date

    def pin(self) -> Pin:
        return Pin(**self.model_dump())


class AbsentChange(Record):
    amendment: PinIn
    effective: date


def _two_accounts(first: str, second: str) -> None:
    if first.strip().casefold() == second.strip().casefold():
        raise ValueError("the account that approves is not the account that reviewed")


class MappingIn(Record):
    """The reviewed correspondence of a provision in one edition to the same provision in the next."""

    work: str = Field(min_length=1, max_length=160)
    component: str = Field(min_length=1, max_length=200)
    language: str = Field(min_length=2, max_length=35)
    revision: int = Field(ge=1)
    from_pin: PinIn
    to_pin: PinIn
    reviewed_by: str = Field(min_length=1, max_length=200)
    approved_by: str = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def consistent(self):
        _two_accounts(self.reviewed_by, self.approved_by)
        for pin in (self.from_pin, self.to_pin):
            if (pin.work, pin.language) != (self.work, self.language):
                raise ValueError("a mapping is within one work and one language")
        if self.from_pin.published >= self.to_pin.published:
            raise ValueError("a mapping runs from an earlier edition to a later one")
        return self


class DatedReviewIn(Record):
    id: str = Field(pattern=REVIEW_ID)
    revision: int = Field(ge=1)
    supersedes: str | None = Field(default=None, pattern=REVIEW_ID)
    component: str = Field(min_length=1, max_length=200)
    mapping_revision: int | None = Field(default=None, ge=1)
    reference: str = Field(min_length=1, max_length=300)
    # Legal effect: inclusive start, exclusive end. An end not known is not an open end.
    starts_on: date
    ends_on: date | None = None
    end_state: Literal["known", "open", "unknown"]
    reviewed_through: date  # inclusive: the last day the review answers for
    authority: Literal["authoritative", "translation", "unstated"]
    programme: str = Field(min_length=1, max_length=200)
    review_due: date
    kind: Literal["original", "consolidation", "translation"]
    result: Literal["reviewed", "no_consolidation", "language_gap", "incomplete"]
    selected: PinIn
    fallback: PinIn | None = None
    requires: tuple[PinIn, ...] = ()
    translation: PinIn | None = None
    previous: PinIn | None = None
    absent_change: AbsentChange | None = None
    review_state: Literal["approved", "withdrawn"] = "approved"
    reviewed_by: str = Field(min_length=1, max_length=200)
    reviewer_role: str = Field(min_length=1, max_length=300)
    approved_by: str = Field(min_length=1, max_length=200)
    approver_role: str = Field(min_length=1, max_length=300)
    reviewed_at: datetime
    approved_at: datetime

    @model_validator(mode="after")
    def consistent(self):
        _two_accounts(self.reviewed_by, self.approved_by)
        if self.reviewed_at.tzinfo is None or self.approved_at.tzinfo is None:
            raise ValueError("reviewed_at and approved_at need a time zone")
        if self.approved_at < self.reviewed_at:
            raise ValueError("a review is approved after it is made")
        if (self.end_state == "known") != (self.ends_on is not None):
            raise ValueError("ends_on is given when, and only when, the end is known")
        if self.ends_on is not None and self.ends_on <= self.starts_on:
            raise ValueError("an interval ends after it starts")
        if self.reviewed_through < self.starts_on:
            raise ValueError("reviewed_through is on or after the start")
        if self.supersedes == self.id:
            raise ValueError("a review does not supersede itself")
        if (self.previous is None) != (self.mapping_revision is None):
            raise ValueError("an earlier provision is named with the mapping revision that reviewed it")
        return self

    def decision(self) -> dict:
        return json.loads(
            self.model_dump_json(
                include={"reference", "kind", "result", "selected", "fallback", "requires", "translation",
                         "previous", "absent_change"}
            )
        )  # fmt: skip

    def review(self, *, overdue: bool = False) -> Review:
        return _review(
            self.decision(), self.starts_on, self.ends_on, self.end_state, self.reviewed_through,
            self.component, overdue,
        )  # fmt: skip


def too_early(review: Review) -> str | None:
    """Why a review cannot be recorded or put in use: it starts before a text it rests on was published, so
    its first days would find no text at all, and no reason (KF-DT-03). None when it starts in time. This is
    asked of what is about to be recorded or used, never of a revision recorded before the rule (R19)."""
    absent = review.absent_change and review.absent_change[0]
    for pin in filter(None, (review.selected, review.fallback, review.previous, absent, *review.requires)):
        if pin.published > review.start:
            return (
                f"it starts on {review.start.isoformat()}, before a text it rests on was published "
                f"({pin.published.isoformat()}): start it on that day or later"
            )
    return None


class DatedReviewFile(Record):
    mappings: tuple[MappingIn, ...] = ()
    reviews: tuple[DatedReviewIn, ...] = ()


def _pin(value) -> Pin | None:
    return Pin(**{**value, "published": date.fromisoformat(value["published"])}) if value else None


def _review(decision, starts_on, ends_on, end_state, reviewed_through, component, overdue) -> Review:
    absent = decision.get("absent_change")
    return Review(
        decision["reference"], starts_on, ends_on, reviewed_through, decision["kind"], decision["result"],
        _pin(decision["selected"]), _pin(decision.get("fallback")),
        tuple(_pin(p) for p in decision.get("requires", ())), _pin(decision.get("translation")),
        _pin(decision.get("previous")),
        (_pin(absent["amendment"]), date.fromisoformat(absent["effective"])) if absent else None,
        component=component, overdue=overdue, end_unknown=end_state == "unknown",
    )  # fmt: skip


def _tables(conn) -> dict[str, str]:
    from changes.record import namespace

    ns = namespace(conn)
    return {name: ns.qualified(conn, "corpus", name) for name in TABLES}


def _open(conn, *, write: bool) -> dict[str, str]:
    from api.store import check_legacy_authority

    if conn.dialect.name != "postgresql":
        raise Refused("Dated reviews are stored in the PostgreSQL catalogue.")
    check_legacy_authority(conn, write=write)
    t = _tables(conn)
    if conn.scalar(text("SELECT to_regclass(:t)"), {"t": t["dated_review"]}) is None:
        raise Refused("The catalogue has no dated-review tables yet: migrate it first.")
    return t


def stage(engine, file: DatedReviewFile) -> dict:
    """Write the file's mappings and review revisions in one transaction, or none of them. A row already
    held with the same content is left; one held with other content is refused: a revision is not
    edited. Nothing staged is in use until it is activated."""
    from changes.record import digest

    report = {"mappings_added": 0, "reviews_added": 0, "unchanged": 0}
    with engine.begin() as conn:
        t = _open(conn, write=True)
        conn.execute(text("SELECT pg_advisory_xact_lock(hashtext('open_alvary.dated_review'))"))
        for m in file.mappings:
            key = {"w": m.work, "c": m.component, "l": m.language, "r": m.revision}
            body = (json.loads(m.from_pin.model_dump_json()), json.loads(m.to_pin.model_dump_json()))
            held = conn.execute(
                text(
                    f"SELECT from_pin, to_pin FROM {t['component_mapping']} WHERE work_id = :w"
                    " AND component = :c AND language = :l AND revision = :r"
                ),
                key,
            ).one_or_none()
            if held is not None:
                if (held.from_pin, held.to_pin) != body:
                    raise Refused(
                        f"Mapping {m.component} revision {m.revision} is recorded: it is not edited"
                    )
                report["unchanged"] += 1
                continue
            latest = conn.scalar(
                text(
                    f"SELECT max(revision) FROM {t['component_mapping']} WHERE work_id = :w"
                    " AND component = :c AND language = :l"
                ),
                key,
            )
            if m.revision != (latest or 0) + 1:
                raise Refused(f"Mapping {m.component}: the next revision is {(latest or 0) + 1}")
            conn.execute(
                text(
                    f"INSERT INTO {t['component_mapping']} (work_id, component, language, revision, from_pin,"
                    " to_pin, reviewed_by, approved_by) VALUES (:w, :c, :l, :r, CAST(:f AS jsonb),"
                    " CAST(:t AS jsonb), :by, :ok)"
                ),
                key | {"f": json.dumps(body[0]), "t": json.dumps(body[1]), "by": m.reviewed_by,
                       "ok": m.approved_by},
            )  # fmt: skip
            report["mappings_added"] += 1
        for r in file.reviews:
            decision = r.decision()
            row = {
                "id": r.id, "rev": r.revision, "sup": r.supersedes, "w": r.selected.work, "c": r.component,
                "m": r.mapping_revision, "l": r.selected.language, "v": r.selected.version, "s": r.starts_on,
                "e": r.ends_on, "es": r.end_state, "rt": r.reviewed_through, "a": r.authority,
                "p": r.programme, "due": r.review_due, "d": json.dumps(decision, ensure_ascii=False),
                "st": r.review_state, "by": r.reviewed_by, "role": r.reviewer_role, "ok": r.approved_by,
                "okrole": r.approver_role, "at": r.reviewed_at, "okat": r.approved_at,
            }  # fmt: skip
            # What a revision is, whole: any difference is another revision.
            row["h"] = digest({k: str(v) if isinstance(v, date | datetime) else v
                               for k, v in row.items() if k != "d"} | {"d": decision})  # fmt: skip
            held = conn.execute(
                text(f"SELECT revision, decision_hash FROM {t['dated_review']} WHERE review_id = :id"),
                {"id": r.id},
            ).all()
            same = [h for h in held if h.revision == r.revision]
            if same:
                if same[0].decision_hash != row["h"]:
                    raise Refused(f"{r.id} revision {r.revision} is recorded: it is not edited")
                report["unchanged"] += 1
                continue
            latest = max((h.revision for h in held), default=0)
            if r.revision != latest + 1:
                raise Refused(f"{r.id}: the next revision is {latest + 1}")
            if r.review_state == "approved" and (early := too_early(r.review())):
                raise Refused(f"{r.id}: {early}")
            if r.supersedes:
                latest_of = dict(
                    conn.execute(
                        text(
                            f"SELECT DISTINCT ON (review_id) review_id, supersedes FROM {t['dated_review']}"
                            " ORDER BY review_id, revision DESC"
                        )
                    )
                    .tuples()
                    .all()
                )
                if r.supersedes not in latest_of:
                    raise Refused(f"{r.id} supersedes {r.supersedes}, which is not recorded")
                if r.id in in_a_circle(latest_of | {r.id: r.supersedes}):
                    raise Refused(f"{r.id} supersedes {r.supersedes}, which already replaces it")
            if r.previous is not None:
                mapped = conn.execute(
                    text(
                        f"SELECT from_pin, to_pin FROM {t['component_mapping']} WHERE work_id = :w"
                        " AND component = :c AND language = :l AND revision = :m"
                    ),
                    row,
                ).one_or_none()
                wanted = (json.loads(r.previous.model_dump_json()), json.loads(r.selected.model_dump_json()))
                if mapped is None or (mapped.from_pin, mapped.to_pin) != wanted:
                    raise Refused(
                        f"{r.id}: no mapping revision {r.mapping_revision} joins those two provisions"
                    )
            conn.execute(
                text(
                    f"INSERT INTO {t['dated_review']} (review_id, revision, supersedes, work_id, component,"
                    " mapping_revision, language, version_id, starts_on, ends_on, end_state, reviewed_through,"
                    " authority, programme, review_due, decision, decision_hash, review_state, reviewed_by,"
                    " reviewer_role, approved_by, approver_role, reviewed_at, approved_at) VALUES (:id, :rev,"
                    " :sup, :w, :c, :m, :l, :v, :s, :e, :es, :rt, :a, :p, :due, CAST(:d AS jsonb), :h, :st,"
                    " :by, :role, :ok, :okrole, :at, :okat)"
                ),
                row,
            )
            report["reviews_added"] += 1
    return report


def _service(conn):
    from api.catalogue import LegacyCatalogue
    from api.repositories import LegacyRepository

    return LegacyCatalogue(LegacyRepository(conn))


def _span(row) -> tuple[date, date]:
    """The days a review in use answers for, as [first, last]. An end not known stops at the last day
    reviewed; so does an open one, which says only that no end was found up to that day."""
    last = row.reviewed_through
    if row.ends_on is not None:
        last = min(last, date.fromordinal(row.ends_on.toordinal() - 1))
    return row.starts_on, last


SELECT = (
    "SELECT r.review_id, r.revision, r.supersedes, r.work_id, r.component, r.language, r.starts_on,"
    " r.ends_on, r.end_state, r.reviewed_through, r.review_due, r.decision, r.review_state"
)


def activate(engine, ids, *, by: str, today: date | None = None) -> dict:
    """Put the latest revision of each named review in use, or take it out of use if that revision is
    withdrawn; all of them, or none. Every pin of every revision is verified against the catalogue as it
    is now, and the reviews in use afterwards must not answer the same provision, language and day twice.
    A review that supersedes another takes it out of use in the same step."""
    if not by.strip():
        raise Refused("Name who activates.")
    today = today or datetime.now(UTC).date()
    report = {"activated": 0, "deactivated": 0, "unchanged": 0}
    with engine.begin() as conn:
        t = _open(conn, write=True)
        conn.execute(text("SELECT pg_advisory_xact_lock(hashtext('open_alvary.dated_review'))"))
        service = _service(conn)
        for review_id in dict.fromkeys(ids):
            row = conn.execute(
                text(
                    f"{SELECT} FROM {t['dated_review']} r WHERE r.review_id = :id ORDER BY r.revision DESC LIMIT 1"
                ),
                {"id": review_id},
            ).one_or_none()
            if row is None:
                raise Refused(f"{review_id} is not recorded")
            now = conn.scalar(
                text(f"SELECT revision FROM {t['dated_review_active']} WHERE review_id = :id"),
                {"id": review_id},
            )
            if row.review_state == "withdrawn":
                done = conn.execute(
                    text(f"DELETE FROM {t['dated_review_active']} WHERE review_id = :id"), {"id": review_id}
                ).rowcount
                report["deactivated" if done else "unchanged"] += 1
                continue
            if row.reviewed_through > today:
                raise Refused(f"{review_id}: reviewed through a day that has not come")
            if row.review_due < today:
                raise Refused(f"{review_id}: its review is overdue; record a fresh one")
            review = _review(row.decision, row.starts_on, row.ends_on, row.end_state, row.reviewed_through,
                             row.component, False)  # fmt: skip
            if early := too_early(review):
                raise Refused(f"{review_id}: {early}")
            pins = [review.selected, review.fallback, *review.requires, review.translation, review.previous]
            if review.absent_change:
                pins.append(review.absent_change[0])
            try:
                for pin in filter(None, pins):
                    pin.verify(service, row.reviewed_through)
            except SourceUnavailable:
                # Which dependency is not said: it may be one the public cannot be told of.
                raise Refused(f"{review_id}: a source it rests on is not available as reviewed") from None
            if now == row.revision:
                report["unchanged"] += 1
            else:
                conn.execute(
                    text(
                        f"INSERT INTO {t['dated_review_active']} (review_id, revision, activated_by)"
                        " VALUES (:id, :rev, :by) ON CONFLICT (review_id) DO UPDATE SET revision = :rev,"
                        " activated_by = :by, activated_at = statement_timestamp()"
                    ),
                    {"id": review_id, "rev": row.revision, "by": by.strip()},
                )
                report["activated"] += 1
            if row.supersedes:
                report["deactivated"] += conn.execute(
                    text(f"DELETE FROM {t['dated_review_active']} WHERE review_id = :id"),
                    {"id": row.supersedes},
                ).rowcount
        used = conn.execute(
            text(
                f"{SELECT} FROM {t['dated_review']} r JOIN {t['dated_review_active']} a"
                " ON a.review_id = r.review_id AND a.revision = r.revision ORDER BY r.review_id"
            )
        ).all()
        for i, one in enumerate(used):
            for other in used[i + 1 :]:
                if (one.work_id, one.component, one.language) != (
                    other.work_id,
                    other.component,
                    other.language,
                ):
                    continue
                (a, b), (c, d) = _span(one), _span(other)
                if a <= d and c <= b:
                    raise Refused(
                        f"{one.review_id} and {other.review_id} would both answer {one.component} in"
                        f" {one.language} on {max(a, c).isoformat()}"
                    )
    return report


def stored(engine, *, today=None):
    """The reviews in use, read from the catalogue at each call: what api.dated_reading chooses from.
    A review past its deadline is still returned, marked overdue: the reader is told its last check is
    overdue and no dated conclusion is drawn from it (Q04-T4)."""

    def reviews() -> list[Review]:
        day = today() if callable(today) else (today or datetime.now(UTC).date())
        with engine.connect() as conn:
            t = _tables(conn)
            rows = conn.execute(
                text(
                    f"{SELECT} FROM {t['dated_review']} r JOIN {t['dated_review_active']} a"
                    " ON a.review_id = r.review_id AND a.revision = r.revision"
                    " WHERE r.review_state = 'approved' ORDER BY r.review_id"
                )
            ).all()
        return [
            _review(r.decision, r.starts_on, r.ends_on, r.end_state, r.reviewed_through, r.component,
                    r.review_due < day)
            for r in rows
        ]  # fmt: skip

    return reviews


def record_of(review: Review, **values) -> dict:
    """A review held in memory as a file entry (for fixtures and imports): the caller adds the identities."""
    body = {
        "reference": review.reference, "starts_on": review.start.isoformat(),
        "ends_on": review.until.isoformat() if review.until else None,
        "end_state": "known" if review.until else "open",
        "reviewed_through": review.reviewed_through.isoformat(), "kind": review.kind, "result": review.result,
    }  # fmt: skip
    for name in ("selected", "fallback", "translation", "previous"):
        pin = getattr(review, name)
        body[name] = _plain(pin) if pin else None
    body["requires"] = [_plain(p) for p in review.requires]
    if review.absent_change:
        body["absent_change"] = {
            "amendment": _plain(review.absent_change[0]), "effective": review.absent_change[1].isoformat(),
        }  # fmt: skip
    return body | values


def _plain(pin: Pin) -> dict:
    return asdict(pin) | {"published": pin.published.isoformat()}
