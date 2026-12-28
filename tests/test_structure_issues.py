"""The structure issues a reviewer is asked to settle: which, in what order, in what words."""

import copy

from test_structure_editing import PATH, ready
from test_structure_followups import preview
from test_workbench import world as world  # noqa: F401

from workbench import looks, page_hints, publication, structure, structure_issues, structure_words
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
    assert kinds == {"number_inside_provision", "marker_without_place"}
    assert [(i["page"], i["unit"]) for i in issues] == sorted((i["page"], i["unit"]) for i in issues)
    assert len({i["id"] for i in issues}) == len(issues)
    for issue in issues:
        assert issue["sentence"].endswith(".") and "page 1" in issue["sentence"].lower()
        assert issue["state"] == "open" and issue["choices"]
        # A correction is offered only where the rules would accept it.
        assert ("start_here" in issue["choices"]) == bool(issue["starts"])
        if issue["start_byte"] is None:
            # No place in the words: nothing that needs a place is offered.
            assert not {"start_here", "mark_quotation"} & set(issue["choices"])
        else:
            words = text.serialized.text.encode()[issue["start_byte"] : issue["end_byte"]].decode()
            assert words.startswith(issue["label"])
    table = next(i for i in issues if i["kind"] == "marker_without_place")
    # The two numbers of one table are one question.
    assert table["choices"] == ["keep_inside", "edit_page", "show_each"]
    assert "page editor" in table["sentence"] and [m["label"] for m in table["members"]] == ["5.", "(a)"]
    assert all(m["choices"][:2] == ["keep_inside", "edit_page"] for m in table["members"])


def test_a_marker_at_a_boundary_is_not_an_issue_and_ids_do_not_move():
    issues, _ = issues_of(FINAL)
    assert all(i["label"] != "1." for i in issues)
    again, _ = issues_of(FINAL)
    assert [i["id"] for i in issues] == [i["id"] for i in again]


def test_a_recorded_reason_settles_a_marker_until_its_words_or_owner_change():
    issues, text = issues_of(FINAL)
    markers = inventory.compare(inventory.scan(FINAL), text)
    first = issues[0]
    kept = {
        "kind": "keep_marker",
        "markers": [markers[i] for i in first["markers"]],
        "open": False,
        "file_changed": False,
    }
    assert first["id"] not in {i["id"] for i in issues_of(FINAL, [kept])[0]}
    assert first["id"] in {i["id"] for i in issues_of(FINAL, [kept | {"file_changed": True}])[0]}
    moved = kept | {"markers": [m | {"owner": "sec_99"} for m in kept["markers"]]}
    assert first["id"] in {i["id"] for i in issues_of(FINAL, [moved])[0]}


def test_a_number_in_a_paragraph_joined_across_a_page_break_has_its_place():
    """It is not a question: the reviewer joined the two parts, and each begins at a known byte."""
    for dash, extra in ((" ", {}), ("-", {"dehyphenate": True}), ("-", {"keep_hyphen": True})):
        final = act(
            "1. This Act is the Example Act.", f"2. The fées are\n(a) for a shop; and\n(b) for a st{dash}"
        )
        joined = {"kind": "paragraph", "text": "all.\n(c) for a van.", "continues_previous": True} | extra
        final.append({"page": final[-1]["page"] + 1, "units": [joined]})
        text = publication.build({"jurisdiction": "ng", "type": "act"}, final)
        assert not text.errors
        raw = text.serialized.text.encode()
        for marker in inventory.compare(inventory.scan(final), text):
            assert raw[marker["byte"] :].decode().startswith(marker["label"]), marker
        assert "marker_without_place" not in {
            i["kind"]
            for i in structure_issues.listed(text, inventory.compare(inventory.scan(final), text), [])
        }


def test_a_reason_is_about_the_passage_and_not_the_whole_document():
    issues, text = issues_of(FINAL)
    markers = inventory.compare(inventory.scan(FINAL), text)
    first = issues[0]
    kept = {"kind": "keep_marker", "markers": [markers[i] for i in first["markers"]], "file_changed": False}
    elsewhere = copy.deepcopy(FINAL)
    elsewhere[-1]["units"].append({"kind": "paragraph", "text": "Printed by the Government Printer."})
    assert first["id"] not in {i["id"] for i in issues_of(elsewhere, [kept])[0]}
    changed = [m | {"passage": "other words"} for m in kept["markers"]]
    assert first["id"] in {i["id"] for i in issues_of(FINAL, [kept | {"markers": changed}])[0]}


