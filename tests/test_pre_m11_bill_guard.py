"""M11-T8a: a bill, or any other draft family, is never published, whatever its print form says.

Governing text: M11 spec draft 2.3.1, section 0. Each test runs the real publishing run over the
collection double of test_publish.
"""

from datetime import UTC, datetime, timedelta

import pytest
from test_publish import (
    EVIDENCE,
    TEXT_DECISION,
    Collection,
    public_records,
    public_texts,
    regional_record,
    rwanda_law,
)

from operations import publish
from schema.record import BillProfile, Identity, RegionalProfile, Status, TextInfo, Version

FORMS = [pytest.param("gazette_publication", id="plain"), pytest.param("certified_copy", id="certified-copy")]


def bill(form="gazette_publication"):
    return rwanda_law(
        identity=Identity(
            family="bill", type="bill", work_uri="/akn/rw/bill/2026/9", title="Example Bill, 2026"
        ),
        profile=BillProfile(family="bill", stage="introduced"),
        status=Status(legal="pending"),
        text=TextInfo(form=form, version=Version(label="As passed")),
    )


@pytest.fixture
def decisions(tmp_path, monkeypatch):
    monkeypatch.setattr(publish, "DECISIONS", tmp_path)
    return tmp_path


@pytest.fixture
def both_decisions(decisions):
    # The text decision names "other" too: before the guard, a bill's text went out as an "other" text.
    publish.decide("rw", "Ada Reviewer", 12, [], "", "")
    publish.decide_text("rw", "Ada Reviewer", 12, EVIDENCE, **(TEXT_DECISION | {"types": ["act", "other"]}))
    return decisions


class Reviewed(Collection):
    """The double, answering also for the family a document's Details held when it was approved."""

    def add(self, doc, work, language="en", **state):
        super().add(doc, work, language, **state)
        self.docs[doc]["family_then"] = (self.docs[doc]["record"] or rwanda_law()).identity.family

    def family_when_approved(self, act, head):
        return self.docs[act["id"]]["family_then"]


def seed_published_bill(collection, store, monkeypatch, form="gazette_publication"):
    """A bill published as the code before the guard published it: as an "other" record with its text."""
    collection.add("rw-bill-en", "rw-bill", record=bill(form), words="A Bill to lend.", raw="8" * 64)
    with monkeypatch.context() as before:
        before.setattr(publish, "DRAFT_FAMILIES", frozenset(), raising=False)
        collection.run(store)
    assert "rw-bill" in public_records(store) and ("rw-bill", "en") in public_texts(store)


@pytest.mark.parametrize("form", FORMS)
def test_a_bill_is_never_published_whatever_its_print_form(both_decisions, store, tmp_path, form):
    collection = Reviewed(tmp_path)
    collection.add("rw-bill-en", "rw-bill", record=bill(form), words="A Bill to lend.", raw="8" * 64)
    collection.add("rw-law-en", "rw-law")
    summary = collection.run(store)["countries"]["rw"]
    assert public_records(store) == ["rw-law"] and public_texts(store) == [("rw-law", "en")]
    assert all(source.id != "rw-bill" for source in store.load().sources)  # not even kept unshown
    row = collection.statuses()["rw-bill-en"]
    assert row["details"] == "blocked" and row["text"] == "blocked"
    assert row["reason"] == publish.DRAFT_REFUSED
    assert summary["texts"]["published"] == 1
    # And it stays so on every later run.
    collection.run(store)
    assert public_records(store) == ["rw-law"] and public_texts(store) == [("rw-law", "en")]


@pytest.mark.parametrize("family", ["bill", "draft_rule", "consultation"])
def test_a_catalogue_entry_for_a_draft_family_is_refused_on_its_own(decisions, family):
    # The last guard, whatever let the record through: an entry is never made.
    decision = publish.decide("rw", "Ada Reviewer", 12, [], "", "")
    record = bill()
    if family != "bill":  # a later draft family, not yet in the schema
        record = record.model_copy(update={"identity": record.identity.model_copy(update={"family": family})})
    item = publish.Approved("rw-bill", record, ["en"], "Ada Reviewer", datetime.now(UTC))
    with pytest.raises(publish.Refused, match="(?i)draft|bill"):
        publish.catalogue_entries(item, decision)


def test_an_act_printed_as_a_certified_bill_publishes_as_any_act(both_decisions, store, tmp_path):
    # "authenticated_bill" is a print form of an Act (record form certified_copy), never a family.
    from workbench.record_view import to_record  # noqa: F401 - the mapping lives there

    act = rwanda_law(text=TextInfo(form="certified_copy", version=Version(label="As passed")))
    assert act.identity.family == "legislation"
    collection = Reviewed(tmp_path)
    collection.add("rw-law-en", "rw-law", record=act)
    collection.run(store)
    assert public_records(store) == ["rw-law"] and public_texts(store) == [("rw-law", "en")]
    assert next(s for s in store.load().sources if s.id == "rw-law").document_type == "act"


