"""Scoped findings on a citation (S4 M9c, EDT-07): how one opinion treats one proposition.

A citation links two passages and is kept as it is. What the citing judgment does with the cited one is
not one fact: its majority may follow proposition P and distinguish Q, a dissent may reject P, and a
later court may reverse only the order. Each is its own reviewed finding here, with its own ID and
revisions, proposed by one account and approved by another: the opinion, the proposition of the cited
judgment at one revision, the forum and matter if it is limited to one, and what it does. A procedure
finding says what happened to the order, and is never a doctrinal treatment. Two findings that disagree
on one scope are kept as contested, and neither is told as the conclusion.

The old shape (one treatment per citation, migration 0042) is kept for citations with no finding here
(scope unknown, never read as a holding). Where a citation has any, the old treatment is shown only
when exactly one live finding says the same thing without loss (``shown_in_v1``); otherwise the
citation alone is shown. Withdrawing every finding does not bring the old treatment back.

No public route serves the findings themselves yet.
"""

import hashlib
import json
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import text

from operations.citations import CITATION_ID, COURTS_OWN, OPINIONS, TREATMENTS
from operations.dated_reviews import UUID4, Refused, _two_accounts
from operations.precedent import PROPOSITION_ID

ASSERTION_ID = rf"^tas_{UUID4}$"
TABLES = ("treatment_assertion", "proposition", "citation")


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AssertionIn(Record):
    id: str = Field(pattern=ASSERTION_ID)
    revision: int = Field(ge=1)
    citation: str = Field(pattern=CITATION_ID)
    family: Literal["treatment", "procedure"]
    opinion: OPINIONS  # the opinion of the citing judgment the passage is in
    # A treatment: of which proposition of the cited judgment, and what it does with it.
    proposition: str | None = Field(default=None, pattern=PROPOSITION_ID)
    proposition_revision: int | None = Field(default=None, ge=1)
    treatment: TREATMENTS | None = None
    direction: Literal["positive", "negative", "neutral"] | None = None
    # Procedure: what the later court did to the order, and to how much of it. Not a view of the law.
    outcome: Literal["affirmed", "reversed", "varied", "remitted", "dismissed"] | None = None
    order_scope: str | None = Field(default=None, min_length=1, max_length=500)
    issue: str = Field(min_length=1, max_length=200)
    forum: str | None = Field(default=None, min_length=1, max_length=100)
    forum_jurisdiction: str | None = Field(default=None, min_length=2, max_length=40)
    matter: str | None = Field(default=None, min_length=1, max_length=100)
    assessed_on: date
    locator: str = Field(min_length=1, max_length=300)  # the citing paragraph
    quote: str = Field(min_length=1, max_length=2000)  # its own words
    reasons: str = Field(min_length=1, max_length=2000)
    contrary_considered: tuple[str, ...] = ()
    review_state: Literal["approved", "contested", "withdrawn"] = "approved"
    proposed_by: str = Field(min_length=1, max_length=200)
    approved_by: str = Field(min_length=1, max_length=200)
    approver_qualification: str = Field(min_length=1, max_length=300)

    @model_validator(mode="after")
    def consistent(self):
        _two_accounts(self.proposed_by, self.approved_by)
        if not self.approver_qualification.strip():
            raise ValueError("a finding is approved by a reviewer who states a legal qualification")
        doctrine = (self.proposition, self.proposition_revision, self.treatment, self.direction)
        procedure = (self.outcome, self.order_scope)
        if self.family == "treatment" and (None in doctrine or any(v is not None for v in procedure)):
            raise ValueError(
                "a treatment names the proposition, its revision, the treatment and its direction"
            )
        if self.family == "procedure" and (None in procedure or any(v is not None for v in doctrine)):
            raise ValueError("a procedure finding says what was done to the order, and nothing of the law")
        if self.treatment == "overrules" and self.opinion != COURTS_OWN:
            raise ValueError("an overruling is the court's: it is recorded from the majority opinion")
        if (self.forum is None) != (self.forum_jurisdiction is None):
            raise ValueError("a forum is named with its jurisdiction")
        return self

    def scope(self) -> str:
        """What a finding is about, apart from what it concludes: one live approved finding per scope."""
        key = [self.citation, self.family, self.opinion, self.proposition, self.forum, self.forum_jurisdiction,
               self.matter]  # fmt: skip
        return hashlib.sha256(json.dumps(key).encode()).hexdigest()


