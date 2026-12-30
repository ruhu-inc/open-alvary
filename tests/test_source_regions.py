"""What became of every region of the original (S1, S7.2)."""

import pytest

from workbench import publication, source_regions

DOCUMENT = {"id": "ng-example", "jurisdiction": "ng", "type": "act", "language": "en", "pages": [1, 4]}
LONG = "This Act may be cited as the Example Act and it applies to every example made in its words. " * 4


def reading(*pages):
    return {
        "input_sha256": "0" * 64,
        "primary": "x",
        "checks": [],
        "pages": [{"page": n, "nodes": nodes} for n, nodes in pages],
    }


def para(text, kind="paragraph"):
    return {"kind": kind, "text": text}


def test_every_region_has_one_outcome_and_the_same_inputs_the_same_manifest():
    read = reading(
        (1, [para("Official Gazette 7", "furniture"), para("1. Title words here."), para("Stamped COPY")]),
        (3, [para("Official Gazette 8", "furniture"), para("2. A fee is payabel in June.")]),
    )
    final = [
        {"page": 1, "revision": 1, "units": [para("1. Title words here.")]},
        {"page": 3, "revision": 1, "units": [para("2. A fee is payable"), para("in June.")]},
    ]
    text = publication.build(DOCUMENT, final, read)
    made = source_regions.manifest(DOCUMENT, read, final, text, {"sha256": "f" * 64})
    assert [[r["outcome"] for r in p["regions"]] for p in made["pages"]] == [
        ["furniture", "in_text", "left_out"],
        ["furniture", "changed"],
    ]
    split = made["pages"][1]["regions"][1]
    assert split["units"] == [0, 1] and len(split["spans"]) == 2  # one region, two units and two places
    raw = text.serialized.text.encode()
    assert [raw[a:b].decode() for a, b, _ in split["spans"]] == ["2. A fee is payable", "in June."]
    assert made == source_regions.manifest(DOCUMENT, read, final, text, {"sha256": "f" * 64})

    told = source_regions.summary(DOCUMENT, made, text.issues)
    assert told["counts"] == {"in_text": 1, "changed": 1, "left_out": 1, "furniture": 2}
    assert told["left_out"] == [{"page": 1, "words": "Stamped COPY"}]
    assert told["furniture"] == [{"words": "Official Gazette 7", "pages": [1, 3]}]  # one running head
    assert told["other_pages"] == [2, 4]


def test_a_margin_note_moved_to_another_place_is_in_the_text_and_not_left_out():
    read = reading(
        (1, [para("1. Title words here."), para("Short title"), para("2. A fee is payable."), para("Fees")])
    )
    final = [
        {
            "page": 1,
            "units": [
                para("1. Title words here.") | {"notes": ["Short title"]},
                para("2. A fee is payable."),
            ],
        }
    ]
    final[0]["units"].insert(0, para("Fees"))
    text = publication.build(DOCUMENT, final, read)
    made = source_regions.manifest(DOCUMENT, read, final, text)
    assert [r["outcome"] for r in made["pages"][0]["regions"]] == ["in_text"] * 4
    final[0]["units"].pop(0)  # its word stands nowhere else on the page now
    made = source_regions.manifest(DOCUMENT, read, final, publication.build(DOCUMENT, final, read))
    assert [r["outcome"] for r in made["pages"][0]["regions"]] == ["in_text"] * 3 + ["left_out"]


def test_a_page_without_words_and_a_page_read_twice_are_said_and_do_not_stop_approval():
    read = reading((1, [para(LONG)]), (2, []), (3, [para(LONG)]))
    final = [{"page": p["page"], "revision": 0, "units": p["nodes"]} for p in read["pages"]]
    found = [i for i in publication.build(DOCUMENT, final, read).issues if i.code.startswith("page_")]
    assert [(i.level, i.code, i.page) for i in found] == [
        ("warning", "page_without_words", 2),
        ("warning", "page_repeated", 3),
    ]
    final[1]["revision"] = 1  # a reviewer saved it empty
    again = publication.build(DOCUMENT, final, read).issues
    assert [i.code for i in again if i.code.startswith("page_")] == ["page_repeated"]


def test_a_reviewed_word_the_text_does_not_have_stops_approval():
    final = [{"page": 1, "revision": 0, "units": [para("1. Title words.")]}]
    text = publication.build(DOCUMENT, final)
    assert source_regions.issues(final, text.serialized) == []
    text.serialized.text = text.serialized.text.replace("words", "word")
    (fault,) = source_regions.issues(final, text.serialized)
    assert (fault.level, fault.code) == ("error", "words_not_reconciled")


@pytest.mark.parametrize(
    "read, now, asked",
    [
        ("Decree-law n ° 8/75 of 1975", "Decree-law n° 8/75 of 1975", False),
        ("Decree-law n° 8/75 of 1975", "Decree-law n ° 8/75 of 1975", False),
        ("a levy of 5 % is due", "a levy of 5% is due", False),
        ("a fine of $ 500 is due", "a fine of $500 is due", False),
        ("Decree-law n ° 8/75 of 1975", "Decree-law n 8/75 of 1975", True),  # the sign is gone
        ("a levy of 5 % is due", "a levy of 5 is due", True),
        ("under sections 5, 6 of the Act", "under sections 56 of the Act", True),
        ("it is not able to pay", "it is able to pay", True),
    ],
)
def test_a_space_closed_beside_a_sign_loses_nothing(read, now, asked):
    page = {
        "page": 1,
        "nodes": [{"kind": "paragraph", "text": read}],
        "text": read,
        "flags": [],
        "checks": {},
    }
    final = [{"page": 1, "revision": 1, "units": [{"kind": "paragraph", "text": now}]}]
    assert bool(source_regions.left_out({"pages": [page]}, final, "en")) is asked