def test_a_legitimate_other_record_is_published_and_kept_beside_a_refused_bill(
    both_decisions, store, tmp_path
):
    directive = regional_record(
        "regional_instrument",
        "directive",
        "rw",
        "/akn/rw/act/directive/2008/1",
        RegionalProfile(
            family="regional_instrument", organ=publish_body(), legal_effect="directly_applicable"
        ),
    )
    assert publish.document_type("regional_instrument", "directive") == "other"
    collection = Reviewed(tmp_path)
    collection.add("rw-directive-en", "rw-directive", record=directive)
    collection.run(store)
    assert public_records(store) == ["rw-directive"]
    collection.add("rw-bill-en", "rw-bill", record=bill(), words="A Bill to lend.", raw="8" * 64)
    collection.run(store)
    assert public_records(store) == ["rw-directive"]
    assert next(s for s in store.load().sources if s.id == "rw-directive").document_type == "other"


def publish_body():
    from schema.record import Body

    return Body(name="Council of Ministers", kind="regional_body")


@pytest.mark.parametrize("form", FORMS)
def test_a_bill_already_published_comes_down_and_a_valid_act_with_a_waiting_edit_stays(
    both_decisions, store, tmp_path, monkeypatch, form
):
    collection = Reviewed(tmp_path)
    collection.add("rw-law-en", "rw-law")
    seed_published_bill(collection, store, monkeypatch, form)
    assert public_records(store) == ["rw-bill", "rw-law"]
    # An ordinary edit waits on the Act; the draft of it even says "bill". Its approval stood on an Act.
    collection.docs["rw-law-en"]["approved"] = False
    collection.docs["rw-law-en"]["record"] = bill()
    done = collection.run(store)  # no --allow-take-downs: a recorded reason, never a guess from absence
    assert public_records(store) == ["rw-law"] and public_texts(store) == [("rw-law", "en")]
    assert "refused" not in str(done["countries"]["rw"].get("take_downs", "")).lower()
    rows = collection.statuses()
    assert rows["rw-bill-en"]["details"] == "taken_down" and rows["rw-bill-en"]["text"] == "blocked"
    assert rows["rw-bill-en"]["reason"] == publish.DRAFT_REFUSED
    assert done["countries"]["rw"]["texts"]["withdrawn"] == 1
    assert rows["rw-law-en"]["details"] == "public" and rows["rw-law-en"]["text"] == "public"
    # The row is kept, unshown: the change log can say it came down.
    assert any(source.id == "rw-bill" for source in store.load().sources)


def test_a_published_bill_with_a_waiting_edit_still_comes_down(both_decisions, store, tmp_path, monkeypatch):
    collection = Reviewed(tmp_path)
    collection.add("rw-law-en", "rw-law")
    seed_published_bill(collection, store, monkeypatch)
    # Someone starts correcting it to an Act. Until that is approved, what is public rests on a bill.
    collection.docs["rw-bill-en"]["approved"] = False
    collection.docs["rw-bill-en"]["record"] = rwanda_law()
    collection.run(store)
    assert public_records(store) == ["rw-law"] and public_texts(store) == [("rw-law", "en")]
    # Approved again as an Act, by the ordinary two-account review, it publishes as any Act.
    collection.docs["rw-bill-en"].update(approved=True, family_then="legislation")
    collection.run(store)
    assert public_records(store) == ["rw-bill", "rw-law"]
    assert next(s for s in store.load().sources if s.id == "rw-bill").document_type == "act"


def test_the_family_at_approval_is_read_from_the_details_as_they_then_stood(tmp_path):
    # The real Review, on a real review store: a later saved draft does not change the answer.
    from types import SimpleNamespace

    from workbench.review import Review

    then = datetime(2026, 12, 1, tzinfo=UTC)
    history = [
        {"created_at": datetime(2026, 12, 20, tzinfo=UTC), "details": {"identity.family": "bill"}},
        {"created_at": datetime(2026, 11, 20, tzinfo=UTC), "details": {"identity.family": "legislation"}},
    ]
    review = Review.__new__(Review)
    review.store = SimpleNamespace(detail_history=lambda key: history)
    review.details_key = lambda act: act["id"]
    assert review.family_when_approved({"id": "rw-law-en"}, {"created_at": then}) == "legislation"
    assert (
        review.family_when_approved({"id": "rw-law-en"}, {"created_at": datetime(2026, 12, 21, tzinfo=UTC)})
        == "bill"
    )
    assert (
        review.family_when_approved({"id": "rw-law-en"}, {"created_at": datetime(2026, 1, 1, tzinfo=UTC)})
        is None
    )


