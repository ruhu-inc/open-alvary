"""A public version must stand on its own publication, across retries and shared content."""

import hashlib
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from test_postgres import migrate
from test_postgres import pg_engine as pg_engine
from test_publish import (
    Collection,
    approved_text,
    decided,
    edit,
    named_judgment,
    public_records,
    public_texts,
)
from test_publish import (
    both_decisions as both_decisions,
)
from test_publish import (
    decisions as decisions,
)

from api.main import create_app
from api.store import Store
from api.v1 import create_v1_app
from operations import publish
from rights.policy import public_corpus
from workbench.store import metadata, publication_run, publication_status

W = "rw-law"
D = "rw-case"


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)])
def pair(request, tmp_path, both_decisions):
    c = Collection(tmp_path)
    c.legal_event_revisions = lambda: []
    if request.param == "postgres":
        engine = request.getfixturevalue("pg_engine")
        migrate(engine)
        # This fixture shares the catalogue connection with the review log. Include the
        # register read by a real run, even when no document has a publication yet.
        register = [t for t in metadata.tables.values() if t.name.startswith(("series_", "occurrence_"))]
        metadata.create_all(engine, tables=[publication_run, publication_status, *register])
        c.engine = engine
        s = Store(engine)
    else:
        s = request.getfixturevalue("store")
    return c, s


@pytest.mark.parametrize("tie", [True, False])
def test_revocation_survives_blocked_reapproval(pair, tmp_path, tie):
    c, s = pair
    c.add(D, D, record=named_judgment(), unconfirmed=True)
    c.run(s)
    doc = c.docs[D]
    sha = doc["bound"].text_sha256
    doc["record"] = named_judgment(title="New v Example Services Limited")
    decided(c, D, ("approved", sha, 0), ("revoked", sha, 0 if tie else 1), ("approved", sha, 2))
    for rev, decision in enumerate(reversed(doc["approvals"]), 1):
        decision["revision"] = rev
    f = tmp_path / "rw-catalogue.json"
    before = f.read_bytes()
    f.unlink()
    c.run(s)
    assert D not in public_records(s)
    f.write_bytes(before)
    edit(c, D)
    c.run(s)
    assert D not in public_records(s)


@pytest.mark.parametrize("blocked", [True, False])
def test_unpublished_unmask_does_not_release_status(pair, tmp_path, blocked):
    c, s = pair
    c.add(D, D, record=named_judgment(True, title="A.B. v Example Services Limited"), anonymisation="partial")
    c.run(s)
    doc = c.docs[D]
    doc.update(record=named_judgment(), anonymisation="none", unconfirmed=True, approved_at=datetime.now(UTC))
    if blocked:
        f = tmp_path / "rw-catalogue.json"
        before = f.read_bytes()
        f.unlink()
        c.run(s)
        f.write_bytes(before)
    edit(c, D)
    doc.update(
        status={
            "legal_status": "decided",
            "as_of": "2026-12-01",
            "note": "Ada Bello",
            "evidence_url": "https://example.org/ada-bello",
        }
    )
    for _ in range(2):
        c.run(s)
        [source] = public_corpus(s.load()).sources
        assert source.title.startswith("A.B.") and not source.status_note and not source.status_evidence
    if c.engine.dialect.name == "postgresql":
        for response in [
            TestClient(create_v1_app(s, tmp_path, lambda: [])).get("/sources/" + D),
            TestClient(create_app(store=s)).get("/changes"),
        ]:
            assert response.status_code == 200
            assert "Ada Bello" not in response.text and "ada-bello" not in response.text


