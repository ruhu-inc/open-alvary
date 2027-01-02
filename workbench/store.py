"""Workflow database for the review workbench.

Every review action is an immutable row: a page revision is never updated, only superseded by
the next revision number for that page; approvals and audit events are append-only. PostgreSQL
in production (ALVARY_REVIEW_DATABASE_URL); SQLite is accepted for a local trial and tests.
"""

import hashlib
import json
import os
import re
import secrets
import sys
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    TypeDecorator,
    UniqueConstraint,
    create_engine,
    delete,
    false,
    func,
    insert,
    inspect,
    select,
    text,
    update,
)
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError

ROLES = {"reviewer", "approver", "admin", "access_admin"}
SESSION_IDLE = timedelta(hours=1)
SESSION_MAX = timedelta(hours=12)
CHALLENGE_TTL = timedelta(minutes=5)
ENROLMENT_TTL = timedelta(hours=24)


class Moment(TypeDecorator):
    """A time in UTC, whatever keeps it: SQLite drops the zone and PostgreSQL answers in the session's, so
    each is said again as UTC. Without it a browser reads a local copy's times as its own clock."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return value if value is None or value.tzinfo is None else value.astimezone(UTC)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


metadata = MetaData()

operator = Table(
    "operator",
    metadata,
    Column("email", String(320), primary_key=True),
    Column("name", String(200), nullable=False),
    Column("roles", String(100), nullable=False),
    Column("active", Boolean, nullable=False, default=True),
    # The database's own default too: a copy of the release before, which does not know these columns,
    # can then still add an operator to a database this code made.
    Column("agent", Boolean, nullable=False, default=False, server_default=false()),
    Column("may_change_approved", Boolean, nullable=False, default=False, server_default=false()),
    Column("created_at", Moment(), nullable=False),
)

session = Table(
    "session",
    metadata,
    Column("token_hash", String(64), primary_key=True),
    Column("email", String(320), nullable=False),
    Column("csrf", String(64), nullable=False),
    Column("created_at", Moment(), nullable=False),
    Column("last_seen", Moment(), nullable=False),
    Column("ended_at", Moment()),
    Column("passkey_at", Moment()),  # the last passkey check in this session
    Column("challenge", String(64)),  # one WebAuthn challenge at a time, used once
    Column("challenge_purpose", String(20)),
    Column("challenge_at", Moment()),
)

# Operators' passkeys for the Access section (workbench/passkeys.py); never deleted, only revoked.
passkey = Table(
    "operator_passkey",
    metadata,
    Column("credential_id", String(1400), primary_key=True),
    Column("email", String(320), nullable=False, index=True),
    Column("name", String(100), nullable=False),
    Column("public_key", Text, nullable=False),
    Column("algorithm", Integer, nullable=False),
    Column("sign_count", BigInteger, nullable=False),
    Column("created_at", Moment(), nullable=False),
    Column("last_used_at", Moment()),
    Column("revoked_at", Moment()),
)

# One-time codes, issued on the server, that let an operator register a first passkey.
enrolment = Table(
    "passkey_enrolment",
    metadata,
    Column("code_hash", String(64), primary_key=True),
    Column("email", String(320), nullable=False),
    Column("created_at", Moment(), nullable=False),
    Column("used_at", Moment()),
)

auth_flow = Table(
    "auth_flow",
    metadata,
    Column("state", String(64), primary_key=True),
    Column("nonce", String(64), nullable=False),
    Column("verifier", String(128), nullable=False),
    Column("created_at", Moment(), nullable=False),
)

page_revision = Table(
    "page_revision",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("act_id", String(140), nullable=False),
    Column("page", Integer, nullable=False),
    Column("revision", Integer, nullable=False),
    Column("reading_sha256", String(64), nullable=False),  # the machine reading this was based on
    Column("units", JSON, nullable=False),
    Column("status", String(20), nullable=False),  # checked | attention
    Column("resolutions", JSON, nullable=False),  # flag id -> {decision, note}
    Column("comment", Text, nullable=False, default=""),
    Column("author", String(320), nullable=False),
    Column("label", String(40)),
    Column("task", String(20)),
    Column("words", Integer),  # the page's words as saved: the Agents screen sums these, never the units
    Column("created_at", Moment(), nullable=False),
    UniqueConstraint("act_id", "page", "revision"),
)

detail_revision = Table(
    "detail_revision",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("act_id", String(140), nullable=False),
    Column("revision", Integer, nullable=False),
    Column("details", JSON, nullable=False),  # field -> value (workbench/details.py, DETAILS-1)
    Column("absent", JSON, nullable=False),  # field -> why it is not given
    Column("status", String(20), nullable=False),  # draft | confirmed
    Column("comment", Text, nullable=False, default=""),
    Column("author", String(320), nullable=False),
    Column("label", String(40)),
    Column("task", String(20)),
    Column("created_at", Moment(), nullable=False),
    UniqueConstraint("act_id", "revision"),
)

# Level 2 per-document component details (annexes, schedules, concurring/dissenting opinions).
# Keyed by document act_id (never shared across siblings); optional overlay on top of Level 1 detail_revision.
component_detail_revision = Table(
    "component_detail_revision",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("act_id", String(140), nullable=False),
    Column("revision", Integer, nullable=False),
    Column("component", JSON, nullable=False),
    Column("comment", Text, nullable=False, default=""),
    Column("author", String(320), nullable=False),
    Column("label", String(40)),
    Column("task", String(20)),
    Column("created_at", Moment(), nullable=False),
    UniqueConstraint("act_id", "revision"),
)

structure_revision = Table(
    "structure_revision",
    metadata,
    Column("act_id", String(160), primary_key=True),
    Column("revision", Integer, primary_key=True),
    Column("author", String(320), nullable=False),
    Column("created_at", Moment(), nullable=False),
    Column("base_digest", String(64), nullable=False),
    Column("evidence", JSON),
    Column("operations", JSON, nullable=False),
    Column("reason", Text, nullable=False),
    Column("command", String(64), unique=True, nullable=False),
)

# Private review tasks never create, split or withdraw a published work.
structure_followup = Table(
    "structure_followup",
    metadata,
    Column("act_id", String(160), primary_key=True),
    Column("revision", Integer, primary_key=True),
    Column("author", String(320), nullable=False),
    Column("created_at", Moment(), nullable=False),
    Column("kind", String(32), nullable=False),
    Column("resolves", Integer),
    Column("evidence", JSON, nullable=False),
    Column("reason", Text, nullable=False),
    Column("command", String(64), unique=True, nullable=False),
    UniqueConstraint("act_id", "resolves"),
)


def structure_tasks(db, act_id=None):
    t = structure_followup
    closed = t.alias()
    query = select(t).where(
        t.c.kind.in_(("mixed_language", "mixed_instrument", "check_marker")),
        ~select(closed.c.revision)
        .where(closed.c.act_id == t.c.act_id, closed.c.resolves == t.c.revision)
        .exists(),
    )
    if act_id is not None:
        query = query.where(t.c.act_id == act_id)
    return db.execute(query.order_by(t.c.act_id, t.c.revision)).mappings().all()


structure_command = Table(
    "structure_command",
    metadata,
    Column("id", String(64), primary_key=True),
    Column("act_id", String(160), nullable=False),
    Column("author", String(320), nullable=False),
    Column("digest", String(64), nullable=False),
    Column("issued_at", Moment(), nullable=False),
)

# Crash-safe, attributable private intent before any external structural hold decision (F02).
# An intent alone never grants access; it preserves plaintext actor, reason and exact target
# before the external store is called, and supports idempotent completion and reconciliation.
structure_hold_intent = Table(
    "structure_hold_intent",
    metadata,
    Column("id", String(64), primary_key=True),
    Column("act_id", String(160), nullable=False),
    Column("version", String(160)),
    Column("assertion", String(160)),
    Column("locator", String(300)),
    Column("target_event_id", String(64), nullable=False),
    Column("result_event_id", String(64), nullable=False),
    Column("action", String(20), nullable=False),  # request | reinstate
    Column("actor", String(320), nullable=False),
    Column("reason", Text, nullable=False),
    Column("state", String(20), nullable=False),  # pending | completed | stale | refused
    Column("created_at", Moment(), nullable=False),
    Column("resolved_at", Moment()),
    Column("resolution_note", Text),
    Index("ix_structure_hold_intent_doc_state", "act_id", "state"),
    Index("ix_structure_hold_intent_result", "result_event_id"),
)

approval = Table(
    "approval",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("act_id", String(140), nullable=False),
    Column("revision", Integer, nullable=False),
    Column("decision", String(20), nullable=False),  # approved | revoked
    Column("content_sha256", String(64), nullable=False),
    Column("details_sha256", String(64)),  # the confirmed details approved with the text
    # What publishing will write (TXP-01): the canonical text and structure, and the rules that made them.
    Column("text_sha256", String(64)),
    Column("structure_sha256", String(64)),
    Column("structure_revision", Integer),
    Column("command_id", String(64)),
    Column("reading_choice", JSON),
    Column("serialization_profile", String(60)),
    Column("structure_rules", String(60)),
    Column("source_manifest", String(64)),  # what became of every source region: source_manifest.digest
    Column("rights_basis", Text, nullable=False),
    Column("materials", JSON, nullable=False),
    Column("note", Text, nullable=False, default=""),
    # Under a verification-routing decision (CPR-01, D28): the routes, audit sample and escalation approved.
    Column("routing", JSON),
    Column("author", String(320), nullable=False),
    Column("created_at", Moment(), nullable=False),
    UniqueConstraint("act_id", "revision"),
)

# The build each approval signed (S7.2, workbench.source_regions): its inputs, and where every region of the
# original went. Named by its own digest, so one build is kept once however often it is approved. Private.
source_manifest = Table(
    "source_manifest",
    metadata,
    Column("digest", String(64), primary_key=True),
    Column("act_id", String(140), nullable=False),
    Column("manifest", JSON, nullable=False),
    Column("created_at", Moment(), nullable=False),
    Index("ix_source_manifest_act", "act_id"),
)

# Legal events read from a work's text (CPR-02, workbench.editorial): a proposal, each edit and the
# review are revisions; an event is never updated in place.
legal_event_revision = Table(
    "legal_event_revision",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("event_id", String(60), nullable=False),  # evt_<uuid4>: its id when published
    Column("work", String(160), nullable=False),  # the work whose text it was read from
    Column("act_id", String(140), nullable=False),  # the document (language version) it was saved on
    Column("revision", Integer, nullable=False),
    Column("event", JSON, nullable=False),  # operations.events.EventIn fields, less its id and review
    # The work the event changes (event["affected_work"]), so a law's "Changes" lists the events recorded on
    # the law that makes them too (legal-status plan, Phase 1, 2026-12-06). Empty in rows saved before.
    Column("affected_work", String(160)),
    Column("status", String(20), nullable=False),  # proposed | reviewed | rejected
    Column("proposed_from", String(400)),  # what the text proposed (type, provision, title), if it did
    Column("comment", Text, nullable=False, default=""),
    Column("author", String(320), nullable=False),
    Column("created_at", Moment(), nullable=False),
    UniqueConstraint("event_id", "revision"),
)

# What people decide about a law named by a change and not held here (workbench.law_links): two names joined,
# a name matched to a record with each change's place in its text, or a match undone. Revisions, by name.
law_link_revision = Table(
    "law_link_revision",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("key", String(400), nullable=False),  # law_links.key_of: jurisdiction and name
    Column("revision", Integer, nullable=False),
    Column("action", String(20), nullable=False),  # join | separate | match | undo
    Column("status", String(20), nullable=False),  # proposed | reviewed | rejected
    Column("target", String(400)),  # join: the other name's key; match: the law's work
    Column("act_id", String(140)),  # match: the document whose text the changes were placed in
    Column("sections", JSON),  # match: {event_id: its place, with the digest of the change placed}
    Column("comment", Text, nullable=False, default=""),
    Column("author", String(320), nullable=False),
    Column("created_at", Moment(), nullable=False),
    UniqueConstraint("key", "revision"),
)

# "In this text?" for one event and one document, the edition the reviewer had open (S1 Q04.2;
# workbench.inclusion). Kept beside the event, so a reviewed event is never edited to answer for a later
# edition. Each save is a revision; the latest one per (event, document) is the only one that counts. It
# answers for the words read (text_sha256) and the event's legal content as it then stood (content_digest).
inclusion_decision = Table(
    "inclusion_decision",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("event_id", String(60), nullable=False),
    Column("document_id", String(140), nullable=False),
    Column("revision", Integer, nullable=False),
    Column("work", String(160), nullable=False),  # the law whose text this is (the event's affected work)
    Column("language", String(16)),
    Column("text_sha256", String(64), nullable=False),
    Column("content_digest", String(64), nullable=False),
    Column("answer", String(10), nullable=False),
    Column("origin", String(12), nullable=False),  # direct, or batch_copy: a suggestion for another version
    Column("status", String(20), nullable=False),  # proposed | reviewed
    Column("reason", Text, nullable=False, default=""),
    Column("author", String(320), nullable=False),
    Column("created_at", Moment(), nullable=False),
    UniqueConstraint("event_id", "document_id", "revision"),
    CheckConstraint("answer IN ('yes', 'no', 'partly', 'unknown')", name="inclusion_decision_answer"),
    CheckConstraint("origin IN ('direct', 'batch_copy')", name="inclusion_decision_origin"),
    CheckConstraint("status IN ('proposed', 'reviewed')", name="inclusion_decision_status"),
    CheckConstraint("revision > 0", name="inclusion_decision_revision"),
    CheckConstraint("origin = 'direct' OR status = 'proposed'", name="inclusion_decision_copy_unreviewed"),
)

# A work's legal status as it stands now (legal-status plan, Phase 1b, 2026-12-06): kept outside the text's
# approval, so a status checked again never takes an approved text down. Each save is a revision; a proposal
# is checked by another account (an approver for a status that says the law has ceased). The work's Details
# keep a copy of the status they were confirmed with, for the approval they belong to.
work_status_revision = Table(
    "work_status_revision",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("work", String(160), nullable=False),
    Column("revision", Integer, nullable=False),
    Column("act_id", String(140), nullable=False),  # the document (language version) it was saved on
    Column("legal_status", String(40), nullable=False),
    Column("as_of", String(10)),  # the day it was checked, YYYY-MM-DD
    Column("note", Text),
    Column("evidence_url", String(1000)),
    Column("no_changes_found_as_of", String(10)),  # "no later law changes it", as of that day
    Column("status", String(20), nullable=False),  # proposed | checked | rejected
    Column("comment", Text, nullable=False, default=""),
    Column("author", String(320), nullable=False),
    Column("created_at", Moment(), nullable=False),
    UniqueConstraint("work", "revision"),
)

# Consolidation instructions read from an amending work (CPR-03), reviewed by two editors (EDT-04).
instruction_revision = Table(
    "instruction_revision",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("instruction_id", String(80), nullable=False),
    Column("work", String(160), nullable=False),  # the amending work
    Column("act_id", String(140), nullable=False),  # the document (language version) it was saved on
    Column("target_work", String(160), nullable=False),  # the work it amends
    Column("revision", Integer, nullable=False),
    Column("instruction", JSON, nullable=False),  # workbench.consolidation.Instruction, less its id
    Column("status", String(20), nullable=False),  # proposed | reviewed | second_reviewed | rejected
    Column("comment", Text, nullable=False, default=""),
    Column("author", String(320), nullable=False),
    Column("created_at", Moment(), nullable=False),
    UniqueConstraint("instruction_id", "revision"),
)

# A judgment's citations (EDT-01, workbench.citations): a proposal, its confirmation or rejection and its
# withdrawal are revisions; a citation is never updated in place.
citation_revision = Table(
    "citation_revision",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("citation_id", String(60), nullable=False),  # cit_<uuid4>: its id when published
    Column("work", String(160), nullable=False),  # the citing judgment
    Column("act_id", String(140), nullable=False),  # the document (language version) it was saved on
    Column("revision", Integer, nullable=False),
    Column("citation", JSON, nullable=False),  # what it cites, its words and its review
    Column("status", String(20), nullable=False),  # proposed | confirmed | rejected | withdrawn
    Column("proposed_from", String(400)),  # the proposal's paragraph, work and part
    Column("comment", Text, nullable=False, default=""),
    Column("author", String(320), nullable=False),
    Column("created_at", Moment(), nullable=False),
    UniqueConstraint("citation_id", "revision"),
)

# Scoped findings on a confirmed citation (EDT-07, workbench.findings): how one opinion of the judgment
# treats one proposition of the judgment it cites, or what a court did to the order. One account
# proposes and another approves; each step is a revision, and a finding is never updated in place.
finding_revision = Table(
    "finding_revision",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("finding_id", String(60), nullable=False),  # tas_<uuid4>: its id when staged
    Column("work", String(160), nullable=False),  # the citing judgment
    Column("act_id", String(140), nullable=False),  # the document (language version) it was saved on
    Column("revision", Integer, nullable=False),
    Column("finding", JSON, nullable=False),  # its citation, scope, conclusion, words and approval
    Column("status", String(20), nullable=False),  # proposed | approved | rejected | contested | withdrawn
    Column("comment", Text, nullable=False, default=""),
    Column("author", String(320), nullable=False),
    Column("created_at", Moment(), nullable=False),
    UniqueConstraint("finding_id", "revision"),
)

# Dated reviews, the correspondence of a provision from one edition to the next, and coverage statements
# (M9b, Q04.3 and Q04.4; workbench.dated). A reviewer proposes; another account, an approver, approves
# or rejects; an approved one is withdrawn, never edited. Each step is a revision. Nothing here is public:
# the approved ones are exported for ``operations.dated_reviews`` and ``operations.coverage`` to stage.
dated_review_revision = Table(
    "dated_review_revision",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("dated_review_id", String(60), nullable=False),  # dtr_<uuid4>: its id when staged
    Column("work", String(160), nullable=False),  # the work whose provision it answers for
    Column("act_id", String(140), nullable=False),  # the document (language version) it was saved on
    Column("revision", Integer, nullable=False),
    Column("review", JSON, nullable=False),
    Column("status", String(20), nullable=False),  # proposed | approved | rejected | withdrawn
    Column("comment", Text, nullable=False, default=""),
    Column("author", String(320), nullable=False),
    Column("created_at", Moment(), nullable=False),
    UniqueConstraint("dated_review_id", "revision"),
)

component_mapping_revision = Table(
    "component_mapping_revision",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("mapping_id", String(60), nullable=False),  # cmp_<uuid4>: its id when staged
    Column("work", String(160), nullable=False),  # the work both editions are of
    Column("act_id", String(140), nullable=False),  # the document (language version) it was saved on
    Column("revision", Integer, nullable=False),
    Column("mapping", JSON, nullable=False),
    Column("status", String(20), nullable=False),  # proposed | approved | rejected | withdrawn
    Column("comment", Text, nullable=False, default=""),
    Column("author", String(320), nullable=False),
    Column("created_at", Moment(), nullable=False),
    UniqueConstraint("mapping_id", "revision"),
)

coverage_revision = Table(
    "coverage_revision",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("coverage_id", String(60), nullable=False),  # cov_<uuid4>: its id when staged
    Column("work", String(160), nullable=False),  # the work whose changes were checked
    Column("act_id", String(140), nullable=False),  # the document (language version) it was saved on
    Column("revision", Integer, nullable=False),
    Column("coverage", JSON, nullable=False),
    Column("status", String(20), nullable=False),  # proposed | approved | rejected | withdrawn
    Column("comment", Text, nullable=False, default=""),
    Column("author", String(320), nullable=False),
    Column("created_at", Moment(), nullable=False),
    UniqueConstraint("coverage_id", "revision"),
)

# What a judgment decided and where it has authority (EDT-06, workbench.precedent). A proposition is one
# passage of one opinion on one issue; an assessment is whether an approved proposition carries
# authority in one court, on one matter, from one day. One account proposes and another approves; each
# step is a revision, and neither is ever updated in place.
proposition_revision = Table(
    "proposition_revision",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("proposition_id", String(60), nullable=False),  # prp_<uuid4>: its id when staged
    Column("work", String(160), nullable=False),  # the judgment
    Column("act_id", String(140), nullable=False),  # the document (language version) it was saved on
    Column("revision", Integer, nullable=False),
    Column("proposition", JSON, nullable=False),
    Column("status", String(20), nullable=False),  # proposed | approved | rejected | withdrawn
    Column("comment", Text, nullable=False, default=""),
    Column("author", String(320), nullable=False),
    Column("created_at", Moment(), nullable=False),
    UniqueConstraint("proposition_id", "revision"),
)

assessment_revision = Table(
    "assessment_revision",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("assessment_id", String(60), nullable=False),  # fas_<uuid4>: its id when staged
    Column("work", String(160), nullable=False),  # the judgment its proposition is of
    Column("act_id", String(140), nullable=False),
    Column("revision", Integer, nullable=False),
    Column("assessment", JSON, nullable=False),
    Column("status", String(20), nullable=False),  # proposed | approved | rejected | withdrawn
    Column("comment", Text, nullable=False, default=""),
    Column("author", String(320), nullable=False),
    Column("created_at", Moment(), nullable=False),
    UniqueConstraint("assessment_id", "revision"),
)

review_denial = Table(
    "review_denial",
    metadata,
    Column("revision", Integer, primary_key=True, autoincrement=False),
    Column("event_id", String(36), nullable=False, unique=True),
    Column("kind", String(50), nullable=False),
    Column("subject", String(64), nullable=False),
    Column("at", Moment(), nullable=False),
    Column("sequence", Integer, unique=True),
    Column("chain", String(64)),
)

# The series register (M11b-02, docs/architecture/series-register-design-draft-3.md with 3.1): which
# gazettes, journals and law reports exist as publications, and which record appeared in which. Two shapes,
# the same for a series and for an appearance: a revision, written once, and one decision on that exact
# revision by another account. What is in force is the latest checked revision; rejecting a later proposal
# leaves it so. A publishing run copies what is in force (PUBLISHER_READS); the workbench never writes the
# catalogue.
SERIES_KINDS = ("gazette", "gazette_supplement", "journal_officiel", "law_report", "court_record")
SERIES_DECISIONS = ("checked", "rejected", "withdrawn")
_in = lambda column, values: f"{column} IN ({', '.join(repr(v) for v in values)})"  # noqa: E731
series_revision = Table(
    "series_revision",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("series_id", String(120), nullable=False),  # permanent, never reused: rw-official-gazette
    Column("revision", Integer, nullable=False),
    Column("jurisdiction", String(160), nullable=False),
    Column("kind", String(24), nullable=False),
    Column("publisher", String(300)),  # as printed; not the issuing authority of any record
    Column("languages", JSON, nullable=False),  # in display order; the first must have a current name
    Column("lifecycle", String(10), nullable=False),  # active | ended: an ended series keeps its records
    Column("duplicate_of", String(120)),  # made by mistake: this ID then reads as that series
    Column("evidence_url", String(2000)),
    Column("numbering_note", Text, nullable=False, default=""),  # how to enter its numbers (D2)
    Column("reason", Text, nullable=False, default=""),
    Column("expected_head", Integer),  # the revision this one was written against; none for the first
    Column("author", String(320), nullable=False),
    Column("created_at", Moment(), nullable=False),
    UniqueConstraint("series_id", "revision"),
    CheckConstraint("revision >= 1", name="series_revision_positive"),
    CheckConstraint(_in("kind", SERIES_KINDS), name="series_revision_kind"),
    CheckConstraint("lifecycle IN ('active', 'ended')", name="series_revision_lifecycle"),
    CheckConstraint("duplicate_of IS NULL OR duplicate_of <> series_id", name="series_revision_not_itself"),
    CheckConstraint(
        "(revision = 1 AND expected_head IS NULL) OR (expected_head IS NOT NULL AND expected_head = revision - 1)",
        name="series_revision_follows_its_head",
    ),
)
series_name = Table(
    "series_name",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("series_id", String(120), nullable=False),
    Column("revision", Integer, nullable=False),
    Column("position", Integer, nullable=False),
    Column("language", String(64), nullable=False),
    Column("name", String(300), nullable=False),  # spelt as printed
    Column("role", String(10), nullable=False),  # current | former
    Column("used_from", String(10)),  # a year, a month or a day, as far as it is known
    Column("used_to", String(10)),
    UniqueConstraint("series_id", "revision", "position"),
    ForeignKeyConstraint(
        ["series_id", "revision"], ["series_revision.series_id", "series_revision.revision"]
    ),
    CheckConstraint("position >= 1", name="series_name_position"),
    CheckConstraint("role IN ('current', 'former')", name="series_name_role"),
    Index(
        "series_name_one_current",
        "series_id",
        "revision",
        "language",
        unique=True,
        postgresql_where=text("role = 'current'"),
        sqlite_where=text("role = 'current'"),
    ),
)
series_relation = Table(
    "series_relation",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("series_id", String(120), nullable=False),
    Column("revision", Integer, nullable=False),
    Column("other_series", String(120), nullable=False),
    Column("kind", String(16), nullable=False),  # succeeded_by | split_into | merged_into
    Column("effective", String(10)),
    Column("evidence_url", String(2000)),
    UniqueConstraint("series_id", "revision", "other_series", "kind"),
    ForeignKeyConstraint(
        ["series_id", "revision"], ["series_revision.series_id", "series_revision.revision"]
    ),
    CheckConstraint("other_series <> series_id", name="series_relation_not_itself"),
    CheckConstraint("kind IN ('succeeded_by', 'split_into', 'merged_into')", name="series_relation_kind"),
)
series_decision = Table(
    "series_decision",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("series_id", String(120), nullable=False),
    Column("revision", Integer, nullable=False),
    Column("decision", String(10), nullable=False),
    Column("reason", Text, nullable=False, default=""),
    Column("decided_by", String(320), nullable=False),
    Column("decided_at", Moment(), nullable=False),
    UniqueConstraint("series_id", "revision"),  # one decision on one exact revision
    ForeignKeyConstraint(
        ["series_id", "revision"], ["series_revision.series_id", "series_revision.revision"]
    ),
    CheckConstraint(_in("decision", SERIES_DECISIONS), name="series_decision_kind"),
)
# Whether two entries are one thing (GRF-10): two records, or two courts of the registers. A finding is a
# revision written once, with both entries' facts as its author saw them, and one decision on that exact
# revision by another account. It changes no ID and nothing public: a record's merge is made later, when
# its collection is prepared again from the findings in force (workbench.identity.merges).
IDENTITY_FINDINGS = ("same", "distinct", "related_edition", "successor", "unresolved")
identity_revision = Table(
    "identity_revision",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("pair_id", String(64), nullable=False),  # made from the kind and both IDs, in order
    Column("revision", Integer, nullable=False),
    Column("kind", String(10), nullable=False),  # record | court
    Column("one", String(160), nullable=False),  # the two IDs, the smaller first
    Column("other", String(160), nullable=False),
    Column("finding", String(20), nullable=False),
    Column("first", String(160)),  # same: the ID that stays; successor: the earlier of the two
    Column("method", String(40), nullable=False),  # what suggested the pair
    Column("period_from", String(10)),  # when the two are said to be the same (a year, month or day)
    Column("period_to", String(10)),
    Column("evidence_url", String(2000)),
    Column("reason", Text, nullable=False),
    Column("conflicts", JSON, nullable=False),  # the facts that differed, which the reason answers
    Column("facts", JSON, nullable=False),  # both entries as the author saw them
    Column("facts_sha256", String(64), nullable=False),
    Column("expected_head", Integer),
    Column("author", String(320), nullable=False),
    Column("created_at", Moment(), nullable=False),
    UniqueConstraint("pair_id", "revision"),
    CheckConstraint("kind IN ('record', 'court')", name="identity_revision_kind"),
    CheckConstraint(_in("finding", IDENTITY_FINDINGS), name="identity_revision_finding"),
    CheckConstraint("one < other", name="identity_revision_in_order"),
    CheckConstraint(
        "(finding IN ('same', 'successor')) = (first IS NOT NULL) AND (first IS NULL OR first IN (one, other))",
        name="identity_revision_first",
    ),
    CheckConstraint(
        "finding <> 'same' OR (evidence_url IS NOT NULL AND period_from IS NOT NULL)",
        name="identity_revision_same_has_evidence",
    ),
    CheckConstraint(
        "(revision = 1 AND expected_head IS NULL) OR (expected_head IS NOT NULL AND expected_head = revision - 1)",
        name="identity_revision_follows_its_head",
    ),
)
identity_decision = Table(
    "identity_decision",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("pair_id", String(64), nullable=False),
    Column("revision", Integer, nullable=False),
    Column("decision", String(10), nullable=False),
    Column("reason", Text, nullable=False, default=""),
    Column("decided_by", String(320), nullable=False),
    Column("decided_at", Moment(), nullable=False),
    UniqueConstraint("pair_id", "revision"),
    ForeignKeyConstraint(
        ["pair_id", "revision"], ["identity_revision.pair_id", "identity_revision.revision"]
    ),
    CheckConstraint(_in("decision", SERIES_DECISIONS), name="identity_decision_kind"),
)
# What is done about a conclusion that no longer stands as it was approved (GRF-11, workbench.lapsed): who
# looks at it again and by when, each attempt, and for a link the decision that it still holds. The list
# itself is worked out afresh each time from what is held, so nothing is missed and nothing is kept twice.
LAPSED_ACTIONS = ("assigned", "tried", "settled")
lapsed_followup = Table(
    "lapsed_followup",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("dependency", String(64), nullable=False),  # the item, its revision and what moved under it
    Column("sequence", Integer, nullable=False),
    Column("action", String(10), nullable=False),
    Column("reviewer", String(320)),
    Column("due", String(10)),
    Column("note", Text, nullable=False, default=""),
    Column("what", JSON, nullable=False),  # the item as it was listed, for when it no longer is
    Column("author", String(320), nullable=False),
    Column("created_at", Moment(), nullable=False),
    UniqueConstraint("dependency", "sequence"),
    CheckConstraint(_in("action", LAPSED_ACTIONS), name="lapsed_followup_action"),
    CheckConstraint(
        "(action = 'assigned') = (reviewer IS NOT NULL AND due IS NOT NULL)", name="lapsed_followup_assigned"
    ),
    CheckConstraint("action = 'assigned' OR note <> ''", name="lapsed_followup_says_what"),
)
# One appearance of a record in a series. A tied appearance takes its printed facts from the record's
# own Details publication (or gazette profile) and copies none, so the two cannot disagree; an extra one,
# a republication, carries its own. origin_work never changes: after a merge the appearance is shown on
# the kept record and still reads its origin's Details.
occurrence_revision = Table(
    "occurrence_revision",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("occurrence_id", String(60), nullable=False),  # occ_<uuid4>
    Column("revision", Integer, nullable=False),
    Column("origin_work", String(160), nullable=False),
    Column("series_id", String(120), nullable=False),  # may still be proposed: the appearance then waits
    Column("kind", String(8), nullable=False),  # tied | extra
    Column("scope", JSON),  # one language or version, where the appearance printed only that
    Column("facts", JSON, nullable=False),  # extra: its printed facts; tied: a second number at most
    Column("tie_fingerprint", String(64)),  # tied: the Details publication's printed name and kind as checked
    Column("evidence", JSON, nullable=False),  # a page of a held document version, or a link and its day
    Column("historic", Boolean, nullable=False, default=False),  # proposed here, judged at publishing (D9)
    Column("historic_reason", Text, nullable=False, default=""),
    Column("reason", Text, nullable=False, default=""),
    Column("expected_head", Integer),
    Column("author", String(320), nullable=False),
    Column("created_at", Moment(), nullable=False),
    UniqueConstraint("occurrence_id", "revision"),
    CheckConstraint("revision >= 1", name="occurrence_revision_positive"),
    CheckConstraint("kind IN ('tied', 'extra')", name="occurrence_revision_kind"),
    CheckConstraint("(kind = 'tied') = (tie_fingerprint IS NOT NULL)", name="occurrence_revision_tie"),
    CheckConstraint(
        "(revision = 1 AND expected_head IS NULL) OR (expected_head IS NOT NULL AND expected_head = revision - 1)",
        name="occurrence_revision_follows_its_head",
    ),
    # One tied appearance for a record, for good: every appearance has one first revision.
    Index(
        "occurrence_one_tie",
        "origin_work",
        unique=True,
        postgresql_where=text("kind = 'tied' AND revision = 1"),
        sqlite_where=text("kind = 'tied' AND revision = 1"),
    ),
    Index("occurrence_revision_work", "origin_work"),
    Index("occurrence_revision_series", "series_id"),
)
occurrence_decision = Table(
    "occurrence_decision",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("occurrence_id", String(60), nullable=False),
    Column("revision", Integer, nullable=False),
    Column("decision", String(10), nullable=False),
    Column("confidential", Boolean, nullable=False, default=False),  # a withdrawal that must tell no one
    Column("reason", Text, nullable=False, default=""),
    Column("decided_by", String(320), nullable=False),
    Column("decided_at", Moment(), nullable=False),
    UniqueConstraint("occurrence_id", "revision"),
    ForeignKeyConstraint(
        ["occurrence_id", "revision"], ["occurrence_revision.occurrence_id", "occurrence_revision.revision"]
    ),
    CheckConstraint(_in("decision", SERIES_DECISIONS), name="occurrence_decision_kind"),
    CheckConstraint("NOT confidential OR decision = 'withdrawn'", name="occurrence_decision_confidential"),
)

# What the last publishing run that looked at an appearance made of it (operations.series): shown, or left
# out and why. A record held back is counted by the run and named nowhere, so nothing is said of it here either.
appearance_outcome = Table(
    "appearance_outcome",
    metadata,
    Column("occurrence_id", String(60), primary_key=True),
    Column("revision", Integer, nullable=False),  # the revision in force the run read
    Column("outcome", String(40)),  # published | waiting | why it was left out; null: nothing is said
    Column("run_id", Integer, nullable=False),
    Column("at", Moment(), nullable=False),
)

publication_fence = Table(
    "publication_fence",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("at", Moment(), nullable=False),
    Column("incident", String(200), nullable=False),
    Column("released_at", Moment()),
)

audit = Table(
    "audit_event",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("at", Moment(), nullable=False),
    Column("actor", String(320), nullable=False),
    Column("action", String(60), nullable=False),
    Column("act_id", String(140)),
    Column("page", Integer),
    Column("detail", JSON, nullable=False),
)

# A warning about a document's text that someone looked at, or asked to see again (workbench.looks): the latest
# row for a key says which. The key is made from the warning and the words it is about, so it answers for
# those words only. No part of the text, the Details or the approval.
warning_look = Table(
    "warning_look",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("act_id", String(140), nullable=False),
    Column("key", String(64), nullable=False),
    Column("looked", Boolean, nullable=False),
    Column("code", String(60), nullable=False),
    Column("page", Integer),
    Column("message", Text, nullable=False),  # as it read when it was looked at
    Column("reason", String(20)),  # for words left out of the text: why (source_regions.REASONS)
    Column("author", String(320), nullable=False),
    Column("created_at", Moment(), nullable=False),
    Index("warning_look_act_id_id_idx", "act_id", "id"),
)

# Each worked-on document's summary and page tasks, kept between copies of the workbench
# (workbench.kept_summaries). Made again from the review whenever it is missing or out of date.
kept_summary = Table(
    "kept_summary",
    metadata,
    Column("act_id", String(140), primary_key=True),
    Column("shape", Integer, nullable=False),
    Column("key", String(64), nullable=False),  # all it was made from but the code
    Column("code", String(64), nullable=False),  # the code that made it
    Column("body", JSON, nullable=False),  # {"row": …, "tasks": […], "place": …}
    Column("made_at", Moment(), nullable=False),
)

# Multi-agent review claims, releases, blocked labels and page audits (docs/architecture/multi-agent-review-design.md).
work_claim = Table(
    "work_claim",
    metadata,
    Column("work_id", String(140), primary_key=True),
    Column("account", String(320), nullable=False),
    Column("label", String(40), nullable=False),
    Column("token_hash", String(64), nullable=False),
    Column("task", String(20), nullable=False),
    Column("claimed_at", Moment(), nullable=False),
    Column("renewed_at", Moment(), nullable=False),
    Column("expires_at", Moment(), nullable=False),
    # When the holder last did something on the work (opened or saved a page), not just kept a tab open:
    # the tab's heartbeat keeps the claim only while this is recent (claims.renew_claim).
    Column("active_at", Moment()),
)

work_release = Table(
    "work_release",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("work_id", String(140), nullable=False),
    Column("account", String(320), nullable=False),
    Column("label", String(40), nullable=False),
    Column("task", String(20), nullable=False),
    Column("outcome", String(20), nullable=False),  # done | parked | abandoned
    Column("reason", Text, nullable=False, default=""),
    Column("released_at", Moment(), nullable=False),
)

blocked_label = Table(
    "blocked_label",
    metadata,
    Column("account", String(320), primary_key=True),
    Column("label", String(40), primary_key=True),
    Column("blocked_at", Moment(), nullable=False),
    Column("blocked_by", String(320), nullable=False),
    Column("reason", Text, nullable=False, default=""),
)

review_audit = Table(
    "review_audit",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("work_id", String(140), nullable=False),
    Column("act_id", String(140), nullable=False),
    Column("page", Integer, nullable=False),
    Column("release_id", Integer, nullable=False),
    Column("reviewer", String(320), nullable=False),
    Column("reviewer_label", String(40), nullable=False),
    Column("reviewer_revision", Integer, nullable=False),
    Column("drawn_at", Moment(), nullable=False),
    Column("auditor", String(320)),
    Column("auditor_label", String(40)),
    Column("auditor_units", JSON),
    Column("auditor_resolutions", JSON),
    Column("auditor_status", String(20)),
    Column("audited_at", Moment()),
    Column("paragraphs_changed", Integer),
    Column("words_changed", Integer),
    Column("other_changes", Integer),
    Column("verdict", String(20)),  # clean | minor | material
    Column("owner_decision", String(20)),  # accepted_auditor | kept_reviewer
    Column("owner_decided_by", String(320)),
    Column("owner_decided_at", Moment()),
)


# Publishing (operations.publish run): every run, asked for from the workbench or started by the nightly
# schedule, and where each document considered stands in public view after the latest run. The
# publisher's own login (PUBLISHER) writes these two tables and only reads the review tables it needs
# (PUBLISHER_READS); the workbench asks for a run and reads them.
publication_run = Table(
    "publication_run",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("requested_at", Moment(), nullable=False),
    Column("trigger", String(20), nullable=False),  # manual | schedule
    Column("requested_by", String(320)),  # who asked, for a manual run
    Column("status", String(20), nullable=False),  # requested | running | succeeded | failed
    Column("started_at", Moment()),
    Column("finished_at", Moment()),
    Column("summary", JSON, nullable=False),  # per jurisdiction: decisions and what was done
    Column("error", Text),
    # What the run reconciled (S2 M7 step 5, AR22), written when it ends: "full" (the whole catalogue) or
    # "bounded" (the works its plan named). NULL when unknown (a run that ended before this was kept, or
    # one still going), which the next run's plan never takes for a full reconciliation.
    Column(
        "scope", String(10), CheckConstraint("scope IN ('full', 'bounded')", name="publication_run_scope")
    ),
    # The run's decisions and rules, as operations.publish.run_inputs hashes them; NULL when unknown.
    Column("inputs", String(64), CheckConstraint("length(inputs) = 64", name="publication_run_inputs")),
)
# The documents the collections list, kept as verified generations (S2 M7 step 6, AR23; workbench.inventory).
# A generation is written whole, checked, then exposed by moving the head: a missing, corrupt or partial
# manifest leaves the head where it was, and the queue says it is updating.
inventory_generation = Table(
    "inventory_generation",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("state", String(20), nullable=False),  # building | verified | refused
    Column("started_at", Moment(), nullable=False),
    Column("finished_at", Moment()),
    Column("sources", JSON, nullable=False),  # each collection: its manifest's SHA-256 and document count
    Column("digest", String(64)),  # of every document entry, in order: two equal generations have one
    Column("documents", Integer),
    Column("tombstones", Integer),
    Column("duplicates", JSON),  # ids listed by more than one collection: kept once, from the first
    Column("reasons", JSON),  # why it was refused
)
inventory_document = Table(
    "inventory_document",
    metadata,
    Column("generation", Integer, ForeignKey("inventory_generation.id"), primary_key=True),
    Column("document_id", String(160), primary_key=True),
    Column("collection", Text, nullable=False),  # its folder or cache folder (inventory.source_key)
    Column("work", String(160), nullable=False),
    Column("entry_sha256", String(64), nullable=False),  # its manifest entry: what changed, and when
    Column("entry", JSON, nullable=False),  # the manifest entry as the queue reads it
    Column("tombstone", Boolean, nullable=False),  # left the collections in this generation
)
inventory_head = Table(
    "inventory_head",
    metadata,
    Column("singleton", Boolean, primary_key=True),
    Column("generation", Integer, ForeignKey("inventory_generation.id"), nullable=False),
    Column("exposed_at", Moment(), nullable=False),
)
# The publish job's time limit (deployment/gcp-terraform/env/publish.tf, its task timeout): a run still "running"
# longer than this was stopped by it, or its task lost, and never wrote its end. It no longer counts as running
# (workbench.publishing), and the next run records it as stopped (operations.publish.PublicationLog.start).
PUBLISH_TIME_LIMIT = timedelta(hours=3)
STOPPED_RUN = "Stopped before it finished: the publish job's time limit ended it, or its task was lost."


def run_is_live(run: dict, at: datetime) -> bool:
    """Whether a run is asked for or still running: one "running" past PUBLISH_TIME_LIMIT is not."""
    if run["status"] == "requested":
        return True
    if run["status"] != "running":
        return False
    started = run.get("started_at")
    if started is None:
        return True
    if started.tzinfo is None:  # SQLite keeps no zone
        started = started.replace(tzinfo=UTC)
    return at - started < PUBLISH_TIME_LIMIT


publication_status = Table(
    "publication_status",
    metadata,
    Column("document_id", String(140), primary_key=True),
    Column("work", String(140), nullable=False),
    Column("jurisdiction", String(8), nullable=False),
    Column("details", String(20), nullable=False),  # public | waiting | blocked | taken_down
    # public | held | not_covered | no_decision | blocked | withdrawn | waiting
    Column("text", String(20), nullable=False),
    Column("reason", Text, nullable=False),
    Column("details_since", Moment()),
    Column("text_since", Moment()),
    Column("run_id", Integer, nullable=False),
    Column("updated_at", Moment(), nullable=False),
    # When the approval was given that what is public of it stands under: the one the run read. While an
    # edit waits, what is public stays only if no revocation is later than this (operations.publish,
    # settle_edits). Null where a run has not found it public under an approval.
    Column("approved_at", Moment()),
    # Separate proof for the catalogue and each version actually served. NULL denotes legacy rows.
    Column("publication_evidence", JSON),
)
PUBLISHER = "review_publisher"
PUBLISHER_READS = (
    "operator",
    "page_revision",
    "detail_revision",
    "component_detail_revision",
    "approval",
    "structure_revision",
    "warning_look",  # what a reviewer marked as looked at: an approval waits for it (Review.state)
    "publication_fence",
    "work_status_revision",  # the checked legal status, published apart from the approval (Phase 2A)
    "legal_event_revision",  # reviewed legal events and changes, published every run (Phase 2B)
    "inclusion_decision",  # "in this text?" per edition, published with the changes (S1 Q04.2)
    "law_link_revision",  # laws named by a change and matched to a record: published with the changes
    # The series register and each record's appearances, published every run (M11b-02).
    "series_revision",
    "series_name",
    "series_relation",
    "series_decision",
    "occurrence_revision",
    "occurrence_decision",
)
PUBLISHER_WRITES = ("publication_run", "publication_status", "appearance_outcome")
# Which list of rights the two above are: raise it by one with every change to either. An older copy that starts
# beside a newer one, or in its place after an undo, adds the rights it needs and takes none away.
PUBLISHER_RIGHTS = 1
PUBLISHER_LOCK = 0x6F61707562  # "oapub": one copy at a time gives them
publisher_rights = Table(
    "publisher_rights",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=False),  # one row: 1
    Column("version", Integer, nullable=False),
)


def session_authorized(db, who, role):
    """Hold the authority and session stable for a protected review transaction."""
    account = (
        db.execute(select(operator).where(operator.c.email == who["email"]).with_for_update(read=True))
        .mappings()
        .first()
    )
    if not account or not account["active"] or role not in account["roles"].split(","):
        return False
    if any(bool(who["operator"].get(k)) != bool(account[k]) for k in ("agent", "may_change_approved")):
        return False
    row = db.execute(
        select(session)
        .where(
            session.c.token_hash == who["token_hash"],
            session.c.email == who["email"],
            session.c.ended_at.is_(None),
        )
        .with_for_update(read=True)
    ).first()
    if not row:
        return False
    idle, age = session_limits(dict(account) | {"roles": set(account["roles"].split(","))})
    current = now()
    return current - _aware(row.last_seen) <= idle and current - _aware(row.created_at) <= age


def lock_review(db, act_id):
    if db.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:doc, 1843))"), {"doc": act_id})
    elif db.dialect.name == "sqlite":
        db.exec_driver_sql("BEGIN IMMEDIATE")


def wait_for_signature(db, act_id):
    """Before a save changes what an approval signs (a page, the details): wait while one of this document is being
    signed, so that no change lands between its last look and its row (E08). SQLite has one writer at a time."""
    if db.dialect.name == "postgresql":
        lock_review(db, act_id)


class Conflict(Exception):
    """Someone saved first: the client must reload and reapply."""


def now() -> datetime:
    return datetime.now(UTC)


def db_now(db):
    """Database clock on PostgreSQL (avoids cross-instance skew); UTC Python clock on SQLite."""
    return func.now() if db.dialect.name == "postgresql" else now()


def session_limits(person: dict | None) -> tuple[timedelta, timedelta]:
    """Idle and maximum session lifetimes for an operator (section 3.3)."""
    if (
        person
        and person.get("active", True)
        and bool(person.get("agent"))
        and set(person.get("roles") or ()) == {"reviewer"}
    ):
        idle_hours = float(os.environ.get("ALVARY_REVIEW_AGENT_IDLE_HOURS", "24"))
        max_hours = float(os.environ.get("ALVARY_REVIEW_AGENT_MAX_HOURS", "168"))
        return timedelta(hours=idle_hours), timedelta(hours=max_hours)
    return SESSION_IDLE, SESSION_MAX


def session_max_age(person: dict | None) -> int:
    """Cookie max_age in seconds matching the account's maximum session lifetime."""
    return int(session_limits(person)[1].total_seconds())