@pytest.mark.parametrize(
    ("edited", "now_a_bill", "public"),
    [
        pytest.param("rw-bill-en", True, ["rw-law"], id="published-bill-still-a-bill"),
        pytest.param("rw-law-en", False, ["rw-law"], id="act-still-an-act"),
        pytest.param("rw-law-en", True, [], id="act-now-says-bill"),
    ],
)
def test_with_no_details_found_at_the_approval_the_details_as_they_are_decide(
    both_decisions, store, tmp_path, monkeypatch, edited, now_a_bill, public
):
    # KM11-02: clock skew, an import or a hand edit can leave an approval with no Details row at or
    # before it. A waiting edit is then judged by the Details as they are: a draft comes down, an Act stays.
    collection = Reviewed(tmp_path)
    collection.add("rw-law-en", "rw-law")
    seed_published_bill(collection, store, monkeypatch)
    collection.docs[edited].update(approved=False, family_then=None, record=bill() if now_a_bill else None)
    collection.run(store)
    assert public_records(store) == public


def test_a_draft_text_comes_down_for_a_recorded_reason_and_says_which(
    both_decisions, store, tmp_path, monkeypatch
):
    # KM11-03: the reason is "revoked" (through Texts.unsupported), never one guessed from absence, so
    # the mass take-down check does not count it. A change to that path must change this test.
    collection = Reviewed(tmp_path)
    collection.add("rw-law-en", "rw-law")
    seed_published_bill(collection, store, monkeypatch)
    seen, real = [], publish.unbound_texts

    def spy(corpus, texts):
        found = real(corpus, texts)
        seen.extend((item.work, item.why, item.denied) for item in found)
        return found

    monkeypatch.setattr(publish, "unbound_texts", spy)
    collection.run(store)
    mine = {(why, denied) for work, why, denied in seen if work == "rw-bill"}
    assert mine == {("revoked", True)}
    assert not {why for _, why, _ in seen} & set(publish.INFERRED)
    assert "draft" not in publish.INFERRED and "revoked" not in publish.INFERRED  # KF-02
    assert public_texts(store) == [("rw-law", "en")]


def three_languages(collection):
    collection.add("rw-law-rw", "rw-law", "rw", words="Ikigega kiguriza.", raw="1" * 64)
    collection.add("rw-law-en", "rw-law", "en")
    collection.add("rw-law-fr", "rw-law", "fr", words="Le Fonds prête.", raw="9" * 64)


def test_a_work_approved_as_a_bill_in_one_language_comes_down_whole(both_decisions, store, tmp_path):
    # KM11-01, owner's rule (option A, 24 December 2026): "this is a bill" is a fact of the work. Its
    # newest approval says so in one language; nothing of it stays public as an Act in the others.
    collection = Reviewed(tmp_path)
    three_languages(collection)
    collection.add("rw-other-en", "rw-other", words="Another law.", raw="5" * 64)
    collection.run(store)
    assert public_records(store) == ["rw-law", "rw-other"] and len(public_texts(store)) == 4
    # The shared Details are changed to a bill: all three approvals go out of date. One is given again.
    for doc in ("rw-law-rw", "rw-law-en", "rw-law-fr"):
        collection.docs[doc].update(approved=False, record=bill())
    collection.docs["rw-law-en"].update(
        approved=True, family_then="bill", approved_at=datetime.now(UTC) + timedelta(minutes=1)
    )
    done = collection.run(store)  # no --allow-take-downs
    assert public_records(store) == ["rw-other"] and public_texts(store) == [("rw-other", "en")]
    assert done["countries"]["rw"]["texts"]["withdrawn"] == 3
    rows = collection.statuses()
    for doc in ("rw-law-rw", "rw-law-en", "rw-law-fr"):
        assert rows[doc]["details"] == "taken_down" and rows[doc]["reason"] == publish.DRAFT_REFUSED, doc
        assert rows[doc]["text"] != "public", doc
    # A second run writes nothing more.
    assert collection.run(store)["countries"]["rw"]["texts"]["withdrawn"] == 0
    # Approved again as an Act, it returns whole.
    for doc in ("rw-law-rw", "rw-law-en", "rw-law-fr"):
        collection.docs[doc].update(
            approved=True, record=None, family_then="legislation",
            approved_at=datetime.now(UTC) + timedelta(minutes=2),
        )  # fmt: skip
    collection.run(store)
    assert public_records(store) == ["rw-law", "rw-other"] and len(public_texts(store)) == 4