class AssertionFile(Record):
    assertions: tuple[AssertionIn, ...] = ()


def _tables(conn) -> dict[str, str]:
    from changes.record import namespace

    ns = namespace(conn)
    return {name: ns.qualified(conn, "corpus", name) for name in TABLES}


def tables(conn) -> dict[str, str] | None:
    """The tables a finding is read from, or None where there are none (SQLite, or before 0081)."""
    if conn.dialect.name != "postgresql":
        return None
    t = _tables(conn)
    if conn.scalar(text("SELECT to_regclass(:t)"), {"t": t["treatment_assertion"]}) is None:
        return None
    return t


def _live(t: dict, citation: str) -> str:
    """FROM and WHERE of a citation's live findings: the latest revision of each, unless withdrawn."""
    a = t["treatment_assertion"]
    return (
        f"FROM {a} a WHERE a.citation_id = {citation} AND a.review_state <> 'withdrawn' AND a.revision ="
        f" (SELECT max(n.revision) FROM {a} n WHERE n.assertion_id = a.assertion_id)"
    )


def _stands(t: dict) -> str:
    """The proposition a finding names is still approved at the revision it named."""
    p = t["proposition"]
    return (
        f"EXISTS (SELECT 1 FROM {p} p WHERE p.proposition_id = a.proposition_id AND p.revision ="
        " a.proposition_revision AND p.review_state = 'approved' AND NOT EXISTS"
        f" (SELECT 1 FROM {p} q WHERE q.proposition_id = p.proposition_id AND q.revision > p.revision))"
    )


def shown_in_v1(t: dict, *, citation: str, treatment: str) -> str:
    """SQL: whether the old one-treatment row of a citation may be shown. ``citation`` and ``treatment``
    are the outer query's column references. Yes where the citation has no finding at all (the old
    observation, scope unknown). Where it has any: only when exactly one is live, and that one is
    approved, a treatment by the majority, of a proposition that still stands, not limited to a forum or
    matter, and the same treatment the old row states. Never by order or severity among several."""
    a = t["treatment_assertion"]
    return (
        f"(NOT EXISTS (SELECT 1 FROM {a} x WHERE x.citation_id = {citation}) OR COALESCE((SELECT count(*) = 1"
        " AND bool_and(a.review_state = 'approved' AND a.family = 'treatment' AND a.opinion = 'majority'"
        f" AND a.treatment = {treatment} AND a.body ->> 'forum' IS NULL AND a.body ->> 'matter' IS NULL"
        f" AND {_stands(t)}) {_live(t, citation)}), false))"
    )


