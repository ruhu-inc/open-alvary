"""Every kind a country's catalogue or reader can give maps to a record type (schema.kinds; owner
approved the crosswalk and the six new types on 2026-12-05)."""

import pytest

from schema import kinds
from schema.record import FAMILIES


def valid(found):
    family, type_, _ = found
    return family in FAMILIES and type_ in FAMILIES[family][1]


def test_every_entry_of_the_crosswalk_is_a_record_type():
    for table in (kinds.DEFAULT, *kinds.BY_COUNTRY.values()):
        for kind, found in table.items():
            assert valid(found), kind


@pytest.mark.parametrize(
    "country, types",
    [
        ("gh", "ingestion.countries.gh:TYPES"),
        ("za", "ingestion.countries.za:TYPES"),
        ("ng", "ingestion.nigeria:TYPES"),
        ("tz", "ingestion.countries.tz:TYPES"),
        ("ohada", "ingestion.countries.ohada:TYPES"),
    ],
)
def test_every_kind_a_catalogue_gives_maps(country, types):
    import importlib

    module, name = types.split(":")
    try:
        listed = getattr(importlib.import_module(module), name)
    except ModuleNotFoundError:
        pytest.skip(f"{module} not built yet")
    missing = [k for k in listed if kinds.record_kind(country, k) is None]
    assert missing == []


def test_every_kind_rwandas_and_nigerias_readers_give_maps():
    from ingestion import ng_volumes, rw_gazette, rwanda

    for kind in {*rw_gazette.KIND.values(), *rwanda.KINDS.values()}:
        assert kinds.record_kind("rw", kind), kind
    for _, kind in ng_volumes.KINDS:
        assert kinds.record_kind("ng", kind), kind


def test_the_same_word_means_what_each_country_means_by_it():
    assert kinds.record_kind("gh", "notice") == ("subsidiary_legislation", "regulatory_notice", None)
    assert kinds.record_kind("za", "notice") == ("subsidiary_legislation", "government_notice", "gn")
    assert kinds.record_kind("ke", "notice")[1] == "legal_notice"
    assert kinds.record_kind("gh", "decree") == ("legislation", "decree_law", None)
    assert kinds.record_kind("rw", "decree") == ("executive_instrument", "decree", None)
    # A regulator's directive is subsidiary legislation, not a regional body's directive; a regulator's
    # guideline is guidance, not international soft law.
    assert kinds.record_kind("gh", "directive")[0] == "subsidiary_legislation"
    assert kinds.record_kind("ng", "guideline") == ("official_document", "guidance", None)
    assert kinds.record_kind("gh", "constitutional_instrument")[2] == "ci"
    assert kinds.record_kind("gh", "executive_instrument")[2] == "ei"
    assert kinds.record_kind("gh", "compilation") == ("official_document", "compilation", None)
    assert kinds.record_kind("gh", "something new") is None


def test_an_ohada_act_is_a_uniform_act_that_its_structure_rules_read():
    # The catalogue's "act" must reach the workbench as the type its rules are keyed on, never as a
    # national Act (which would be read by a country's Act rules or by none).
    from workbench import structure

    assert kinds.record_kind("ohada", "act") == ("regional_instrument", "uniform_act", None)
    assert ("aa-ohada", "uniform_act") in structure.RULES
    assert kinds.record_kind("ohada", "regulation")[:2] == ("regional_instrument", "regulation")
    assert kinds.record_kind("ohada", "directive")[:2] == ("regional_instrument", "directive")
    assert kinds.record_kind("ohada", "order")[:2] == ("regional_instrument", "decision")
    # Elsewhere the same words keep their national meaning.
    assert kinds.record_kind("gh", "act") == ("legislation", "act", None)
    assert kinds.record_kind("gh", "directive")[0] == "subsidiary_legislation"
