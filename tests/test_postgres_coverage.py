"""/coverage counted by the database (migration 0045) gives what reading every record through the rights
policy gives, whatever a record's rights or versions say, at any time of asking; it reads no payload, and a
withdrawal or an expiry takes effect on the next answer (F01)."""

import random
from datetime import datetime, timedelta
from hashlib import sha256

import pytest
from alembic import command
from alembic.config import Config
from conftest import NOW
from sqlalchemy import event, text
from test_postgres import pg_engine as pg_engine

from api.catalogue import LegacyCatalogue
from api.reach import country
from api.repositories import LegacyRepository
from api.store import Store
from rights.policy import decide
from schema.models import RightsRecord, SourceVersion

pytestmark = pytest.mark.postgres

ASKED = NOW + timedelta(days=10)
EARLIER, LATER = ASKED - timedelta(days=5), ASKED + timedelta(days=5)
# One change each to a record that may otherwise be read: everything decide asks of its rights.
RIGHTS_CHANGES = [
    {},
    *({"status": status} for status in ("LINK_ONLY", "RESTRICTED", "RIGHTS_UNDER_REVIEW")),
    {"status": "OPEN_WITH_CONDITIONS"},
    {"status": "OPEN_WITH_CONDITIONS", "conditions": ["Attribute the ministry"]},
    {
        "status": "OPEN_WITH_CONDITIONS",
        "conditions": ["Attribute the ministry"],
        "conditions_satisfied": True,
    },
    {"redistribution_allowed": "conditional"},
    {"redistribution_allowed": "conditional", "conditions": ["Attribute"], "conditions_satisfied": True},
    {"redistribution_allowed": "conditional", "conditions_satisfied": True},
    {"conditions": ["Attribute the ministry"]},
    {"conditions": ["Attribute the ministry"], "conditions_satisfied": True},
    {"conditions_satisfied": True},
    *({"redistribution_allowed": value} for value in ("no", "unknown")),
    *({"commercial_reuse_allowed": value} for value in ("no", "conditional", "unknown")),
    *({"derivatives_allowed": value} for value in ("no", "conditional", "unknown")),
    *(
        {name: None}
        for name in ("reviewer", "licence", "rights_holder", "legal_note", "database_rights_notes")
    ),
    *({name: ""} for name in ("licence", "rights_holder", "legal_note", "database_rights_notes")),
    {"reviewed_at": None},
    {"reviewed_at": LATER},
    {"reviewed_at": ASKED},
    {"reviewed_at": datetime.fromisoformat("2026-01-05T09:30:00+01:00")},
    {"evidence": []},
    {"evidence": ["https://example.org/a", "https://example.org/b"]},
    {"expires_at": EARLIER},
    {"expires_at": ASKED},
    {"expires_at": LATER},
    *({"privacy_status": value} for value in ("pending", "redacted", "blocked")),
    {"attribution_required": None},
    {"attribution_required": False, "attribution_text": None},
    {"attribution_required": True, "attribution_text": None},
    {"attribution_required": True, "attribution_text": ""},
    {"metadata_public": False},
    {"metadata_basis": None},
]
# And to its version.
VERSION_CHANGES = [
    {"verification_status": "pending"},
    {"verification_status": "rejected"},
    {"content_verifier": None},
    {"content_verified_at": None},
    {"content_verified_at": LATER},
    {"content_verified_at": ASKED},
    {"content_verified_at": datetime.fromisoformat("2026-01-05T09:30:00-05:00")},
]


def version_of(source_id: str, words: str, **changes) -> SourceVersion:
    digest = sha256(words.encode()).hexdigest()
    return SourceVersion(
        **{
            "id": f"v-{digest[:12]}",
            "source_id": source_id,
            "canonical_url": "https://example.org/text",
            "retrieved_at": NOW,
            "raw_hash": digest,
            "content_hash": digest,
            "canonical_text": words,
            "parser": "fixture",
            "verification_status": "verified",
            "content_verifier": "content-reviewer",
            "content_verified_at": NOW,
            **changes,
        }
    )


