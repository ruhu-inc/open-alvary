"""What preparing the collections again would do to review work already done (workbench.impact; owner,
2026-10-30): pages whose reading is the same keep their check, changed pages are to check again, a
document no longer in the new copy is named with where its pages are now, and approvals that would lapse
are listed, all before the workbench is switched to the new copy."""

import json

from test_workbench import ACT, reading

from schema.jurisdictions import registry
from workbench import content, impact
from workbench.store import Store, connect


def test_review_work_against_a_newly_prepared_copy(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    new.mkdir()
    before = reading()
    (old / f"{ACT}.reading.json").write_text(json.dumps(before))
    after = json.loads(json.dumps(before))
    after["pages"][1]["nodes"][0]["text"] = "2. Short title."  # the reader now reads page 2 otherwise
    (new / f"{ACT}.reading.json").write_text(json.dumps(after))
    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))
    for page in before["pages"]:
        store.save_page(
            ACT,
            page["page"],
            0,
            "rev@example.org",
            reading_sha256=content.reading_sha256(page),
            units=[],
            status="checked",
            resolutions={},
            comment="",
        )
    found = impact.report(store, content.Library(old), content.Library(new), registry())
    assert found["summary"]["pages unchanged (their check stands)"] == 1
    assert found["summary"]["pages changed (check again)"] == 1
    assert found["changed"] == [{"id": ACT, "pages_to_check_again": [2], "pages_no_longer_here": []}]
    gone = impact.report(store, content.Library(old), content.Library(tmp_path / "empty"), registry())
    assert (
        gone["documents_gone"][0]["id"] == ACT and gone["summary"]["documents no longer in the new copy"] == 1
    )


def test_a_judgment_without_a_neutral_citation_says_so_in_its_first_draft():
    from workbench import record_view as V

    assert V.first_absent({"identity.family": "judgment"}) == {"identity.citation": "not_in_source"}
    assert V.first_absent({"identity.family": "judgment", "identity.citation": "[2026] NICN 1"}) == {}
    assert V.first_absent({"identity.family": "legislation"}) == {}


def test_a_document_found_in_another_file_is_named_as_where_its_pages_are_now():
    old = {"id": "rw-instructions-2012-b5acd9-en", "url": "https://example.org/rlrc.pdf", "language": "en"}

    class Library:
        def documents(self):
            return [
                {
                    "id": "rw-instructions-002-03-2012-en",
                    "url": "https://example.org/gazette.pdf",
                    "language": "en",
                    "pages": [66, 70],
                    "other_sources": [{"url": "https://example.org/rlrc.pdf"}],
                },
                {
                    "id": "rw-instructions-002-03-2012-fr",
                    "url": "https://example.org/gazette.pdf",
                    "language": "fr",
                },
            ]

    assert impact.successors(old, Library(), {1, 2}) == ["rw-instructions-002-03-2012-en"]


def test_a_renamed_documents_checks_carry_over_only_where_its_pages_read_the_same(tmp_path):
    """2026-11-01: RURA's regulation, its number read whole, took a new id; the 22 pages its reviewer had
    checked under the old one were carried over where they read exactly the same."""
    new = tmp_path / "new"
    new.mkdir()
    before = reading()
    after = json.loads(json.dumps(before))
    after["pages"][1]["nodes"][0]["text"] = "2. Short title."  # page 2 reads otherwise now
    (new / f"{ACT}.reading.json").write_text(json.dumps(after))
    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))
    old = "ng-renamed-act"
    for page in before["pages"]:
        store.save_page(old, page["page"], 0, "rev@example.org", reading_sha256=content.reading_sha256(page),
                        units=[], status="checked", resolutions={}, comment="")  # fmt: skip
    listed = impact.carry(store, content.Library(new), old, ACT)
    assert listed == {"carried": [1], "changed": [2], "not_in_document": [], "already_checked": []}
    assert store.latest_pages(ACT) == {}  # nothing written without --apply
    impact.carry(store, content.Library(new), old, ACT, apply=True)
    (carried,) = store.latest_pages(ACT).values()
    assert carried["page"] == 1 and carried["author"] == "rev@example.org" and old in carried["comment"]
    assert impact.carry(store, content.Library(new), old, ACT)["already_checked"] == [1]


