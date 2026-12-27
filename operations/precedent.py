"""Judicial precedent in a named forum (S4 M9a, EDT-06): three facts, kept apart.

1. What was decided: a reviewed proposition, which is one passage of one opinion of a decision, with its
   role (holding or other), its issue and the court that decided it on that day.
2. How that court bears on the forum: the court register's answer for the two courts, the matter and the
   day asked, from reviewed entries only (api.courts). Without a forum, only what the register says in
   general.
3. Whether this proposition carries that authority there: a separate reviewed assessment for this
   proposition, forum, matter and day, which names the register entries it rests on.

None is inferred from another. A binding court relation leaves the proposition unassessed until an
assessment says so; a minority opinion, or a plurality without a verified shared rationale, is never
recorded as a holding; where the jurisdiction's reviewed rule is that precedent does not bind, no
assessment is told as binding. When a review something rests on is withdrawn or the entry changes, the
conclusion that rested on it becomes unassessed, and comes back only by a fresh decision.

One account proposes and another approves; a revision is written once. The API
and a judgment's page read it (api.catalogue).
"""

import argparse
import json
import sys
from collections.abc import Callable
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import text

from api import courts
from operations.dated_reviews import UUID4, Refused, _two_accounts

PROPOSITION_ID = rf"^prp_{UUID4}$"
ASSESSMENT_ID = rf"^fas_{UUID4}$"
OPINIONS = Literal["majority", "concurrence", "dissent", "plurality", "order", "unknown"]
UNASSESSED = {"state": "unassessed"}


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PropositionIn(Record):
    id: str = Field(pattern=PROPOSITION_ID)
    revision: int = Field(ge=1)
    decision: str = Field(min_length=1, max_length=160)
    jurisdiction: str = Field(min_length=2, max_length=40)
    court: str = Field(min_length=1, max_length=100)  # the register's court that decided it
    decided_on: date
    opinion: OPINIONS
    shared_rationale_verified: bool = False  # a plurality: the opinions that make the result share this
    locator: str = Field(min_length=1, max_length=300)
    quote: str = Field(min_length=1, max_length=2000)
    language: str = Field(min_length=2, max_length=35)
    role: Literal["holding", "obiter", "other"]
    issue: str = Field(min_length=1, max_length=200)
    statement: str = Field(min_length=1, max_length=1000)
    review_state: Literal["approved", "withdrawn"] = "approved"
    proposed_by: str = Field(min_length=1, max_length=200)
    approved_by: str = Field(min_length=1, max_length=200)
    approver_qualification: str = Field(min_length=1, max_length=300)

    @model_validator(mode="after")
    def consistent(self):
        _two_accounts(self.proposed_by, self.approved_by)
        if not self.approver_qualification.strip():
            raise ValueError("a proposition is approved by a reviewer who states a legal qualification")
        if self.role == "holding" and not (
            self.opinion == "majority" or (self.opinion == "plurality" and self.shared_rationale_verified)
        ):
            raise ValueError(
                "a holding is recorded from the majority, or from a plurality whose shared rationale is verified"
            )
        return self


class AssessmentIn(Record):
    id: str = Field(pattern=ASSESSMENT_ID)
    revision: int = Field(ge=1)
    proposition: str = Field(pattern=PROPOSITION_ID)
    proposition_revision: int = Field(ge=1)
    forum: str = Field(min_length=1, max_length=100)  # the receiving court, in its jurisdiction's register
    forum_jurisdiction: str = Field(min_length=2, max_length=40)
    matter: str | None = Field(default=None, min_length=1, max_length=100)
    valid_from: date
    valid_until: date | None = None
    outcome: Literal["binding", "persuasive", "not_binding", "unresolved"]
    reasons: str = Field(min_length=1, max_length=2000)
    contrary_considered: tuple[str, ...] = ()
    # Each register entry the assessment rests on, with the digest it had when assessed.
    rests_on: dict[str, str] = Field(min_length=1)
    review_state: Literal["approved", "withdrawn"] = "approved"
    proposed_by: str = Field(min_length=1, max_length=200)
    approved_by: str = Field(min_length=1, max_length=200)
    approver_qualification: str = Field(min_length=1, max_length=300)

    @model_validator(mode="after")
    def consistent(self):
        _two_accounts(self.proposed_by, self.approved_by)
        if not self.approver_qualification.strip():
            raise ValueError("an assessment is approved by a reviewer who states a legal qualification")
        if self.valid_until is not None and self.valid_until <= self.valid_from:
            raise ValueError("an interval ends after it starts")
        return self


class PrecedentFile(Record):
    propositions: tuple[PropositionIn, ...] = ()
    assessments: tuple[AssessmentIn, ...] = ()


def _tables(conn) -> dict[str, str]:
    from changes.record import namespace

    ns = namespace(conn)
    return {name: ns.qualified(conn, "corpus", name) for name in ("proposition", "forum_assessment")}