def unit_word_count(units: list[dict]) -> int:
    """The words on a page as saved: its paragraphs', and its tables' captions and cells."""
    count = 0
    for unit in units:
        if unit.get("kind") == "table":
            count += len(str(unit.get("caption") or "").split())
            count += sum(len(str(cell or "").split()) for row in unit.get("rows") or [] for cell in row)
        else:
            count += len(str(unit.get("text") or "").split())
    return count


def command_current(issued_at: datetime) -> bool:
    """SQLite returns a naive UTC time. PostgreSQL may return a local offset."""
    return timedelta(0) <= now() - _aware(issued_at) < timedelta(days=1)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def engine_from_environment() -> Engine:
    url = os.environ.get("ALVARY_REVIEW_DATABASE_URL")
    if not url:
        raise SystemExit("Set ALVARY_REVIEW_DATABASE_URL (PostgreSQL in production)")
    return connect(url)


def connect(url: str) -> Engine:
    pool_kwargs = (
        {}
        if make_url(url).drivername.startswith("sqlite")
        else {"pool_size": 4, "max_overflow": 4, "pool_recycle": 1800}
    )
    engine = create_engine(url, future=True, pool_pre_ping=True, **pool_kwargs)
    _make_schema(engine)
    publisher = os.environ.get("ALVARY_REVIEW_PUBLISHER_DATABASE_URL")
    if publisher and engine.dialect.name == "postgresql":
        try:
            provision_publisher(engine, make_url(publisher).password or "")
        except (SystemExit, Exception) as error:  # noqa: BLE001 - reviewing goes on; publishing waits
            print(
                f"workbench: the publisher's login was not made: {said(error)}", file=sys.stderr, flush=True
            )
    return engine