def add_record(corpus, template, rights_changes=(), version_changes=(), approve=True, extra_texts=0):
    """A record that may be read, but for the changes given."""
    index = len(corpus.sources)
    source = template.model_copy(update={"id": f"record-{index}"})
    words = f"Text of record {index}.\n"
    versions = [version_of(source.id, words, **dict(version_changes))]
    versions += [version_of(source.id, f"{words}Edition {n}.\n") for n in range(extra_texts)]
    rights = RightsRecord.model_validate(
        {
            **corpus.rights[0].model_dump(mode="json"),
            "id": f"rights-{source.id}",
            "source_id": source.id,
            "approved_content_hashes": [v.content_hash for v in versions] if approve else [],
            # Published, so granted by name as a run grants (S1 Slice 2 Phase D).
            "approved_versions": sorted(v.id for v in versions) if approve else [],
            **dict(rights_changes),
        }
    )
    corpus.sources.append(source)
    corpus.rights.append(rights)
    corpus.versions.extend(versions)
    return source, rights, versions


def counted(engine, now=ASKED):
    """What the database counts and what reading each record through the policy gives, side by side."""
    with engine.begin() as conn:
        repository = LegacyRepository(conn)
        service = LegacyCatalogue(repository)
        service.now = now
        assert repository._gated()
        view = service.coverage()
        gated_counts = repository.public_counts()
        repository._has_gates = False
        read = service.coverage()
        assert repository.public_counts() == gated_counts
        assert list(repository.public_counts()) == list(gated_counts)  # in the same order too
    assert view == read
    return view


def expected(corpus, now=ASKED):
    """And decide's answer on the corpus as written, so the walk above is checked as well."""
    rights = {r.source_id: r for r in corpus.rights}
    public = [s for s in corpus.sources if decide(rights[s.id], now=now).metadata]
    readable = [v for v in corpus.versions if decide(rights[v.source_id], v, now=now).full_text]
    return len(public), len({v.source_id for v in readable}), len(readable)


def numbers(view):
    return view.catalogued_sources, view.open_full_text_sources, view.published_versions


@pytest.fixture
def corpus(cleared):
    corpus = cleared.model_copy(deep=True)
    corpus.structure, corpus.citations, corpus.amendments = [], [], []
    return corpus


def test_the_database_counts_what_the_policy_allows_for_each_thing_it_asks(corpus, pg_engine):
    template = corpus.sources[0]
    for changes in RIGHTS_CHANGES:
        add_record(corpus, template, changes.items())
    for changes in VERSION_CHANGES:
        add_record(corpus, template, (), changes.items())
    add_record(corpus, template, approve=False)
    add_record(corpus, template, extra_texts=2)
    _, rights, versions = add_record(corpus, template, extra_texts=1)
    rights.approved_content_hashes.remove(versions[1].content_hash)  # one of its two approved
    Store(pg_engine).save(corpus)
    for now in (ASKED, EARLIER, LATER, NOW, NOW - timedelta(days=1)):
        assert numbers(counted(pg_engine, now)) == expected(corpus, now), now
    catalogued, open_sources, published = expected(corpus)
    assert open_sources < catalogued and published > open_sources  # the fixture does tell them apart


def test_the_same_when_several_things_are_wrong_at_once(corpus, pg_engine):
    template = corpus.sources[0]
    rng = random.Random(45)
    for _ in range(120):
        rights_changes = [i for c in rng.sample(RIGHTS_CHANGES, rng.randint(0, 3)) for i in c.items()]
        version_changes = [i for c in rng.sample(VERSION_CHANGES, rng.randint(0, 1)) for i in c.items()]
        add_record(corpus, template, rights_changes, version_changes, extra_texts=rng.randint(0, 2))
    Store(pg_engine).save(corpus)
    assert numbers(counted(pg_engine)) == expected(corpus)