@pytest.mark.parametrize("variant", ["other", "held", "new"])
def test_shared_bytes_do_not_rescue_french_version(pair, tmp_path, variant):
    c, s = pair
    c.add("rw-en", W)
    c.add("rw-fr", W, "fr", raw="9" * 64)
    if variant != "new":
        c.add("rw-other", W, "fr", raw="8" * 64, words="Other words.")
    c.run(s)
    initial = s.load()
    v = next(v for v in initial.versions if v.language == "fr" and "lend" in v.canonical_text)
    node = next(n for n in initial.structure if n.version_id == v.id and n.locator == "sec_1")
    if c.engine.dialect.name == "postgresql":
        client = TestClient(create_v1_app(s, tmp_path, lambda: []))
        routes = ["/versions/" + v.id + "/text", "/anchors/" + quote(node.id, safe="")]
        search = "/search/text?q=lend&language=fr"
        assert all(client.get(u).status_code == 200 for u in routes)
        assert v.id in client.get(search).text
    edit(c, "rw-en")
    doc = c.docs["rw-fr"]
    sha = doc["bound"].text_sha256
    if variant == "held":
        doc["text_held"] = {"note": "held"}
    elif variant == "new":
        t = doc["approved_at"]
        c.approve("rw-fr", "Replacement.")
        doc["approved_at"] = t
        decided(
            c, "rw-fr", ("approved", sha, 0), ("revoked", sha, 1), ("approved", doc["bound"].text_sha256, 2)
        )
    else:
        doc["decision"] = "revoked"
        decided(c, "rw-fr", ("approved", sha, 0), ("revoked", sha, 1))
    for _ in range(2):
        c.run(s)
        live = public_corpus(s.load()).versions
        assert v.id not in {item.id for item in live}
        assert sorted(item.language for item in live) == ["en", "fr"]
        if c.engine.dialect.name == "postgresql":
            assert all(client.get(u).status_code == 404 for u in routes)
            assert v.id not in client.get(search).text
            events = TestClient(create_app(store=s)).get("/changes").json()["events"]
            assert [e["event_type"] for e in events if v.id in str(e)] == ["withdrawal"]


@pytest.mark.parametrize("move", [True, False])
def test_sibling_bytes_do_not_prove_replacement(pair, tmp_path, move):
    c, s = pair
    c.add("rw-en", W)
    if not move:
        c.add("rw-fr", W, "fr", raw="9" * 64, words="Replacement.")
    c.run(s)
    if move:
        edit(c, "rw-en")
        c.docs["rw-en"]["language"] = "fr"
    else:
        c.approve("rw-en", "Replacement.")
        path = tmp_path / "rw-text.json"
        before = path.read_bytes()
        path.unlink()
    c.run(s)
    assert (W, "en") in public_texts(s)
    if move:
        c.docs["rw-en"]["approved"] = True
    else:
        path.write_bytes(before)
    for _ in range(2):
        c.run(s)
        assert public_texts(s) == ([(W, "fr")] if move else [(W, "en"), (W, "fr")])
        assert c.statuses()["rw-en"]["text"] == "public"


def test_mass_gate_counts_distinct_works(pair):
    c, s = pair
    c.add("rw-en", W)
    c.add("rw-fr", W, "fr", raw="9" * 64)
    c.add("rw-other", "rw-other")
    c.run(s)
    del c.docs["rw-fr"]
    for doc in ["rw-en", "rw-other"]:
        edit(c, doc)
        c.docs[doc]["status"] = {"legal_status": "repealed", "as_of": "2026-12-01"}
    with pytest.raises(publish.Refused):
        c.run(s)
    assert all(x.legal_status == "current" for x in public_corpus(s.load()).sources)


def forget_evidence(c):
    """The rows as they were before publication evidence was kept."""
    with c.engine.begin() as db:
        db.execute(publication_status.update().values(approved_at=None, publication_evidence=None))


def test_a_row_from_before_evidence_takes_its_current_approval_at_the_first_run(pair):
    c, s = pair
    c.add(W, W)
    c.add("x", "rw-x", raw="1" * 64, words="Another law.")
    c.run(s)
    kept = {doc: row["publication_evidence"] for doc, row in c.statuses().items()}
    forget_evidence(c)
    assert "publication_evidence_missing" not in c.run(s)
    assert {doc: row["publication_evidence"] for doc, row in c.statuses().items()} == kept
    assert "publication_evidence_missing" not in c.run(s)
    edit(c, W)
    for _ in range(2):
        c.run(s)
        assert W in public_records(s) and (W, "en") in public_texts(s)


def test_a_row_from_before_evidence_that_was_edited_waits_alone_and_stops_nothing_else(pair):
    c, s = pair
    c.add(W, W)
    c.add("x", "rw-x", raw="1" * 64, words="Another law.")
    c.run(s)
    forget_evidence(c)
    edit(c, W)
    c.add("new", "rw-new", raw="2" * 64, words="A law approved since.")
    for _ in range(2):
        report = c.run(s)
        assert report["publication_evidence_missing"] == [W]
        assert W in public_records(s) and (W, "en") in public_texts(s)
        row = c.statuses()[W]
        assert row["publication_evidence"] is None and row["text"] == "public"
        assert "approve it again" in row["reason"]
        assert c.statuses()["x"]["publication_evidence"]["record"]
        assert "rw-new" in public_records(s) and ("rw-new", "en") in public_texts(s)
    c.docs[W]["decision"] = "revoked"
    c.run(s)
    assert W not in public_records(s) and (W, "en") not in public_texts(s)
    assert "rw-x" in public_records(s)


