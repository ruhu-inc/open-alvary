"""Whether two entries are one thing (GRF-10): what suggests a pair, what a finding must show, who decides it,
that a changed entry brings it back, and that nothing public or already issued is touched (GRF-T10)."""

import json
import random

import pytest
from sqlalchemy import insert
from test_editorial import reading
from test_workbench import signed_in

from api import courts
from workbench import admin, content, identity
from workbench.store import Store, citation_revision, connect, now

EVIDENCE = "https://example.org/register"
RECORDS = {
    # The same judgment uploaded twice, its title spelt two ways.
    "ng-made-up-obi-v-state": {"title": "Obi v State", "date": "2019-04-30", "suit_no": "SC/1/2019"},
    "ng-made-up-obi-v-state-r2": {"title": "Obi v. The State", "date": "2019-04-30", "suit_no": "SC/1/2019",
                                  "likely_duplicates": ["ng-made-up-obi-v-state"]},
    # The same title and day, and another matter.
    "ng-made-up-ex-parte-a": {"title": "Ex parte Ade", "date": "2020-01-02", "suit_no": "FHC/7/2020"},
    "ng-made-up-ex-parte-b": {"title": "Ex Parte: Adé", "date": "2020-01-02", "suit_no": "FHC/9/2020"},
    "gh-made-up-obi-v-state": {"title": "Obi v State", "date": "2019-04-30", "jurisdiction": "gh"},
    "ng-made-up-notice": {"title": "إشعار رسمي", "date": "2021-01-01", "language": "ar"},
    "ng-made-up-notice-en": {"title": "Official notice", "date": "2021-01-01"},
}  # fmt: skip
OBI = ("ng-made-up-obi-v-state", "ng-made-up-obi-v-state-r2")
ADE = ("ng-made-up-ex-parte-a", "ng-made-up-ex-parte-b")


def court(court_id, name, **more):
    return {"id": court_id, "name": name, "level": "superior", "sources": ["law"], **more}


REGISTERS = [
    courts.CourtRegister.model_validate(
        {
            "jurisdiction": place,
            "sources": [{"id": "law", "title": "Made-up Courts Act", "url": EVIDENCE}],
            "courts": listed,
        }
    )
    for place, listed in {
        "ng": [
            court("ng-old", "Made-up Revenue Court", valid_until="1990-01-01"),
            court("ng-new", "Made-up Tax Court", valid_from="1990-01-01"),
            court("ng-high", "Made-up High Court"),
        ],
        "cm": [
            court("cm-high", "Made-up High Court"),
            court("cm-haute", "Haute cour fictive"),
        ],
    }.items()
]


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(identity, "_registers", lambda: REGISTERS)
    store = Store(connect(f"sqlite:///{tmp_path / 'workbench.db'}"))
    for name, roles, agent in (
        ("reviewer", {"reviewer"}, False),
        ("approver", {"reviewer", "approver"}, False),
        ("agent", {"reviewer"}, True),
    ):
        store.add_operator(f"{name}@example.org", name.title(), roles, agent=agent)
    return store, library_of(tmp_path, monkeypatch, RECORDS)


def library_of(folder, monkeypatch, records):
    documents = [
        {"id": i, "type": "judgment", "jurisdiction": "ng", "language": "en", "page_count": 1,
         "url": f"https://example.org/{i}.pdf", **record}
        for i, record in records.items()
    ]  # fmt: skip
    for document in documents:
        (folder / f"{document['id']}.reading.json").write_text(json.dumps(reading()))
    manifest = {"collection": "first", "jurisdiction": "ng", "documents": documents}
    monkeypatch.setattr(content.first_collection, "load_manifest", lambda: manifest)
    return content.Library(folder)


def people(world):
    return {n: signed_in(world, f"{n}@example.org") for n in ("reviewer", "approver", "agent")}


def look(browser, pair, kind="record"):
    return browser.get(f"/api/identity/{kind}", params={"a": pair[0], "b": pair[1]})


def propose(browser, pair, finding, kind="record", **more):
    seen = look(browser, pair, kind).json()
    body = {
        "finding": finding, "reason": "Read side by side", "facts_sha256": seen["facts_sha256"],
        "conflicts": seen["conflicts"], "expected_revision": seen["history"][0]["revision"] if seen["history"] else None,
        **({"first": pair[0], "evidence_url": EVIDENCE, "period_from": "2019"} if finding == "same" else {}),
        **more,
    }  # fmt: skip
    return browser.post(f"/api/identity/{kind}", params={"a": pair[0], "b": pair[1]}, json=body)


def decide(browser, pair, decision="checked", kind="record", **more):
    seen = look(browser, pair, kind).json()
    body = {"revision": seen["history"][0]["revision"], "decision": decision, **more}
    return browser.post(f"/api/identity/{kind}/decision", params={"a": pair[0], "b": pair[1]}, json=body)


def found(p, pair, finding, kind="record", **more):
    made = propose(p["agent"], pair, finding, kind, **more)
    assert made.status_code == 200, made.json()
    checked = decide(p["approver"], pair, kind=kind)
    assert checked.status_code == 200, checked.json()


