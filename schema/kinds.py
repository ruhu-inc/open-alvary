"""From a catalogue's or reader's kind of document to the record's family, type and local subtype
(docs/specification/subjects-and-document-types-proposal.md, 1.4; owner approved 2026-12-05).

A catalogue's kind is a guess from a listing ("notice", "regulation", "directive"); its record type is
decided here, per country where the same word means different things: a Ghanaian regulator's notice is
a regulatory notice, a South African one a Government Notice, a Nigerian or Kenyan one a Legal Notice.
Every kind a country's catalogue or reader can give must map (tests/test_kinds.py), so nothing reaches
the workbench under a type the record does not have.
"""

from schema.record import FAMILIES

# (family, type, local subtype or None)
Kind = tuple[str, str, str | None]

DEFAULT: dict[str, Kind] = {
    # constitution
    "constitution": ("constitution", "constitution", None),
    "constitutional_amendment": ("constitution", "constitutional_amendment", None),
    "constitutional_alteration": ("constitution", "constitutional_amendment", None),  # Nigeria's word
    # primary legislation
    "act": ("legislation", "act", None),
    "law": ("legislation", "law", None),
    "organic_law": ("legislation", "organic_law", None),
    "ordinance": ("legislation", "ordinance", None),
    "proclamation": ("legislation", "proclamation", None),
    "decree_law": ("legislation", "decree_law", None),
    "code": ("legislation", "code", None),
    "bill": ("bill", "bill", None),
    # subsidiary legislation
    "regulation": ("subsidiary_legislation", "regulations", None),
    "regulations": ("subsidiary_legislation", "regulations", None),
    "rules": ("subsidiary_legislation", "rules", None),
    "order": ("subsidiary_legislation", "order", None),
    "practice_direction": ("subsidiary_legislation", "practice_direction", None),
    "rules_of_court": ("subsidiary_legislation", "rules_of_court", None),
    "by_law": ("subsidiary_legislation", "by_law", None),
    "bye_laws": ("subsidiary_legislation", "by_law", None),
    "instrument": ("subsidiary_legislation", "statutory_instrument", None),
    "statutory_instrument": ("subsidiary_legislation", "statutory_instrument", "si"),
    "legislative_instrument": ("subsidiary_legislation", "legislative_instrument", "li"),
    "constitutional_instrument": ("subsidiary_legislation", "constitutional_instrument", "ci"),
    "legal_notice": ("subsidiary_legislation", "legal_notice", "ln"),
    "declaration": ("subsidiary_legislation", "legal_notice", None),  # a Region's declarations under a Law
    "directive": ("subsidiary_legislation", "directive", None),
    "regulatory_notice": ("subsidiary_legislation", "regulatory_notice", None),
    # executive instruments
    "decree": ("executive_instrument", "decree", None),
    "royal_decree": ("executive_instrument", "royal_decree", None),
    "executive_order": ("executive_instrument", "executive_order", None),
    "presidential_order": ("executive_instrument", "presidential_order", None),
    "prime_ministers_order": ("executive_instrument", "prime_ministers_order", None),
    "ministerial_order": ("executive_instrument", "ministerial_order", None),
    "instructions": ("executive_instrument", "instructions", None),
    "circular": ("executive_instrument", "circular", None),
    "executive_instrument": ("executive_instrument", "executive_instrument", "ei"),
    # other families
    "judgment": ("judgment", "judgment", None),
    "ruling": ("judgment", "ruling", None),
    "gazette": ("gazette", "gazette", None),
    "treaty": ("treaty", "treaty", None),
    "convention": ("treaty", "convention", None),
    "protocol": ("treaty", "protocol", None),
    "charter": ("treaty", "charter", None),
    "agreement": ("treaty", "agreement", None),
    "guideline": (
        "official_document",
        "guidance",
        None,
    ),  # a regulator's guideline; soft law is international
    "guidance": ("official_document", "guidance", None),
    "compilation": ("official_document", "compilation", None),
    "press_release": ("official_document", "press_release", None),
    "other": ("official_document", "other", None),
}

BY_COUNTRY: dict[str, dict[str, Kind]] = {
    # Ghana: a regulator's notices bind (or the reviewer files them as guidance); the military-era
    # NLCD, NRCD, SMCD, AFRCD and PNDCL decrees have the force of Acts.
    "gh": {
        "notice": ("subsidiary_legislation", "regulatory_notice", None),
        "decree": ("legislation", "decree_law", None),
    },
    # Nigeria: a bound volume's notices are the Regions' legal notices (ingestion.ng_volumes).
    "ng": {"notice": ("subsidiary_legislation", "legal_notice", "ln")},
    # South Africa: Government Notices ("GN R …" in the Regulation Gazette).
    "za": {"notice": ("subsidiary_legislation", "government_notice", "gn")},
    # Kenya: Legal Notices (the Legislative Supplement).
    "ke": {"notice": ("subsidiary_legislation", "legal_notice", "ln")},
    # Tanzania: Government Notices (GN), the Gazette's numbered subsidiary legislation (Tangazo la Serikali).
    "tz": {"notice": ("subsidiary_legislation", "government_notice", "gn")},
    # OHADA and the regional bodies its catalogue shares (BCEAO, CIMA, OAPI, UEMOA): an "act" is a Uniform
    # Act, and a regulation, directive or Council of Ministers' decision is the regional body's own
    # instrument, never a national Act or a national regulator's (the structure rules read Uniform Acts
    # under aa-ohada/uniform_act).
    "ohada": {
        "act": ("regional_instrument", "uniform_act", None),
        "regulation": ("regional_instrument", "regulation", None),
        "directive": ("regional_instrument", "directive", None),
        "order": ("regional_instrument", "decision", None),
    },
}


def record_kind(country: str | None, kind: str | None) -> Kind | None:
    """The record's (family, type, local subtype) for a catalogue's or reader's kind, or None when the
    kind is unknown here (the reviewer chooses)."""
    if not kind:
        return None
    found = (BY_COUNTRY.get((country or "").lower()) or {}).get(kind) or DEFAULT.get(kind)
    if found is None:
        return None
    family, type_, _ = found
    if family not in FAMILIES or type_ not in FAMILIES[family][1]:
        raise ValueError(f"{kind!r} maps to {family}/{type_}, which the record does not have")
    return found