def test_a_row_from_before_evidence_is_confirmed_by_approving_it_again(pair):
    c, s = pair
    c.add(W, W)
    c.run(s)
    forget_evidence(c)
    edit(c, W)
    c.run(s)
    assert c.statuses()[W]["publication_evidence"] is None
    c.docs[W].update(approved=True, bound=c.docs[W]["built"], approved_at=datetime.now(UTC))
    c.run(s)
    evidence = c.statuses()[W]["publication_evidence"]
    assert evidence["record"] and evidence["versions"]
    assert W in public_records(s) and public_texts(s) == [(W, "en")]


@pytest.mark.parametrize("change", ["tie", "mismatch", "mask"])
def test_ordered_decisions_since_real_publication(pair, change):
    c, s = pair
    c.add(W, W)
    original = c.state
    first = original(c.act(W))["head"] | {"revision": 1}
    history = [first]

    def state(*args, **kwargs):
        return original(*args, **kwargs) | {"head": history[0], "approvals": history}

    c.state = state
    c.run(s)
    evidence = c.statuses()[W]["publication_evidence"]
    assert evidence["record"]["revision"] == 1
    assert [v["revision"] for v in evidence["versions"].values()] == [1]
    edit(c, W)
    if change == "mismatch":
        history[0] = first | {"structure_sha256": "2" * 64}
        with pytest.raises(publish.Refused, match="history"):
            c.run(s, allow_take_downs=99)
        assert c.statuses()[W]["publication_evidence"] == evidence
        assert W in public_records(s)
        return
    intermediate = (
        {"decision": "revoked"} if change == "tie" else {"materials": {"withheld_wording": "4" * 64}}
    )
    history[:0] = [first | {"revision": 3}, first | {"revision": 2} | intermediate]
    for _ in range(2):
        c.run(s)
        assert W not in public_records(s) and not public_texts(s)


def test_same_mask_survives_a_pending_unmask(pair):
    c, s = pair
    c.add(D, D, record=named_judgment(True, title="A.B. v Example Services Limited"), anonymisation="partial")
    c.run(s)
    first = c.state(c.act(D))["head"]
    c.docs[D].update(
        approved_at=datetime.now(UTC),
        anonymisation="none",
        approvals=[first | {"created_at": datetime.now(UTC)}, first],
    )
    edit(c, D)
    for _ in range(2):
        c.run(s)
        assert D in public_records(s) and not public_texts(s)


@pytest.mark.parametrize("command", ["records", "texts"])
@pytest.mark.parametrize("missing", [True, False])
def test_standalone_enforces_privacy(pair, tmp_path, monkeypatch, command, missing):
    c, s = pair
    c.add(D, D, record=named_judgment(), unconfirmed=True)
    c.run(s)
    assert D in public_records(s)
    c.docs[D].update(
        approved_at=datetime.now(UTC),
        unconfirmed=False,
        record=named_judgment(True, title="A.B. v Example Services Limited"),
    )
    edit(c, D)
    if missing:
        (tmp_path / "rw-catalogue.json").unlink()
    monkeypatch.setenv("ALVARY_REVIEW_DATABASE_URL", "sqlite://")
    monkeypatch.setattr(publish.settings, "load", lambda: None)
    monkeypatch.setattr(publish, "ReviewStore", lambda _: c)
    monkeypatch.setattr(publish, "Review", lambda *_: c)
    monkeypatch.setattr(publish, "Library", lambda: c)
    monkeypatch.setattr(publish, "registry", lambda: {})
    monkeypatch.setattr(publish, "engine_for", lambda: s.engine)
    monkeypatch.setattr(publish, "Store", lambda engine: s)
    for _ in range(2):
        if missing:
            with pytest.raises(SystemExit, match="No catalogue decision"):
                publish.main([command, "--jurisdiction", "rw"])
        else:
            assert publish.main([command, "--jurisdiction", "rw"]) == 0
        assert D not in public_records(s) and not public_texts(s)


