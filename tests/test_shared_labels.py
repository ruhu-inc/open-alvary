"""S1 (Q04-T3, brief step 5): a record's change list and summary name no one text, so a part's label is
the one every public text that has it agrees on, never the first text's borrowed for the others."""

from types import SimpleNamespace

from retrieval.qualifications import labeller, shared_labeller


def part(locator, label, heading=None, parent=None, kind="section"):
    return SimpleNamespace(
        id=locator, locator=locator, label=label, heading=heading, parent_id=parent, kind=kind
    )


ENGLISH = [part("sec_2", "2."), part("sec_3", "3.")]
REVISED = [part("sec_2", "2."), part("sec_3", "3A."), part("sec_9", "9.")]


def test_a_label_every_text_agrees_on_is_shown_in_any_order():
    for structures in ([ENGLISH, REVISED], [REVISED, ENGLISH]):
        assert shared_labeller(structures, "act")("sec_2") == labeller(ENGLISH, "act")("sec_2") == "s. 2"


def test_texts_that_cite_a_part_differently_give_the_locator_in_any_order():
    assert labeller(ENGLISH, "act")("sec_3") != labeller(REVISED, "act")("sec_3")
    for structures in ([ENGLISH, REVISED], [REVISED, ENGLISH]):
        assert shared_labeller(structures, "act")("sec_3") == "sec_3"


def test_a_part_only_one_text_has_takes_that_texts_label_and_an_unknown_part_its_locator():
    for structures in ([ENGLISH, REVISED], [REVISED, ENGLISH]):
        label = shared_labeller(structures, "act")
        assert label("sec_9") == "s. 9" and label("sec_99") == "sec_99"
    assert shared_labeller([], "act")("sec_2") == "sec_2"
