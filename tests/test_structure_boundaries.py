"""Coverage, numbering and nesting in the claimed-reviewer structure editor."""

import pytest
from test_structure_editing import built

from workbench import publication
from workbench import structure_changes as changes
from workbench.structure_edits import apply_saved, basis, corrected


def split_at(text, marker, kind="section"):
    words = text.serialized.text
    return {"start_character": len(words[: words.index(marker)].encode("utf-16-le")) // 2, "kind": kind}


def verify(base, *ops):
    old = base.structure.canonical()
    result = corrected(base, list(ops))
    assert old == base.structure.canonical()
    assert base.text_sha256 == result.text_sha256
    raw = base.serialized.text.encode()
    spans = changes.partition(result)
    assert b"".join(raw[a:b] for a, b, _ in spans) == raw
    assert spans[0][0] == 0 and all(
        left[1] == right[0] for left, right in zip(spans, spans[1:], strict=False)
    )
    return {n.locator: n for n in result.structure.nodes}


def test_outer_split_rehomes_following_branch_across_pages():
    text = built(
        "14. Accounts", "(1) First.", "(2) Last.\n15. Report", "(1) Every year.", "(a) Submitted.", "16. Next"
    )
    nodes = verify(text, split_at(text, "15."))
    assert nodes["sec_15"].page_start == 3
    assert nodes["sec_15"].page_end == 5
    assert nodes["sec_14"].end == nodes["sec_14__subsec_2"].end == nodes["sec_15"].start
    assert nodes["sec_15__subsec_1__para_a"].parent is nodes["sec_15__subsec_1"]
    assert nodes["sec_16"].order == 2


def test_table_and_margin_note_travel_intact():
    text = publication.build(
        {"jurisdiction": "ng", "type": "act"},
        [
            {
                "page": 1,
                "units": [
                    {"kind": "paragraph", "text": "14. Accounts.\n15. Report."},
                    {"kind": "paragraph", "text": "(1) Every year.", "notes": ["Annual report"]},
                    {
                        "kind": "table",
                        "rows": [["Fees", "Charge"], ["16. Apples", ""]],
                        "cell_states": {"1,1": "illegible"},
                    },
                    {"kind": "paragraph", "text": "16. Next."},
                ],
            }
        ],
    )
    nodes = verify(text, split_at(text, "15."))
    assert nodes["sec_15__subsec_1__table_1"].parent is nodes["sec_15__subsec_1"]
    assert nodes["sec_15__subsec_1"].start == text.serialized.text.index("Annual")
    with pytest.raises(ValueError, match="tables"):
        corrected(text, [split_at(text, "16. Apples")])


def test_nested_inline_units_non_bmp_rtl_and_sequential_offsets():
    text = built("1. 🧭 مادة.\n(1) One.\n(2) Two.\n(a) First.\n(b) Last.\n(i) Item.\n2. Next.")
    ops = [
        split_at(text, k, kind)
        for k, kind in zip(
            ["(1)", "(2)", "(a)", "(b)", "(i)", "2."],
            ["subsection", "subsection", "paragraph", "paragraph", "subparagraph", "section"],
            strict=True,
        )
    ]
    nodes = verify(text, *ops)
    assert nodes["sec_1__subsec_2__para_b__subpara_i"].end == nodes["sec_2"].start
    assert nodes["sec_2"].page_start == 1
    with pytest.raises(ValueError, match="Change 2"):
        corrected(text, [ops[0], ops[0]])
    with pytest.raises(ValueError, match="Change 1"):
        corrected(text, [{"start_character": 4}])


def test_numbering_override_only_allows_printed_unclaimed_section():
    text = built("1. Pilot.\n3. Later.")
    op = split_at(text, "3.")
    with pytest.raises(ValueError, match="explained exception"):
        corrected(text, [op])
    assert "sec_3" in verify(text, op | {"numbering_exception": True})
    for bad in ("true", 1, None, []):
        with pytest.raises(ValueError):
            corrected(text, [op | {"numbering_exception": bad}])
    with pytest.raises(ValueError):
        corrected(text, [split_at(text, "Pilot") | {"numbering_exception": True}])
    assert "sec_1a" in verify(built("1. First. 1A. Added."), {"start_section": 10})


@pytest.mark.parametrize(
    "prefix",
    ["See section ", "As in s. ", "Art. ", "the year ", "“New text.\n", "«New text.\n", "'New text.\n"],
)
def test_prose_or_nested_quote_is_not_a_heading(prefix):
    text = built("1. " + prefix + "2. Shared.")
    with pytest.raises(ValueError):
        corrected(text, [split_at(text, "2.") | {"numbering_exception": True}])


def test_preexisting_correctly_signed_split_replays_but_no_new_inline_prose():
    text = built("1. Heading 2. Next.")
    ops = [split_at(text, "2.")]
    row = {"base_digest": basis(text, "a", "b"), "operations": ops}
    assert apply_saved(text, row, "a", "b", {}).structure.nodes[-1].locator == "sec_2"
    with pytest.raises(ValueError):
        corrected(text, ops)


def test_list_and_nested_merge_keep_printed_order():
    text = built("1. This list follows:", "2. Apples.", "3. Pears.", "4. Final.")
    op = {"scope": "list", "first": "sec_2", "last": "sec_3"}
    nodes = verify(text, op)
    assert [c.locator for c in nodes["sec_1"].children] == ["sec_1__para_2", "sec_1__para_3"]
    assert nodes["sec_4"].order == 1
    for bad in ({"first": "sec_1"}, {"last": "sec_1"}, {"first": {}}):
        with pytest.raises(ValueError):
            corrected(text, [op | bad])
    text = built("1. A.", "(1) One.", "2. Two.", "(2) Last.", "3. End.")
    nodes = verify(text, {"merge_previous": "sec_2"})
    assert nodes["sec_1__subsec_2"].parent is nodes["sec_1"]
    assert nodes["sec_1"].page_end == 4
    assert nodes["sec_3"].order == 1


def test_relink_does_not_accept_a_number_in_an_unrelated_schedule():
    from test_v1_text import UNITS

    units = [
        UNITS[0],
        {"kind": "paragraph", "text": "Arrangement of Sections"},
        {"kind": "list_item", "marker": "1.", "text": "Loans"},
        *UNITS[1:],
    ]
    text = publication.build({"jurisdiction": "ng", "type": "act"}, [{"page": 1, "units": units}])
    target = next(
        n for n in text.structure.nodes if n.parent and n.parent.kind == "schedule" and n.label == "1."
    )
    target.kind = "section"
    with pytest.raises(ValueError, match="contradicted"):
        corrected(text, [{"entry": "contents__entry_1", "target": target.locator}])
