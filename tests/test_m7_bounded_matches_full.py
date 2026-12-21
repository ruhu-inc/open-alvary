"""S2 M7 step 3 (AR20, C2-T20): a bounded routine run ends exactly where a full reconciliation would.

Each seed builds one random catalogue twice, each with its own catalogue and review database, and applies
the same random history to both: new texts, revocations, approvals given again, edits that wait, documents
added, gone or merged, links, reviewed relations (both directions, to works published later or abroad), an operator's privacy block or withdrawal, an expired rights review. One
side runs as the publish job does (bounded where the plan allows), the other with ``full=True``. After
every run both must hold the same public records and texts, the same catalogue rows (IDs and times
aside), the same standing for every document and the same outcome, a refusal included.

More seeds: OA_M7_START and OA_M7_COUNT (the gate runs 0-2000).
"""

import os
from datetime import UTC, datetime, timedelta
from random import Random

import pytest
from test_publish import (
    EVIDENCE,
    TEXT_DECISION,
    Collection,
    decided,
    edit,
    named_judgment,
    public_records,
    public_texts,
    rwanda_law,
)
from test_publish import both_decisions as both_decisions  # noqa: F401
from test_publish import decisions as decisions  # noqa: F401

from operations import publish
from schema.models import Amendment
from schema.record import Identity, Place, Reference, Relation

START = int(os.getenv("OA_M7_START", "0"))
COUNT = int(os.getenv("OA_M7_COUNT", "12"))


def _fresh():
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool

    from api.store import Store, metadata

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    metadata.create_all(engine)
    return Store(engine)


def catalogue_rows(store):
    """What the catalogue holds, without what differs between two runs of the same history: generated
    version IDs and the times things were done."""
    corpus = store.load()
    hashes = {v.id: (v.source_id, v.language, v.content_hash) for v in corpus.versions}
    drop = {"retrieved_at", "reviewed_at", "content_verified_at", "approved_at", "expires_at"}

    def plain(model, *extra):
        return {k: v for k, v in model.model_dump(mode="json").items() if k not in drop | set(extra)}

    return {
        "sources": sorted((s.id, str(sorted(plain(s).items()))) for s in corpus.sources),
        "rights": sorted(
            (
                r.source_id,
                str(sorted(plain(r, "approved_versions", "id").items())),
                str(sorted(hashes[v] for v in r.approved_versions if v in hashes)),
            )
            for r in corpus.rights
        ),  # fmt: skip
        "versions": sorted(
            (v.source_id, v.language, v.content_hash, v.verification_status, v.component_role or "")
            for v in corpus.versions
        ),
        "nodes": len(corpus.structure),
        "links": sorted((a.id, a.verified, str(a.evidence_url)) for a in corpus.amendments),
        "citations": sorted((c.id, c.value) for c in corpus.citations),
    }


def standing(collection):
    return {
        doc: (row["work"], row["details"], row["text"], row["reason"])
        for doc, row in collection.statuses().items()
    }


def outcome(collection, store, **options):
    try:
        summary = collection.run(store, **options)
    except publish.Refused as refused:
        return ("refused", str(refused)), None
    return ("ok",), summary


class Pair:
    """A fixed history on two catalogues, the job's run and a full reconciliation, compared after each run
    (test_m7_bounded_findings)."""

    def __init__(self, tmp_path):
        self.sides = []
        for name in ("bounded", "full"):
            (tmp_path / name).mkdir()
            self.sides.append((Collection(tmp_path / name), _fresh()))
        self.summary = None

    def each(self, change):
        for collection, store in self.sides:
            change(collection, store)

    def run(self, step):
        (bounded, bstore), (full, fstore) = self.sides
        ours, self.summary = outcome(bounded, bstore)
        theirs, _ = outcome(full, fstore, full=True)
        assert ours == theirs, step
        assert public_records(bstore) == public_records(fstore), step
        assert public_texts(bstore) == public_texts(fstore), step
        assert catalogue_rows(bstore) == catalogue_rows(fstore), step
        assert standing(bounded) == standing(full), step
        return ours

    def last_scope(self):
        return (self.summary or {}).get("scope")

    def links(self) -> set[str]:
        return {a.id for a in self.sides[0][1].load().amendments if a.verified}

    def status(self, work):
        return next(s for s in self.sides[0][1].load().sources if s.id == work).legal_status_detail

    def expired(self, work):
        now = datetime.now(UTC)
        return [
            bool(r.expires_at and r.expires_at <= now)
            for _c, store in self.sides
            for r in store.load().rights
            if r.source_id == work
        ]


