"""S1 Slice 2 prerequisite tests (POL-T21, AR21): a grant names a version, never a bare hash. Not product code.

Passing tests are regression guards for what holds today: twin versions with identical bytes are
already refused one by one (operations.publish marks the refused version rejected), so no refusal or
grant transfers between them. Strict-xfail tests state what Slice 2 must
change and fail loudly once it does; their marker then comes off. Slice 2 may change how a grant is
stored; it must not change the outcome each test asserts.
"""

from datetime import UTC, datetime, timedelta
from hashlib import sha256

import pytest
from test_publish import Collection, decided, public_components
from test_publish import both_decisions as both_decisions  # noqa: F401
from test_publish import decisions as decisions  # noqa: F401

from rights.policy import decide
from schema.models import Permission, RightsRecord, RightsStatus, SourceVersion

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
WORDS = "The Fund shall lend."
SHA = sha256(WORDS.encode()).hexdigest()


def version(vid, work="rw-law", **more):
    return SourceVersion(
        id=vid, source_id=work, canonical_url="https://example.org/law.pdf", retrieved_at=NOW, raw_hash=SHA,
        content_hash=SHA, canonical_text=WORDS, parser="fixture",
        verification_status="verified", content_verifier="reviewer", content_verified_at=NOW, **more,
    )  # fmt: skip


def granted(work="rw-law", hashes=(SHA,), **more):
    return RightsRecord(
        id=f"rights-{work}", source_id=work, status=RightsStatus.OPEN, rights_holder="Republic",
        licence="Public domain", redistribution_allowed=Permission.YES, commercial_reuse_allowed=Permission.YES,
        derivatives_allowed=Permission.YES, attribution_required=False, database_rights_notes="None claimed.",
        privacy_status="cleared", reviewer="Ada", reviewed_at=NOW - timedelta(days=1),
        expires_at=NOW + timedelta(days=300), evidence=["https://example.org/basis"], legal_note="Official text.",
        approved_content_hashes=list(hashes), metadata_public=True, metadata_basis="Catalogue entry.", **more,
    )  # fmt: skip


def test_a_grant_on_one_work_never_covers_a_sibling_work_with_the_same_words():
    """POL-T21: no sibling grant transfers (a grant is the work's own)."""
    record = granted("rw-law", approved_versions=["ver_a", "ver_b"])
    assert decide(record, version("ver_a"), now=NOW).full_text
    assert not decide(record, version("ver_b", work="rw-other"), now=NOW).full_text


@pytest.mark.parametrize("revoked", ["rw-law-en", "rw-law-fr"])
def test_revoking_one_language_keeps_its_twin_with_the_same_words(
    both_decisions,  # noqa: F811
    store,
    tmp_path,
    revoked,
):
    """POL-T21, both orders: a permitted version stays when its twin with identical bytes is refused; the
    refused one alone stops being served (operations.publish marks that version rejected)."""
    collection = Collection(tmp_path)
    collection.add("rw-law-en", "rw-law", "en", raw="7" * 64)
    collection.add("rw-law-fr", "rw-law", "fr", raw="8" * 64)
    collection.run(store)
    assert public_components(store) == [("en", "main"), ("fr", "main")]
    sha = collection.docs[revoked]["bound"].text_sha256
    assert {d["bound"].text_sha256 for d in collection.docs.values()} == {sha}  # the same words
    collection.docs[revoked]["decision"] = "revoked"
    decided(collection, revoked, ("approved", sha, 0), ("revoked", sha, 1))
    collection.run(store)
    assert public_components(store) == [("fr" if revoked.endswith("en") else "en", "main")]


def test_an_annex_comes_down_with_its_main_law_even_with_the_same_words(
    both_decisions,  # noqa: F811
    store,
    tmp_path,
):
    """By design, not a transfer: the main law's revoked approval takes the record down, and an annex is
    never public without its record."""
    collection = Collection(tmp_path)
    collection.add("rw-law", "rw-law", raw="7" * 64)
    collection.add("rw-annex", "rw-law", raw="8" * 64, role="annex")
    collection.run(store)
    sha = collection.docs["rw-law"]["bound"].text_sha256
    collection.docs["rw-law"]["decision"] = "revoked"
    decided(collection, "rw-law", ("approved", sha, 0), ("revoked", sha, 1))
    collection.run(store)
    assert public_components(store) == []
    assert collection.statuses()["rw-annex"]["details"] == "taken_down"


def test_a_bare_hash_is_not_a_grant():
    """AR21, POL-T21: "An approval list of hashes cannot confer permission." A record that grants only a
    hash serves no version, whichever version carries those bytes; a grant must name the version."""
    record = granted()
    for vid, more in (("ver_main", {}), ("ver_annex", {"component_role": "annex", "component_key": "a1"})):
        assert not decide(record, version(vid, **more), now=NOW).full_text, vid


@pytest.mark.xfail(
    strict=True,
    reason="Phase C option A deferred by the owner (20 Dec 2026): no record grants quoting apart from full "
    "text yet; stored quotes are bound to their exact version instead (option B)",
)
def test_a_full_text_grant_is_not_a_grant_to_quote():
    """AR21: "A grant to quote is distinct from full-text." The decision must say what operation it
    permits; today it has only metadata and full text."""
    from rights.policy import Decision

    assert "quote" in Decision.model_fields


# --- Phase A: a record names the versions it grants ------------------------------------------------------


def rights_of(store, work="rw-law"):
    return next(r for r in store.load().rights if r.source_id == work)