def test_a_referred_marker_stays_listed_as_waiting_with_nothing_to_choose():
    issues, text = issues_of(FINAL)
    markers = inventory.compare(inventory.scan(FINAL), text)
    first = issues[0]
    task = {
        "kind": "check_marker",
        "markers": [markers[i] for i in first["markers"]],
        "open": True,
        "file_changed": False,
    }
    waiting = next(i for i in issues_of(FINAL, [task])[0] if i["id"] == first["id"])
    assert waiting["state"] == "referred" and waiting["choices"] == ["close_referral"]
    assert waiting["blocks_approval"] and waiting["task"] is None
    closed = next(i for i in issues_of(FINAL, [task | {"open": False}])[0] if i["id"] == first["id"])
    assert closed["state"] == "open"


def test_a_provision_is_named_as_a_reviewer_says_it():
    _, text = issues_of(FINAL)
    section = next(n for n in text.structure.nodes if n.kind == "section")
    named = structure_words.named
    assert named(section) == "section 1"
    assert named(text.structure.root) == "the opening of the text"
    assert named(None) == "no provision"
    # A label that prints the word is not given it twice.
    for kind, label, words in (
        ("article", "Article One", "Article One"),
        ("article", "Art. 68", "Art. 68"),
        ("article", "Ingingo ya 8:", "Ingingo ya 8"),
        ("schedule", "SCHEDULE", "SCHEDULE"),
        ("paragraph", "(a)", "paragraph (a)"),
    ):
        assert named(structure.Node(kind, "x", label=label)) == words


def test_the_routes_list_issues_and_a_correction_or_a_reason_takes_one_off(world, monkeypatch):
    editor, _ = ready(world, monkeypatch)
    before = editor.get(PATH).json()
    # A section's own number under its heading is where it belongs: a marker, never an issue.
    own = [i for i, m in enumerate(before["markers"]) if m["status"] == "label after opening material"]
    assert own and not {n for i in before["issues"] for n in i["markers"]} & set(own)
    issue = next(i for i in before["issues"] if i["kind"] == "number_inside_provision")
    assert "inside section 2" in issue["sentence"] and issue["choices"][0] == "start_here"
    assert issue["starts"] == ["section"]
    answer = editor.post(
        PATH + "/preview",
        json={
            "base": before["base"],
            "reason": "Printed section",
            "operations": [{"start_section": issue["start_byte"]}],
        },
    )
    assert answer.is_success, answer.text
    assert answer.json()["saveable"]
    assert issue["id"] not in {i["id"] for i in answer.json()["issues"]}
    # A look without a reason shows the same consequences and cannot be saved.
    look = editor.post(
        PATH + "/preview",
        json={"base": before["base"], "reason": "", "operations": [{"start_section": issue["start_byte"]}]},
    )
    assert look.is_success and not look.json()["saveable"]
    assert look.json()["changed_parts"] == answer.json()["changed_parts"]
    refused = editor.post(
        PATH,
        json={
            "base": before["base"],
            "reason": "",
            "operations": [{"start_section": issue["start_byte"]}],
            "command": look.json()["command"],
            "comparison": look.json()["comparison"],
        },
    )
    assert refused.status_code == 422 and "reason" in refused.text.lower()
    assert (
        editor.post(
            PATH + "/preview", json={"base": before["base"], "reason": " ", "operations": []}
        ).status_code
        == 422
    )
    # Nothing was saved: the issue is still there.
    assert issue["id"] in {i["id"] for i in editor.get(PATH).json()["issues"]}
    keep = preview(editor, {"kind": "keep_marker", "indexes": issue["markers"]}, "Quoted in the amendment.")
    assert editor.post(PATH, json=keep).is_success
    after = editor.get(PATH).json()
    assert issue["id"] not in {i["id"] for i in after["issues"]}
    assert len(after["issues"]) == len(before["issues"]) - 1