@pytest.mark.parametrize(
    ("table", "field"),
    [
        ("sources", "id"),
        ("sources", "jurisdiction_id"),
        ("sources", "authority_id"),
        ("sources", "language"),
        ("rights", "id"),
        ("rights", "source_id"),
        ("versions", "id"),
        ("versions", "source_id"),
        ("versions", "language"),
    ],
)
def test_a_payload_that_disagrees_with_its_row_is_refused_and_the_counts_stand(
    corpus, pg_engine, table, field
):
    """Before migration 0077 coverage left such a row out; now the database refuses to store it."""
    from sqlalchemy.exc import IntegrityError

    source, _, _ = add_record(corpus, corpus.sources[0], extra_texts=1)
    Store(pg_engine).save(corpus)
    where = {"sources": "id", "rights": "source_id", "versions": "source_id"}[table]
    with pytest.raises(IntegrityError, match=f"{table}_keys_match_payload"), pg_engine.begin() as conn:
        conn.execute(
            text(
                f"UPDATE {table} SET payload = (payload::jsonb || jsonb_build_object('{field}', 'other'))::json"
                f" WHERE {where} = :source"
            ),
            {"source": source.id},
        )
    assert numbers(counted(pg_engine)) == expected(corpus)


def test_coverage_reads_no_payload_and_keeps_nothing(corpus, pg_engine):
    add_record(corpus, corpus.sources[0], extra_texts=1)
    Store(pg_engine).save(corpus)
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(pg_engine, "before_cursor_execute", capture)
    try:
        with pg_engine.begin() as conn:
            service = LegacyCatalogue(LegacyRepository(conn))
            service.now = ASKED
            first = service.coverage()
    finally:
        event.remove(pg_engine, "before_cursor_execute", capture)
    assert numbers(first) == expected(corpus)
    assert statements and not any("payload" in statement for statement in statements)


def test_withdrawing_a_record_or_its_review_expiring_takes_effect_on_the_next_answer(corpus, pg_engine):
    _, rights, _ = add_record(corpus, corpus.sources[0], (("expires_at", LATER),))
    store = Store(pg_engine)
    store.save(corpus)
    catalogued, open_sources, published = expected(corpus)
    assert numbers(counted(pg_engine)) == (catalogued, open_sources, published)
    # The review ran out; nothing was written.
    assert numbers(counted(pg_engine, LATER)) == (catalogued, open_sources - 1, published - 1)
    rights.metadata_public = False
    store.save(corpus)
    assert numbers(counted(pg_engine)) == (catalogued - 1, open_sources - 1, published - 1)


def test_the_sitemaps_walk_names_the_same_records_by_the_gates_a_file_at_a_time(corpus, pg_engine):
    template = corpus.sources[0]
    for changes in RIGHTS_CHANGES:
        add_record(corpus, template, changes.items())
    Store(pg_engine).save(corpus)
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    with pg_engine.begin() as conn:
        repository = LegacyRepository(conn)
        assert repository._gated()
        event.listen(pg_engine, "before_cursor_execute", capture)
        try:
            walked = repository.public_source_ids(1000)
            in_files = [
                source_id
                for start in range(0, len(walked) + 7, 7)
                for source_id in repository.public_source_ids(7, offset=start)
            ]
        finally:
            event.remove(pg_engine, "before_cursor_execute", capture)
        repository._has_gates = False
        assert repository.public_source_ids(1000) == walked
    assert in_files == walked
    assert set(walked) == {r.source_id for r in corpus.rights if decide(r).metadata}
    assert statements and not any("payload" in statement for statement in statements)


def add_jurisdictions(corpus):
    """A sub-national part of Nigeria, another country and a regional body, which belongs to no country."""
    for identifier, name in (("ng-la", "Lagos"), ("rw", "Rwanda"), ("aa-ecowas", "ECOWAS")):
        corpus.jurisdictions.append(
            corpus.jurisdictions[0].model_copy(update={"id": identifier, "name": name})
        )
    return ("ng", "ng-la", "rw", "aa-ecowas")


