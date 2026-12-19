"""Reproducible selection checks for reviewed files and physical publication retries."""

from collections import defaultdict
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from random import Random
from types import SimpleNamespace

from test_publish import Collection, approved_text
from test_publish import both_decisions as both_decisions
from test_publish import decisions as decisions

from operations import publish


def test_ten_thousand_review_histories():
    at = datetime(2025, 1, 1, tzinfo=UTC)
    base = approved_text()
    for seed in range(10000):
        rng = Random(seed)
        documents = defaultdict(list)
        copies = defaultdict(list)
        # A corpus of independent editions, with dated and undated positions,
        # tied approvals, multiple languages and a choice of scans of one reading.
        for i in range(rng.randint(1, 8)):
            role = rng.choice([None, None, "annex", "opinion"])
            doc = replace(
                base,
                document_id=f"d{i}",
                language=rng.choice(["en", "en ", "fr"]),
                approved_at=at + timedelta(days=rng.randint(0, 3)),
                component_role=role,
                component_key="a" if role else None,
                component_title=rng.choice(["A", "B"]) if role else None,
                component_pages=str(i + 1),
                provenance={"sha256": str(rng.randrange(3))},
            )
            documents[doc.place].append(doc)
        for i in range(rng.randint(0, 20)):
            place = rng.choice(list(documents))
            previous = copies[place]
            previous.append(
                SimpleNamespace(
                    id=f"v{i}",
                    prior_version_id=previous[-1].id if previous and rng.randrange(2) else None,
                    raw_hash=str(rng.randrange(4)),
                    retrieved_at=at + timedelta(days=rng.randrange(4)),
                    effective_from=at.date() + timedelta(days=rng.randrange(2)),
                    content_verified_at=at,
                )
            )
        for place, group in documents.items():
            older = copies[place]
            replaced = {v.prior_version_id for v in older}
            heads = [v for v in older if v.id not in replaced]
            expected = max(heads, key=lambda v: (v.effective_from, v.retrieved_at, v.id), default=None)
            # Latest approval per file, then the latest reading across files.
            latest = {}
            for item in sorted(group, key=lambda item: (item.approved_at, item.document_id)):
                latest[item.provenance["sha256"]] = item
            winner = max(latest.values(), key=lambda item: (item.approved_at, item.document_id))
            incumbent = latest.get(expected.raw_hash) if expected else None
            selected = (
                incumbent if incumbent and incumbent.component_title == winner.component_title else winner
            )
            rng.shuffle(older)
            rng.shuffle(group)
            for versions, items in [(older, group), (older[::-1], group[::-1])]:
                opened = publish._served(versions)
                assert opened is expected, seed
                assert publish._file_to_publish(items, opened) is selected, seed


def test_repeat_publication_is_physically_stable(store, both_decisions, tmp_path):
    collection = Collection(tmp_path)
    for language in ("en", "fr"):
        collection.add("document-" + language, "rw-law", language, words="Trial " + language)
    collection.run(store)
    collection.approve("document-en", "Changed reading.")
    collection.run(store)

    def physical():
        corpus = store.load()
        return {
            name: sorted((row.id, row.model_dump_json()) for row in getattr(corpus, name))
            for name in ("versions", "structure", "sources", "rights")
        }

    before = physical()
    assert len(before["versions"]) == 3 and before["structure"]
    for attempt in range(100):
        collection.docs = dict(reversed(collection.docs.items()))
        result = collection.run(store)
        assert not any(result["take_downs"]["rw"].values()), attempt
        assert physical() == before, attempt


def test_seeded_publisher_runs_with_retry(store, both_decisions, tmp_path):
    """Exercise publish.run, its review log, physical rows and the public projection.

    Reproduce a failure with OA_HISTORY_START and OA_HISTORY_COUNT=1. The
    10,000-case campaign can be split into disjoint ranges on separate workers.
    No external database, files, credentials or production corpus are used.
    """
    import os

    from sqlalchemy import select
    from test_publication_continuity import History
    from test_publish import edit

    from api.store import tables
    from rights.policy import public_corpus
    from workbench.store import publication_run, publication_status

    assert store.engine.dialect.name == "sqlite" and not store.engine.url.database
    review = History(tmp_path)
    start = int(os.getenv("OA_HISTORY_START", "0"))
    count = int(os.getenv("OA_HISTORY_COUNT", "8"))
    assert 0 <= start < start + count <= 10_000

    def physical():
        with store.engine.connect() as db:
            return {
                name: db.execute(select(table).order_by(table.c.id)).all() for name, table in tables.items()
            }

    for seed in range(start, start + count):
        if seed != start:
            # Only the test fixture's private in-memory store and temporary log.
            with store.engine.begin() as db:
                for table in reversed(list(tables.values())):
                    db.execute(table.delete())
            with review.engine.begin() as db:
                for table in (publication_status, publication_run):
                    db.execute(table.delete())
            review.docs.clear()
            review.asked.clear()
        review.clock = datetime.now(UTC) - timedelta(hours=2)
        rng = Random(seed)
        total = rng.randint(1, 8)
        expected = {}
        for i in range(total):
            key = f"d{i}"
            raw = f"{i + 1:064x}"
            lang = "fr" if i == 1 else "en"
            kwargs = {"role": "annex"} if i >= 2 else {}
            review.add(key, "rw-law", lang, words=f"Printed text {i}.", raw=raw, **kwargs)
            expected[key] = (lang, raw)
        review.run(store)
        assert sorted((v.language, v.raw_hash) for v in public_corpus(store.load()).versions) == sorted(
            expected.values()
        ), seed
        replaced = {}
        for key in list(expected):
            # Keep a main text in the language of every surviving annex.
            action = rng.choice(["wait", "change", "same", "deny", "unchanged"])
            if action == "wait":
                edit(review, key, "Unapproved draft.")
            elif action == "change":
                replaced[expected[key][1]] = f"Replacement {key}."
                review.reapprove(key, replaced[expected[key][1]])
            elif action == "same":
                review.decide(key, "revoked")
                review.reapprove(key)
            elif action == "deny" and (key != "d0" or total < 3):
                review.decide(key, "revoked")
                del expected[key]
        keys = list(review.docs)
        rng.shuffle(keys)
        review.docs = {key: review.docs[key] for key in keys}
        review.run(store)
        visible = public_corpus(store.load()).versions
        assert sorted({(v.language, v.raw_hash) for v in visible}) == sorted(expected.values()), seed
        assert all("Unapproved draft" not in v.canonical_text for v in visible), seed
        for raw, phrase in replaced.items():
            assert any(v.raw_hash == raw and phrase in v.canonical_text for v in visible), seed
        before = physical()
        review.docs = dict(reversed(review.docs.items()))
        review.run(store)
        assert before == physical(), seed