def test_a_suggestion_brings_a_pair_and_says_nothing_of_it(world):
    seen = people(world)["reviewer"].get("/api/identity").json()
    pairs = {(p["kind"], p["one"], p["other"]): p for p in seen["pairs"]}
    assert set(pairs) == {
        ("record", *OBI),
        ("record", *ADE),  # the same words once case, accents and marks are out of the way
        ("court", "cm:cm-high", "ng:ng-high"),
    }  # nothing across places for a record, and nothing for a name in another language
    assert {p["state"] for p in pairs.values()} == {"suggested"} and seen["counts"] == {"suggested": 3}
    assert pairs[("record", *OBI)]["method"] == "collection" and pairs[("record", *ADE)]["method"] == "title"


def test_the_two_are_shown_as_printed_with_what_differs(world):
    p = people(world)["reviewer"]
    seen = look(p, tuple(reversed(ADE))).json()  # either way round is the same pair
    assert [e["name"] for e in seen["entries"]] == ["Ex parte Ade", "Ex Parte: Adé"]
    assert seen["conflicts"] == ["name", "number"] and seen["impossible"] is None
    notice = look(p, ("ng-made-up-notice", "ng-made-up-notice-en")).json()
    assert [e["script"] for e in notice["entries"]] == ["Arabic", "Latin"]
    assert "translation" in notice["impossible"]
    assert look(p, ("ng-made-up-notice", "ng-none")).status_code == 404
    assert look(p, (OBI[0], OBI[0])).status_code == 422


@pytest.mark.parametrize(
    ("pair", "kind", "change", "why"),
    [
        (OBI, "record", {"evidence_url": ""}, "Give the address"),
        (OBI, "record", {"period_from": ""}, "Give the year"),
        (OBI, "record", {"first": None}, "Choose which ID stays"),
        (OBI, "record", {"reason": " "}, "The reason is needed"),
        (OBI, "record", {"conflicts": []}, "answer every fact that differs"),
        ((OBI[0], "gh-made-up-obi-v-state"), "record", {}, "different places"),
        (("ng-made-up-notice", "ng-made-up-notice-en"), "record", {}, "different languages"),
        (("ng:ng-old", "ng:ng-new"), "court", {}, "never sat at the same time"),
        (("cm:cm-high", "ng:ng-high"), "court", {}, "different places"),
    ],
)
def test_the_same_needs_evidence_of_one_entry_in_one_period(world, pair, kind, change, why):
    refused = propose(people(world)["reviewer"], pair, "same", kind, **change)
    assert refused.status_code == 422 and why in refused.json()["message"]


def test_another_account_that_approves_decides_it(world):
    p = people(world)
    assert propose(p["approver"], OBI, "same").status_code == 200
    assert decide(p["approver"], OBI).status_code == 403  # its own
    assert decide(p["reviewer"], OBI).status_code == 403
    assert decide(p["agent"], OBI).status_code == 403
    assert propose(p["reviewer"], OBI, "distinct", expected_revision=None).status_code == 409  # written since
    assert propose(p["reviewer"], OBI, "distinct").status_code == 200
    assert decide(p["approver"], OBI, "rejected").status_code == 422  # it says why
    assert decide(p["approver"], OBI, "rejected", reason="One suit number").status_code == 200
    seen = look(p["reviewer"], OBI).json()
    assert seen["state"] == "rejected" and seen["in_force"] is None
    # What was looked at and turned down stays, with how it was found and why.
    assert [r["finding"] for r in seen["history"]] == ["distinct", "same"]
    assert seen["history"][0]["method"] == "collection"
    assert seen["history"][0]["decision"]["reason"] == "One suit number"


def test_a_change_to_either_entry_brings_the_finding_back(world, tmp_path, monkeypatch):
    store, _ = world
    p = people(world)
    found(p, OBI, "same")
    assert identity.merges(store, world[1], "ng") == [
        {"kept": OBI[0], "merged": OBI[1], "decided_by": "approver@example.org"}
    ]
    changed = {**RECORDS, OBI[1]: {**RECORDS[OBI[1]], "suit_no": "SC/2/2019"}}
    later = store, library_of(tmp_path, monkeypatch, changed)
    p = people(later)
    assert look(p["reviewer"], OBI).json()["state"] == "changed"
    assert identity.merges(*later, "ng") == []  # not acted on until it is looked at again
    [row] = identity.export(*later)
    assert row["in_force"] is False
    propose(p["reviewer"], OBI, "distinct")
    changed[OBI[1]]["suit_no"] = "SC/3/2019"
    p = people((store, library_of(tmp_path, monkeypatch, changed)))
    refused = decide(p["approver"], OBI)
    assert refused.status_code == 409 and "changed since this was proposed" in refused.json()["message"]


