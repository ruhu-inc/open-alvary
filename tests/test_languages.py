"""A law's language versions compared by their provisions (S2): what one has and another lacks."""

from workbench import languages, publication


def built(jurisdiction, language, *lines):
    units = [{"kind": "paragraph", "text": line} for line in lines]
    document = {"jurisdiction": jurisdiction, "type": "act", "language": language}
    return publication.build(document, [{"page": 4, "units": units}])


def test_a_provision_only_one_version_has_is_named_and_nothing_is_copied():
    first = languages.provisions(
        built("ng", "en", "1. Title.", "2. Insert: “9. A quoted provision.”", "3. A fee.", "4. End.")
    )
    second = languages.provisions(built("ng", "en", "1. Titre.", "2. Insérer.", "4. Fin."))
    assert [p["marker"] for p in first] == ["1.", "2.", "3.", "4."] and first[0]["page"] == 4
    answer = languages.compare({"en": first, "fr": second, "rw": []})
    assert answer["missing"] == {"en": [], "fr": ["3."]} and answer["unread"] == ["rw"]
    assert [row["number"] for row in answer["rows"]] == ["1.", "2.", "3.", "4."]
    assert [row["complete"] for row in answer["rows"]] == [True, True, False, True]
    assert answer["rows"][2]["versions"]["fr"] is None and answer["rows"][2]["versions"]["rw"] is None


def test_a_provision_the_first_version_lacks_is_placed_where_the_other_prints_it():
    first = languages.provisions(built("ng", "en", "1. One.", "3. Three."))
    second = languages.provisions(built("ng", "en", "1. One.", "2. Two.", "3. Three."))
    answer = languages.compare({"en": first, "fr": second})
    assert [row["number"] for row in answer["rows"]] == ["1.", "2.", "3."]
    assert answer["missing"] == {"en": ["2."], "fr": []}