def test_the_newest_approval_decides_so_an_act_approved_after_a_bill_is_published(
    both_decisions, store, tmp_path
):
    # The reverse: one language still rests on an approval given when the Details said bill; a later
    # approval in another language found an Act. The record is an Act's; only the stale language waits.
    collection = Reviewed(tmp_path)
    three_languages(collection)
    old = datetime.now(UTC) - timedelta(days=2)
    collection.docs["rw-law-rw"].update(approved=False, family_then="bill", approved_at=old)
    collection.docs["rw-law-fr"].update(approved=False, family_then="bill", approved_at=old)
    collection.run(store)
    assert public_records(store) == ["rw-law"] and public_texts(store) == [("rw-law", "en")]
    assert next(s for s in store.load().sources if s.id == "rw-law").document_type == "act"


def test_the_texts_pass_refuses_every_language_of_a_draft_work_on_its_own_and_in_a_run(
    both_decisions, store, tmp_path, monkeypatch
):
    # The texts command reads the works itself; a run hands over what it read. Either way a sibling whose
    # own approval found an Act binds nothing once the work is a bill.
    collection = Reviewed(tmp_path)
    three_languages(collection)
    collection.run(store)
    for doc in ("rw-law-rw", "rw-law-en", "rw-law-fr"):
        collection.docs[doc].update(approved=False, record=bill())
    collection.docs["rw-law-en"].update(
        approved=True, family_then="bill", approved_at=datetime.now(UTC) + timedelta(minutes=1)
    )
    alone = publish.texts_from_workbench(collection, collection, collection, "rw")
    assert alone.drafts == {"rw-law"} and alone.approved == []
    for doc in ("rw-law-rw", "rw-law-en", "rw-law-fr"):
        bound = alone.of(doc)
        assert bound.why == "draft" and not bound.hashes and not bound.edited, doc
    assert alone.skipped == dict.fromkeys(("rw-law-rw", "rw-law-en", "rw-law-fr"), publish.DRAFT_REFUSED)
    handed, real = [], publish.publish_texts

    def spy(public, jurisdiction, texts, decision, **options):
        handed.append((set(texts.drafts), {d: texts.of(d).why for d in collection.docs}))
        return real(public, jurisdiction, texts, decision, **options)

    monkeypatch.setattr(publish, "publish_texts", spy)
    collection.run(store)
    assert handed == [({"rw-law"}, dict.fromkeys(collection.docs, "draft"))]


@pytest.mark.parametrize("bill_first", [True, False], ids=["bill-read-first", "act-read-first"])
def test_approvals_at_the_same_instant_a_draft_wins_whatever_the_order(
    both_decisions, store, tmp_path, bill_first
):
    # KF-01: two approvals of one work with one timestamp, one on a bill and one on an Act. The order the
    # library lists them in must not decide: a tie with a draft is a draft.
    collection = Reviewed(tmp_path)
    collection.add("rw-law-en", "rw-law", "en")
    collection.add("rw-law-fr", "rw-law", "fr", words="Le Fonds prête.", raw="9" * 64)
    collection.run(store)
    assert public_records(store) == ["rw-law"]
    at = datetime.now(UTC) + timedelta(minutes=1)
    bill_doc, act_doc = ("rw-law-en", "rw-law-fr") if bill_first else ("rw-law-fr", "rw-law-en")
    collection.docs[bill_doc].update(approved=False, family_then="bill", approved_at=at)
    collection.docs[act_doc].update(approved=False, family_then="legislation", approved_at=at)
    collection.run(store)
    assert public_records(store) == [] and public_texts(store) == []


def test_a_run_reads_each_state_once_plainly_and_the_texts_command_holds_no_more(
    both_decisions, store, tmp_path, monkeypatch
):
    # KF-03: the run hands the works it found to be drafts to the texts pass, which must not read every
    # state again. KF-04: alone, the texts command reads them itself, once each, and keeps per work only
    # the newest approval.
    collection = Reviewed(tmp_path)
    three_languages(collection)
    collection.add("rw-other-en", "rw-other", words="Another law.", raw="5" * 64)
    collection.run(store)
    collection.asked.clear()
    monkeypatch.setattr(publish, "CONTROL_WORKS", 0)  # the control reads its own few works once more (C4)
    collection.run(store)
    plain = [doc for doc, with_text in collection.asked if not with_text]
    assert sorted(plain) == sorted(collection.docs)  # once each, not twice
    kept, real = [], publish.work_draft

    def spy(review, states):
        kept.append(len(states))
        return real(review, states)

    monkeypatch.setattr(publish, "work_draft", spy)
    collection.asked.clear()
    assert publish.draft_works(collection, collection, "rw") == set()
    assert sorted(doc for doc, with_text in collection.asked if not with_text) == sorted(collection.docs)
    assert kept == [1, 1]  # three approvals at three instants: one kept for the work