def stage(engine, file: PrecedentFile) -> dict:
    """Write the file's revisions once each, all or none. An assessment is of one revision of a
    proposition that is a holding; of anything else it may say only persuasive, not binding or
    unresolved."""
    from api.store import check_legacy_authority
    from changes.record import digest

    report = {"propositions_added": 0, "assessments_added": 0, "unchanged": 0}
    with engine.begin() as conn:
        if conn.dialect.name != "postgresql":
            raise Refused("Propositions are stored in the PostgreSQL catalogue.")
        check_legacy_authority(conn, write=True)
        t = _tables(conn)
        conn.execute(text("SELECT pg_advisory_xact_lock(hashtext('open_alvary.precedent'))"))

        def write(table, key, item, body, extra_columns="", extra_values="", extra=None):
            held = conn.execute(
                text(f"SELECT revision, body_hash FROM {table} WHERE {key} = :id"), {"id": item.id}
            ).all()
            same = [h for h in held if h.revision == item.revision]
            if same:
                if same[0].body_hash != digest(body):
                    raise Refused(f"{item.id} revision {item.revision} is recorded: it is not edited")
                return False
            latest = max((h.revision for h in held), default=0)
            if item.revision != latest + 1:
                raise Refused(f"{item.id}: the next revision is {latest + 1}")
            conn.execute(
                text(
                    f"INSERT INTO {table} ({key}, revision, {extra_columns} body, body_hash, review_state,"
                    f" proposed_by, approved_by) VALUES (:id, :rev, {extra_values} CAST(:body AS jsonb), :h,"
                    " :state, :by, :ok)"
                ),
                {"id": item.id, "rev": item.revision, "body": json.dumps(body, ensure_ascii=False),
                 "h": digest(body), "state": item.review_state, "by": item.proposed_by,
                 "ok": item.approved_by} | (extra or {}),
            )  # fmt: skip
            return True

        for p in file.propositions:
            body = json.loads(p.model_dump_json())
            added = write(t["proposition"], "proposition_id", p, body, "decision,", ":decision,",
                          {"decision": p.decision})  # fmt: skip
            report["propositions_added" if added else "unchanged"] += 1
        for a in file.assessments:
            of = conn.execute(
                text(
                    f"SELECT body, review_state FROM {t['proposition']} WHERE proposition_id = :id AND revision = :r"
                ),
                {"id": a.proposition, "r": a.proposition_revision},
            ).one_or_none()
            if of is None or of.review_state != "approved":
                raise Refused(f"{a.id}: revision {a.proposition_revision} of its proposition is not approved")
            if a.outcome == "binding" and of.body["role"] != "holding":
                raise Refused(f"{a.id}: only a holding is assessed as binding")
            body = json.loads(a.model_dump_json())
            added = write(t["forum_assessment"], "assessment_id", a, body, "proposition_id, proposition_revision,",
                          ":p, :pr,", {"p": a.proposition, "pr": a.proposition_revision})  # fmt: skip
            report["assessments_added" if added else "unchanged"] += 1
    return report


def _latest(conn, table: str, key: str, where: str, params: dict) -> list:
    return conn.execute(
        text(
            f"SELECT DISTINCT ON ({key}) {key} AS id, revision, body, review_state FROM {table}"
            f" WHERE {where} ORDER BY {key}, revision DESC"
        ),
        params,
    ).all()


def _entry(register, entry_id: str):
    return next((e for e in register.entries() if e.id == entry_id), None)


def _decided(row, parts: dict) -> dict:
    """What was decided: only while the paragraph still holds the words. ``parts`` are the public parts
    of the decision's text."""
    p = row.body
    decided = dict(UNASSESSED)
    part = parts.get(p["locator"])
    if part is not None:
        decided |= {"decision": p["decision"], "locator": p["locator"], "pinpoint": part["pinpoint"]}
        if row.review_state == "approved" and p["quote"] in part["words"]:
            decided = {
                "state": "reviewed", "revision": row.revision,
                **{k: p[k] for k in ("decision", "locator", "quote", "language", "opinion", "role", "issue",
                                     "statement")},
                "pinpoint": part["pinpoint"],
            }  # fmt: skip
    return decided


# What a reader is told of a proposition. A reviewer's statement of it, the reasons of an assessment and
# the contrary cases considered are the reviewers' own words: they stay in the record (EDT-08).
TOLD = ("state", "revision", "locator", "pinpoint", "quote", "language", "opinion", "role", "issue")


def told(proposition_id: str, decided: dict) -> dict:
    return {"proposition_id": proposition_id} | {k: decided[k] for k in TOLD if k in decided}


def decision_of(conn, proposition_id: str) -> str | None:
    """The decision a proposition is of, whatever its state; None when there is no such proposition."""
    if conn.dialect.name != "postgresql":
        return None
    t = _tables(conn)
    rows = _latest(conn, t["proposition"], "proposition_id", "proposition_id = :id", {"id": proposition_id})
    return rows[0].body["decision"] if rows else None