def stage(engine, file: AssertionFile) -> dict:
    """Write the file's revisions once each, all or none. A treatment is of a proposition of the very
    judgment its citation cites, approved at the revision named. Afterwards each scope has at most one
    live approved finding: a disagreement is recorded as contested, not as two conclusions."""
    from api.store import check_legacy_authority
    from changes.record import digest

    report = {"added": 0, "unchanged": 0}
    with engine.begin() as conn:
        if conn.dialect.name != "postgresql":
            raise Refused("Findings are stored in the PostgreSQL catalogue.")
        check_legacy_authority(conn, write=True)
        t = _tables(conn)
        a = t["treatment_assertion"]
        conn.execute(text("SELECT pg_advisory_xact_lock(hashtext('open_alvary.treatment_assertion'))"))
        for item in file.assertions:
            cited = conn.execute(
                text(
                    f"SELECT cited_work FROM {t['citation']} WHERE citation_id = :id AND review_state = 'reviewed'"
                ),
                {"id": item.citation},
            ).scalar_one_or_none()
            if cited is None:
                raise Refused(f"{item.id}: its citation is not a reviewed citation")
            if item.family == "treatment" and item.review_state != "withdrawn":
                of = conn.execute(
                    text(
                        f"SELECT decision, review_state FROM {t['proposition']} WHERE proposition_id = :p"
                        " AND revision = :r"
                    ),
                    {"p": item.proposition, "r": item.proposition_revision},
                ).one_or_none()
                if of is None or of.review_state != "approved":
                    raise Refused(
                        f"{item.id}: revision {item.proposition_revision} of its proposition is not approved"
                    )
                if of.decision != cited:
                    raise Refused(f"{item.id}: that is not a proposition of the judgment this citation cites")
            body = json.loads(item.model_dump_json())
            held = dict(
                conn.execute(
                    text(f"SELECT revision, body_hash FROM {a} WHERE assertion_id = :id"), {"id": item.id}
                ).all()
            )
            if item.revision in held:
                if held[item.revision] != digest(body):
                    raise Refused(f"{item.id} revision {item.revision} is recorded: it is not edited")
                report["unchanged"] += 1
                continue
            if item.revision != max(held, default=0) + 1:
                raise Refused(f"{item.id}: the next revision is {max(held, default=0) + 1}")
            if (
                held
                and conn.scalar(
                    text(f"SELECT scope_hash FROM {a} WHERE assertion_id = :id LIMIT 1"), {"id": item.id}
                )
                != item.scope()
            ):
                raise Refused(f"{item.id}: a finding keeps its scope; another scope is another finding")
            conn.execute(
                text(
                    f"INSERT INTO {a} (assertion_id, revision, citation_id, family, opinion, treatment,"
                    " proposition_id, proposition_revision, scope_hash, body, body_hash, review_state, proposed_by,"
                    " approved_by) VALUES (:id, :rev, :c, :family, :opinion, :treatment, :p, :pr, :scope,"
                    " CAST(:body AS jsonb), :h, :state, :by, :ok)"
                ),
                {"id": item.id, "rev": item.revision, "c": item.citation, "family": item.family,
                 "opinion": item.opinion, "treatment": item.treatment, "p": item.proposition,
                 "pr": item.proposition_revision, "scope": item.scope(), "body": json.dumps(body, ensure_ascii=False),
                 "h": digest(body), "state": item.review_state, "by": item.proposed_by, "ok": item.approved_by},
            )  # fmt: skip
            report["added"] += 1
        for citation in sorted({item.citation for item in file.assertions}):
            twice = conn.execute(
                text(
                    f"SELECT 1 {_live(t, ':c')} AND a.review_state = 'approved' GROUP BY a.scope_hash HAVING count(*) > 1"
                ),
                {"c": citation},
            ).first()
            if twice is not None:
                raise Refused(
                    f"{citation}: two approved findings for one scope; record a disagreement as contested"
                )
    return report


SHOWN = ("opinion", "proposition", "proposition_revision", "issue", "forum", "forum_jurisdiction", "matter",
         "assessed_on", "locator", "quote")  # fmt: skip


def findings(conn, citation_id: str) -> dict:
    """A citation's live findings, in three groups that are never merged: treatments, procedure, and
    what is unresolved. A contested finding, and one whose proposition no longer stands as it was
    assessed, keeps its scope and passage and loses its conclusion."""
    t = tables(conn)
    out = {"citation": citation_id, "treatments": [], "procedure": [], "unresolved": []}
    if t is None:
        return out
    rows = conn.execute(
        text(
            f"SELECT a.assertion_id, a.revision, a.family, a.review_state, a.body, a.family = 'procedure' OR"
            f" {_stands(t)} AS stands {_live(t, ':c')} ORDER BY a.assertion_id"
        ),
        {"c": citation_id},
    ).all()
    for row in rows:
        entry = {"id": row.assertion_id, "revision": row.revision} | {k: row.body.get(k) for k in SHOWN}
        if row.review_state == "contested" or not row.stands:
            why = "contested" if row.review_state == "contested" else "unassessed"
            out["unresolved"].append(entry | {"family": row.family, "state": why})
        elif row.family == "procedure":
            out["procedure"].append(entry | {k: row.body[k] for k in ("outcome", "order_scope")})
        else:
            out["treatments"].append(entry | {k: row.body[k] for k in ("treatment", "direction")})
    return out