def test_a_record_that_names_its_versions_serves_no_other_version_with_the_same_words():
    """AR21: once named, a version needs its own entry; the hash alone no longer grants it."""
    record = granted(approved_versions=["ver_main"])
    assert decide(record, version("ver_main"), now=NOW).full_text
    refused = decide(record, version("ver_other", component_role="annex", component_key="a1"), now=NOW)
    assert not refused.full_text and "This exact version has not been approved" in refused.reasons


def test_publishing_names_exactly_the_versions_it_served_and_a_second_run_writes_nothing(
    both_decisions,  # noqa: F811
    store,
    tmp_path,
):
    collection = Collection(tmp_path)
    collection.add("rw-law-en", "rw-law", "en", raw="7" * 64)
    collection.add("rw-law-fr", "rw-law", "fr", words="Le Fonds prête.", raw="8" * 64)
    collection.run(store)
    versions = sorted(v.id for v in store.load().versions if v.source_id == "rw-law")
    assert rights_of(store).approved_versions == versions
    before = store.load().model_dump(mode="json")
    collection.run(store)
    assert store.load().model_dump(mode="json") == before


def test_a_record_granted_by_hash_before_names_what_it_served_and_opens_nothing_new(
    both_decisions,  # noqa: F811
    store,
    tmp_path,
):
    """Phase D: a record stored with hashes only serves nothing (fail closed); migration 0076 names what it
    served beforehand. If one is ever met, the next run names what its hashes served, and no more."""
    from rights.policy import public_corpus, served_by_hash

    collection = Collection(tmp_path)
    collection.add("rw-law-en", "rw-law", "en", raw="7" * 64)
    collection.run(store)
    served = sorted(v.id for v in public_corpus(store.load()).versions)
    corpus = store.load()
    record = next(r for r in corpus.rights if r.source_id == "rw-law")
    record.approved_versions = []  # as stored before versions were named
    assert served_by_hash(record, corpus.versions) == served
    store.save(corpus)
    assert public_corpus(store.load()).versions == []
    collection.run(store)
    assert sorted(v.id for v in public_corpus(store.load()).versions) == served
    assert rights_of(store).approved_versions == served


def test_revoking_one_language_takes_only_its_version_out_of_the_grant(
    both_decisions,  # noqa: F811
    store,
    tmp_path,
):
    collection = Collection(tmp_path)
    collection.add("rw-law-en", "rw-law", "en", raw="7" * 64)
    collection.add("rw-law-fr", "rw-law", "fr", words="Le Fonds prête.", raw="8" * 64)
    collection.run(store)
    french = next(v.id for v in store.load().versions if v.language == "fr")
    english = next(v.id for v in store.load().versions if v.language == "en")
    sha = collection.docs["rw-law-fr"]["bound"].text_sha256
    collection.docs["rw-law-fr"]["decision"] = "revoked"
    decided(collection, "rw-law-fr", ("approved", sha, 0), ("revoked", sha, 1))
    collection.run(store)
    assert (
        rights_of(store).approved_versions == [english] and french not in rights_of(store).approved_versions
    )
    assert public_components(store) == [("en", "main")]


def test_when_the_last_named_version_leaves_no_hash_is_left_to_grant_anything(
    both_decisions,  # noqa: F811
    store,
    tmp_path,
):
    """Two languages with identical words, revoked one after the other: each leaves the grant on its own
    (its hash stays for its twin), and once none is left the hash goes too, so an empty list never falls
    back to granting by hash."""
    collection = Collection(tmp_path)
    collection.add("rw-law-en", "rw-law", "en", raw="7" * 64)
    collection.add("rw-law-fr", "rw-law", "fr", raw="8" * 64)
    collection.run(store)
    sha = collection.docs["rw-law-en"]["bound"].text_sha256
    for n, doc in enumerate(("rw-law-en", "rw-law-fr"), 1):
        collection.docs[doc]["decision"] = "revoked"
        decided(collection, doc, ("approved", sha, 0), ("revoked", sha, 1))
        collection.run(store)
        record = rights_of(store)
        assert len(record.approved_versions) == 2 - n
        assert record.approved_content_hashes == ([sha] if n == 1 else [])


def test_the_grant_by_version_is_never_told():
    from rights.policy import told_rights
    from schema.public import RightsViewRecord

    record = granted(approved_versions=["ver_main"])
    assert "approved_versions" not in told_rights(record)
    view = RightsViewRecord.model_validate(record.model_dump(mode="json"))
    assert view.approved_versions == ("ver_main",) and "approved_versions" not in view.model_dump(mode="json")


def test_a_replaced_version_leaves_the_grant_though_its_twin_keeps_the_words(
    both_decisions,  # noqa: F811
    store,
    tmp_path,
    monkeypatch,
):
    """AG-S1S2A-02: a text no approval binds any more (here replaced) stops being served by its own name,
    even where a twin keeps the same words public; the twin keeps its grant and the hash."""
    from operations import publish

    collection = Collection(tmp_path)
    collection.add("rw-law-en", "rw-law", "en", raw="7" * 64)
    collection.add("rw-law-fr", "rw-law", "fr", raw="8" * 64)
    collection.run(store)
    corpus = store.load()
    english, french = (next(v for v in corpus.versions if v.language == x) for x in ("en", "fr"))
    gone = publish.Unbound(english.id, "rw-law", "en", english.content_hash, "replaced")
    monkeypatch.setattr(publish, "unbound_texts", lambda corpus, texts: [gone])
    report = publish.take_down_texts(corpus, publish.Texts())
    record = next(r for r in corpus.rights if r.source_id == "rw-law")
    assert record.approved_versions == [french.id] and record.approved_content_hashes == [french.content_hash]
    assert report["superseded"] == [english.id]
    assert not decide(record, english).full_text and decide(record, french).full_text
