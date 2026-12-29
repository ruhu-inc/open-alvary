"""Coverage attestations (S4 M9b, Q04-T5): whether a record's inventory of changes was checked.

An empty list of changes says nothing by itself. Only a stored, approved statement for a named scope
and day lets a reader be told "No recorded changes in the checked scope", and only while everything it
rests on still holds: it is the latest revision, it is approved, its day has come and its deadline has
not passed, the record it rests on is public, it is the only such statement, and the changes the
catalogue holds for the record are exactly the ones it lists. Anything else is "unknown". A statement
with a known gap is "incomplete" and never an all-clear. "Complete" is only ever of the scope named: the
language, the period and the exclusions go with it. The answer never names who made the statement or
what it rests on.
"""

import json
from datetime import UTC, date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import text

from operations.dated_reviews import UUID4, Refused, _two_accounts

ATTESTATION_ID = rf"^cov_{UUID4}$"
NONE_RECORDED = "No recorded changes in the checked scope"
UNKNOWN = {"state": "unknown"}
Exclusion = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300)]


class AttestationIn(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=ATTESTATION_ID)
    revision: int = Field(ge=1)
    work: str = Field(min_length=1, max_length=160)
    scope: Literal["whole"] = "whole"
    state: Literal["complete", "incomplete"] = "complete"
    language: str | None = Field(default=None, pattern=r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})*$", max_length=35)
    since: date | None = None  # the first day whose changes were looked for; none is from the start
    exclusions: tuple[Exclusion, ...] = Field(default=(), max_length=10)  # readers are shown these
    programme: str = Field(min_length=1, max_length=200)
    cutoff: date
    review_due: date
    inventory: tuple[str, ...] = ()  # the reviewed change events found in the scope; none is an answer
    evidence_work: str = Field(min_length=1, max_length=160)
    review_state: Literal["approved", "withdrawn"] = "approved"
    reviewed_by: str = Field(min_length=1, max_length=200)
    approved_by: str = Field(min_length=1, max_length=200)
    reviewed_at: datetime
    approved_at: datetime

    @model_validator(mode="after")
    def consistent(self):
        _two_accounts(self.reviewed_by, self.approved_by)
        if self.reviewed_at.tzinfo is None or self.approved_at.tzinfo is None:
            raise ValueError("reviewed_at and approved_at need a time zone")
        if self.approved_at < self.reviewed_at or self.review_due < self.cutoff:
            raise ValueError("approved after it is made, and due on or after the day checked up to")
        if self.since and self.since > self.cutoff:
            raise ValueError("the period checked starts on or before the day checked up to")
        if self.state == "incomplete" and not self.exclusions:
            raise ValueError("an incomplete statement says what was not checked")
        if len(set(self.inventory)) != len(self.inventory):
            raise ValueError("a change is listed once")
        return self


# What a statement could not say before migration 0093, each at what every earlier statement meant.
SINCE_0093 = {"state": "complete", "language": None, "since": None, "exclusions": []}


def content(attestation: AttestationIn) -> dict:
    """What a revision's digest is made of. A field added since the first statements is left out while it
    says what they all meant, so a revision recorded before it can be staged again unchanged (C15)."""
    body = json.loads(attestation.model_dump_json())
    return {k: v for k, v in body.items() if k not in SINCE_0093 or v != SINCE_0093[k]}


def _table(conn) -> str:
    from changes.record import namespace

    return namespace(conn).qualified(conn, "corpus", "coverage_attestation")


def stage(engine, attestations) -> dict:
    """Write each revision once, all or none. A statement is in use as soon as its latest revision is
    approved: what it rests on is checked at every read, not here."""
    from api.store import check_legacy_authority
    from changes.record import digest

    report = {"added": 0, "unchanged": 0}
    with engine.begin() as conn:
        if conn.dialect.name != "postgresql":
            raise Refused("Coverage attestations are stored in the PostgreSQL catalogue.")
        check_legacy_authority(conn, write=True)
        table = _table(conn)
        conn.execute(text("SELECT pg_advisory_xact_lock(hashtext('open_alvary.coverage_attestation'))"))
        for a in attestations:
            body = content(a)
            held = conn.execute(
                text(f"SELECT revision, content_hash FROM {table} WHERE attestation_id = :id"), {"id": a.id}
            ).all()
            same = [h for h in held if h.revision == a.revision]
            if same:
                # Between migration 0093 and 2026-12-28 a digest was made of every field, whatever it said (R06).
                whole = json.loads(a.model_dump_json())
                if same[0].content_hash not in (digest(body), digest(whole)):
                    raise Refused(f"{a.id} revision {a.revision} is recorded: it is not edited")
                report["unchanged"] += 1
                continue
            latest = max((h.revision for h in held), default=0)
            if a.revision != latest + 1:
                raise Refused(f"{a.id}: the next revision is {latest + 1}")
            conn.execute(
                text(
                    f"INSERT INTO {table} (attestation_id, revision, work_id, scope, state, language, since,"
                    " exclusions, programme, cutoff,"
                    " review_due, inventory, evidence_work, review_state, reviewed_by, approved_by,"
                    " reviewed_at, approved_at, content_hash) VALUES (:id, :revision, :work, :scope,"
                    " :state, :language, :since, CAST(:exclusions AS jsonb), :programme, :cutoff, :review_due, CAST(:inventory AS jsonb), :evidence_work,"
                    " :review_state, :reviewed_by, :approved_by, :reviewed_at, :approved_at, :h)"
                ),
                a.model_dump()
                | {
                    "inventory": json.dumps(list(a.inventory)),
                    "exclusions": json.dumps(list(a.exclusions)),
                    "h": digest(body),
                },
            )
            report["added"] += 1
    return report


def coverage(service, work_id: str, language: str | None = None, *, today: date | None = None) -> dict:
    """What a reader of a text in ``language`` may be told of whether this record's changes were checked. ``service`` is the
    catalogue of this request; the caller has shown the record itself is public."""
    from retrieval.qualifications import Changes

    conn = service.repository.connection
    if conn.dialect.name != "postgresql":
        return dict(UNKNOWN)
    table = _table(conn)
    if conn.scalar(text("SELECT to_regclass(:t)"), {"t": table}) is None:
        return dict(UNKNOWN)
    today = today or datetime.now(UTC).date()
    rows = conn.execute(
        text(
            f"SELECT DISTINCT ON (attestation_id) attestation_id, scope, state, language, since,"
            f" exclusions, cutoff, review_due, inventory,"
            f" evidence_work, review_state FROM {table} WHERE work_id = :w"
            " ORDER BY attestation_id, revision DESC"
        ),
        {"w": work_id},
    ).all()
    standing = [r for r in rows if r.review_state == "approved" and r.language in (None, language)]
    # Two statements for one scope are a question for an editor, not an answer for a reader.
    if len(standing) != 1:
        return dict(UNKNOWN)
    one = standing[0]
    reader = Changes(conn)
    held = {c.event_id for c in reader.of(work_id)}
    if (
        not one.cutoff <= today <= one.review_due
        or reader._not_public({one.evidence_work})
        or held != set(one.inventory)
    ):
        return dict(UNKNOWN)
    return {
        "state": one.state,
        "scope": one.scope,
        "language": one.language,
        "since": one.since.isoformat() if one.since else None,
        "exclusions": list(one.exclusions),
        "cutoff": one.cutoff.isoformat(),
        "statement": NONE_RECORDED if not held and one.state == "complete" else None,
    }