def test_a_check_is_kept_where_only_a_pages_flags_changed_and_none_serious_is_new(tmp_path):
    """2026-11-01: the comparison of readings stopped flagging words both readings have elsewhere on the
    page; checked pages whose text had not changed were to be checked again for their flags alone."""
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    new.mkdir()
    before = reading()
    third = {**before["pages"][1], "page": 3, "nodes": [{**before["pages"][1]["nodes"][0], "page": 3}]}
    before["pages"].append(third)
    (old / f"{ACT}.reading.json").write_text(json.dumps(before))
    after = json.loads(json.dumps(before))
    after["pages"][0]["flags"] = [{"severity": "low", "kind": "moved", "primary": "198", "tokens": [4, 5]}]
    after["pages"][1]["flags"] = [
        {"severity": "medium", "kind": "differs", "primary": "Citation", "tokens": [1, 2]}
    ]
    after["pages"][2]["nodes"][0]["text"] = "3. Commencement."
    after["pages"][2]["flags"] = []
    (new / f"{ACT}.reading.json").write_text(json.dumps(after))
    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))
    (high,) = content.page_flags(before["pages"][0])
    for page in before["pages"]:
        resolved = (
            {high["id"]: {"decision": "primary", "reader": "", "note": ""}} if page["page"] == 1 else {}
        )
        store.save_page(ACT, page["page"], 0, "rev@example.org", reading_sha256=content.reading_sha256(page),
                        units=[], status="checked", resolutions=resolved, comment="")  # fmt: skip
    previous, library = content.Library(old), content.Library(new)
    listed = impact.carry_unchanged(store, previous, library)
    assert listed == {"carried": {ACT: [1]}, "new_flags": {ACT: [2]}, "text_changed": {ACT: [3]},
                      "not_as_checked": {}}  # fmt: skip
    assert store.latest_pages(ACT)[1]["revision"] == 1  # nothing written without --apply
    impact.carry_unchanged(store, previous, library, apply=True)
    kept = store.latest_pages(ACT)[1]
    assert kept["revision"] == 2 and kept["author"] == "rev@example.org" and kept["resolutions"] == {}
    assert kept["reading_sha256"] == content.reading_sha256(after["pages"][0])
    assert impact.carry_unchanged(store, previous, library)["carried"] == {}  # its check stands now


# --- the gate before a switch (docs/architecture/multi-country-ingestion-design.md, 4.4) -------------


def _checked(store, pages):
    for page in pages:
        store.save_page(ACT, page["page"], 0, "rev@example.org", reading_sha256=content.reading_sha256(page),
                        units=[], status="checked", resolutions={}, comment="")  # fmt: skip


def test_the_gate_passes_a_copy_that_reads_the_same_and_refuses_a_changed_page_unless_allowed(tmp_path):
    old, same, changed = tmp_path / "old", tmp_path / "same", tmp_path / "changed"
    for folder in (old, same, changed):
        folder.mkdir()
    before = reading()
    after = json.loads(json.dumps(before))
    after["pages"][1]["nodes"][0]["text"] = "2. Short title."
    (old / f"{ACT}.reading.json").write_text(json.dumps(before))
    (same / f"{ACT}.reading.json").write_text(json.dumps(before))
    (changed / f"{ACT}.reading.json").write_text(json.dumps(after))
    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))
    _checked(store, before["pages"])
    current = content.Library(old)
    assert impact.gate(store, current, content.Library(same), registry())["passes"]
    refused = impact.gate(store, current, content.Library(changed), registry())
    assert not refused["passes"]
    assert [(r["kind"], r["id"], r["pages"]) for r in refused["blocking"]] == [
        ("page_text_changed", ACT, [2])
    ]
    allowed = impact.gate(store, current, content.Library(changed), registry(), allow=[ACT])
    assert allowed["passes"] and allowed["summary"]["allowed by id"] == 1


