"""S1 Slice 2 prerequisite tests (POL-T21, AR21): a grant names a version, never a bare hash. Not product code.

Passing tests are regression guards for what holds today. Strict-xfail tests state what Slice 2 must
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

SLICE2 = pytest.mark.xfail(strict=True, reason="S1 Slice 2: grants still name content hashes (POL-T21, AR21)")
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
    assert decide(granted("rw-law"), version("ver_a"), now=NOW).full_text
    assert not decide(granted("rw-law"), version("ver_b", work="rw-other"), now=NOW).full_text


@SLICE2
def test_revoking_the_main_text_while_its_annex_with_the_same_words_is_approved_keeps_the_annex(
    both_decisions,  # noqa: F811
    store,
    tmp_path,
):
    """POL-T21, reverse order of tests/test_publish.py's annex case: a permitted version stays when its twin
    with identical bytes is refused. Today the revocation is kept by hash, so the approved annex comes down
    with the main text (fails closed, but a sibling's refusal transfers)."""
    collection = Collection(tmp_path)
    collection.add("rw-law", "rw-law", raw="7" * 64)
    collection.add("rw-annex", "rw-law", raw="8" * 64, role="annex")
    collection.run(store)
    assert public_components(store) == [("en", "annex"), ("en", "main")]
    sha = collection.docs["rw-law"]["bound"].text_sha256
    assert sha == collection.docs["rw-annex"]["bound"].text_sha256  # the same words
    collection.docs["rw-law"]["decision"] = "revoked"
    decided(collection, "rw-law", ("approved", sha, 0), ("revoked", sha, 1))
    collection.run(store)
    assert public_components(store) == [("en", "annex")]


@SLICE2
def test_a_bare_hash_is_not_a_grant():
    """AR21, POL-T21: "An approval list of hashes cannot confer permission." A record that grants only a
    hash serves no version, whichever version carries those bytes; a grant must name the version."""
    record = granted()
    for vid, more in (("ver_main", {}), ("ver_annex", {"component_role": "annex", "component_key": "a1"})):
        assert not decide(record, version(vid, **more), now=NOW).full_text, vid


@SLICE2
def test_a_full_text_grant_is_not_a_grant_to_quote():
    """AR21: "A grant to quote is distinct from full-text." The decision must say what operation it
    permits; today it has only metadata and full text."""
    from rights.policy import Decision

    assert "quote" in Decision.model_fields