def _missing_table(error: BaseException) -> bool:
    """Whether a database error says only that a table does not exist: PostgreSQL's undefined_table
    (SQLSTATE 42P01), or SQLite's "no such table"."""
    orig = getattr(error, "orig", None)
    code = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    if code is not None:
        return code == "42P01"
    return "no such table" in str(orig or error).lower()


def said(error: BaseException) -> str:
    """What went wrong, without the statement: a database error carries the SQL it refused, and the
    publisher's password is written into one."""
    diag = getattr(getattr(error, "orig", None), "diag", None)
    primary = getattr(diag, "message_primary", None)
    if primary:
        return f"{type(error.orig).__name__}: {primary}"
    return type(error).__name__ if hasattr(error, "statement") else str(error)


def provision_publisher(engine: Engine, password: str) -> None:
    """The publisher's login (operations.publish run): it reads approvals, details, page revisions and
    operators' names, and writes only the publishing tables; never sessions, passkeys or enrolment
    codes, and never a review. Made or brought up to date each time the workbench starts, so a table
    added later is granted with it. A copy older than the one that last gave the rights only adds to them: it does
    not know the tables a newer publisher reads (30 December 2026: "permission denied for table warning_look")."""
    # Generated letters and digits only (Terraform's random_password): a role's password cannot be a bound
    # parameter, so it is written into the statement, and nothing else can be written there with it.
    if not re.fullmatch(r"[A-Za-z0-9]{20,}", password):
        raise SystemExit("The publisher's password must be generated: 20 or more letters and digits")
    with engine.begin() as db:
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": PUBLISHER_LOCK})
        given = db.execute(select(publisher_rights.c.version)).scalar() or 0
        exists = db.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :name"), {"name": PUBLISHER}).first()
        # Made with no attribute beyond signing in (a role's defaults: no superuser, databases or roles);
        # afterwards only its password is set again: naming the other attributes needs a superuser, which
        # the workbench's own login on Cloud SQL is not.
        if exists:
            db.execute(text(f"ALTER ROLE {PUBLISHER} LOGIN PASSWORD '{password}'"))
        else:
            db.execute(text(f"CREATE ROLE {PUBLISHER} LOGIN NOINHERIT PASSWORD '{password}'"))
        database = db.execute(text("SELECT current_database()")).scalar()
        db.execute(text(f'GRANT CONNECT ON DATABASE "{database}" TO {PUBLISHER}'))
        db.execute(text(f"GRANT USAGE ON SCHEMA public TO {PUBLISHER}"))
        if given <= PUBLISHER_RIGHTS:
            db.execute(text(f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {PUBLISHER}"))
            db.execute(delete(publisher_rights))
            db.execute(insert(publisher_rights).values(id=1, version=PUBLISHER_RIGHTS))
        db.execute(text(f"GRANT SELECT ON {', '.join(PUBLISHER_READS)} TO {PUBLISHER}"))
        db.execute(text(f"GRANT SELECT, INSERT, UPDATE ON {', '.join(PUBLISHER_WRITES)} TO {PUBLISHER}"))
        db.execute(text(f"GRANT USAGE, SELECT ON SEQUENCE publication_run_id_seq TO {PUBLISHER}"))


# Copies of the workbench that start together (a release with several instances) must not each try to
# create the same new table: PostgreSQL then refuses all but one with a duplicate in its own catalogue,
# and that copy fails to start. One session-level advisory lock makes them take turns; the later ones
# find everything made. SQLite has one writer and needs no lock.
SCHEMA_LOCK = 0x6F61726576696577  # "oareview"


def _make_schema(engine: Engine) -> None:
    """The tables, then the columns and indexes added since a database was first made, one copy at a time."""
    if engine.dialect.name != "postgresql":
        metadata.create_all(engine)
        _upgrade(engine)
        return
    with engine.connect() as holder:
        holder.execute(text("SELECT pg_advisory_lock(:key)"), {"key": SCHEMA_LOCK})
        try:
            metadata.create_all(engine)
            _upgrade(engine)
        finally:
            holder.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": SCHEMA_LOCK})
            holder.commit()


def _upgrade(engine: Engine) -> None:
    """Columns and indexes added after a database was first created (create_all adds only missing tables).

    The catalogue is read first and a statement is issued only for what is missing. On PostgreSQL even
    ``ADD COLUMN IF NOT EXISTS`` and ``CREATE INDEX IF NOT EXISTS`` take their lock on the table before
    they look, so issued at every start they queue every reader and writer of the table behind whatever
    transaction is in flight, and the start with them. What does have to be added goes one statement to
    a transaction and waits five seconds for its lock at most: a start that cannot get it fails, and is
    tried again, rather than hold the others up."""
    added = {
        "structure_revision": {"evidence": "JSON"},
        "publication_status": {"approved_at": "TIMESTAMP WITH TIME ZONE", "publication_evidence": "JSON"},
        "approval": {
            "details_sha256": "VARCHAR(64)",
            "text_sha256": "VARCHAR(64)",
            "structure_sha256": "VARCHAR(64)",
            "structure_revision": "INTEGER",
            "command_id": "VARCHAR(64)",
            "reading_choice": "JSON",
            "serialization_profile": "VARCHAR(60)",
            "structure_rules": "VARCHAR(60)",
            "source_manifest": "VARCHAR(64)",
            "routing": "JSON",
        },
        "session": {
            "passkey_at": "TIMESTAMP WITH TIME ZONE",
            "challenge": "VARCHAR(64)",
            "challenge_purpose": "VARCHAR(20)",
            "challenge_at": "TIMESTAMP WITH TIME ZONE",
        },
        "warning_look": {"reason": "VARCHAR(20)"},
        "operator": {
            "agent": "BOOLEAN NOT NULL DEFAULT FALSE",
            "may_change_approved": "BOOLEAN NOT NULL DEFAULT FALSE",
        },
        "page_revision": {
            "label": "VARCHAR(40)",
            "task": "VARCHAR(20)",
            "words": "INTEGER",
        },
        "work_claim": {
            "active_at": "TIMESTAMP WITH TIME ZONE",
        },
        "detail_revision": {
            "label": "VARCHAR(40)",
            "task": "VARCHAR(20)",
        },
        "legal_event_revision": {
            "affected_work": "VARCHAR(160)",
        },
        "publication_run": {
            "scope": "VARCHAR(10) CONSTRAINT publication_run_scope CHECK (scope IN ('full', 'bounded'))",
            "inputs": "VARCHAR(64) CONSTRAINT publication_run_inputs CHECK (length(inputs) = 64)",
        },
    }
    indexes = {
        "work_claim": {
            "work_claim_account_label_uq": "CREATE UNIQUE INDEX IF NOT EXISTS work_claim_account_label_uq "
            "ON work_claim (account, label) WHERE label <> 'unlabelled'",
            "work_claim_expires_at_idx": "CREATE INDEX IF NOT EXISTS work_claim_expires_at_idx "
            "ON work_claim (expires_at)",
        },
        "work_release": {
            "work_release_work_id_id_idx": "CREATE INDEX IF NOT EXISTS work_release_work_id_id_idx "
            "ON work_release (work_id, id)",
        },
        "page_revision": {
            "page_revision_author_label_idx": "CREATE INDEX IF NOT EXISTS page_revision_author_label_idx "
            "ON page_revision (author, label)",
        },
        "detail_revision": {
            "detail_revision_author_label_idx": "CREATE INDEX IF NOT EXISTS detail_revision_author_label_idx "
            "ON detail_revision (author, label)",
        },
        "component_detail_revision": {
            "component_detail_revision_author_label_idx": "CREATE INDEX IF NOT EXISTS "
            "component_detail_revision_author_label_idx ON component_detail_revision (author, label)",
        },
        "audit_event": {
            "audit_event_actor_at_idx": "CREATE INDEX IF NOT EXISTS audit_event_actor_at_idx "
            "ON audit_event (actor, at)",
            "audit_event_act_id_id_idx": "CREATE INDEX IF NOT EXISTS audit_event_act_id_id_idx "
            "ON audit_event (act_id, id)",
        },
        "legal_event_revision": {
            "legal_event_revision_affected_work_idx": "CREATE INDEX IF NOT EXISTS "
            "legal_event_revision_affected_work_idx ON legal_event_revision (affected_work)",
        },
        "review_audit": {
            "review_audit_work_id_audited_at_idx": "CREATE INDEX IF NOT EXISTS "
            "review_audit_work_id_audited_at_idx ON review_audit (work_id, audited_at)",
            "review_audit_reviewer_label_audited_at_idx": "CREATE INDEX IF NOT EXISTS "
            "review_audit_reviewer_label_audited_at_idx ON review_audit (reviewer, reviewer_label, audited_at)",
            "review_audit_reviewer_revision_idx": "CREATE INDEX IF NOT EXISTS "
            "review_audit_reviewer_revision_idx ON review_audit (reviewer_revision)",
        },
    }
    found = inspect(engine)
    wanted: list[str] = []
    for table, columns in added.items():
        present = {column["name"] for column in found.get_columns(table)}
        wanted += [
            f"ALTER TABLE {table} ADD COLUMN {name} {kind}"
            for name, kind in columns.items()
            if name not in present
        ]
    for table, named in indexes.items():
        present = {index["name"] for index in found.get_indexes(table)}
        wanted += [statement for name, statement in named.items() if name not in present]
    for statement in wanted:
        with engine.begin() as db:
            if db.dialect.name == "postgresql":
                db.execute(text("SET LOCAL lock_timeout = '5s'"))
            db.execute(text(statement))
    _backfill_affected_work(engine)


def _backfill_affected_work(engine: Engine) -> None:
    """Rows saved before legal_event_revision had affected_work: filled from their event, once (a small
    table; nothing is read when every row has it)."""
    t = legal_event_revision
    with engine.connect() as db:
        rows = db.execute(select(t.c.id, t.c.event).where(t.c.affected_work.is_(None))).all()
    filled = [(row.id, (row.event or {}).get("affected_work")) for row in rows]
    filled = [(i, w) for i, w in filled if w]
    if not filled:
        return
    with engine.begin() as db:
        if db.dialect.name == "postgresql":
            db.execute(text("SET LOCAL lock_timeout = '5s'"))
        for row_id, affected in filled:
            db.execute(update(t).where(t.c.id == row_id).values(affected_work=affected[:160]))


class Store:
    def __init__(self, engine: Engine):
        self.engine = engine

    # --- operators and audit -----------------------------------------------------------------

    def restrict_after_restore(self, *, incident: str) -> None:
        """Offline recovery only. Never trust operators or factors from the restored snapshot."""
        if not incident.strip() or len(incident) > 200:
            raise ValueError("A bounded incident reference is required")
        at = now()
        with self.engine.begin() as db:
            db.execute(operator.update().values(active=False))
            db.execute(
                session.update()
                .where(session.c.ended_at.is_(None))
                .values(
                    ended_at=at, challenge=None, challenge_at=None, challenge_purpose=None, passkey_at=None
                )
            )
            db.execute(passkey.update().where(passkey.c.revoked_at.is_(None)).values(revoked_at=at))
            db.execute(enrolment.update().where(enrolment.c.used_at.is_(None)).values(used_at=at))
            for table in (work_claim, auth_flow, structure_command):
                db.execute(table.delete())
            db.execute(publication_fence.insert().values(at=at, incident=incident.strip()))
            self._audit(db, "restore", "restore_restricted", detail={"incident": incident.strip()})

    def publication_fenced(self):
        with self.engine.connect() as db:
            return (
                db.scalar(
                    select(publication_fence.c.id).where(publication_fence.c.released_at.is_(None)).limit(1)
                )
                is not None
            )

    def add_operator(
        self,
        email: str,
        name: str,
        roles: set[str],
        actor: str = "admin-cli",
        *,
        agent: bool | None = None,
        may_change_approved: bool | None = None,
    ) -> None:
        if not roles or not roles <= ROLES:
            raise ValueError(f"roles must be among {sorted(ROLES)}")
        email = email.strip().lower()
        with self.engine.begin() as db:
            existing = db.execute(select(operator).where(operator.c.email == email)).first()
            new_agent = bool(existing.agent) if (existing and agent is None) else bool(agent)
            new_may_change = (
                bool(existing.may_change_approved)
                if (existing and may_change_approved is None)
                else bool(may_change_approved)
            )
            if new_agent and roles != {"reviewer"}:
                raise ValueError("An agent account may hold only the reviewer role.")
            if (
                existing
                and new_agent != bool(existing.agent)
                and set(existing.roles.split(",")) != {"reviewer"}
            ):
                raise ValueError("An account with privileged roles may not be marked as an agent account.")
            values = {
                "name": name,
                "roles": ",".join(sorted(roles)),
                "agent": new_agent,
                "may_change_approved": new_may_change,
            }
            if existing:
                old_roles = set(existing.roles.split(","))
                # An edit of name or roles leaves a deactivated operator deactivated: only reactivate
                # brings one back (findings 2026-11-16, item 24).
                db.execute(update(operator).where(operator.c.email == email).values(**values))
                if (
                    old_roles != roles
                    or bool(existing.agent) != new_agent
                    or bool(existing.may_change_approved) != new_may_change
                ):
                    from workbench.restrictions import queue

                    queue(db, "operator_changed")
                    db.execute(
                        update(session)
                        .where(session.c.email == email, session.c.ended_at.is_(None))
                        .values(ended_at=now())
                    )
            else:
                db.execute(insert(operator).values(email=email, created_at=now(), active=True, **values))
            self._audit(
                db,
                actor,
                "operator_saved",
                detail={
                    "email": email,
                    "roles": sorted(roles),
                    "agent": new_agent,
                    "may_change_approved": new_may_change,
                },
            )

    def deactivate(self, email: str, actor: str = "admin-cli") -> None:
        with self.engine.begin() as db:
            db.execute(update(operator).where(operator.c.email == email.lower()).values(active=False))
            db.execute(
                update(session)
                .where(session.c.email == email.lower(), session.c.ended_at.is_(None))
                .values(ended_at=now())
            )
            self._audit(db, actor, "operator_deactivated", detail={"email": email.lower()})

    def operators(self) -> list[dict]:
        """Every operator, active or not, with their last sign-in and how many passkeys they hold."""
        with self.engine.connect() as db:
            people = db.execute(select(operator).order_by(operator.c.active.desc(), operator.c.name)).all()
            last = dict(
                db.execute(
                    select(session.c.email, func.max(session.c.created_at)).group_by(session.c.email)
                ).all()
            )
            keys = dict(
                db.execute(
                    select(passkey.c.email, func.count())
                    .where(passkey.c.revoked_at.is_(None))
                    .group_by(passkey.c.email)
                ).all()
            )
        return [
            {
                "email": row.email,
                "name": row.name,
                "roles": sorted(row.roles.split(",")),
                "active": bool(row.active),
                "agent": bool(row.agent),
                "may_change_approved": bool(row.may_change_approved),
                "created_at": row.created_at,
                "last_sign_in": last.get(row.email),
                "passkeys": keys.get(row.email, 0),
            }
            for row in people
        ]

    def reactivate(self, email: str, actor: str = "admin-cli") -> None:
        with self.engine.begin() as db:
            db.execute(update(operator).where(operator.c.email == email.lower()).values(active=True))
            self._audit(db, actor, "operator_reactivated", detail={"email": email.lower()})

    def names(self, emails) -> dict[str, str]:
        """Display names of operators, active or not, for crediting work already done."""
        wanted = {email.lower() for email in emails if email}
        if not wanted:
            return {}
        with self.engine.connect() as db:
            rows = db.execute(select(operator.c.email, operator.c.name).where(operator.c.email.in_(wanted)))
            return {row.email: row.name for row in rows}

    def operator(self, email: str) -> dict | None:
        with self.engine.connect() as db:
            row = db.execute(
                select(operator).where(operator.c.email == email.strip().lower(), operator.c.active.is_(True))
            ).first()
        if not row:
            return None
        return {
            **row._mapping,
            "roles": set(row.roles.split(",")),
            "active": bool(row.active),
            "agent": bool(row.agent),
            "may_change_approved": bool(row.may_change_approved),
        }

    def _audit(self, db, actor: str, action: str, act_id=None, page=None, detail=None) -> None:
        from workbench.restrictions import ACCESS, queue

        if action in ACCESS:
            queue(db, action)
        db.execute(
            insert(audit).values(
                at=now(), actor=actor, action=action, act_id=act_id, page=page, detail=detail or {}
            )
        )

    def audit(self, actor: str, action: str, act_id=None, page=None, detail=None) -> None:
        with self.engine.begin() as db:
            self._audit(db, actor, action, act_id, page, detail)

    # --- publishing ------------------------------------------------------------------------------

    def request_publication(self, email: str) -> int:
        """A run asked for now (the workbench then starts the publish job, which takes it up)."""
        with self.engine.begin() as db:
            run = db.execute(
                insert(publication_run).values(
                    requested_at=now(), trigger="manual", requested_by=email, status="requested", summary={}
                )
            ).inserted_primary_key[0]
            self._audit(db, email, "publication_requested", detail={"run": run})
        return run

    def approved_ids(self) -> set[str]:
        """Every document an approval (or its revocation) names: the only ones publishing looks at."""
        with self.engine.connect() as db:
            return {row.act_id for row in db.execute(select(approval.c.act_id).distinct())}

    def publication_runs(self, limit: int = 10) -> list[dict]:
        with self.engine.connect() as db:
            rows = db.execute(
                select(publication_run).order_by(publication_run.c.id.desc()).limit(limit)
            ).all()
        return [dict(row._mapping) for row in rows]

    def publication_statuses(self) -> dict[str, dict]:
        """Each document considered by a run, as the latest run left it."""
        with self.engine.connect() as db:
            rows = db.execute(select(publication_status)).all()
        return {row.document_id: dict(row._mapping) for row in rows}

    def events(self, act_id: str | None = None, limit: int = 200) -> list[dict]:
        query = select(audit).order_by(audit.c.id.desc()).limit(limit)
        if act_id:
            query = query.where(audit.c.act_id == act_id)
        with self.engine.connect() as db:
            return [dict(row._mapping) for row in db.execute(query)]

    def activity_stamps(self) -> dict[str, int]:
        """For each document anyone has worked on, its latest audited event: a document's review
        state changes only with such an event (a page saved, an approval recorded or revoked)."""
        query = (
            select(audit.c.act_id, func.max(audit.c.id))
            .where(audit.c.act_id.is_not(None))
            .group_by(audit.c.act_id)
        )
        with self.engine.connect() as db:
            return {act_id: stamp for act_id, stamp in db.execute(query)}

    def detail_stamps(self) -> dict[str, int]:
        """For each details record anyone has saved, its latest revision."""
        query = select(detail_revision.c.act_id, func.max(detail_revision.c.revision)).group_by(
            detail_revision.c.act_id
        )
        with self.engine.connect() as db:
            return {key: revision for key, revision in db.execute(query)}

    def component_detail_stamps(self) -> dict[str, int]:
        """For each document with saved Level 2 component details, its latest revision."""
        query = select(
            component_detail_revision.c.act_id, func.max(component_detail_revision.c.revision)
        ).group_by(component_detail_revision.c.act_id)
        try:
            with self.engine.connect() as db:
                return {act_id: revision for act_id, revision in db.execute(query)}
        except (OperationalError, ProgrammingError) as error:
            if not _missing_table(error):
                raise
            return {}

    def status_stamps(self) -> dict[str, int]:
        """For each work with a status anyone has saved, its latest revision: it is every language version's."""
        t = work_status_revision
        with self.engine.connect() as db:
            return {
                work: revision
                for work, revision in db.execute(select(t.c.work, func.max(t.c.revision)).group_by(t.c.work))
            }

    def kept_summaries(self, shape: int) -> dict[str, tuple[str, str, dict]]:
        """Each document's kept summary of this shape: its key, the code that made it, and what it says."""
        t = kept_summary
        with self.engine.connect() as db:
            rows = db.execute(select(t.c.act_id, t.c.key, t.c.code, t.c.body).where(t.c.shape == shape))
            return {row.act_id: (row.key, row.code, row.body) for row in rows}

    def keep_summaries(self, rows: list[dict], shape: int) -> None:
        """Keep these summaries in place of any before them. Two copies may keep the same document at once: the
        rows are written in one order, so neither waits for the other in a circle, and the later stands."""
        if not rows:
            return
        write = (postgresql if self.engine.dialect.name == "postgresql" else sqlite).insert(kept_summary)
        values = [{**r, "shape": shape, "made_at": now()} for r in sorted(rows, key=lambda r: r["act_id"])]
        write = write.on_conflict_do_update(
            index_elements=["act_id"],
            set_={k: write.excluded[k] for k in ("shape", "key", "code", "body", "made_at")},
        )
        with self.engine.begin() as db:
            db.execute(write, values)

    def latest_events_for(self, act_ids) -> dict[str, dict]:
        """Latest audit_event row for each requested act_id in batched SQL queries."""
        ids = list(dict.fromkeys(act_ids))
        if not ids:
            return {}
        out: dict[str, dict] = {}
        with self.engine.connect() as db:
            for i in range(0, len(ids), 500):
                chunk = ids[i : i + 500]
                sub = (
                    select(audit.c.act_id, func.max(audit.c.id).label("max_id"))
                    .where(audit.c.act_id.in_(chunk))
                    .group_by(audit.c.act_id)
                    .subquery()
                )
                query = select(audit).join(sub, audit.c.id == sub.c.max_id)
                for row in db.execute(query):
                    out[row.act_id] = dict(row._mapping)
        return out

    def activity_began(self) -> dict[str, datetime]:
        """For each document anyone has worked on, when its first audited event was recorded."""
        query = select(audit.c.act_id, func.min(audit.c.at)).where(audit.c.act_id.is_not(None))
        with self.engine.connect() as db:
            return {act_id: _aware(at) for act_id, at in db.execute(query.group_by(audit.c.act_id))}

    def last_event(self, actor: str, action: str) -> dict | None:
        query = (
            select(audit)
            .where(audit.c.actor == actor, audit.c.action == action)
            .order_by(audit.c.id.desc())
            .limit(1)
        )
        with self.engine.connect() as db:
            row = db.execute(query).first()
        return dict(row._mapping) if row else None

    # --- sessions and sign-in flows -------------------------------------------------------------

    def start_session(self, email: str) -> tuple[str, str]:
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
        with self.engine.begin() as db:
            db.execute(
                insert(session).values(
                    token_hash=digest(token),
                    email=email.lower(),
                    csrf=csrf,
                    created_at=now(),
                    last_seen=now(),
                )
            )
            self._audit(db, email.lower(), "signed_in")
        return token, csrf

    def resume(self, token: str) -> dict | None:
        """The session behind a cookie, if live; enforces per-account idle/max limits and throttles
        last_seen updates to at most once every 60 seconds."""
        with self.engine.begin() as db:
            row = db.execute(
                select(
                    session,
                    operator.c.name.label("op_name"),
                    operator.c.roles.label("op_roles"),
                    operator.c.active.label("op_active"),
                    operator.c.agent.label("op_agent"),
                    operator.c.may_change_approved.label("op_may_change_approved"),
                    operator.c.created_at.label("op_created_at"),
                )
                .select_from(session.join(operator, session.c.email == operator.c.email))
                .where(session.c.token_hash == digest(token))
            ).first()
            if not row or row.ended_at or not row.op_active:
                return None
            person = {
                "email": row.email,
                "name": row.op_name,
                "roles": set(row.op_roles.split(",")),
                "active": bool(row.op_active),
                "agent": bool(row.op_agent),
                "may_change_approved": bool(row.op_may_change_approved),
                "created_at": row.op_created_at,
            }
            idle_limit, max_limit = session_limits(person)
            moment = now()
            if moment - _aware(row.last_seen) > idle_limit or moment - _aware(row.created_at) > max_limit:
                db.execute(
                    update(session).where(session.c.token_hash == row.token_hash).values(ended_at=moment)
                )
                return None
            if moment - _aware(row.last_seen) >= timedelta(seconds=60):
                db.execute(
                    update(session).where(session.c.token_hash == row.token_hash).values(last_seen=moment)
                )
        return {
            "email": row.email,
            "csrf": row.csrf,
            "operator": person,
            "token_hash": row.token_hash,
            "passkey_at": row.passkey_at and _aware(row.passkey_at),
        }

    def end_session(self, token: str) -> None:
        with self.engine.begin() as db:
            row = db.execute(select(session).where(session.c.token_hash == digest(token))).first()
            if row:
                db.execute(
                    update(session).where(session.c.token_hash == row.token_hash).values(ended_at=now())
                )
                self._audit(db, row.email, "signed_out")

    def list_sessions(self, email: str) -> list[dict]:
        """Live sessions for an operator: short id (first 12 chars of token_hash), created_at, last_seen."""
        email = email.strip().lower()
        person = self.operator(email)
        idle_limit, max_limit = session_limits(person)
        moment = now()
        with self.engine.connect() as db:
            rows = db.execute(
                select(session)
                .where(session.c.email == email, session.c.ended_at.is_(None))
                .order_by(session.c.created_at.desc())
            ).all()
        live = []
        for row in rows:
            created = _aware(row.created_at)
            seen = _aware(row.last_seen)
            if moment - seen <= idle_limit and moment - created <= max_limit:
                live.append(
                    {
                        "id": row.token_hash[:12],
                        "created_at": created.isoformat(),
                        "last_seen": seen.isoformat(),
                    }
                )
        return live

    def end_session_by_id(self, email: str, short_id: str, actor: str = "admin-cli") -> bool:
        """End one live session identified by the first 12 characters of its token hash."""
        email = email.strip().lower()
        if not short_id or len(short_id) < 12 or not re.fullmatch(r"[0-9a-f]+", short_id):
            return False
        with self.engine.begin() as db:
            done = db.execute(
                update(session)
                .where(
                    session.c.email == email,
                    session.c.token_hash.startswith(short_id),
                    session.c.ended_at.is_(None),
                )
                .values(ended_at=now())
            ).rowcount
            if done:
                self._audit(
                    db,
                    actor,
                    "session_ended",
                    detail={"email": email, "session_id": short_id[:12]},
                )
        return bool(done)

    def end_all_sessions(self, email: str, actor: str = "admin-cli") -> int:
        """End every live session for an operator."""
        email = email.strip().lower()
        with self.engine.begin() as db:
            done = db.execute(
                update(session)
                .where(session.c.email == email, session.c.ended_at.is_(None))
                .values(ended_at=now())
            ).rowcount
            self._audit(
                db,
                actor,
                "sessions_ended_all",
                detail={"email": email, "count": int(done or 0)},
            )
        return int(done or 0)

    def has_agent_accounts(self) -> bool:
        """Whether any active account is marked as an agent's."""
        with self.engine.connect() as db:
            return (
                db.execute(
                    select(operator.c.email)
                    .where(operator.c.agent.is_(True), operator.c.active.is_(True))
                    .limit(1)
                ).first()
                is not None
            )

    def pause_all_agents(self, actor: str = "admin-cli") -> list[str]:
        """Deactivate every active agent account and end all of their live sessions."""
        with self.engine.begin() as db:
            rows = db.execute(
                select(operator.c.email).where(operator.c.agent.is_(True), operator.c.active.is_(True))
            ).all()
            emails = sorted(row.email for row in rows)
            if emails:
                db.execute(update(operator).where(operator.c.email.in_(emails)).values(active=False))
                db.execute(
                    update(session)
                    .where(session.c.email.in_(emails), session.c.ended_at.is_(None))
                    .values(ended_at=now())
                )
            self._audit(
                db,
                actor,
                "agents_paused_all",
                detail={"accounts": emails, "count": len(emails)},
            )
        return emails

    # --- passkeys (Access section) --------------------------------------------------------------

    def issue_enrolment(self, email: str, actor: str = "admin-cli") -> str:
        """A one-time code (24 hours) with which an operator registers a passkey; printed once."""
        email = email.strip().lower()
        if not self.operator(email):
            raise ValueError("No active operator with that email")
        alphabet = "ABCDEFGHJKMNPQRSTVWXYZ23456789"
        code = "-".join("".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(4))
        with self.engine.begin() as db:
            db.execute(insert(enrolment).values(code_hash=digest(code), email=email, created_at=now()))
            self._audit(db, actor, "passkey_enrolment_issued", detail={"email": email})
        return code

    def take_enrolment(self, email: str, code: str) -> bool:
        """Spend a code: only the operator it was issued to, once, within 24 hours. Spending it is one
        conditional write, so two requests racing with the same code cannot both succeed."""
        letters = "".join(c for c in code.upper() if c.isalnum())
        code = "-".join(letters[i : i + 4] for i in range(0, len(letters), 4))
        with self.engine.begin() as db:
            row = db.execute(
                update(enrolment)
                .where(
                    enrolment.c.code_hash == digest(code),
                    enrolment.c.email == email,
                    enrolment.c.used_at.is_(None),
                )
                .values(used_at=now())
                .returning(enrolment.c.created_at)
            ).first()
        # A code past its time is spent all the same: it was never going to be good again.
        return row is not None and now() - _aware(row.created_at) <= ENROLMENT_TTL

    def passkeys(self, email: str) -> list[dict]:
        with self.engine.connect() as db:
            rows = db.execute(
                select(passkey)
                .where(passkey.c.email == email, passkey.c.revoked_at.is_(None))
                .order_by(passkey.c.created_at)
            )
            return [dict(row._mapping) for row in rows]

    def add_passkey(self, email: str, record: dict, name: str) -> None:
        with self.engine.begin() as db:
            db.execute(insert(passkey).values(email=email, name=name, created_at=now(), **record))
            self._audit(db, email, "passkey_added", detail={"name": name})

    def revoke_passkey(self, email: str, credential_id: str) -> bool:
        with self.engine.begin() as db:
            done = db.execute(
                update(passkey)
                .where(
                    passkey.c.credential_id == credential_id,
                    passkey.c.email == email,
                    passkey.c.revoked_at.is_(None),
                )
                .values(revoked_at=now())
            ).rowcount
            if done:
                self._audit(db, email, "passkey_removed", detail={"credential": credential_id[:16]})
            return bool(done)

    def begin_challenge(self, token_hash: str, purpose: str) -> str:
        challenge = secrets.token_urlsafe(32)
        with self.engine.begin() as db:
            db.execute(
                update(session)
                .where(session.c.token_hash == token_hash)
                .values(challenge=challenge, challenge_purpose=purpose, challenge_at=now())
            )
        return challenge

    def take_challenge(self, token_hash: str, purpose: str) -> str | None:
        """The session's open challenge for this purpose, once, within five minutes. Taking it clears it,
        whatever its purpose, and only where it is still the one read: of two requests racing for it, the
        second finds it gone and gets nothing."""
        with self.engine.begin() as db:
            row = db.execute(select(session).where(session.c.token_hash == token_hash)).first()
            if not row or not row.challenge:
                return None
            taken = db.execute(
                update(session)
                .where(session.c.token_hash == token_hash, session.c.challenge == row.challenge)
                .values(challenge=None, challenge_purpose=None, challenge_at=None)
            ).rowcount
        if not taken or row.challenge_purpose != purpose:
            return None
        return row.challenge if now() - _aware(row.challenge_at) <= CHALLENGE_TTL else None

    def passkey_checked(self, token_hash: str, email: str, credential_id: str, counter: int) -> None:
        with self.engine.begin() as db:
            db.execute(
                update(passkey)
                .where(passkey.c.credential_id == credential_id)
                .values(sign_count=counter, last_used_at=now())
            )
            db.execute(update(session).where(session.c.token_hash == token_hash).values(passkey_at=now()))
            self._audit(db, email, "passkey_checked")

    def begin_flow(self, nonce: str, verifier: str) -> str:
        state = secrets.token_urlsafe(32)
        with self.engine.begin() as db:
            db.execute(
                insert(auth_flow).values(state=state, nonce=nonce, verifier=verifier, created_at=now())
            )
        return state

    def take_flow(self, state: str) -> dict | None:
        """One use only, within ten minutes: deleted by the write that reads it, so two callbacks with the
        same state cannot both have it."""
        with self.engine.begin() as db:
            row = db.execute(
                auth_flow.delete().where(auth_flow.c.state == state).returning(*auth_flow.c)
            ).first()
        if not row:
            return None
        return dict(row._mapping) if now() - _aware(row.created_at) < timedelta(minutes=10) else None

    # --- page revisions ------------------------------------------------------------------------

    def latest_pages(self, act_id: str) -> dict[int, dict]:
        latest = (
            select(page_revision.c.page, func.max(page_revision.c.revision).label("revision"))
            .where(page_revision.c.act_id == act_id)
            .group_by(page_revision.c.page)
            .subquery()
        )
        query = (
            select(page_revision)
            .join(
                latest,
                (page_revision.c.page == latest.c.page) & (page_revision.c.revision == latest.c.revision),
            )
            .where(page_revision.c.act_id == act_id)
        )
        with self.engine.connect() as db:
            return {row.page: dict(row._mapping) for row in db.execute(query)}

    def pages_as_of(self, act_id: str, when: datetime) -> dict[int, dict]:
        """Each page's revision that stood at a time: what an approval made then covered."""
        latest = (
            select(page_revision.c.page, func.max(page_revision.c.revision).label("revision"))
            .where(page_revision.c.act_id == act_id, page_revision.c.created_at <= when)
            .group_by(page_revision.c.page)
            .subquery()
        )
        query = (
            select(page_revision)
            .join(
                latest,
                (page_revision.c.page == latest.c.page) & (page_revision.c.revision == latest.c.revision),
            )
            .where(page_revision.c.act_id == act_id)
        )
        with self.engine.connect() as db:
            return {row.page: dict(row._mapping) for row in db.execute(query)}

    def latest_pages_for(self, act_ids) -> dict[str, dict[int, dict]]:
        """Latest page_revision per page for each requested act_id in batched SQL queries."""
        ids = list(dict.fromkeys(act_ids))
        if not ids:
            return {}
        out: dict[str, dict[int, dict]] = {}
        with self.engine.connect() as db:
            for i in range(0, len(ids), 500):
                chunk = ids[i : i + 500]
                latest = (
                    select(
                        page_revision.c.act_id,
                        page_revision.c.page,
                        func.max(page_revision.c.revision).label("revision"),
                    )
                    .where(page_revision.c.act_id.in_(chunk))
                    .group_by(page_revision.c.act_id, page_revision.c.page)
                    .subquery()
                )
                query = select(page_revision).join(
                    latest,
                    (page_revision.c.act_id == latest.c.act_id)
                    & (page_revision.c.page == latest.c.page)
                    & (page_revision.c.revision == latest.c.revision),
                )
                for row in db.execute(query):
                    out.setdefault(row.act_id, {})[row.page] = dict(row._mapping)
        return out

    def latest_details_for(self, work_ids) -> dict[str, dict]:
        """Latest detail_revision for each requested work/act key in batched SQL queries."""
        ids = list(dict.fromkeys(work_ids))
        if not ids:
            return {}
        out: dict[str, dict] = {}
        with self.engine.connect() as db:
            for i in range(0, len(ids), 500):
                chunk = ids[i : i + 500]
                latest = (
                    select(
                        detail_revision.c.act_id,
                        func.max(detail_revision.c.revision).label("revision"),
                    )
                    .where(detail_revision.c.act_id.in_(chunk))
                    .group_by(detail_revision.c.act_id)
                    .subquery()
                )
                query = select(detail_revision).join(
                    latest,
                    (detail_revision.c.act_id == latest.c.act_id)
                    & (detail_revision.c.revision == latest.c.revision),
                )
                for row in db.execute(query):
                    out[row.act_id] = dict(row._mapping)
        return out

    def page_history(self, act_id: str, page: int) -> list[dict]:
        query = (
            select(page_revision)
            .where(page_revision.c.act_id == act_id, page_revision.c.page == page)
            .order_by(page_revision.c.revision.desc())
        )
        with self.engine.connect() as db:
            return [dict(row._mapping) for row in db.execute(query)]

    def save_page(
        self,
        act_id: str,
        page: int,
        expected: int,
        author: str,
        *,
        label: str | None = None,
        task: str | None = None,
        db=None,
        **values,
    ) -> int:
        """Write revision expected+1; Conflict if someone else saved since the client loaded."""

        def _write(conn) -> int:
            wait_for_signature(conn, act_id)
            current = (
                conn.execute(
                    select(func.max(page_revision.c.revision)).where(
                        page_revision.c.act_id == act_id, page_revision.c.page == page
                    )
                ).scalar()
                or 0
            )
            if current != expected:
                raise Conflict(f"page {page} is at revision {current}, not {expected}")
            try:
                conn.execute(
                    insert(page_revision).values(
                        act_id=act_id,
                        page=page,
                        revision=expected + 1,
                        author=author,
                        label=label,
                        task=task,
                        words=unit_word_count(values.get("units") or []),
                        created_at=db_now(conn),
                        **values,
                    )
                )
            except IntegrityError as error:
                raise Conflict(str(error)) from error
            self._audit(
                conn,
                author,
                "page_saved",
                act_id,
                page,
                {
                    "revision": expected + 1,
                    "status": values["status"],
                    "resolved": len(values["resolutions"]),
                },
            )
            return expected + 1

        if db is not None:
            return _write(db)
        with self.engine.begin() as conn:
            return _write(conn)

    # --- document details ----------------------------------------------------------------------

    def detail_history(self, act_id: str) -> list[dict]:
        query = (
            select(detail_revision)
            .where(detail_revision.c.act_id == act_id)
            .order_by(detail_revision.c.revision.desc())
        )
        with self.engine.connect() as db:
            return [dict(row._mapping) for row in db.execute(query)]

    def latest_details(self, act_id: str) -> dict | None:
        history = self.detail_history(act_id)
        return history[0] if history else None

    def save_details(
        self,
        act_id: str,
        expected: int,
        author: str,
        *,
        label: str | None = None,
        task: str | None = None,
        db=None,
        **values,
    ) -> int:
        """Write details revision expected+1; Conflict if someone else saved since the client loaded."""

        def _write(conn) -> int:
            wait_for_signature(conn, act_id)
            current = (
                conn.execute(
                    select(func.max(detail_revision.c.revision)).where(detail_revision.c.act_id == act_id)
                ).scalar()
                or 0
            )
            if current != expected:
                raise Conflict(f"details are at revision {current}, not {expected}")
            try:
                conn.execute(
                    insert(detail_revision).values(
                        act_id=act_id,
                        revision=expected + 1,
                        author=author,
                        label=label,
                        task=task,
                        created_at=db_now(conn),
                        **values,
                    )
                )
            except IntegrityError as error:
                raise Conflict(str(error)) from error
            self._audit(
                conn,
                author,
                "details_saved",
                act_id,
                None,
                {"revision": expected + 1, "status": values["status"], "given": len(values["details"])},
            )
            return expected + 1

        if db is not None:
            return _write(db)
        with self.engine.begin() as conn:
            return _write(conn)

    # --- Level 2 per-document component details ------------------------------------------------

    def component_detail_history(self, act_id: str) -> list[dict]:
        query = (
            select(component_detail_revision)
            .where(component_detail_revision.c.act_id == act_id)
            .order_by(component_detail_revision.c.revision.desc())
        )
        try:
            with self.engine.connect() as db:
                return [dict(row._mapping) for row in db.execute(query)]
        except (OperationalError, ProgrammingError) as error:
            # A publishing job on the new image may run before the workbench has started on it and made the
            # table: then no one can have saved component details, and none is the truth. Any other error
            # (a dropped connection, a refused grant) is raised: read as "none saved", it would change a
            # document's details hash and its approval would silently go out of date.
            if not _missing_table(error):
                raise
            return []

    def latest_component_details(self, act_id: str) -> dict | None:
        history = self.component_detail_history(act_id)
        return history[0] if history else None

    def latest_component_details_all(self) -> dict[str, dict]:
        sub = (
            select(
                component_detail_revision.c.act_id,
                func.max(component_detail_revision.c.revision).label("rev"),
            )
            .group_by(component_detail_revision.c.act_id)
            .subquery()
        )
        query = select(component_detail_revision).join(
            sub,
            (component_detail_revision.c.act_id == sub.c.act_id)
            & (component_detail_revision.c.revision == sub.c.rev),
        )
        try:
            with self.engine.connect() as db:
                return {row.act_id: dict(row._mapping) for row in db.execute(query)}
        except (OperationalError, ProgrammingError) as error:
            if not _missing_table(error):  # as component_detail_history
                raise
            return {}

    def save_component_details(
        self,
        act_id: str,
        expected: int,
        author: str,
        *,
        component: dict,
        comment: str = "",
        label: str | None = None,
        task: str | None = None,
        db=None,
    ) -> int:
        """Write Level 2 component details revision expected+1; Conflict on concurrent edit."""

        def _write(conn) -> int:
            wait_for_signature(conn, act_id)
            current = (
                conn.execute(
                    select(func.max(component_detail_revision.c.revision)).where(
                        component_detail_revision.c.act_id == act_id
                    )
                ).scalar()
                or 0
            )
            if current != expected:
                raise Conflict(f"component details are at revision {current}, not {expected}")
            try:
                conn.execute(
                    insert(component_detail_revision).values(
                        act_id=act_id,
                        revision=expected + 1,
                        component=component,
                        comment=comment,
                        author=author,
                        label=label,
                        task=task,
                        created_at=db_now(conn),
                    )
                )
            except IntegrityError as error:
                raise Conflict(str(error)) from error
            self._audit(
                conn,
                author,
                "component_details_saved",
                act_id,
                None,
                {"revision": expected + 1, "keys": sorted(component.keys())},
            )
            return expected + 1

        if db is not None:
            return _write(db)
        with self.engine.begin() as conn:
            return _write(conn)

    # --- legal events, amendment instructions (workbench.editorial) and citations (workbench.citations) ---

    def _revisions(self, table, work: str | None) -> list[dict]:
        """Every revision, oldest first: of one work's items, or of all."""
        query = select(table).order_by(table.c.id)
        if work is not None:
            query = query.where(table.c.work == work)
        with self.engine.connect() as db:
            return [{**row._mapping, "created_at": _aware(row.created_at)} for row in db.execute(query)]

    def _save_revision(
        self, table, key: str, item: str, expected: int, author: str, action: str, also=None, **values
    ):
        """Write the item's revision expected+1; Conflict if someone else saved since the client loaded,
        or if the item belongs to another work."""
        with self.engine.begin() as db:
            held = db.execute(
                select(table.c.revision, table.c.work)
                .where(table.c[key] == item)
                .order_by(table.c.revision.desc())
                .limit(1)
            ).first()
            current = held.revision if held else 0
            if current != expected:
                raise Conflict(f"{item} is at revision {current}, not {expected}")
            if held and held.work != values["work"]:
                raise Conflict(f"{item} belongs to {held.work}")
            try:
                db.execute(
                    insert(table).values(
                        **{key: item}, revision=expected + 1, author=author, created_at=now(), **values
                    )
                )
            except IntegrityError as error:
                raise Conflict(str(error)) from error
            self._audit(
                db,
                author,
                action,
                values["act_id"],
                None,
                {key: item, "revision": expected + 1, "status": values["status"]},
            )
            if also is not None:
                also(db)
        return expected + 1

    def legal_event_revisions(self, work: str | None = None) -> list[dict]:
        return self._revisions(legal_event_revision, work)

    def status_revisions(self, work: str) -> list[dict]:
        """A work's status revisions, newest first."""
        t = work_status_revision
        query = select(t).where(t.c.work == work).order_by(t.c.revision.desc())
        with self.engine.connect() as db:
            return [{**row._mapping, "created_at": _aware(row.created_at)} for row in db.execute(query)]

    def latest_statuses(self, works) -> dict[str, dict]:
        """Each work's latest status revision and its latest checked one: {work: {"latest": …, "checked": …}}."""
        t = work_status_revision
        ids = list(dict.fromkeys(works))
        out: dict[str, dict] = {}
        with self.engine.connect() as db:
            for i in range(0, len(ids), 500):
                chunk = ids[i : i + 500]
                for row in db.execute(select(t).where(t.c.work.in_(chunk)).order_by(t.c.work, t.c.revision)):
                    entry = out.setdefault(row.work, {"latest": None, "checked": None})
                    item = {**row._mapping, "created_at": _aware(row.created_at)}
                    entry["latest"] = item
                    if row.status == "checked":
                        entry["checked"] = item
        return out

    def save_status(self, work: str, expected: int, author: str, **values) -> int:
        """Write the work's status revision expected+1; Conflict if someone saved since."""
        t = work_status_revision
        with self.engine.begin() as db:
            current = db.execute(select(func.max(t.c.revision)).where(t.c.work == work)).scalar() or 0
            if current != expected:
                raise Conflict(f"the status of {work} is at revision {current}, not {expected}")
            try:
                db.execute(
                    insert(t).values(
                        work=work, revision=expected + 1, author=author, created_at=now(), **values
                    )
                )
            except IntegrityError as error:
                raise Conflict(str(error)) from error
            self._audit(db, author, "status_saved", values["act_id"], None,
                        {"work": work, "revision": expected + 1, "status": values["status"],
                         "legal_status": values["legal_status"]})  # fmt: skip
        return expected + 1

    def warning_looks(self, act_id: str, db=None) -> dict[str, dict]:
        """The latest mark on each of the document's warnings, by the warning's key; read in the caller's
        transaction where one is given."""
        t = warning_look
        with nullcontext(db) if db is not None else self.engine.connect() as db:
            rows = db.execute(select(t).where(t.c.act_id == act_id).order_by(t.c.id))
            return {row.key: {**row._mapping, "created_at": _aware(row.created_at)} for row in rows}

    def lock_review(self, db, act_id: str) -> None:
        """Wait for, and hold until this transaction ends, the lock an approval of the document is signed under."""
        lock_review(db, act_id)

    def mark_warning(self, db, act_id: str, key: str, looked: bool, author: str, *, code: str,
                     page: int | None, message: str, reason: str | None = None) -> None:  # fmt: skip
        """Mark a warning looked at, or to be shown again, inside the caller's transaction."""
        db.execute(
            insert(warning_look).values(
                act_id=act_id, key=key, looked=looked, code=code, page=page, message=message, reason=reason,
                author=author, created_at=now(),
            )
        )  # fmt: skip
        self._audit(db, author, "warning_looked_at" if looked else "warning_shown_again", act_id, page,
                    {"code": code, "message": message[:500], **({"reason": reason} if reason else {})})  # fmt: skip

    def save_new_legal_events(self, items: list[dict], author: str, inclusions: list[dict] = ()) -> None:
        """New events (revision 1 each) and their first answers, all in one transaction: all are saved,
        or none."""
        with self.engine.begin() as db:
            for values in items:
                db.execute(
                    insert(legal_event_revision).values(revision=1, author=author, created_at=now(), **values)
                )
                self._audit(db, author, "legal_event_saved", values["act_id"], None,
                            {"event_id": values["event_id"], "revision": 1, "status": values["status"]})  # fmt: skip
            for values in inclusions:
                self._save_inclusion(db, author, values)

    def inclusion_decisions(self, event_ids=None) -> list[dict]:
        """Every revision, oldest first, of the "in this text?" decisions: of these events, or all."""
        t = inclusion_decision
        query = select(t).order_by(t.c.id)
        with self.engine.connect() as db:
            if event_ids is None:
                rows = db.execute(query).all()
            else:
                ids, rows = list(dict.fromkeys(event_ids)), []
                for i in range(0, len(ids), 500):
                    rows += db.execute(query.where(t.c.event_id.in_(ids[i : i + 500]))).all()
                rows.sort(key=lambda row: row.id)
            return [{**row._mapping, "created_at": _aware(row.created_at)} for row in rows]

    def save_inclusion(self, author: str, values: dict) -> int:
        """One document's next decision revision; Conflict if ``expected`` is given and stale."""
        with self.engine.begin() as db:
            return self._save_inclusion(db, author, values)

    def _save_inclusion(self, db, author: str, values: dict) -> int:
        """Inside the caller's transaction. A retry that would save what the latest revision already says
        saves nothing and returns that revision (idempotent)."""
        t = inclusion_decision
        values = dict(values)
        expected = values.pop("expected", None)
        key = (t.c.event_id == values["event_id"]) & (t.c.document_id == values["document_id"])
        held = db.execute(select(t).where(key).order_by(t.c.revision.desc()).limit(1)).mappings().first()
        current = held["revision"] if held else 0
        same = ("work", "text_sha256", "content_digest", "answer", "origin", "status")
        if held and held["author"] == author and all(held[k] == values.get(k) for k in same):
            return current
        if expected is not None and current != expected:
            raise Conflict(f"the answer for {values['document_id']} is at revision {current}, not {expected}")
        try:
            db.execute(insert(t).values(revision=current + 1, author=author, created_at=now(), **values))
        except IntegrityError as error:
            raise Conflict(str(error)) from error
        self._audit(db, author, "inclusion_saved", values["document_id"], None,
                    {"event_id": values["event_id"], "revision": current + 1, "answer": values["answer"],
                     "status": values["status"], "origin": values["origin"]})  # fmt: skip
        return current + 1

    def legal_events_touching(self, work: str) -> list[dict]:
        """Every revision, oldest first, of the events recorded on this work or changing it (recorded on
        the law that makes the change): a law's legal events and its "Changes" are one list."""
        t = legal_event_revision
        ids = select(t.c.event_id).where((t.c.work == work) | (t.c.affected_work == work)).distinct()
        query = select(t).where(t.c.event_id.in_(ids)).order_by(t.c.id)
        with self.engine.connect() as db:
            return [{**row._mapping, "created_at": _aware(row.created_at)} for row in db.execute(query)]

    def legal_events_concerning(self, work: str, event_ids=()) -> list[dict]:
        """``legal_events_touching``, with the changes to words this work put into another law, and the
        given events (those a match places in it)."""
        t = legal_event_revision
        put_in = t.c.event[("change", "put_in_by", "work")].as_string() == work
        ids = select(t.c.event_id).where(
            (t.c.work == work) | (t.c.affected_work == work) | put_in | t.c.event_id.in_(list(event_ids))
        )
        query = select(t).where(t.c.event_id.in_(ids.distinct())).order_by(t.c.id)
        with self.engine.connect() as db:
            return [{**row._mapping, "created_at": _aware(row.created_at)} for row in db.execute(query)]

    def law_link_revisions(self) -> list[dict]:
        """Every decision about a law named and not held, oldest first."""
        t = law_link_revision
        with self.engine.connect() as db:
            rows = db.execute(select(t).order_by(t.c.id)).all()
        return [{**row._mapping, "created_at": _aware(row.created_at)} for row in rows]

    def save_law_link(self, key: str, expected: int, author: str, **values) -> int:
        t = law_link_revision
        with self.engine.begin() as db:
            held = db.scalar(select(func.max(t.c.revision)).where(t.c.key == key)) or 0
            if held != expected:
                raise Conflict("Someone else decided about this law since you opened it: load it again")
            try:
                db.execute(
                    insert(t).values(
                        key=key, revision=expected + 1, author=author, created_at=now(), **values
                    )
                )
            except IntegrityError as error:
                raise Conflict(str(error)) from error
            self._audit(db, author, "law_link_saved", values.get("act_id"), None,
                        {"key": key, "revision": expected + 1, "action": values["action"],
                         "status": values["status"], "target": values.get("target")})  # fmt: skip
        return expected + 1

    def save_legal_event(
        self, event_id: str, expected: int, author: str, inclusion: dict | None = None, **values
    ) -> int:
        """The event's next revision and, given one, its answer for the document saved on: both or neither."""
        return self._save_revision(
            legal_event_revision, "event_id", event_id, expected, author, "legal_event_saved",
            also=(lambda db: self._save_inclusion(db, author, inclusion)) if inclusion else None, **values,
        )  # fmt: skip

    def instruction_revisions(self, work: str | None = None) -> list[dict]:
        return self._revisions(instruction_revision, work)

    def citation_revisions(self, work: str | None = None) -> list[dict]:
        return self._revisions(citation_revision, work)

    def proposition_revisions(self, work: str | None = None) -> list[dict]:
        return self._revisions(proposition_revision, work)

    def save_proposition(self, proposition_id: str, expected: int, author: str, **values) -> int:
        return self._save_revision(
            proposition_revision,
            "proposition_id",
            proposition_id,
            expected,
            author,
            "proposition_saved",
            **values,
        )

    def assessment_revisions(self, work: str | None = None) -> list[dict]:
        return self._revisions(assessment_revision, work)

    def save_assessment(self, assessment_id: str, expected: int, author: str, **values) -> int:
        return self._save_revision(
            assessment_revision,
            "assessment_id",
            assessment_id,
            expected,
            author,
            "assessment_saved",
            **values,
        )

    def finding_revisions(self, work: str | None = None) -> list[dict]:
        return self._revisions(finding_revision, work)

    def save_finding(self, finding_id: str, expected: int, author: str, **values) -> int:
        return self._save_revision(
            finding_revision, "finding_id", finding_id, expected, author, "finding_saved", **values
        )

    def dated_review_revisions(self, work: str | None = None) -> list[dict]:
        return self._revisions(dated_review_revision, work)

    def save_dated_review(self, review_id: str, expected: int, author: str, **values) -> int:
        return self._save_revision(
            dated_review_revision, "dated_review_id", review_id, expected, author, "dated_review_saved",
            **values,
        )  # fmt: skip

    def component_mapping_revisions(self, work: str | None = None) -> list[dict]:
        return self._revisions(component_mapping_revision, work)

    def save_component_mapping(self, mapping_id: str, expected: int, author: str, **values) -> int:
        return self._save_revision(
            component_mapping_revision, "mapping_id", mapping_id, expected, author,
            "component_mapping_saved", **values,
        )  # fmt: skip

    def coverage_revisions(self, work: str | None = None) -> list[dict]:
        return self._revisions(coverage_revision, work)

    def save_coverage(self, coverage_id: str, expected: int, author: str, **values) -> int:
        return self._save_revision(
            coverage_revision, "coverage_id", coverage_id, expected, author, "coverage_saved", **values
        )

    def save_citation(self, citation_id: str, expected: int, author: str, **values) -> int:
        return self._save_revision(
            citation_revision, "citation_id", citation_id, expected, author, "citation_saved", **values
        )

    def save_instruction(self, instruction_id: str, expected: int, author: str, **values) -> int:
        table, action = instruction_revision, "instruction_saved"
        return self._save_revision(
            table, "instruction_id", instruction_id, expected, author, action, **values
        )

    # --- approvals -----------------------------------------------------------------------------

    def structure_at(self, act_id: str, revision: int) -> dict | None:
        t = structure_revision
        with self.engine.connect() as db:
            row = (
                db.execute(select(t).where(t.c.act_id == act_id, t.c.revision == revision)).mappings().first()
            )
        return dict(row) if row else None

    def structures_for(self, ids):
        t = structure_revision
        latest = (
            select(t.c.act_id, func.max(t.c.revision).label("last"))
            .where(t.c.act_id.in_(ids))
            .group_by(t.c.act_id)
            .subquery()
        )
        with self.engine.connect() as db:
            return {
                r["act_id"]: dict(r)
                for r in db.execute(
                    select(t).join(latest, (latest.c.act_id == t.c.act_id) & (latest.c.last == t.c.revision))
                ).mappings()
            }

    def approvals(self, act_id: str) -> list[dict]:
        query = select(approval).where(approval.c.act_id == act_id).order_by(approval.c.revision.desc())
        with self.engine.connect() as db:
            return [dict(row._mapping) for row in db.execute(query)]

    def latest_approvals_for(self, act_ids) -> dict[str, list[dict]]:
        """Latest approval row (as a 1-element list) for each requested act_id in batched SQL queries."""
        ids = list(dict.fromkeys(act_ids))
        if not ids:
            return {}
        out: dict[str, list[dict]] = {}
        with self.engine.connect() as db:
            for i in range(0, len(ids), 500):
                chunk = ids[i : i + 500]
                latest = (
                    select(approval.c.act_id, func.max(approval.c.revision).label("revision"))
                    .where(approval.c.act_id.in_(chunk))
                    .group_by(approval.c.act_id)
                    .subquery()
                )
                query = select(approval).join(
                    latest,
                    (approval.c.act_id == latest.c.act_id) & (approval.c.revision == latest.c.revision),
                )
                for row in db.execute(query):
                    out[row.act_id] = [dict(row._mapping)]
        return out

    def prepare_signature(self, act_id, author, payload):
        key = secrets.token_hex(24)
        with self.engine.begin() as db:
            db.execute(
                structure_command.delete().where(structure_command.c.issued_at <= now() - timedelta(days=1))
            )
            db.execute(
                insert(structure_command).values(
                    id=key, author=author, act_id=act_id, issued_at=now(), digest=payload
                )
            )
        return key

    def signature_receipt(self, act_id, author, key, payload, db=None):
        if db is None:
            with self.engine.begin() as tx:
                lock_review(tx, act_id)
                return self.signature_receipt(act_id, author, key, payload, tx)
        t = structure_command
        issued = db.execute(
            select(t).where(t.c.act_id == act_id, t.c.author == author, t.c.id == key)
        ).first()
        if not issued or not command_current(issued.issued_at):
            raise Conflict("Expired comparison. Review the document again.")
        if issued.digest != payload:
            raise Conflict("The proposed decision changed. Compare again.")
        return db.scalar(
            select(approval.c.revision).where(
                approval.c.act_id == act_id, approval.c.author == author, approval.c.command_id == key
            )
        )

    def record_approval(
        self,
        act_id: str,
        expected: int,
        author: str,
        *,
        command_id=None,
        command_digest=None,
        compare=None,
        signing_session=None,
        work_key=None,
        manifest=None,
        **values,
    ) -> int:
        with self.engine.begin() as db:
            if work_key and db.dialect.name == "postgresql":
                db.execute(
                    text("SELECT pg_advisory_xact_lock(hashtextextended(:work, 1844))"), {"work": work_key}
                )
            lock_review(db, act_id)
            if signing_session is not None and (
                author != signing_session["email"] or not session_authorized(db, signing_session, "approver")
            ):
                raise Conflict("Your signing authority has changed. Sign in again.")
            if command_id:
                if self.signature_receipt(act_id, author, command_id, command_digest, db):
                    raise Conflict("Already recorded. Retry to refresh the current state.")
                if compare and not compare():
                    raise Conflict("Document or eligibility changed. Compare again.")
                values["command_id"] = command_id
            if values["decision"] == "approved":
                if structure_tasks(db, act_id):
                    raise Conflict("Resolve the outstanding structure review tasks before approval.")
                revision = (
                    db.scalar(
                        select(func.max(structure_revision.c.revision)).where(
                            structure_revision.c.act_id == act_id
                        )
                    )
                    or 0
                )
                if (values.get("structure_revision") or 0) != revision:
                    raise Conflict("Structure changed. Refresh the comparison.")
            current = (
                db.execute(select(func.max(approval.c.revision)).where(approval.c.act_id == act_id)).scalar()
                or 0
            )
            if current != expected:
                raise Conflict(f"approval is at revision {current}, not {expected}")
            if manifest is not None:
                values["source_manifest"] = manifest["digest"]
                if not db.scalar(
                    select(source_manifest.c.digest).where(source_manifest.c.digest == manifest["digest"])
                ):
                    db.execute(
                        insert(source_manifest).values(
                            digest=manifest["digest"], act_id=act_id, manifest=manifest, created_at=now()
                        )
                    )
            db.execute(
                insert(approval).values(
                    act_id=act_id, revision=expected + 1, author=author, created_at=now(), **values
                )
            )
            if values["decision"] == "revoked":
                from workbench.restrictions import queue

                queue(db, "approval_revoked", act_id, expected + 1)
            self._audit(
                db,
                author,
                f"act_{values['decision']}",
                act_id,
                None,
                {
                    "revision": expected + 1,
                    "content_sha256": values["content_sha256"],
                    "text_sha256": values.get("text_sha256"),
                },
            )
        return expected + 1

    # --- review audits (section 7.2) -----------------------------------------------------------

    def create_audit_draw(
        self,
        *,
        work_id: str,
        act_id: str,
        page: int,
        release_id: int,
        reviewer: str,
        reviewer_label: str,
        reviewer_revision: int,
        db=None,
    ) -> int:
        """Record a drawn page in review_audit."""

        def _write(conn) -> int:
            return int(
                conn.execute(
                    insert(review_audit).values(
                        work_id=work_id,
                        act_id=act_id,
                        page=page,
                        release_id=release_id,
                        reviewer=reviewer.strip().lower(),
                        reviewer_label=reviewer_label,
                        reviewer_revision=reviewer_revision,
                        drawn_at=db_now(conn),
                    )
                ).inserted_primary_key[0]
            )

        if db is not None:
            return _write(db)
        with self.engine.begin() as conn:
            return _write(conn)

    def save_audit_submission(
        self,
        audit_id: int,
        *,
        auditor: str,
        auditor_label: str,
        units: list[dict],
        resolutions: dict,
        status: str,
        paragraphs_changed: int | None = None,
        words_changed: int | None = None,
        other_changes: int | None = None,
        verdict: str | None = None,
        db=None,
    ) -> dict:
        """Store an auditor's page submission on review_audit without touching live page_revision."""
        auditor = auditor.strip().lower()

        def _write(conn) -> dict:
            row = conn.execute(select(review_audit).where(review_audit.c.id == audit_id)).first()
            if row is None:
                raise KeyError(f"No review_audit row {audit_id}")
            if row.audited_at is not None:
                raise Conflict(f"Audit {audit_id} was already submitted")
            if row.reviewer == auditor:
                raise ValueError("Auditor account must differ from reviewer account")
            conn.execute(
                update(review_audit)
                .where(review_audit.c.id == audit_id)
                .values(
                    auditor=auditor,
                    auditor_label=auditor_label,
                    auditor_units=units,
                    auditor_resolutions=resolutions,
                    auditor_status=status,
                    audited_at=db_now(conn),
                    paragraphs_changed=paragraphs_changed,
                    words_changed=words_changed,
                    other_changes=other_changes,
                    verdict=verdict,
                )
            )
            self._audit(
                conn,
                auditor,
                "audit_submitted",
                detail={
                    "audit_id": audit_id,
                    "work_id": row.work_id,
                    "act_id": row.act_id,
                    "page": row.page,
                    "label": auditor_label,
                    "verdict": verdict,
                },
            )
            updated = conn.execute(select(review_audit).where(review_audit.c.id == audit_id)).first()
            return dict(updated._mapping)

        if db is not None:
            return _write(db)
        with self.engine.begin() as conn:
            return _write(conn)

    def resolve_audit(
        self,
        audit_id: int,
        *,
        decision: str,
        decided_by: str,
        reading_sha256: str | None = None,
        comment: str = "",
    ) -> dict:
        """Record an owner's decision on an audited page. Only accepted_auditor writes a live
        page_revision (under the owner's account)."""
        if decision not in {"accepted_auditor", "kept_reviewer"}:
            raise ValueError("decision must be accepted_auditor or kept_reviewer")
        decided_by = decided_by.strip().lower()
        with self.engine.begin() as conn:
            row = conn.execute(select(review_audit).where(review_audit.c.id == audit_id)).first()
            if row is None:
                raise KeyError(f"No review_audit row {audit_id}")
            if row.audited_at is None:
                raise ValueError(f"Audit {audit_id} has not been submitted yet")
            if row.owner_decision is not None:
                raise Conflict(f"Audit {audit_id} has already been resolved")
            if decided_by in {(row.reviewer or "").lower(), (row.auditor or "").lower()}:
                # Nobody settles a difference over their own reading (KF-H1-07).
                raise Conflict(
                    "This account read the page itself, as its reviewer or its auditor: another person decides."
                )
            conn.execute(
                update(review_audit)
                .where(review_audit.c.id == audit_id)
                .values(
                    owner_decision=decision,
                    owner_decided_by=decided_by,
                    owner_decided_at=db_now(conn),
                )
            )
            new_revision = None
            if decision == "accepted_auditor":
                latest = conn.execute(
                    select(page_revision)
                    .where(page_revision.c.act_id == row.act_id, page_revision.c.page == row.page)
                    .order_by(page_revision.c.revision.desc())
                    .limit(1)
                ).first()
                expected = latest.revision if latest else 0
                if expected != int(row.reviewer_revision or 0):
                    # The auditor's text would go over an edit made after the audit was drawn.
                    raise Conflict(
                        f"Page {row.page} has been changed since this audit was drawn (it is at revision "
                        f"{expected}, the audit read revision {row.reviewer_revision}). Nothing was changed: "
                        "correct the page itself, or keep the reviewer's text."
                    )
                approved = conn.execute(
                    select(approval.c.decision)
                    .where(approval.c.act_id == row.act_id)
                    .order_by(approval.c.revision.desc())
                    .limit(1)
                ).scalar()
                if approved == "approved":
                    # Changing an approved document's text ends its approval, and its publication that night.
                    raise Conflict(
                        "This document has been approved since the audit was drawn. Nothing was changed: "
                        "correct the page itself if it must change, or keep the reviewer's text."
                    )
                sha = reading_sha256 or (latest.reading_sha256 if latest else "")
                new_revision = self.save_page(
                    row.act_id,
                    row.page,
                    expected,
                    decided_by,
                    reading_sha256=sha,
                    units=row.auditor_units or [],
                    status=row.auditor_status or "checked",
                    resolutions=row.auditor_resolutions or {},
                    comment=comment or f"Accepted audit #{audit_id}",
                    db=conn,
                )
            self._audit(
                conn,
                decided_by,
                "audit_resolved",
                detail={
                    "audit_id": audit_id,
                    "work_id": row.work_id,
                    "act_id": row.act_id,
                    "page": row.page,
                    "decision": decision,
                    "new_revision": new_revision,
                },
            )
            updated = conn.execute(select(review_audit).where(review_audit.c.id == audit_id)).first()
            return {**updated._mapping, "new_revision": new_revision}

    def list_audits(
        self,
        *,
        work_id: str | None = None,
        open_only: bool = False,
        verdict: str | None = None,
        unresolved_only: bool = False,
        limit: int = 200,
    ) -> list[dict]:
        """List review_audit rows matching the given filters."""
        query = select(review_audit).order_by(review_audit.c.id.desc()).limit(limit)
        if work_id is not None:
            query = query.where(review_audit.c.work_id == work_id)
        if open_only:
            query = query.where(review_audit.c.audited_at.is_(None))
        if verdict is not None:
            query = query.where(review_audit.c.verdict == verdict)
        if unresolved_only:
            query = query.where(review_audit.c.owner_decision.is_(None))
        with self.engine.connect() as db:
            return [dict(row._mapping) for row in db.execute(query)]


def canonical_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