def test_later_language_cannot_reopen_a_withdrawn_version(pair):
    c, s = pair
    c.add("rw-en", W, words="Original words.")
    c.add("rw-fr", W, "fr", raw="8" * 64)
    c.run(s)
    c.docs["rw-fr"]["decision"] = "revoked"
    c.run(s)
    c.approve("rw-en", "The Fund shall lend.")
    for _ in range(2):
        c.run(s)
        assert public_texts(s) == [(W, "en")]
        assert c.statuses()["rw-fr"]["text"] == "withdrawn"


def test_unrelated_review_database_cannot_replace_publication_history(pair):
    c, s = pair
    c.add(W, W)
    c.run(s)
    with c.engine.begin() as db:
        db.execute(publication_status.delete())
    c.approve(W, "A competing text")
    with pytest.raises(publish.Refused, match="no publication history"):
        c.run(s)
    [public] = public_corpus(s.load()).versions
    assert "lend" in public.canonical_text


@pytest.mark.parametrize("block", [None, "text", "catalogue"])
def test_pending_component_refile_keeps_the_original_main(pair, tmp_path, block):
    c, s = pair
    c.add("rw-en", W)
    c.add("rw-fr", W, "fr", raw="8" * 64, words="Autre texte.")
    c.role_when_approved = lambda act, head: "main"
    c.run(s)
    original = next(v.id for v in public_corpus(s.load()).versions if v.language == "en")
    edit(c, "rw-en")
    c.docs["rw-en"]["role"] = "annex"
    for _ in range(2):
        c.run(s)
        assert original in {v.id for v in public_corpus(s.load()).versions}
        assert c.statuses()["rw-en"]["text"] == "public"
    c.docs["rw-en"]["approved"] = True
    if block:
        path = tmp_path / f"rw-{block}.json"
        keep = path.read_bytes()
        path.unlink()
        c.run(s)
        assert original in {v.id for v in public_corpus(s.load()).versions}
        path.write_bytes(keep)
    for _ in range(2):
        c.run(s)
        live = public_corpus(s.load()).versions
        assert original not in {v.id for v in live}
        assert any(v.language == "en" and v.component_role == "annex" for v in live)


class History(Collection):
    """Decisions kept as the workbench keeps them: newest first, numbered, with the hashes they bound."""

    def __init__(self, tmp_path):
        super().__init__(tmp_path)
        self.legal_event_revisions = lambda: []
        self.clock = datetime.now(UTC) - timedelta(hours=3)

    def add(self, doc, work, language="en", words="The Fund shall lend.", raw="7" * 64, **state):
        super().add(doc, work, language, words, raw, **state)
        self.docs[doc]["history"] = []
        self.decide(doc, "approved")

    def decide(self, doc, decision):
        f, b = self.docs[doc], self.docs[doc]["bound"]
        self.clock += timedelta(minutes=1)
        f["history"].insert(
            0,
            {
                "decision": decision,
                "author": "ada@example.org",
                "created_at": self.clock,
                "revision": len(f["history"]) + 1,
                "text_sha256": b.text_sha256,
                "structure_sha256": b.structure_sha256,
                "serialization_profile": b.profile_id,
                "structure_rules": b.rules_id,
                "details_sha256": hashlib.sha256(repr(f["record"]).encode()).hexdigest(),
                "materials": {},
                "role": f.get("role") or "main",
            },
        )
        f["approved_at"], f["decision"] = self.clock, decision
        f["approved"] = decision == "approved"

    def reapprove(self, doc, words=None, record=None):
        f = self.docs[doc]
        if words:
            f["built"] = f["bound"] = approved_text(words, raw=f["raw"]).text
        if record is not None:
            f["record"] = record
        self.decide(doc, "approved")

    def role_when_approved(self, act, head):
        return (head or {}).get("role") or "main"

    def family_when_approved(self, act, head):
        return "legislation"  # every history here is of an enacted law (M11-T8a)

    def state(self, act, text=False):
        base, f = super().state(act, text), self.docs[act["id"]]
        head = f["history"][0]
        base.update(head=head, approvals=list(f["history"]))
        base["approved"] = f["approved"] and head["decision"] == "approved"
        return base


def shown(s, work=W):
    return sorted(
        (v.language, v.component_role or "main")
        for v in public_corpus(s.load()).versions
        if v.source_id == work
    )