def test_a_stored_contents_destination_is_checked_against_the_printed_words():
    """S3.1, S3-T1: only the stored destination is changed; every menu and lookup still answers."""
    lines = ["ARRANGEMENT OF SECTIONS", "1. Short title", "2. Amendment", "3. Commencement"]
    final = [
        {
            "page": 1,
            "units": [{"kind": "heading", "text": lines[0]}]
            + [{"kind": "paragraph", "text": line} for line in lines[1:]]
            + [
                {"kind": "paragraph", "text": "ENACTED by the National Assembly—"},
                {"kind": "paragraph", "text": "1. This Act is the Example Act."},
                {"kind": "paragraph", "text": "2. Insert the following section:\n“3. A new fee.”"},
                {"kind": "paragraph", "text": "3. This Act commences on 1 July."},
            ],
        }
    ]
    text = publication.build({"jurisdiction": "ng", "type": "act"}, final)
    root = text.structure.root
    entries = [n for n in root.walk() if n.kind == "contents_entry"]
    assert [e.target for e in entries] == ["sec_1", "sec_2", "sec_3"]
    assert inventory.destinations(text.serialized, root) == []

    entries[2].target = "sec_2"  # another provision, though it does print “3.” inside its quotation
    (wrong,) = inventory.destinations(text.serialized, root)
    assert (wrong.level, wrong.code, wrong.page, wrong.unit) == ("error", "contents_wrong", 1, 3), wrong
    assert wrong.message == ("The contents list opens “3.” at 2., where “3” is not the printed number")
    quoted = structure.Node(
        "quotation", "sec_2__quote", parent=next(n for n in root.walk() if n.locator == "sec_2")
    )
    quoted.start, quoted.end = text.serialized.text.encode().index("“3.".encode()), 10_000
    quoted.parent.children.append(quoted)
    entries[2].target = quoted.locator
    (wrong,) = inventory.destinations(text.serialized, root)
    assert wrong.message.endswith("quoted words")
    entries[2].target = "sec_99"  # no such provision: reported as unmatched, not as wrong
    assert inventory.destinations(text.serialized, root) == []


def act(*lines, **unit):
    """A made-up Act of one page, one paragraph a line, after its enacting words."""
    lines = ("ENACTED by the National Assembly—", *lines)
    return [
        {
            "page": 1,
            "units": [{"kind": "paragraph", "text": line} for line in lines] + ([unit] if unit else []),
        }
    ]


def set_aside(final, kind="act", jurisdiction="ng"):
    text = publication.build({"jurisdiction": jurisdiction, "type": kind}, final)
    markers = inventory.compare(inventory.scan(final), text)
    return structure_issues.set_aside(text, markers), structure_issues.listed(text, markers, [])


def test_a_number_that_cannot_open_a_provision_is_counted_and_not_asked_about():
    aside, issues = set_aside(
        act(
            "1. This Act is the Example Act.",
            "2. The Board acts under\nSection 1 of this Act and subsections (7) and\n(8) of this Act.",
            kind="table",
            rows=[["(1) Short title", "(2) Long title", "(3) Summary"], ["Example", "Example Act", "Fees"]],
        )
    )
    assert aside == {"references to a provision": 2, "column numbers": 3} and issues == []


def test_items_inside_an_article_are_never_provisions_of_a_rwandan_law():
    final = [
        {
            "page": 1,
            "units": [
                {"kind": "heading", "text": "Article One: Purpose"},
                {
                    "kind": "paragraph",
                    "text": "This Law has two purposes:\n1º the first;\n(a) an item;\n(b) another.",
                },
                {"kind": "heading", "text": "Article 2: Commencement"},
                {"kind": "paragraph", "text": "This Law comes into force today."},
            ],
        }
    ]
    aside, issues = set_aside(final, "law", "rw")
    assert issues == [] and aside.get("items listed inside an article", 0) >= 2


def test_a_heading_with_a_misread_number_is_still_asked_about():
    lines = ["Article One: Purpose", "The purpose.\nARTICLE er 1er :\nMore words."]
    final = [
        {"page": 1, "units": [{"kind": "heading", "text": lines[0]}, {"kind": "paragraph", "text": lines[1]}]}
    ]
    aside, issues = set_aside(final, "law", "rw")
    assert "references to a provision" not in aside
    assert any(i["label"].startswith("ARTICLE") for i in issues)


