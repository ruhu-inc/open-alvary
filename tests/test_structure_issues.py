"""The structure issues a reviewer is asked to settle: which, in what order, in what words."""

from test_structure_editing import PATH, ready
from test_structure_followups import preview
from test_workbench import world as world  # noqa: F401

from workbench import publication, structure_issues
from workbench import structure_inventory as inventory

FINAL = [
    {
        "page": 1,
        "units": [
            {"kind": "paragraph", "marker": "1.", "text": "Short title.\n“2. Insert.\n3. Another.”\n2. End."},
            {"kind": "table", "caption": "SCHEDULE A", "rows": [["5. Item", "(a) Alpha"]]},
        ],
    }
]


def issues_of(final, followups=()):
    text = publication.build({"jurisdiction": "ng", "type": "act"}, final)
    return structure_issues.listed(
        text, inventory.compare(inventory.scan(final), text), list(followups)
    ), text


def test_each_kind_has_a_plain_sentence_and_only_the_choices_that_answer_it():
    issues, text = issues_of(FINAL)
    kinds = {i["kind"] for i in issues}
    assert {"possible_quotation", "marker_without_place"} <= kinds
    assert [(i["page"], i["unit"]) for i in issues] == sorted((i["page"], i["unit"]) for i in issues)
    assert len({i["id"] for i in issues}) == len(issues)
    for issue in issues:
        assert issue["sentence"].endswith(".") and "page 1" in issue["sentence"].lower()
        assert issue["state"] == "open" and issue["choices"]
        if issue["start_byte"] is None:
            # No place in the words: nothing that needs a place is offered.
            assert not {"start_here", "mark_quotation"} & set(issue["choices"])
        else:
            words = text.serialized.text.encode()[issue["start_byte"] : issue["end_byte"]].decode()
            assert words.startswith(issue["label"])
    quoted = next(i for i in issues if i["kind"] == "possible_quotation")
    assert "quotation marks" in quoted["sentence"] and quoted["choices"][0] == "keep_inside"
    table = next(i for i in issues if i["kind"] == "marker_without_place")
    assert table["choices"] == ["keep_inside", "refer"] and "original page" in table["sentence"]


def test_a_marker_at_a_boundary_is_not_an_issue_and_ids_do_not_move():
    issues, _ = issues_of(FINAL)
    assert all(i["label"] != "1." for i in issues)
    again, _ = issues_of(FINAL)
    assert [i["id"] for i in issues] == [i["id"] for i in again]


def test_a_recorded_reason_settles_a_marker_until_its_words_or_owner_change():
    issues, text = issues_of(FINAL)
    markers = inventory.compare(inventory.scan(FINAL), text)
    first = issues[0]
    kept = {"kind": "keep_marker", "marker": markers[first["marker"]], "open": False, "source_stale": False}
    assert first["id"] not in {i["id"] for i in issues_of(FINAL, [kept])[0]}
    assert first["id"] in {i["id"] for i in issues_of(FINAL, [kept | {"source_stale": True}])[0]}
    moved = kept | {"marker": kept["marker"] | {"owner": "sec_99"}}
    assert first["id"] in {i["id"] for i in issues_of(FINAL, [moved])[0]}


def test_a_referred_marker_stays_listed_as_waiting_with_nothing_to_choose():
    issues, text = issues_of(FINAL)
    markers = inventory.compare(inventory.scan(FINAL), text)
    first = issues[0]
    task = {"kind": "check_marker", "marker": markers[first["marker"]], "open": True, "source_stale": False}
    waiting = next(i for i in issues_of(FINAL, [task])[0] if i["id"] == first["id"])
    assert waiting["state"] == "referred" and waiting["choices"] == [] and waiting["blocks_approval"]
    closed = next(i for i in issues_of(FINAL, [task | {"open": False}])[0] if i["id"] == first["id"])
    assert closed["state"] == "open"


def test_a_provision_is_named_as_a_reviewer_says_it():
    _, text = issues_of(FINAL)
    section = next(n for n in text.structure.nodes if n.kind == "section")
    assert structure_issues.named(section) == "section 1"
    assert structure_issues.named(text.structure.root) == "the opening of the text"
    assert structure_issues.named(None) == "no provision"


def test_the_routes_list_issues_and_a_correction_or_a_reason_takes_one_off(world, monkeypatch):
    editor, _ = ready(world, monkeypatch)
    before = editor.get(PATH).json()
    issue = next(i for i in before["issues"] if i["kind"] == "number_inside_provision")
    assert "inside section 2" in issue["sentence"] and issue["choices"][0] == "start_here"
    answer = editor.post(
        PATH + "/preview",
        json={
            "base": before["base"],
            "reason": "Printed section",
            "operations": [{"start_section": issue["start_byte"]}],
        },
    )
    assert answer.is_success, answer.text
    assert issue["id"] not in {i["id"] for i in answer.json()["issues"]}
    # Nothing was saved: the issue is still there.
    assert issue["id"] in {i["id"] for i in editor.get(PATH).json()["issues"]}
    keep = preview(editor, {"kind": "keep_marker", "index": issue["marker"]}, "Quoted in the amendment.")
    assert editor.post(PATH, json=keep).is_success
    after = editor.get(PATH).json()
    assert issue["id"] not in {i["id"] for i in after["issues"]}
    assert len(after["issues"]) == len(before["issues"]) - 1