def others(c):
    """Enough unrelated public works that one work's change is not a mass lapse."""
    for i in range(6):
        c.add(f"o{i}", f"rw-o{i}", raw=str(i) * 64, words=f"Other {i}.")


@pytest.mark.parametrize("sibling", ["french", "annex"])
def test_a_revocation_older_than_the_publication_does_not_act_on_a_later_edit(
    both_decisions, store, tmp_path, sibling
):
    c = History(tmp_path)
    c.add("m", W, words="Main one.")
    if sibling == "french":
        c.add("s", W, "fr", raw="5" * 64, words="Texte un.")
    else:
        c.add("s", W, raw="5" * 64, words="Annex one.", role="annex")
    others(c)
    c.run(store)
    c.decide("m", "revoked")
    c.reapprove("m")
    c.run(store)
    c.run(store)
    before = shown(store)
    assert len(before) == 2
    edit(c, "m")
    for _ in range(3):
        c.run(store)
        assert shown(store) == before and W in public_records(store)


def test_revoking_and_approving_the_same_words_again_between_runs_takes_nothing_down(
    both_decisions, store, tmp_path
):
    c = History(tmp_path)
    c.add("m", W, words="Main one.")
    c.add("a", W, raw="6" * 64, words="Annex one.", role="annex")
    others(c)
    c.run(store)
    edit(c, "a")
    c.decide("m", "revoked")
    c.reapprove("m")
    for _ in range(3):
        report = c.run(store)
        assert not any(report["take_downs"]["rw"].values())
        assert shown(store) == [("en", "annex"), ("en", "main")] and W in public_records(store)


def test_a_better_scan_replaces_a_revoked_one_without_taking_the_record_down(both_decisions, store, tmp_path):
    c = History(tmp_path)
    c.add("m", W, words="Main one.")
    others(c)
    c.run(store)
    c.add("n", W, raw="8" * 64, words="Main rescanned.")
    c.decide("m", "revoked")
    for _ in range(2):
        c.run(store)
        assert W in public_records(store)
        [text] = [v.canonical_text for v in public_corpus(store.load()).versions if v.source_id == W]
        assert "rescanned" in text


def test_a_revocation_still_wins_over_a_changed_approval_that_cannot_publish(both_decisions, store, tmp_path):
    c = History(tmp_path)
    c.add(D, D, record=named_judgment(title="Old v Example Services Limited"), unconfirmed=True)
    others(c)
    c.run(store)
    assert D in public_records(store)
    c.decide(D, "revoked")
    c.reapprove(D, record=named_judgment(title="New v Example Services Limited"))
    f = tmp_path / "rw-catalogue.json"
    kept = f.read_bytes()
    f.unlink()
    c.run(store)
    assert D not in public_records(store)
    f.write_bytes(kept)
    c.run(store)
    assert [x.title for x in public_corpus(store.load()).sources if x.id == D] == [
        "New v Example Services Limited"
    ]


def test_a_revocation_after_publication_takes_the_text_down_whatever_came_before(
    both_decisions, store, tmp_path
):
    c = History(tmp_path)
    c.add("m", W, words="Main one.")
    c.add("s", W, "fr", raw="5" * 64, words="Texte un.")
    others(c)
    c.run(store)
    c.decide("m", "revoked")
    c.reapprove("m")
    c.run(store)
    c.decide("m", "revoked")
    c.run(store)
    assert shown(store) == [("fr", "main")]


@pytest.fixture
def numbered(pair, tmp_path):
    original, store = pair
    c = History(tmp_path)
    c.engine = original.engine
    c.add("m", W, words="First.")
    others(c)
    return c, store


@pytest.mark.parametrize("change", ["role", "language", "key", "revision", "duplicate", "order"])
def test_revoked_text_requires_the_same_edition_and_ordered_approval(numbered, tmp_path, change):
    c, store = numbered
    c.add("s", W, "fr", raw="9" * 64, words="Deux.")
    m = c.docs["m"]
    if change == "key":
        m["role"] = "annex"
        original = c.state

        def state(act, text=False):
            result = original(act, text)
            if act["id"] == "m":
                result["component"]["values"]["component_key"] = m.get("key", "first")
            return result

        c.state = state
    c.run(store)
    c.decide("m", "revoked")
    if change == "language":
        m["language"] = "sw"
    if change == "role":
        m["role"] = "annex"
    if change == "key":
        m["key"] = "second"
    c.reapprove("m")
    revocation = m["history"][1]
    if change == "revision":
        revocation.pop("revision")
    if change == "duplicate":
        revocation["revision"] = 1
    if change == "order":
        revocation["revision"] = 4
    (tmp_path / "rw-text.json").unlink()
    for _ in range(2):
        c.run(store)
        assert shown(store) == [("fr", "main")]