def test_a_number_the_contents_list_wants_leads_to_the_page_editor():
    """“3.” at the end of section 2: its words are on the next line, in another paragraph."""
    final = act(
        "1. This Act is the Example Act.", "2. The Board meets monthly.\n3.", "The Minister may make rules."
    )
    contents = ["ARRANGEMENT OF SECTIONS", "1. Short title", "2. Meetings", "3. Rules"]
    final[0]["units"][:0] = [{"kind": "paragraph", "text": line} for line in contents]
    _, issues = set_aside(final)
    (issue,) = [i for i in issues if i["label"] == "3."]
    assert issue["choices"][0] == "edit_page" and issue["starts"] == []
    assert "at the end of section 2" in issue["sentence"]
    assert "page editor" in issue["sentence"] and issue["sentence"].endswith(
        "The contents list has this number."
    )
    # The contents entry it leaves unmatched is the same question, asked once.
    assert not any(i["kind"] == "contents_unmatched" for i in issues)


def test_numbers_run_together_are_one_issue_and_one_reason_settles_them():
    final = act(
        "1. This Act is the Example Act.", "2. The fees are\nA. ten,\nB. twenty,\nC. thirty,\nD. forty."
    )
    text = publication.build({"jurisdiction": "ng", "type": "act"}, final)
    markers = inventory.compare(inventory.scan(final), text)
    issues = structure_issues.listed(text, markers, [])
    (group,) = [i for i in issues if i["members"]]
    assert len(group["markers"]) == len(group["members"]) >= 3 and "show_each" in group["choices"]
    kept = {
        "kind": "keep_marker",
        "markers": [markers[i] for i in group["markers"]],
        "open": False,
        "file_changed": False,
    }
    assert not {m["id"] for m in group["members"]} & {
        i["id"] for i in structure_issues.listed(text, markers, [kept])
    }


def test_a_section_number_among_list_items_is_asked_by_itself_and_a_run_of_them_together():
    """“3.” before "A." to "D." can start a section; "3." to "6." are a contents list read as the body."""
    items = "\nA. ten,\nB. twenty,\nC. thirty,\nD. forty."
    _, issues = set_aside(act("1. This Act is the Example Act.", "2. The fees are set.\n3. They are" + items))
    assert [(i["label"], i["starts"], len(i["members"])) for i in issues] == [
        ("3.", ["section"], 0),
        ("A.", [], 4),
    ]
    _, issues = set_aside(
        act("1. This Act is the Example Act.", "2. Fees\n3. Rules\n4. Forms\n5. Costs\n6. Repeal")
    )
    assert [(i["label"], len(i["members"])) for i in issues] == [("3.", 4)]


def test_a_repeated_number_the_page_prints_is_answered_by_looking():
    final = act("1. This Act is the Example Act.", "2. The Board shall—", "(a) meet;", "(a) report.")
    text = publication.build({"jurisdiction": "ng", "type": "act"}, final)
    markers = inventory.compare(inventory.scan(final), text)
    (issue,) = [i for i in structure_issues.listed(text, markers, []) if i["kind"] == "repeated_locator"]
    assert issue["sentence"] == "Page 1: section 2(a) occurs more than once. Is the number misread?"
    assert "as_printed" in issue["choices"] and issue["warning"] in looks.keys(text)
    assert not any(
        i["kind"] == "repeated_locator"
        for i in structure_issues.listed(text, markers, [], frozenset({issue["warning"]}))
    )


def test_a_contents_list_read_as_one_paragraph_leads_to_the_page_and_not_to_a_correction():
    listed = [f"{n}. Heading number {n}." for n in range(1, 9)]
    body = [{"kind": "paragraph", "text": f"{n}. The Board shall do thing {n}."} for n in range(1, 9)]

    def pages(contents):
        front = [{"kind": "paragraph", "text": w} for w in ("ARRANGEMENT OF SECTIONS", "SECTION :")]
        opening = [{"kind": "paragraph", "text": "ENACTED by the National Assembly—"}]
        return [
            {"page": 3, "units": [*front, *({"kind": "list_item", "text": w} for w in contents)]},
            {"page": 5, "units": [*opening, *body]},
        ]

    issues, text = issues_of(pages([" ".join(listed)]))
    first = next(i for i in issues if i["kind"] == "contents_unclosed")
    assert first["page"] == 3 and first["choices"] == ["edit_page", "as_printed", "mark_range"]
    assert "on page 3 was read as one paragraph" in first["sentence"]
    assert page_hints.pages(text) == {"joined": [3], "pictures": []}

    # Each entry on its own line, as printed: the contents are contents, and the sections are the law's.
    issues, text = issues_of(pages(listed))
    assert not [i for i in issues if i["kind"] == "contents_unclosed"]
    assert sum(n.kind == "section" for n in text.structure.nodes) == 8
    assert page_hints.pages(text) == {"joined": [], "pictures": []}