def test_the_gate_names_every_key_a_review_table_holds_that_the_new_copy_loses(tmp_path):
    """Review of draft 2, C2: keys in tables the first report never read, and work keys inside JSON."""
    from datetime import UTC, datetime

    from workbench.store import citation_revision

    old, empty = tmp_path / "old", tmp_path / "empty"
    old.mkdir()
    empty.mkdir()
    (old / f"{ACT}.reading.json").write_text(json.dumps(reading()))
    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))
    with store.engine.begin() as db:
        db.execute(
            citation_revision.insert().values(
                citation_id="cit_1",
                work="ng-judgment-elsewhere",  # the citing judgment: in neither copy, so not this switch's loss
                act_id="ng-judgment-elsewhere",
                revision=0,
                citation={"cited_work": ACT, "citing_locator": "para_1"},
                status="confirmed",
                comment="",
                author="rev@example.org",
                created_at=datetime.now(UTC),
            )
        )
    found = impact.gate(store, content.Library(old), content.Library(empty), registry())
    assert not found["passes"]
    assert [(r["kind"], r["id"]) for r in found["blocking"]] == [("key_lost", ACT)]
    assert "citation_revision.citation.cited_work" in found["blocking"][0]["why"]


def test_every_review_table_that_holds_an_id_is_read_by_the_gate():
    """A table added to workbench.store with a document or work key must be added to impact.KEY_COLUMNS."""
    from workbench import store as tables

    keyed = {
        table.name
        for table in tables.metadata.sorted_tables
        if {"act_id", "work", "work_id", "document_id", "target_work", "one"} & set(table.c.keys())
    }
    read = {table.name for table, _ in impact.KEY_COLUMNS.values()}
    assert keyed - set(impact.MIRRORS) == read and set(impact.MIRRORS) <= keyed


def test_the_manifests_are_copied_before_a_switch():
    class Bucket:
        def __init__(self):
            self.objects = {"collections-2026-11-16-n/rw/manifest.json": b'{"documents": []}'}

        def get(self, name):
            return self.objects[name]

        def put(self, name, data, content_type, replace=False):
            self.objects[name] = data
            return True

    class Library:
        collections = [
            ({"_remote": {"bucket": "b", "prefix": "collections-2026-11-16-n/rw/"}}, None),
            ({"documents": []}, None),  # a local collection: nothing to copy
        ]

    bucket = Bucket()
    from datetime import UTC, datetime

    names = impact.snapshot_manifests(Library(), bucket, at=datetime(2026, 12, 5, 12, tzinfo=UTC))
    assert names == ["work/rw/manifests/2026-12-05T120000Z-collections-2026-11-16-n.json"]
    assert bucket.objects[names[0]] == b'{"documents": []}'


def test_the_gate_refuses_an_approval_the_switch_would_lapse_and_lists_one_already_lapsed(
    tmp_path, monkeypatch
):
    """Review of draft 1, C3: an approval standing in the current copy that the new copy would not cover is
    named and blocks. One that already does not cover the current copy blocks nothing: it is listed apart
    (2026-12-05: the live copies measured against themselves named 11 such approvals)."""
    from datetime import UTC, datetime

    from workbench.store import approval

    old, moved = tmp_path / "old", tmp_path / "moved"
    old.mkdir()
    moved.mkdir()
    before = reading()
    (old / f"{ACT}.reading.json").write_text(json.dumps(before))
    after = json.loads(json.dumps(before))
    after["pages"][0]["nodes"][0]["text"] = "1. Another text."
    (moved / f"{ACT}.reading.json").write_text(json.dumps(after))
    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))
    with store.engine.begin() as db:
        db.execute(
            approval.insert().values(
                act_id=ACT,
                revision=0,
                decision="approved",
                content_sha256="0" * 64,
                details_sha256=None,
                rights_basis="NG-1",
                materials={},
                note="",
                author="owner@example.org",
                created_at=datetime.now(UTC),
            )  # fmt: skip
        )
    current, new = content.Library(old), content.Library(moved)

    class Review:  # covered where the reading is the one approved: the current copy's
        def __init__(self, store, library, profiles):
            self.library = library

        def state(self, document, text=False):
            return {"approved": self.library is current}

    monkeypatch.setattr(impact, "Review", Review)
    found = impact.gate(store, current, new, registry())
    assert [(r["kind"], r["why"]) for r in found["blocking"]] == [("approval", "its text or details changed")]
    lapsed_already = impact.gate(store, new, new, registry())  # not covered before the switch either
    assert lapsed_already["passes"]
    assert [(r["kind"], r["id"]) for r in lapsed_already["already"]] == [("approval", ACT)]


