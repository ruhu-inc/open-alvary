"""What each family of relationship between two documents may join, and how it is reviewed and corrected
(GRF-11). One table: the publisher reads which statements make which link from it, the reader how a link is
told from each of its two ends, so neither can hold a rule the other does not.

A family has a revision. Changing what it means, joins or needs is a new revision, never an edit in place
(tests/test_families.py holds each to its fingerprint). ``jurisdictions`` holds what one jurisdiction does
differently, and its approved local terms beside the family they map to; none has been reviewed yet, and a
term that is not there is not mapped.
"""

import hashlib
import json
from dataclasses import asdict, dataclass, field

# Every class of catalogued document but a judgment: a notice in a gazette may amend or commence a law.
LAWS = ("constitution", "act", "regulation", "gazette", "guidance", "treaty", "other")
DOCUMENTS = (*LAWS, "judgment")
OPINIONS = ("majority", "concurrence", "dissent", "plurality", "order", "unknown")


@dataclass(frozen=True)
class Family:
    id: str
    revision: int
    inverse: str  # how it is told from the document it concerns; its own ID when it reads the same both ways
    asserting: tuple[str, ...]  # the classes of document that may state it, and that it may concern
    concerned: tuple[str, ...]
    scope: str  # what it is about: "record" (two whole documents) or "passage" (one passage of each)
    dated: str  # what its date means, or that it has none
    review: str  # who decides it
    correction: str  # how a mistake is put right
    editor: str = "catalogue"  # the desk that answers for it
    opinions: tuple[str, ...] = ()  # the opinions of a judgment it may be recorded from
    also: tuple[tuple[str, str], ...] = ()  # pairs of classes it joins besides
    stated_as: str | None = None  # the word a record states the inverse by, when it may
    jurisdictions: dict = field(default_factory=dict)


DETAILS = "one reviewer proposes it in the document's details, and another account approves them"
FINDING = "a reviewer proposes it, and another account with a stated legal qualification approves it"
REAPPROVED = "the details are corrected and approved again; a link neither document states is withdrawn"
REVISED = "an approved finding is never edited: it is withdrawn or contested, and a new one proposed"
NO_DATE = "none: the day a change took effect belongs to the reviewed change, not to the link"


def _law(id_: str, inverse: str, *, stated: bool = True, also=()) -> Family:
    return Family(id_, 1, inverse, LAWS, LAWS, "record", NO_DATE, DETAILS, REAPPROVED,
                  also=also, stated_as=inverse if stated else None)  # fmt: skip


FAMILIES: dict[str, Family] = {
    family.id: family
    for family in (
        _law("repeals", "repealed_by"),
        _law("amends", "amended_by"),
        # A court's corrected judgment takes the place of the one it corrects.
        _law("supersedes", "superseded_by", also=(("judgment", "judgment"),)),
        _law("commences", "commenced_by"),
        _law("made_under", "enables"),
        _law("transposes", "transposed_by"),
        _law("domesticates", "domesticated_by"),
        _law("implements", "implemented_by"),
        _law("ratifies", "ratified_by", stated=False),
        Family("cites", 1, "cited_by", DOCUMENTS, DOCUMENTS, "record", NO_DATE, DETAILS, REAPPROVED),
        Family("cross_reference", 1, "cross_reference", DOCUMENTS, DOCUMENTS, "record", NO_DATE, DETAILS,
               REAPPROVED),
        Family("treatment", 1, "treatment", ("judgment",), ("judgment",), "passage",
               "the day the finding was assessed", FINDING, REVISED, "case law", OPINIONS),
        Family("procedure", 1, "procedure", ("judgment",), ("judgment",), "passage",
               "the day the finding was assessed", FINDING, REVISED, "case law", OPINIONS),
    )
}  # fmt: skip


def fingerprint(family: Family) -> str:
    return hashlib.sha256(json.dumps(asdict(family), sort_keys=True).encode()).hexdigest()[:16]


def joins(kind: str, asserting: str, concerned: str) -> bool:
    """Whether a link of this family may run from the one class of document to the other."""
    family = FAMILIES[kind]
    return (asserting in family.asserting and concerned in family.concerned) or (
        asserting,
        concerned,
    ) in family.also