def test_answered_revoke_does_not_revive_on_edit_after_text_pass_blocked(numbered, tmp_path):
    c, store = numbered
    c.run(store)
    c.decide("m", "revoked")
    c.reapprove("m")
    (tmp_path / "rw-text.json").unlink()
    c.run(store)
    edit(c, "m")
    for _ in range(2):
        c.run(store)
        assert shown(store) == [("en", "main")]
    c.decide("m", "revoked")
    c.run(store)
    assert not shown(store)


@pytest.mark.parametrize("change", ["legacy", "other", "ready", "blocked"])
def test_revoked_record_requires_a_real_replacement(numbered, tmp_path, change):
    from test_publish import rwanda_law

    c, store = numbered
    c.run(store)
    if change == "legacy":
        forget_evidence(c)
    c.decide("m", "revoked")
    record = rwanda_law()
    other = record.model_copy(
        update={"identity": record.identity.model_copy(update={"title": "Replacement title"})}
    )
    if change == "other":
        c.add("new", W, raw="8" * 64, words="Replacement.", record=other)
    else:
        c.reapprove("m", record=other)
    if change != "ready":
        (tmp_path / "rw-catalogue.json").unlink()
    for _ in range(2):
        report = c.run(store)
        titles = [r.title for r in public_corpus(store.load()).sources if r.id == W]
        if change == "ready":
            assert titles == ["Replacement title"] and shown(store) == [("en", "main")]
            assert not report["take_downs"]["rw"]["taken_down"]
        else:
            assert not titles


@pytest.mark.parametrize("variant", ["annex", "french", "mixed"])
def test_legacy_revocation_only_removes_its_own_text(numbered, variant):
    c, store = numbered
    annex = variant == "annex"
    c.add("s", W, "en" if annex else "fr", words="Deux.", raw="9" * 64, role="annex" if annex else None)
    c.run(store)
    if variant == "mixed":
        with c.engine.begin() as db:
            db.execute(
                publication_status.update()
                .where(publication_status.c.document_id == "m")
                .values(approved_at=None, publication_evidence=None)
            )
    else:
        forget_evidence(c)
    c.decide("s", "revoked")
    for _ in range(2):
        c.run(store)
        assert shown(store) == [("en", "main")]


@pytest.mark.parametrize("change", ["left", "merge", "move", "language", "sibling", "details"])
def test_legacy_identity_questions_wait_locally(numbered, change):
    c, store = numbered
    if change in ("sibling", "details"):
        c.add("s", W, "fr", words="Deux.", raw="9" * 64)
    if change == "details":
        c.docs["m"]["text_held"] = {"note": "withheld"}
    c.run(store)
    before = shown(store)
    forget_evidence(c)
    edit(c, "m")
    if change in ("left", "merge"):
        del c.docs["m"]
        if change == "merge":
            c.docs["o0"]["merged_ids"] = ["m"]
    elif change == "move":
        c.docs["m"]["work"] = "rw-elsewhere"
    elif change != "details":
        c.docs["m"]["language"] = "fr"
    c.add("n", "rw-new", raw="e" * 64, words="Other.")
    for _ in range(2):
        report = c.run(store)
        assert W in public_records(store) and "rw-new" in public_records(store)
        assert "rw-elsewhere" not in public_records(store)
        assert shown(store) == before
        assert report["publication_evidence_missing"] == ["m"]
        assert c.statuses()["m"]["work"] == W


def test_legacy_edits_are_counted_once_by_the_mass_gate(numbered):
    c, store = numbered
    c.run(store)
    forget_evidence(c)
    for i in range(5):
        edit(c, f"o{i}")
    c.run(store)
    edit(c, "o5")
    c.add("n", "rw-new", raw="e" * 64, words="Other.")
    for _ in range(2):
        # The sixth work acquired its evidence on the first run.
        assert c.run(store)["publication_evidence_missing"] == [f"o{i}" for i in range(5)]
        assert "rw-new" in public_records(store)