def test_findings_in_force_never_contradict_one_another(world, tmp_path, monkeypatch):
    three = {f"ng-made-up-{n}": {"title": f"Copy {n}", "date": "2019-04-30"} for n in ("a", "b", "c")}
    p = people((world[0], library_of(tmp_path, monkeypatch, three)))
    a, b, c = three
    found(p, (a, b), "same")  # b goes to a
    propose(p["agent"], (b, c), "same", first=b)
    assert "is itself the same as" in decide(p["approver"], (b, c)).json()["message"]
    found(p, (b, c), "distinct")
    propose(p["agent"], (a, c), "same")
    assert "is found to be different from" in decide(p["approver"], (a, c)).json()["message"]


def test_what_a_merge_would_touch_is_counted_before_it_is_confirmed(world):
    store, _ = world
    for number, cited in ((1, OBI[1]), (2, OBI[1]), (3, OBI[1] + "-other")):
        with store.engine.begin() as db:
            db.execute(insert(citation_revision).values(
                citation_id=f"cit_{number}", work=ADE[0], act_id=ADE[0], revision=1, status="proposed",
                citation={"cited_work": cited}, author="reviewer@example.org", created_at=now()))  # fmt: skip
    kept, gone = look(people(world)["reviewer"], OBI).json()["affected"]
    assert (kept["citations"], gone["citations"]) == (0, 2)  # an ID that only starts the same is another
    assert gone["texts"] == 1 and gone["changes"] == 0


def test_a_merge_already_made_is_not_taken_back(world, tmp_path, monkeypatch):
    store, _ = world
    p = people(world)
    found(p, OBI, "same")
    folded = {k: v for k, v in RECORDS.items() if k != OBI[1]}
    folded[OBI[0]] = {**folded[OBI[0]], "merged_ids": [OBI[1]]}
    later = store, library_of(tmp_path, monkeypatch, folded)
    p = people(later)
    assert look(p["reviewer"], OBI).json()["state"] == "merged"
    refused = decide(p["approver"], OBI, "withdrawn", reason="Two judgments after all")
    assert refused.status_code == 409 and "cannot be taken back yet" in refused.json()["message"]
    assert identity.merges(*later, "ng") == []  # nothing left to do


def test_the_identity_fixture_merges_and_reverses_privately_and_rebuilds_the_same(world, capsys, monkeypatch):
    """GRF-T10, its private part: two courts of one name, a successor, one court under two languages' names
    and a pair that cannot be settled; a merge confirmed and reversed; and the same result in any order."""
    store, library = world
    p = people(world)
    before = [dict(d) for d in library.documents()]
    found(p, ("cm:cm-high", "ng:ng-high"), "distinct", "court")
    found(p, ("ng:ng-new", "ng:ng-old"), "successor", "court", first="ng:ng-old")
    found(p, ("cm:cm-haute", "cm:cm-high"), "same", "court", first="cm:cm-high")
    found(p, ADE, "unresolved")
    found(p, ("ng-made-up-notice", "ng-made-up-notice-en"), "related_edition")
    found(p, OBI, "same")
    merged = identity.export(store, library)
    assert decide(p["approver"], OBI, "withdrawn", reason="Two hearings").status_code == 200
    after = identity.export(store, library)
    assert [f for f in merged if tuple(f["pair"]) != OBI] == after and len(after) == 5
    seen = look(p["reviewer"], OBI).json()
    assert seen["state"] == "withdrawn"
    # What was decided before stays as it was written, under the same IDs.
    assert [r["decision"]["decision"] for r in seen["history"]] == ["withdrawn", "checked"]
    assert identity.merges(store, library, "ng") == [] and library.documents() == before

    # The same decisions, read in any order, are the same result: unsettled pairs and all.
    with store.engine.connect() as db:
        every = identity.histories(db)
    items = list(every.items())
    random.Random(7).shuffle(items)
    monkeypatch.setattr(identity, "histories", lambda db, pairs=None: dict(items))
    assert identity.export(store, library) == after
    assert sum(f["finding"] == "unresolved" for f in after) == 1

    # The export survives a round trip whole, and is refused without its evidence state or its reason.
    told = json.loads(json.dumps(after, ensure_ascii=False))
    assert [identity.Finding.model_validate(f).model_dump(mode="json") for f in told] == after
    notice = next(f for f in told if f["finding"] == "related_edition")
    assert notice["names"][0] == "إشعار رسمي" and notice["period"] == [None, None]
    for lost in ("in_force", "reason", "period", "conflicts", "evidence_url"):
        with pytest.raises(ValueError, match="Field required"):
            identity.Finding.model_validate({k: v for k, v in notice.items() if k != lost})


def test_the_merges_command_prints_what_the_preparation_reads(world, capsys, monkeypatch):
    store, library = world
    found(people(world), OBI, "same")
    monkeypatch.setattr(admin, "Store", lambda _: store)
    monkeypatch.setattr(admin, "engine_from_environment", lambda: None)
    monkeypatch.setattr(content, "Library", lambda: library)
    assert admin.main(["identity-merges", "ng"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["merged"] == OBI[1]


def test_the_real_registers_bring_only_courts_that_share_a_name():
    pairs = identity.suggestions(type("Empty", (), {"documents": lambda self: []})())
    listed = identity._courts()
    assert pairs and all(
        identity.folded(listed[one]["name"]) == identity.folded(listed[other]["name"])
        for _, one, other in pairs
    )