class Twin:
    """One history on two catalogues: the job's run and a full reconciliation."""

    def __init__(self, tmp_path, rng):
        self.sides = []
        for name in ("bounded", "full"):
            (tmp_path / name).mkdir()
            self.sides.append((Collection(tmp_path / name), _fresh()))
        works = rng.randint(3, 8)
        for n in range(works):
            for collection, _store in self.sides:
                collection.add(f"rw-doc-{n}", f"rw-law-{n}", words=f"Law {n}.", raw=f"{n % 10}" * 64)
        for n in rng.sample(range(works), k=min(2, works)):
            for collection, _store in self.sides:
                collection.add(
                    f"rw-annex-{n}", f"rw-law-{n}", words=f"Annex {n}.", raw="a" * 64, role="annex"
                )
        self.case = rng.random() < 0.5  # a judgment naming a party, who may come to be withheld
        self.kenya = rng.random() < 0.4  # a second country, with its own decisions
        if self.kenya:
            publish.decide("ke", "Ada Reviewer", 12, [], "", "")
            publish.decide_text("ke", "Ada Reviewer", 12, EVIDENCE, **TEXT_DECISION)
            kenya = rwanda_law(
                place=Place(code="ke", name="Kenya", level="national"),
                identity=Identity(
                    family="legislation", type="law", work_uri="/akn/ke/act/2026/9", title="Act"
                ),
            )
        for collection, _store in self.sides:
            if self.case:
                collection.add(
                    "rw-case", "rw-case", words="A judgment.", raw="c" * 64, record=named_judgment()
                )
            if self.kenya:
                for n in range(2):
                    collection.add(f"ke-{n}", f"ke-law-{n}", words=f"Kenyan law {n}.", raw="d" * 64,
                                   jurisdiction="ke", record=kenya)  # fmt: skip
        self.works = works
        self.added = 0

    def each(self, change):
        for collection, store in self.sides:
            change(collection, store)

    def run(self, seed, step):
        (bounded, bstore), (full, fstore) = self.sides
        ours, summary = outcome(bounded, bstore)
        theirs, _ = outcome(full, fstore, full=True)
        where = (seed, step)
        assert ours == theirs, where
        assert public_records(bstore) == public_records(fstore), where
        assert public_texts(bstore) == public_texts(fstore), where
        assert catalogue_rows(bstore) == catalogue_rows(fstore), where
        assert standing(bounded) == standing(full), where
        return ours == ("ok",), bool(summary and summary.get("scope", {}).get("bounded"))