def of_decision(service, decision: str) -> list[dict]:
    """The propositions recorded of one public decision, in the order of its paragraphs: each as it may
    be told. A withdrawn one is not listed; one whose paragraph no longer holds its words is listed as
    unassessed, without the words."""
    from operations.citations import _parts

    conn = service.repository.connection
    if conn.dialect.name != "postgresql":
        return []
    t = _tables(conn)
    parts = _parts(service, decision)
    order = {locator: n for n, locator in enumerate(parts)}
    rows = _latest(conn, t["proposition"], "proposition_id", "decision = :d", {"d": decision})
    listed = [
        told(row.id, _decided(row, parts))
        for row in rows
        if row.review_state == "approved" and row.body["locator"] in parts
    ]
    return sorted(listed, key=lambda item: (order[item["locator"]], item["proposition_id"]))


def answer(
    service,
    registers: Callable[[str], courts.CourtRegister | None],
    proposition_id: str,
    *,
    on: date,
    forum: str | None = None,
    forum_jurisdiction: str | None = None,
    matter: str | None = None,
) -> dict:
    """The three facts for one proposition, each from its own reviewed evidence, each ``unassessed`` or
    ``unknown`` on its own when that evidence stops. ``service`` is the catalogue of this request."""
    from operations.citations import _parts
    from retrieval.qualifications import Changes

    conn = service.repository.connection
    t = _tables(conn)
    rows = _latest(conn, t["proposition"], "proposition_id", "proposition_id = :id", {"id": proposition_id})
    if not rows:
        return {"decided": dict(UNASSESSED), "court_relation": {"state": "unknown"},
                "applies_here": dict(UNASSESSED)}  # fmt: skip
    row, p = rows[0], rows[0].body
    public = not Changes(conn)._not_public({p["decision"]})
    decided = _decided(row, _parts(service, p["decision"])) if public else dict(UNASSESSED)
    # 2. How the deciding court bears on the forum, from the register alone.
    relation = {"state": "unknown", "deciding_court": p["court"], "forum": forum, "matter": matter,
                "on": on.isoformat()}  # fmt: skip
    asked = forum_jurisdiction or p["jurisdiction"]
    register = courts.answering(p["court"], p["jurisdiction"], asked, registers, on)
    own = registers(p["jurisdiction"])
    rule = None
    if own is not None:
        court = next((c for c in own.courts if c.id == p["court"]), None)
        decided_on = date.fromisoformat(p["decided_on"])
        # The court that decided it, as the register knew it on the decision's day: a later court of the
        # same name, or one abolished before, did not decide it.
        mapped = court is not None and own.reviewed(court) and court.applies(decided_on)
        # The rule of the register that answers: whether precedent binds there at all, once reviewed.
        # On the day asked about: a rule since replaced, or not yet in force, says nothing of that day.
        if register is not None and (applying := register.rule(on)) is not None:
            rule = applying.binds
        relation["precedent_binds"] = rule
        if mapped and register is not None and forum is not None:
            relation["state"] = courts.relation(
                register, p["court"], asked, before=forum, matter=matter, on=on
            )
        elif mapped and forum is None:
            relation["state"] = "no_forum"  # only what the register says in general
    # 3. Whether this proposition carries that authority here: its own assessment, or nothing.
    applies = dict(UNASSESSED)
    if decided["state"] == "reviewed" and forum is not None:
        found = [
            a for a in _latest(conn, t["forum_assessment"], "assessment_id", "proposition_id = :id",
                               {"id": proposition_id})
            if a.review_state == "approved"
            and (a.body["forum"], a.body["forum_jurisdiction"], a.body["matter"]) == (forum, asked, matter)
            and date.fromisoformat(a.body["valid_from"]) <= on
            and (a.body["valid_until"] is None or on < date.fromisoformat(a.body["valid_until"]))
        ]  # fmt: skip
        if len(found) == 1 and found[0].body["proposition_revision"] == row.revision:
            a = found[0].body
            standing = register is not None and all(
                (entry := _entry(register, name)) is not None
                and entry.applies(on)
                and register.reviewed(entry)
                and courts.digest(register, entry) == seen
                for name, seen in a["rests_on"].items()
            )
            if standing and not (a["outcome"] == "binding" and rule is not True):
                applies = {
                    "state": a["outcome"], "revision": found[0].revision, "reasons": a["reasons"],
                    "contrary_considered": list(a["contrary_considered"]),
                }  # fmt: skip
    return {"decided": decided, "court_relation": relation, "applies_here": applies}


def main(argv=None) -> int:
    """``python -m operations.precedent stage FILE``: record a precedent file, as the workbench exports
    it for one judgment (workbench.precedent). All of it or none."""
    parser = argparse.ArgumentParser(description=main.__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    staging = commands.add_parser("stage")
    staging.add_argument("file")
    args = parser.parse_args(argv)
    from api.store import engine_for

    try:
        with open(args.file, encoding="utf-8") as handle:
            report = stage(engine_for(), PrecedentFile.model_validate_json(handle.read()))
    except Refused as error:
        print(f"Refused: {error}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