def test_a_page_already_stale_in_the_current_copy_is_listed_not_blocking(tmp_path):
    old = tmp_path / "old"
    old.mkdir()
    pages = reading()
    (old / f"{ACT}.reading.json").write_text(json.dumps(pages))
    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))
    store.save_page(
        ACT,
        1,
        0,
        "rev@example.org",
        reading_sha256="0" * 64,
        units=[],
        status="checked",
        resolutions={},
        comment="",
    )  # fmt: skip  (checked on a reading no copy shows now)
    found = impact.gate(store, content.Library(old), content.Library(old), registry())
    assert found["passes"] and [(r["kind"], r["pages"]) for r in found["already"]] == [("page_stale", [1])]


class _Copy:
    """A collection copy as carry_moved reads it: documents with their source file, language and span."""

    def __init__(self, documents: dict[str, tuple[dict, list[dict]]]):
        self._docs = documents

    def documents(self):
        return [listed for listed, _ in self._docs.values()]

    def has(self, act_id):
        return act_id in self._docs

    def listed(self, act_id):
        return self._docs[act_id][0]

    def reading(self, act_id):
        return {"pages": self._docs[act_id][1]}


def _page(number, text):
    return {"page": number, "nodes": [{"kind": "paragraph", "level": "paragraph", "text": text, "page": number}],
            "text": text, "tables": [], "furniture": [], "flags": []}  # fmt: skip


def test_a_checked_page_that_moved_into_another_document_keeps_its_check_there(tmp_path):
    """Owner, 2026-12-06: the Rwanda switch moved each annex's own signature page from its law into the
    annex; the checks made on those pages in the law carry to the annex where the page reads the same."""
    url = "https://example.org/gazette.pdf"

    def doc(act_id, span, language="fr"):
        return {"id": act_id, "url": url, "language": language, "pages": span}

    law, annex, other = "rw-law-2-2021-fr", "rw-law-2-2021-annex-4-fr", "rw-law-3-2021-en"
    pages = {n: _page(n, f"words {n}") for n in range(1, 8)}
    previous = _Copy({
        law: (doc(law, [1, 5]), [pages[n] for n in range(1, 6)]),  # pages 4 and 5 were the annex's
        annex: (doc(annex, [6, 7]), [pages[6], pages[7]]),
        other: (doc(other, [1, 7], "en"), []),
    })  # fmt: skip
    changed_five = _page(5, "words 5, read otherwise")
    new = _Copy({
        law: (doc(law, [1, 3]), [pages[n] for n in range(1, 4)]),
        annex: (doc(annex, [4, 7]), [pages[4], changed_five, pages[6], pages[7]]),
        other: (doc(other, [1, 7], "en"), [pages[4]]),  # another language holds page 4 too: not a home
    })  # fmt: skip
    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))
    for number in range(1, 6):
        store.save_page(law, number, 0, "rev@example.org", reading_sha256=content.reading_sha256(pages[number]),
                        units=[], status="checked", resolutions={}, comment="")  # fmt: skip
    listed = impact.carry_moved(store, previous, new)
    assert listed["carried"] == [{"from": law, "page": 4, "to": annex}]
    assert listed["changed"] == [{"from": law, "page": 5, "to": annex}]
    assert store.latest_pages(annex) == {}  # nothing written without --apply
    impact.carry_moved(store, previous, new, apply=True)
    (carried,) = store.latest_pages(annex).values()
    assert carried["page"] == 4 and carried["author"] == "rev@example.org" and law in carried["comment"]
    assert impact.carry_moved(store, previous, new)["already_checked"] == [
        {"from": law, "page": 4, "to": annex}
    ]


