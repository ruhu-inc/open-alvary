"""Whether one text of a law includes a change: answered per edition, not per hash (S1 Q04.2; AR05,
D4-01, D4-02).

Two editions of one law can have byte-identical words, so a text's hash does not say which edition a
reviewer had open. An answer is therefore kept beside its event (workbench.store.inclusion_decision) for
one document, the edition the reviewer had open, together with the hash of the words they read and a
digest of the event's legal content as it then stood. It holds only while both are unchanged: an
edited date or scope, or new words, leaves it unknown until it is answered again. A spelling fix in a
citation or a note leaves it standing.

An answer is published once an account other than its author reviewed it, and only for the versions
publishing served for that document under its approval with the same words (operations.publish keeps
them in publication_status.publication_evidence). Nothing is borrowed from a twin edition, another
language or a batch copy: a copy made for another version is a suggestion until someone answers on that
version itself.
"""

import hashlib
import json

ANSWERS = ("yes", "no", "partly", "unknown")
ORIGINS = ("direct", "batch_copy")
STATUSES = ("proposed", "reviewed")

# The fields that decide whether a text includes the change. Evidence, notes, comments and how the
# amending law is cited are not among them.
LEGAL_FIELDS = (
    "type", "affected_work", "asserting_work", "scope", "locators", "date_from", "date_to", "precision",
    "conditions", "supersedes",
)  # fmt: skip
LEGAL_CHANGE_FIELDS = ("effect", "inserted", "insert_after")
# Only where a change has them, so an answer given before they existed still holds (2027-01-01).
LATER_CHANGE_FIELDS = ("affected_key", "affected_provision")


def legal_digest(event: dict) -> str:
    """A digest of the event's legal content: what an answer about it was given for."""
    change = event.get("change") or {}
    core = {
        **{k: event.get(k) for k in LEGAL_FIELDS},
        "change": {k: change.get(k) for k in LEGAL_CHANGE_FIELDS}
        | {k: change[k] for k in LATER_CHANGE_FIELDS if change.get(k)},
    }
    core = json.loads(json.dumps(core, sort_keys=True, default=str))
    return hashlib.sha256(json.dumps(core, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def latest(decisions: list[dict]) -> dict[tuple[str, str], dict]:
    """Each (event, document)'s latest decision revision."""
    out: dict[tuple[str, str], dict] = {}
    for row in decisions:
        key = (row["event_id"], row["document_id"])
        if key not in out or row["revision"] > out[key]["revision"]:
            out[key] = row
    return out


def holds(decision: dict | None, event: dict, text_sha256: str | None) -> bool:
    """Whether a decision still answers for this event's legal content and these words."""
    return bool(
        decision
        and decision["content_digest"] == legal_digest(event)
        and (text_sha256 is None or decision["text_sha256"] == text_sha256)
    )


def shown(decision: dict | None, event: dict, text_sha256: str) -> str:
    """The answer the editor shows for one document: its own direct answer while it holds, else unknown."""
    if not holds(decision, event, text_sha256) or decision["origin"] != "direct":
        return "unknown"
    return decision["answer"]


def reviewed(heads: dict[str, dict], decisions: list[dict]) -> dict[str, dict[str, tuple[str, str]]]:
    """For each reviewed event, each document's reviewed direct answer that still holds:
    {event_id: {document_id: (text_sha256, answer)}}. Unknown answers are left out."""
    out: dict[str, dict[str, tuple[str, str]]] = {}
    for (event_id, document_id), row in latest(decisions).items():
        head = heads.get(event_id)
        if head is None or row["status"] != "reviewed" or row["origin"] != "direct":
            continue
        if row["answer"] == "unknown" or not holds(row, head["event"], None):
            continue
        out.setdefault(event_id, {})[document_id] = (row["text_sha256"], row["answer"])
    return out


def by_version(
    answers: dict[str, dict[str, tuple[str, str]]],
    served: dict[str, set[str]],
    versions: dict[str, tuple[str, str]],
    affected: dict[str, str | None],
) -> dict[str, dict[str, str]]:
    """The published answers, by version: {event_id: {version_id: answer}}. ``served``: each document's
    versions as publishing served them under its approval; ``versions``: each version's (work, content
    hash); ``affected``: each event's affected work as published. A version gets an answer only when its
    document was answered, its words are the words answered for, and it is a text of the affected law.
    Two documents that answer differently for one version leave it unknown."""
    out: dict[str, dict[str, str]] = {}
    for event_id, by_document in answers.items():
        found: dict[str, set[str]] = {}
        for document_id, (text_sha256, answer) in by_document.items():
            for version_id in served.get(document_id, ()):
                work, content_hash = versions.get(version_id, (None, None))
                if content_hash == text_sha256 and work is not None and work == affected.get(event_id):
                    found.setdefault(version_id, set()).add(answer)
        agreed = {v: next(iter(a)) for v, a in sorted(found.items()) if len(a) == 1}
        if agreed:
            out[event_id] = agreed
    return out