def countries_by_policy(corpus, now=ASKED) -> list[dict]:
    names = {j.id: j.name for j in corpus.jurisdictions}
    rights = {r.source_id: r for r in corpus.rights}
    readable = {v.source_id for v in corpus.versions if decide(rights[v.source_id], v, now=now).full_text}
    found = {}
    for source in corpus.sources:
        code = country(source.jurisdiction_id)
        if code is None or not decide(rights[source.id], now=now).metadata:
            continue
        entry = found.setdefault(code, {"id": code, "name": names[code], "sources": 0, "full_text": 0})
        entry["sources"] += 1
        entry["full_text"] += source.id in readable
    return sorted(found.values(), key=lambda c: c["name"])


def countries_side_by_side(engine, now=ASKED) -> list[dict]:
    with engine.begin() as conn:
        repository = LegacyRepository(conn)
        service = LegacyCatalogue(repository)
        service.now = now
        assert repository._gated()
        counted_ = service.countries()
        repository._has_gates = False
        assert service.countries() == counted_
    return counted_


def test_countries_are_what_the_policy_allows_with_each_part_under_its_country(corpus, pg_engine):
    places = add_jurisdictions(corpus)
    template = corpus.sources[0]
    changes = [*RIGHTS_CHANGES, *([{}] * 12)]
    for index, change in enumerate(changes):
        place = template.model_copy(update={"jurisdiction_id": places[index % len(places)]})
        add_record(corpus, place, change.items(), extra_texts=index % 3)
    for index, change in enumerate(VERSION_CHANGES):
        place = template.model_copy(update={"jurisdiction_id": places[index % len(places)]})
        add_record(corpus, place, (), change.items())
    only_catalogued = template.model_copy(update={"jurisdiction_id": "rw"})
    add_record(corpus, only_catalogued, approve=False)
    Store(pg_engine).save(corpus)
    for now in (ASKED, EARLIER, LATER, NOW - timedelta(days=1)):
        assert countries_side_by_side(pg_engine, now) == countries_by_policy(corpus, now), now
    found = {entry["id"]: entry for entry in countries_side_by_side(pg_engine)}
    assert set(found) == {"ng", "rw"}  # Lagos under Nigeria; a regional body is no country
    lagos = [s.id for s in corpus.sources if s.jurisdiction_id == "ng-la"]
    assert lagos and found["ng"]["sources"] > len(lagos)
    assert found["ng"]["full_text"] < found["ng"]["sources"]  # the fixture does tell them apart


def test_a_country_with_several_texts_on_a_record_counts_the_record_once(corpus, pg_engine):
    add_record(corpus, corpus.sources[0], extra_texts=3)
    Store(pg_engine).save(corpus)
    [nigeria] = countries_side_by_side(pg_engine)
    assert nigeria["full_text"] == 2  # the fixture's own record and this one, of its four texts


def test_countries_read_no_records_payload(corpus, pg_engine):
    add_record(corpus, corpus.sources[0], extra_texts=1)
    Store(pg_engine).save(corpus)
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(pg_engine, "before_cursor_execute", capture)
    try:
        with pg_engine.begin() as conn:
            service = LegacyCatalogue(LegacyRepository(conn))
            service.now = ASKED
            assert service.countries()
    finally:
        event.remove(pg_engine, "before_cursor_execute", capture)
    assert statements
    for statement in statements:
        for table in ("sources", "rights", "versions"):
            assert f"{table}.payload" not in statement


def test_the_answers_are_the_same_without_the_gates_and_after_they_return(corpus, pg_engine):
    add_record(corpus, corpus.sources[0], extra_texts=1)
    Store(pg_engine).save(corpus)
    before = numbers(counted(pg_engine))
    config = Config("alembic.ini")
    with pg_engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0044")
    with pg_engine.begin() as conn:
        repository = LegacyRepository(conn)
        assert not repository._gated()
        service = LegacyCatalogue(repository)
        service.now = ASKED
        assert numbers(service.coverage()) == before
    with pg_engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "head")
    assert numbers(counted(pg_engine)) == before