def test_a_moved_page_with_no_single_home_is_listed_never_carried(tmp_path):
    url = "https://example.org/gazette.pdf"
    page = _page(3, "words 3")

    def doc(act_id, span):
        return {"id": act_id, "url": url, "language": "fr", "pages": span}

    previous = _Copy(
        {"a": (doc("a", [1, 3]), [page]), "b": (doc("b", [4, 5]), []), "c": (doc("c", [6, 6]), [])}
    )
    new = _Copy(
        {"a": (doc("a", [1, 2]), []), "b": (doc("b", [3, 5]), [page]), "c": (doc("c", [3, 6]), [page])}
    )
    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))
    store.save_page("a", 3, 0, "rev@example.org", reading_sha256=content.reading_sha256(page), units=[],
                    status="checked", resolutions={}, comment="")  # fmt: skip
    found = impact.carry_moved(store, previous, new, apply=True)
    assert found["ambiguous"] == [{"from": "a", "page": 3, "to": ["b", "c"]}] and found["carried"] == []
    assert store.latest_pages("b") == {} and store.latest_pages("c") == {}


def test_a_moved_page_is_never_carried_into_a_document_that_stands_approved(tmp_path):
    """A carried check brings its reviewer's words; written into an approved document it could change the
    approved text and lapse it. Such a page is listed, never carried."""
    url = "https://example.org/gazette.pdf"
    page = _page(3, "words 3")

    def doc(act_id, span):
        return {"id": act_id, "url": url, "language": "fr", "pages": span}

    previous = _Copy({"law": (doc("law", [1, 3]), [page]), "annex": (doc("annex", [4, 5]), [])})
    new = _Copy({"law": (doc("law", [1, 2]), []), "annex": (doc("annex", [3, 5]), [page])})
    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))
    store.save_page("law", 3, 0, "rev@example.org", reading_sha256=content.reading_sha256(page), units=[],
                    status="checked", resolutions={}, comment="")  # fmt: skip
    found = impact.carry_moved(
        store, previous, new, apply=True, stands_approved=lambda act_id: act_id == "annex"
    )
    assert found["approved_there"] == [{"from": "law", "page": 3, "to": "annex"}] and found["carried"] == []
    assert store.latest_pages("annex") == {}


def test_a_switch_that_would_drop_a_reviewed_change_s_provision_is_stopped(tmp_path):
    """Phase 2B: a reviewed event names sec_2; a new copy whose text no longer has it would leave the
    change held back at every publishing run, so the gate blocks the switch until allowed by id."""
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    new.mkdir()
    before = reading()
    (old / f"{ACT}.reading.json").write_text(json.dumps(before))
    after = json.loads(json.dumps(before))
    after["pages"] = after["pages"][:1]  # section 2 is gone from the new copy
    after["summary"]["pages"] = 1
    (new / f"{ACT}.reading.json").write_text(json.dumps(after))
    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))
    event_id = "evt_00000000-0000-4000-8000-000000000001"
    store.save_legal_event(
        event_id, 0, "approver@example.org", work=ACT, act_id=ACT, status="reviewed", comment="",
        event={"type": "amended", "affected_work": ACT, "scope": "explicit_nodes", "locators": ["sec_2"],
               "change": {"effect": "substituted"}},
    )  # fmt: skip
    found = impact.events_losing_provisions(store, content.Library(old), content.Library(new))
    assert found == [(event_id, ACT, ["sec_2"])]
    assert impact.events_losing_provisions(store, content.Library(old), content.Library(old)) == []
    gate = impact.gate(store, content.Library(old), content.Library(new), registry())
    assert any(r["kind"] == "event_provision_gone" and r["id"] == event_id for r in gate["blocking"])
    allowed = impact.gate(store, content.Library(old), content.Library(new), registry(), allow=[event_id])
    assert all(r["allowed"] for r in allowed["blocking"] if r["kind"] == "event_provision_gone")
