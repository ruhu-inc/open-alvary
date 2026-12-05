"""The shared subject list oa-subjects-1 and its suggestions (schema.subjects; owner approved 2026-12-05)."""

from schema import subjects


def test_the_list_holds_22_areas_and_116_topics_with_unique_codes_and_checked_mappings():
    data = subjects.vocabulary()  # raises if any mapping names an unknown code
    assert len(data["areas"]) == 22
    assert sum(len(a["topics"]) for a in data["areas"]) == 116
    codes = list(subjects.labels())
    assert len(codes) == len(set(codes)) == 22 + 116
    assert subjects.labels()["finance.banking"] == "Banking and finance › Banking"


def test_a_reviewers_entry_becomes_a_subject_on_the_list_and_free_text_is_kept():
    assert subjects.as_subject("Banking and finance › Banking") == {
        "scheme": "oa-subjects-1",
        "code": "finance.banking",
        "label": "Banking and finance › Banking",
    }
    assert subjects.as_subject("tax.vat")["label"] == "Tax and customs › Value added tax"
    assert subjects.as_subject("Business › Telecommunication", "rw")["scheme"] == "rw-rlrc"
    assert subjects.as_subject("Fishing licences in lakes", "rw") == {
        "scheme": "free",
        "code": "fishing-licences-in-lakes",
        "label": "Fishing licences in lakes",
    }


def test_suggestions_come_from_the_official_classification_then_the_publisher_then_the_title():
    rw = subjects.suggest("rw", title="Law governing banks", official=["Business › Banking"])
    assert rw[0]["code"] == "finance.banking" and "RLRC" in rw[0]["reason"]
    gh = subjects.suggest("gh", "bog", "Directive on Mobile Money and Electronic Money")
    assert [s["code"] for s in gh] == ["finance.banking", "finance.payments"]
    assert gh[0]["reason"] == "published by bog"
    titled = subjects.suggest("za", "govza-acts", "Income Tax Amendment Act, 2024")
    assert titled[0]["code"] == "tax.income_tax"


def test_an_area_is_made_precise_by_a_later_suggestion_and_never_repeated():
    found = subjects.suggest("za", "sars-legal-counsel", "Value Added Tax Regulations")
    assert [s["code"] for s in found] == ["tax.vat"]
    assert "published by sars-legal-counsel" in found[0]["reason"]


def test_ratification_laws_go_to_treaties_and_at_most_three_are_suggested():
    found = subjects.suggest(
        "rw", title="Law approving the ratification of the loan agreement for the banking and energy sectors"
    )
    assert found[0]["code"] == "international.treaties" or "international.treaties" in [
        s["code"] for s in found
    ]
    assert len(found) <= 3


def test_the_picker_groups_topics_under_their_area():
    choices = subjects.choices()
    assert choices[0] == {
        "value": "Constitutional and state",
        "label": "Constitutional and state",
        "group": "Constitutional and state",
    }
    assert {
        "value": "Banking and finance › Banking",
        "label": "Banking",
        "group": "Banking and finance",
    } in choices