def change_once(twin, rng):
    docs = sorted(twin.sides[0][0].docs)
    doc = rng.choice(docs)
    kind = rng.choice(
        [
            "text",
            "text",
            "revoke",
            "approve_again",
            "edit",
            "add",
            "gone",
            "merge",
            "link",
            "operator",
            "expire",
            "withhold",
            "french",
            "status",
            "held",
            "rename",
            "relate",
            "relate",
            "unstatus",
        ]
    )
    stamp = datetime.now(UTC)

    if kind == "text":
        words = f"Changed {rng.randrange(1000)}."
        twin.each(lambda c, s: c.approve(doc, words))
    elif kind == "revoke":

        def revoke(c, s):
            sha = c.docs[doc]["bound"].text_sha256
            c.docs[doc]["decision"] = "revoked"
            decided(c, doc, ("approved", sha, 0), ("revoked", sha, 1))

        twin.each(revoke)
    elif kind == "approve_again":

        def again(c, s):  # an edit undone, or a revocation taken back: the approval covers it again
            c.docs[doc]["built"] = c.docs[doc]["bound"]
            c.docs[doc]["decision"] = "approved"
            c.docs[doc]["approved"] = True
            c.docs[doc].pop("approvals", None)

        twin.each(again)
    elif kind == "edit":
        twin.each(lambda c, s: edit(c, doc, "An unapproved draft."))
    elif kind == "add":
        twin.added += 1
        n = twin.added
        twin.each(lambda c, s: c.add(f"rw-new-{n}", f"rw-new-{n}", words=f"New {n}.", raw="b" * 64))
    elif kind == "gone" and len(docs) > 1:
        twin.each(lambda c, s: c.docs.pop(doc, None))
    elif kind == "merge" and len(docs) > 1:
        kept = rng.choice([d for d in docs if d != doc])

        def merge(c, s):
            c.docs.pop(doc, None)
            c.docs[kept]["merged_ids"] = [*c.docs[kept].get("merged_ids", []), doc]

        twin.each(merge)
    elif kind == "link":
        a, b = rng.sample(range(twin.works), k=2) if twin.works > 1 else (0, 0)

        def link(c, s):
            corpus = s.load()
            ids = {x.id for x in corpus.sources}
            known = {x.id for x in corpus.amendments}
            if a != b and {f"rw-law-{a}", f"rw-law-{b}"} <= ids and f"amendment-{a}-{b}" not in known:
                corpus.amendments.append(Amendment(
                    id=f"amendment-{a}-{b}", source_id=f"rw-law-{a}", target_source_id=f"rw-law-{b}",
                    kind="amends", effective_date="2024-01-01", evidence_url="https://example.org/a",
                    verified=True,
                ))  # fmt: skip
                s.save(corpus)

        twin.each(link)
    elif kind == "withhold" and "rw-case" in docs:
        withheld = rng.random() < 0.7

        def withhold(c, s):
            c.docs["rw-case"].update(
                anonymisation="partial" if withheld else "none", record=named_judgment(withheld)
            )

        twin.each(withhold)
    elif kind == "french":
        twin.added += 1
        n, work = twin.added, f"rw-law-{rng.randrange(twin.works)}"
        twin.each(lambda c, s: c.add(f"rw-fr-{n}", work, "fr", words=f"Loi {n}.", raw="e" * 64))
    elif kind == "status":
        checked = {
            "legal_status": rng.choice(["in_force", "repealed"]), "as_of": "2026-12-01",
            "note": rng.choice([None, "Checked against the gazette."]), "evidence_url": None,
            "created_at": stamp,
        }  # fmt: skip
        twin.each(lambda c, s: c.docs[doc].update(status=checked))
    elif kind == "unstatus":
        twin.each(lambda c, s: c.docs[doc].pop("status", None))
    elif kind == "relate":  # a reviewed relation, to a work published, later published, or abroad
        targets = [f"rw-law-{n}" for n in range(twin.works)] + [
            f"rw-new-{twin.added + 1}",
            "ke-law-0",
            "rw-case",
        ]
        target = rng.choice(targets)
        relation = Relation(
            kind=rng.choice(["cites", "amends", "amended_by", "domesticated_by", "repealed_by"]),
            target=Reference(citation=target, work_uri=target),
        )

        def relate(c, s):
            record = c.docs[doc]["record"] or rwanda_law()
            c.docs[doc]["record"] = record.model_copy(update={"relations": (relation,)})

        twin.each(relate)
    elif kind == "held":
        hold = None if rng.random() < 0.4 else {"note": "Awaiting the official copy."}
        twin.each(lambda c, s: c.docs[doc].update(text_held=hold))
    elif kind == "rename":  # the reviewer's name as the review database gives it

        def rename(c, s):
            c.names = lambda emails: {email.lower(): "Ada B. Reviewer" for email in emails}

        twin.each(rename)
    elif kind in ("operator", "expire"):
        work = f"rw-law-{rng.randrange(twin.works)}"
        how = rng.choice(["blocked", "withdrawn"])

        def operator(c, s):
            corpus = s.load()
            record = next((r for r in corpus.rights if r.source_id == work), None)
            if record is None:
                return
            if kind == "expire":
                update = {"reviewed_at": stamp - timedelta(days=400), "expires_at": stamp - timedelta(days=1)}
            elif how == "blocked":
                update = {"privacy_status": "blocked"}
            else:
                update = {"privacy_status": "blocked", "metadata_public": False}
            corpus.rights = [r.model_copy(update=update) if r is record else r for r in corpus.rights]
            s.save(corpus)

        twin.each(operator)


@pytest.mark.parametrize("seed", range(START, START + COUNT))
def test_a_bounded_run_ends_where_a_full_reconciliation_would(both_decisions, tmp_path, seed):  # noqa: F811
    rng = Random(seed)
    twin = Twin(tmp_path, rng)
    twin.run(seed, "first")
    for step in range(5):
        for _ in range(rng.choice([0, 1, 1, 2, 3])):
            change_once(twin, rng)
        twin.run(seed, step)
    # Nothing new after a run that succeeded: the job's run is bounded, and both sides stay as they are.
    ok, _ = twin.run(seed, "settle")
    if ok:
        assert twin.run(seed, "again") == (True, True), seed
