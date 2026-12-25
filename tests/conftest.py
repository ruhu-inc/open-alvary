import os
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

import pytest
from postgres_support import migrated_template
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from api.store import Store, metadata
from schema.models import Corpus, RightsRecord, SourceVersion, StructureNode

NOW = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.fixture(autouse=True)
def no_real_mail_or_operator_secrets(monkeypatch):
    """Tests never read the repository's .env (operator keys) and never hold a mail key, so no test
    can send real email; tests that check mail use a recording mailer."""
    monkeypatch.setattr("ingestion.settings.ENV_FILE", Path("/nonexistent/open-alvary-test.env"))
    monkeypatch.delenv("RESEND_API_KEY", raising=False)


@pytest.fixture(autouse=True)
def a_short_wait_for_the_publishing_turn(monkeypatch):
    """A test that leaves a publishing run going fails at its next start within seconds, not after the
    half hour a real start waits for the turn (operations.publish.RUN_WAIT_SECONDS)."""
    monkeypatch.setenv("PUBLISH_RUN_WAIT_SECONDS", "20")


@pytest.fixture
def catalogue():
    return Corpus.model_validate_json(Path("ingestion/catalogue/ng.json").read_text())


@pytest.fixture
def cleared(catalogue):
    corpus = catalogue.model_copy(deep=True)
    text = "Synthetic fixture — not legislation.\nSection 1. Test only."
    digest = sha256(text.encode()).hexdigest()
    source_id = corpus.sources[0].id
    version = SourceVersion(
        id="test-version",
        source_id=source_id,
        canonical_url="https://example.org/synthetic",
        retrieved_at=NOW,
        raw_hash=digest,
        content_hash=digest,
        canonical_text=text,
        parser="fixture",
        verification_status="verified",
        content_verifier="test-content-reviewer",
        content_verified_at=NOW,
    )
    corpus.versions.append(version)
    corpus.structure.append(
        StructureNode(
            id="test-node",
            source_id=source_id,
            version_id=version.id,
            kind="section",
            locator="section/1",
            order=0,
            start_byte=0,
            end_byte=len(text.encode()),
            source_hash=digest,
        )
    )
    corpus.rights[0] = RightsRecord(
        id=corpus.rights[0].id,
        source_id=source_id,
        status="OPEN",
        rights_holder="Synthetic test author",
        licence="TEST-ONLY-NOT-A-LEGAL-LICENCE",
        redistribution_allowed="yes",
        commercial_reuse_allowed="yes",
        derivatives_allowed="yes",
        attribution_required=True,
        attribution_text="Synthetic test author",
        privacy_status="cleared",
        reviewer="test-rights-reviewer",
        reviewed_at=NOW,
        evidence=["https://example.org/test-permission"],
        legal_note="Synthetic fixture only",
        database_rights_notes="Synthetic fixture only",
        approved_content_hashes=[digest],
        approved_versions=[version.id],  # granted by name, as a publishing run grants (S1 Slice 2)
        metadata_public=True,
        metadata_basis="Synthetic test metadata",
    )
    return Corpus.model_validate(corpus.model_dump())


@pytest.fixture
def store():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    metadata.create_all(engine)
    yield Store(engine)
    engine.dispose()


@pytest.fixture(scope="session")
def pg_template():
    with migrated_template() as result:
        yield result


def pytest_addoption(parser):
    parser.addoption("--run-postgres", action="store_true", help="Explicit PostgreSQL acceptance (default)")
    parser.addoption(
        "--fast", action="store_true", help="Explicitly skip PostgreSQL; not acceptance evidence"
    )
    parser.addoption(
        "--fresh-postgres", action="store_true", help="Migrate each disposable database from scratch"
    )


def pytest_collection_modifyitems(config, items):
    if config.getoption("--fast") and (
        config.getoption("--run-postgres") or config.getoption("--fresh-postgres")
    ):
        raise pytest.UsageError("--fast cannot be combined with PostgreSQL acceptance options")
    if config.getoption("--fast"):
        for item in items:
            if "postgres" in item.keywords:
                item.add_marker(
                    pytest.mark.skip(reason="Explicit --fast run; PostgreSQL acceptance excluded")
                )


def pytest_collection_finish(session):
    if (
        not session.config.getoption("--fast")
        and not session.config.option.collectonly
        and any("postgres" in item.keywords for item in session.items)
        and not os.getenv("TEST_DATABASE_URL")
    ):
        raise pytest.UsageError(
            "Full acceptance requires TEST_DATABASE_URL; --fast explicitly excludes PostgreSQL"
        )