@pytest.mark.parametrize("legacy", [False, True])
def test_identical_words_do_not_prove_an_older_structure(numbered, legacy):
    from copy import deepcopy

    c, store = numbered
    c.run(store)
    before = next(iter(c.statuses()["m"]["publication_evidence"]["versions"]))
    if legacy:
        forget_evidence(c)
    m = c.docs["m"]
    changed = deepcopy(m["bound"])
    next(n for n in changed.structure.nodes if n.locator == "contents__entry_1").target = "sec_1__subsec_2"
    assert changed.structure_sha256 != m["bound"].structure_sha256
    m["built"] = m["bound"] = changed
    c.reapprove("m")
    for _ in range(2):
        report = c.run(store)
        proof = c.statuses()["m"]["publication_evidence"]
        if legacy:
            assert proof is None and report["publication_evidence_missing"] == ["m"]
            assert report["publication_versions_to_check"] == {"m": [before]}
        else:
            assert proof["versions"][before]["revision"] == 1
            assert {p["revision"] for p in proof["versions"].values()} == {1, 2}


def test_legacy_revoke_cannot_veto_the_same_words_in_another_language(numbered):
    c, store = numbered
    c.add("s", W, "fr", words="First.", raw="9" * 64)
    c.run(store)
    assert shown(store) == [("en", "main"), ("fr", "main")]
    forget_evidence(c)
    c.decide("s", "revoked")
    for _ in range(2):
        c.run(store)
        assert shown(store) == [("en", "main")]


@pytest.mark.parametrize("new_words", [None, "Revised wording."])
def test_pre_upgrade_revocation_answered_before_an_edit_is_not_live(numbered, new_words):
    c, store = numbered
    c.decide("m", "revoked")
    c.reapprove("m", words=new_words)
    c.run(store)
    forget_evidence(c)
    edit(c, "m")
    for _ in range(2):
        assert c.run(store)["publication_evidence_missing"] == ["m"]
        assert shown(store) == [("en", "main")]


def test_failed_replacement_never_leaves_revoked_record_public(numbered, monkeypatch):
    from test_publish import rwanda_law

    c, store = numbered
    c.run(store)
    c.decide("m", "revoked")
    record = rwanda_law()
    c.reapprove(
        "m",
        record=record.model_copy(
            update={"identity": record.identity.model_copy(update={"title": "New details"})}
        ),
    )

    def interrupted(*args, **kwargs):
        raise RuntimeError("publication interrupted")

    monkeypatch.setattr(publish, "publish_records", interrupted)
    with pytest.raises(RuntimeError, match="publication interrupted"):
        c.run(store)
    assert W not in public_records(store)


def test_unresolved_moved_row_never_publishes_at_new_destination(numbered):
    c, store = numbered
    c.run(store)
    forget_evidence(c)
    c.docs["m"]["work"] = "rw-moved"
    for _ in range(2):
        assert c.run(store)["publication_evidence_missing"] == ["m"]
        assert "rw-moved" not in public_records(store)
        assert shown(store) == [("en", "main")]
    c.decide("m", "revoked")
    c.run(store)
    assert W not in public_records(store) and not shown(store)


def test_only_main_approved_as_annex_cannot_stop_unrelated_publication(numbered):
    c, store = numbered
    c.run(store)
    c.docs["m"]["role"] = "annex"
    c.reapprove("m")
    c.run(store)
    c.add("n", "rw-new", raw="e" * 64, words="Other.")
    for _ in range(2):
        c.run(store)
        assert "rw-new" in public_records(store)
        assert not shown(store)


@pytest.mark.parametrize("unreadable", [False, True])
def test_review_restore_fence_stops_positive_writes_but_records_withdrawals(numbered, unreadable):
    c, store = numbered
    c.run(store)
    c.decide("m", "revoked")
    c.add("n", "rw-new", raw="e" * 64, words="Other.")

    def fence():
        if unreadable:
            raise PermissionError
        return True

    c.publication_fenced = fence
    with pytest.raises(publish.Refused, match="recovery state" if unreadable else "restored"):
        c.run(store)
    assert W not in public_records(store) and "rw-new" not in public_records(store)
    assert c.statuses()["m"]["details"] == "taken_down"
    assert c.statuses()["m"]["text"] == "withdrawn"
