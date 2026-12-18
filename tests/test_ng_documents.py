"""Nigeria's stored PDFs as review documents once the cloud has read them (ingestion.ng_documents).

The readings here are synthetic, in the Layout Parser's page shape (ingestion.readers.layout_pages) and
modelled on the first collection's Gazette issues: a front page with the issue line and the
supplements it publishes, running heads with the printed page numbers. No Nigerian text is quoted.
"""

import json

from ingestion import ng_documents, nicn


def cell(text):
    return {"text": text, "row_span": 1, "col_span": 1}


def table(page, rows, header=1):
    cells = [[cell(text) for text in row] for row in rows]
    return {
        "kind": "table",
        "page": page,
        "caption": "",
        "header_rows": cells[:header],
        "body_rows": cells[header:],
    }


def node(page, text, kind="paragraph", level=None, **extra):
    return {"kind": kind, "text": text, "page": page, "level": level or kind, **extra}


def page(number, nodes, furniture=()):
    return {
        "page": number,
        "nodes": [*(node(number, f, "furniture") for f in furniture), *nodes],
        "text": "\n".join(n.get("text", "") for n in nodes if n["kind"] != "table"),
        "tables": [],
        "furniture": list(furniture),
    }


def gazette(supplements):
    """A Gazette issue publishing the given supplements: (number, title, printed pages, [page texts])."""
    contents = [["Act No.", "Short Title", "Page"]] + [
        [number, f"{title} .. .. .. ..", printed] for number, title, printed, _ in supplements
    ]
    front = page(
        1,
        [
            node(1, "Extraordinary"),
            node(1, "Federal Republic of Nigeria", "heading", "heading-1"),
            node(1, "Official Gazette", "heading", "heading-1"),
            table(1, [["No. 12", "Lagos 3rd March, 2024", "Vol. 111"]], header=0),
            node(1, "Government Notice No. 7 The following is published as supplement to this Gazette :"),
            table(1, contents),
        ],
        ["Printed and Published by the Federal Government Printer, Lagos"],
    )
    pages, number = [front], 2
    for _, title, printed, texts in supplements:
        first = int(printed.split("-")[0][1:])
        for k, text in enumerate(texts):
            head = f"A {first + k}" if k % 2 else f"A {first + k} 2024 No. 3 {title}"
            pages.append(page(number, [node(number, text)], [head] if k != 1 else []))
            number += 1
    return {"sha256": "a" * 64, "reader": "docai", "version": {"processor": "x"}, "pages": pages}


TWO = [
    (
        "3",
        "Example Act, 2024",
        "A10-11",
        ["EXAMPLE ACT, 2024", "1. This Act may be cited as the Example Act."],
    ),
    (
        "4",
        "Example (Amendment) Act, 2024",
        "A12-13",
        ["EXAMPLE (AMENDMENT) ACT, 2024", "1. Section 2 is amended."],
    ),
]


def test_a_gazette_issue_gives_its_own_details_and_the_supplements_it_publishes():
    reading = ng_documents.cloud_reading(gazette(TWO), None)
    assert ng_documents.issue(reading) == {
        "name": "Federal Republic of Nigeria Official Gazette",
        "page": 1,
        "number": "12",
        "volume": "111",
        "place": "Lagos",
        "date": "2024-03-03",
        "notice": "Government Notice No. 7",
        "issue": "extraordinary",
    }
    listed = ng_documents.contents(reading)
    assert [(e["kind"], e["number"], e["title"], e["series"], e["from"], e["to"]) for e in listed] == [
        ("act", "3", "Example Act, 2024", "A", 10, 11),
        ("act", "4", "Example (Amendment) Act, 2024", "A", 12, 13),
    ]
    # Each page's printed number, from its running head, filled in where a page prints none.
    assert ng_documents.printed_pages(reading) == {2: ("A", 10), 3: ("A", 11), 4: ("A", 12), 5: ("A", 13)}


def test_an_issue_is_split_into_its_instruments_each_under_the_issues_page_numbers():
    reading = ng_documents.cloud_reading(gazette(TWO), None)
    record = {"source": "nln-repository", "type": "gazette", "url": "https://x/gazette.pdf", "listed": {}}
    found = ng_documents.documents(reading, record)
    # The issue's front page is its own record (before 2026-10-29 it was in no document).
    assert [(d["id"], d["type"], d["pages"]) for d, _ in found] == [
        ("ng-gazette-111-12-2024", "gazette", [1, 1]),
        ("ng-act-3-2024", "act", [2, 3]),
        ("ng-act-4-2024", "act", [4, 5]),
    ]
    assert (
        found[0][0]["title"] == "Federal Republic of Nigeria Official Gazette No. 12, Vol. 111 (2024-03-03)"
    )
    document, part = found[2]
    assert [p["page"] for p in part["pages"]] == [4, 5] and part["summary"]["pages"] == 2
    assert document["issue"]["number"] == "12" and document["printed_pages"] == "A12-13"
    # With one supplement only, its cover goes with it.
    single = ng_documents.documents(ng_documents.cloud_reading(gazette(TWO[:1]), None), record)
    assert [(d["id"], d["pages"]) for d, _ in single] == [("ng-act-3-2024", [1, 3])]


def test_a_file_with_no_gazette_front_page_is_one_instrument_titled_by_its_first_heading():
    reading = {
        "sha256": "b" * 64,
        "reader": "docai",
        "version": {},
        "pages": [
            page(1, [node(1, "EXAMPLE REGULATIONS, 2024", "heading", "heading-1"), node(1, "1. Citation.")]),
            page(2, [node(2, "2. Commencement.")]),
        ],
    }
    reconciled = ng_documents.cloud_reading(reading, None)
    found = ng_documents.documents(
        reconciled, {"source": "ncaa", "type": "regulation", "url": "u", "listed": {}}
    )
    assert [(d["id"], d["type"], d["pages"]) for d, _ in found] == [
        ("ng-regulation-example-regulations-2024", "regulation", [1, 2])
    ]
    act = ng_documents.documents(
        reconciled, {"source": "nass-acts", "type": "act", "url": "u", "listed": {"number": 5}}
    )
    assert act[0][0]["id"] == "ng-regulation-example-regulations-2024"  # the title decides the kind


def test_the_layout_parser_is_checked_by_the_ocr_and_a_missing_check_blocks_approval():
    docai = gazette(TWO[:1])
    ocr = {
        "version": {"processor": "ocr"},
        "pages": [
            {"page": p["page"], "text": p["text"].replace("Example Act.", "Exampel Act.")}
            for p in docai["pages"]
        ],
    }
    checked = ng_documents.cloud_reading(docai, ocr)
    assert (
        checked["checks"] == {"docai-ocr": {"processor": "ocr"}}
        and checked["summary"]["missing_checks"] == []
    )
    flagged = [f for p in checked["pages"] for f in p["flags"]]
    assert flagged and {"docai-ocr"} <= set(flagged[0]["checks"])
    alone = ng_documents.cloud_reading(docai, None)
    assert alone["summary"]["missing_checks"] == ["docai-ocr"]
    assert ng_documents.cloud_reading(None, ocr) is None  # waits for the Layout Parser


def test_the_ocr_check_as_the_scan_reader_stores_it_words_and_boxes_only():
    """Google's OCR is stored as words with their boxes and no text (layout_parser.ocr_page): the
    check reads them as lines, so a file with its OCR check prepares (before 2026-10-29 it failed)."""
    docai = gazette(TWO[:1])

    def stored(text: str) -> list[dict]:
        words = []
        for row, line in enumerate(text.replace("Example Act.", "Exampel Act.").splitlines()):
            for column, word in enumerate(line.split()):
                y = 0.05 + row * 0.02
                words.append(
                    {
                        "text": word,
                        "x0": 0.1 + column * 0.05,
                        "y0": y,
                        "x1": 0.14 + column * 0.05,
                        "y1": y + 0.015,
                    }
                )
        return words

    ocr = {
        "version": {"processor": "ocr"},
        "pages": [{"page": p["page"], "words": stored(p["text"])} for p in docai["pages"]],
    }
    checked = ng_documents.cloud_reading(docai, ocr)
    assert checked["summary"]["missing_checks"] == []
    flagged = [f for p in checked["pages"] for f in p["flags"]]
    assert flagged and {"docai-ocr"} <= set(flagged[0]["checks"])
    # Read as lines, as printed, not one run of words.
    lines = {p["page"]: len([x for x in p["text"].splitlines() if x.split()]) for p in docai["pages"]}
    assert {p["page"]: len(p["checks"]["docai-ocr"].splitlines()) for p in checked["pages"]} == lines
    assert max(lines.values()) > 1


def test_a_statutory_instrument_is_typed_by_its_title_and_keeps_its_id():
    """A front page listing Statutory Instruments: one whose title is of rules is rules, one of an order an
    order, any other a regulation; each keeps its ng-si id (before 2026-11-06 all were regulations)."""
    supplements = [
        ("21", "Example Court Rules, 2024", "A10-11", ["EXAMPLE COURT RULES, 2024", "1. These Rules apply."]),
        (
            "22",
            "Example Ports Order, 2024",
            "A12-13",
            ["EXAMPLE PORTS ORDER, 2024", "1. This Order applies."],
        ),
        (
            "23",
            "Example Fees Regulations, 2024",
            "A14-15",
            ["EXAMPLE FEES REGULATIONS, 2024", "1. They apply."],
        ),
    ]
    issue_reading = gazette(supplements)
    contents = issue_reading["pages"][0]["nodes"][-1]
    contents["header_rows"][0][0]["text"] = "S. I. No."
    record = {"source": "nln-repository", "type": "regulation", "url": "u", "listed": {}}
    found = ng_documents.documents(ng_documents.cloud_reading(issue_reading, None), record)
    assert [(d["id"], d["type"]) for d, _ in found if not d.get("front")] == [
        ("ng-si-21-2024", "rules"),
        ("ng-si-22-2024", "order"),
        ("ng-si-23-2024", "regulation"),
    ]


def test_the_structure_rules_follow_the_type_and_a_regulation_has_its_own():
    from workbench import content, publication

    reading = ng_documents.cloud_reading(gazette(TWO), None)
    record = {"source": "nln-repository", "type": "gazette", "url": "u", "listed": {}}
    document, part = ng_documents.documents(reading, record)[1]  # [0] is the issue's front page
    final = [{"page": p["page"], "units": content.units_from(p), "revision": 0} for p in part["pages"]]
    assert publication.build(document, final, part).rules_id == "ng-federal-act-1"
    regulation = {**document, "type": "regulation"}
    built = publication.build(regulation, final, part)
    assert built.rules_id == "ng-subsidiary-1" and not built.errors  # since 2026-11-06


def test_a_supreme_court_judgment_takes_its_details_from_the_courts_catalogue():
    listed = {
        "case_id": 77,
        "suit_no": "SC.123/2010",
        "parties": {"petitioner": "A. EXAMPLE", "respondent": "B. EXAMPLE LTD"},
        "case_title": "A. EXAMPLE V. B. EXAMPLE LTD",
        "judgment_date": "2019-05-03",
        "justices": ["C. JUSTICE, JSC", "D. JUSTICE, JSC", "E. JUSTICE, JSC"],
        "lead_judge": "C. JUSTICE",
        "dissenting": "E. JUSTICE",
        "counsel": {"petitioner": "F. Counsel SAN", "respondent": ""},
        "opinion": "lead",
    }
    reading = ng_documents.cloud_reading(
        {"sha256": "c" * 64, "reader": "docai", "version": {}, "pages": [page(1, [node(1, "JUDGMENT")])]},
        None,
    )
    record = {"source": "supreme-court", "type": "judgment", "url": "https://sc/x.pdf", "listed": listed}
    ((document, _),) = ng_documents.documents(reading, record)
    assert document["id"] == "ng-sc-sc-123-2010-2019-05-03"
    values = document["suggested"]
    assert values["profile.court.level"] == "apex" and values["event:decided.date"] == "2019-05-03"
    assert [b["role"] for b in values["profile.bench"]] == ["author", "member", "dissenting"]
    assert values["profile.parties"][0] == {
        "name": "A. Example",
        "role": "petitioner",
        "anonymised": "no",
        "represented_by": "F. Counsel SAN",
    }
    assert "profile.outcome" not in values
    concurring = ng_documents.documents(
        reading, {**record, "listed": {**listed, "opinion": "contribution", "justice": "D. JUSTICE, JSC"}}
    )[0][0]
    assert concurring["id"] == "ng-sc-sc-123-2010-2019-05-03-d-justice-jsc"
    assert concurring["work"] == "ng-sc-sc-123-2010-2019-05-03"
    # The catalogue's, where it gives one, as cases are cited: its "V." is before an initial, so not read as
    # the sides' "v." (it may be a name's: "BARR. V. C. CHUKWUANI").
    assert values["identity.title"] == "A. Example V. B. Example Ltd"
    assert values["identity.full_title"] == "A. EXAMPLE (Petitioner) v. B. EXAMPLE LTD (Respondent)"
    # 2026-10-30: none of the 247 in the catalogue gave a title; it is the parties', as cases are cited.
    untitled = {k: v for k, v in listed.items() if k != "case_title"}
    values = ng_documents.documents(reading, {**record, "listed": untitled})[0][0]["suggested"]
    assert values["identity.title"] == "A. Example v. B. Example Ltd"


class MemoryStore:
    def __init__(self):
        self.objects = {}

    def exists(self, name):
        return name in self.objects

    def get(self, name):
        return self.objects[name]

    def put(self, name, data, content_type, replace=False):
        self.objects[name] = data

    def list(self, prefix):
        return sorted(n for n in self.objects if n.startswith(prefix))


def test_files_are_prepared_once_read_and_again_when_the_ocr_arrives():
    store = MemoryStore()
    sha = "a" * 64
    items = {
        "nln:1": {
            "source": "nln-repository",
            "type": "gazette",
            "sha256": sha,
            "url": "https://x/gazette.pdf",
            "stored": f"gs://b/sources/ng/nln-repository/{sha}.pdf",
            "listed": {},
        }
    }
    collection = nicn.BucketCollection(store, pipeline=ng_documents.PIPELINE)
    assert ng_documents.prepare_pdfs(store, items, list(items), collection)["waiting"] == 1
    store.objects[f"readings/ng/docai/{sha}.json"] = json.dumps(gazette(TWO)).encode()
    first = ng_documents.prepare_pdfs(store, items, list(items), collection)
    # Its two Acts; the issue's front page, a Gazette record, held (not reviewed since 2026-11-05).
    assert (first["prepared"], first["documents"], first["held"]) == (1, 2, 1)
    index = json.loads(store.objects[f"collections/ng/issues/{sha}.json"])
    assert index["readings"] == {"docai": True, "ocr": False} and index["source"] == "nln-repository"
    assert ng_documents.prepare_pdfs(store, items, list(items), collection)["skipped_done"] == 1
    store.objects[f"readings/ng/ocr/{sha}.json"] = json.dumps(
        {"version": {}, "pages": [{"page": p["page"], "text": p["text"]} for p in gazette(TWO)["pages"]]}
    ).encode()
    assert ng_documents.prepare_pdfs(store, items, list(items), collection)["prepared"] == 1  # read again
    collection.save_manifest()
    manifest = json.loads(store.objects["collections/ng/manifest.json"])
    assert [d["id"] for d in manifest["documents"]] == ["ng-act-3-2024", "ng-act-4-2024"]
    (front,) = manifest["held"]
    assert (front["id"], front["type"], front["pages"], front["reason"]) == (
        "ng-gazette-111-12-2024",
        "gazette",
        [1, 1],
        ng_documents.FRONT_PAGE_HELD,
    )
    entry = manifest["documents"][0]
    assert (
        entry["source_object"] == f"sources/ng/nln-repository/{sha}.pdf"
        and entry["objects"] == f"files/{sha}/"
    )


def one_text(heading, body):
    """A file's Layout Parser reading: one page, its heading and its text."""
    return {
        "sha256": "x",
        "version": {},
        "pages": [page(1, [node(1, heading, "heading"), node(1, body)])],
    }


def stored_files(store, files, source="nerc", kind="order"):
    """Each (fingerprint letter, listing's title, heading, text) as a stored file, read, in the ledger."""
    items = {}
    for letter, title, heading, body in files:
        sha = letter * 64
        store.objects[f"readings/ng/docai/{sha}.json"] = json.dumps(one_text(heading, body)).encode()
        items[f"{source}:{letter}"] = {
            "source": source,
            "type": kind,
            "sha256": sha,
            "url": f"https://x/{letter}.pdf",
            "stored": f"gs://b/sources/ng/{source}/{sha}.pdf",
            "listed": {"title": title},
        }
    return items


def prepared_manifest(store, items):
    collection = nicn.BucketCollection(store, pipeline=ng_documents.PIPELINE)
    counts = ng_documents.prepare_pdfs(store, items, list(items), collection)
    collection.save_manifest()
    return counts, json.loads(store.objects["collections/ng/manifest.json"])


LONG = " ".join(f"word{chr(97 + i % 26)}{chr(97 + i // 26)}" for i in range(200))


def test_different_texts_under_one_heading_each_reach_the_review_queue():
    """Orders printed under one heading came to one id, and the others were filed as its copies (before
    2026-11-03: 548 documents, about 450 of them different texts)."""
    store = MemoryStore()
    heading = "BEFORE THE COMMISSION"
    items = stored_files(
        store,
        [
            ("a", "Order on January tariffs", heading, f"January {LONG}"),
            ("b", "Order on meter prices", heading, f"Meters {LONG[:400]} payable in 30 days"),
            ("c", "Order on January tariffs", heading, f"January {LONG}"),
        ],
    )
    _, manifest = prepared_manifest(store, items)
    first, second = "ng-order-before-the-commission", f"ng-order-before-the-commission-{'b' * 8}"
    documents = {d["id"]: d for d in manifest["documents"]}
    assert sorted(documents) == [first, second]
    # The first file keeps the id, so what has been reviewed under it stands; a copy stays a copy.
    assert documents[first]["source_object"] == f"sources/ng/nerc/{'a' * 64}.pdf"
    assert [o["source_object"] for o in documents[first]["other_sources"]] == [
        f"sources/ng/nerc/{'c' * 64}.pdf"
    ]
    assert "other_sources" not in documents[second]
    # The heading says nothing about which order it is: the regulator's listing does.
    assert documents[first]["title"] == "Order on January tariffs"
    assert documents[second]["title"] == "Order on meter prices"
    # The workbench reads a document by its id.
    for suffix in (".reading.json", ".document.json", ".provenance.json"):
        assert f"collections/ng/files/{'b' * 64}/{second}{suffix}" in store.objects
    assert documents[second]["stored_as"] == first and documents[second]["shares_id_with"] == [first]
    assert documents[first]["shares_id_with"] == [second]


def test_a_number_that_differs_makes_a_different_text_and_a_misread_word_does_not():
    store = MemoryStore()
    heading = "AN ORDER OF THE COMMISSION"
    items = stored_files(
        store,
        [
            ("a", "One", heading, f"{LONG} the rate is 10 naira"),
            ("b", "Two", heading, f"{LONG} the rate is 12 naira"),  # one number apart: never a copy
            ("c", "Three", heading, f"{LONG} the ratc is 10 naira"),  # a scan of the first, one word misread
        ],
    )
    _, manifest = prepared_manifest(store, items)
    assert len(manifest["documents"]) == 2
    first = next(d for d in manifest["documents"] if not d.get("stored_as"))
    assert [o["source_object"] for o in first["other_sources"]] == [f"sources/ng/nerc/{'c' * 64}.pdf"]


def test_a_title_that_tells_two_texts_apart_stays_as_printed():
    store = MemoryStore()
    items = stored_files(
        store,
        [
            ("a", "Listing one", "Before the Commission: " + "x" * 90 + " January", "January tariffs"),
            ("b", "Listing two", "Before the Commission: " + "x" * 90 + " February", "February tariffs"),
        ],
    )
    _, manifest = prepared_manifest(store, items)
    assert sorted(d["title"].rsplit(" ", 1)[1] for d in manifest["documents"]) == ["February", "January"]


def test_a_file_read_only_in_part_is_held_not_filed_as_its_first_pages():
    """A 1,283-page National Library volume, 700 pages of it read by the Layout Parser, was filed as one Act
    of 700 pages under its first heading (before 2026-11-03)."""
    store = MemoryStore()
    sha = "d" * 64
    items = stored_files(
        store,
        [("d", "Interpretation Act", "INTERPRETATION ACT, 1964", "Short title.")],
        "nln-repository",
        "act",
    )
    store.objects[f"readings/ng/ocr/{sha}.json"] = json.dumps(
        {"version": {}, "pages": [{"page": n, "text": "words"} for n in range(1, 6)]}
    ).encode()
    counts, manifest = prepared_manifest(store, items)
    assert counts["held"] == 1 and counts["prepared"] == 0
    assert manifest["documents"] == []
    held = manifest["held"][0]
    assert (
        held["title"] == "Interpretation Act" and held["type"] == "act" and held["url"] == "https://x/d.pdf"
    )
    assert "1 of its 5 pages" in held["reason"]
    assert held["source_object"] == f"sources/ng/nln-repository/{sha}.pdf"
    # Read through, it is prepared as any other file.
    store.objects[f"readings/ng/docai/{sha}.json"] = json.dumps(
        {
            "sha256": sha,
            "version": {},
            "pages": [page(n, [node(n, "INTERPRETATION ACT, 1964", "heading")]) for n in range(1, 6)],
        }
    ).encode()
    counts, manifest = prepared_manifest(store, items)
    assert counts["prepared"] == 1 and [d["page_count"] for d in manifest["documents"]] == [5]
    assert manifest["held"] == []


def test_only_the_pages_the_owner_named_are_filled_from_the_ocr_and_read_once(monkeypatch):
    """The Layout Parser answered two Nigerian files' pages with "500 Internal error" on every try; the
    owner had those pages (and only those) filled from the OCR (2026-12-12)."""
    store = MemoryStore()
    sha = "f" * 64
    items = stored_files(store, [("f", "Widget Regulations", "WIDGET REGULATIONS, 2009", "Short title.")])
    store.objects[f"readings/ng/docai/{sha}.json"] = json.dumps(
        {
            "sha256": sha,
            "version": {},
            "pages": [
                page(n, [node(n, "WIDGET REGULATIONS, 2009" if n == 1 else f"text {n}")]) for n in (1, 3)
            ],
        }
    ).encode()
    words = [
        {"text": t, "x0": 0.1, "x1": 0.3, "y0": y, "y1": y + 0.02}
        for t, y in (("(1) alpha", 0.1), ("beta", 0.2))
    ]
    store.objects[f"readings/ng/ocr/{sha}.json"] = json.dumps(
        {
            "version": {},
            "pages": [
                {"page": n, "text": f"text {n}", "words": words if n == 2 else []} for n in (1, 2, 3, 4)
            ],
        }
    ).encode()
    # Not named: held, as any file the Layout Parser read only in part.
    counts, manifest = prepared_manifest(store, items)
    assert counts["held"] == 1 and manifest["documents"] == []
    # Page 2 named, page 4 not: still held, as page 4 is neither read nor named.
    monkeypatch.setitem(ng_documents.OCR_FILLED, sha, (2,))
    counts, manifest = prepared_manifest(store, items)
    assert counts["held"] == 1 and "2 of its 4 pages" in manifest["held"][0]["reason"]
    # Both named: prepared, the OCR's pages read once and saying so.
    monkeypatch.setitem(ng_documents.OCR_FILLED, sha, (2, 4))
    counts, manifest = prepared_manifest(store, items)
    assert counts["prepared"] == 1 and manifest["held"] == []
    (entry,) = manifest["documents"]
    reading = json.loads(store.objects[f"collections/ng/files/{sha}/{entry['id']}.reading.json"])
    pages = {p["page"]: p for p in reading["pages"]}
    assert sorted(pages) == [1, 2, 3, 4] and reading["summary"]["ocr_only_pages"] == [2, 4]
    assert all(f["kind"] != "one_reading" for n in (1, 3) for f in pages[n]["flags"])
    for n in (2, 4):
        assert [f["kind"] for f in pages[n]["flags"]] == ["one_reading"] and pages[n]["read_by"] == "ocr"
    assert [n["text"] for n in pages[2]["nodes"]] == ["(1) alpha beta"]
    index = json.loads(store.objects[f"collections/ng/issues/{sha}.json"])
    assert index["readings"]["ocr_only_pages"] == [2, 4]


def test_a_known_volume_stays_held_when_it_is_read_through(monkeypatch):
    store = MemoryStore()
    sha = "e" * 64
    monkeypatch.setitem(
        ng_documents.VOLUMES, sha, {"what": "a compendium", "held": "a compendium of many laws"}
    )
    items = stored_files(
        store, [("e", "Acts of 1964", "A FIRST ACT, 1964", "Short title.")], "nln-repository", "act"
    )
    counts, manifest = prepared_manifest(store, items)
    assert counts["held"] == 1 and manifest["documents"] == []
    assert manifest["held"][0]["reason"] == "a compendium of many laws"


def test_a_file_prepared_before_it_was_known_to_be_a_volume_is_held_at_the_next_run(monkeypatch):
    store = MemoryStore()
    items = stored_files(
        store, [("e", "Acts of 1964", "A FIRST ACT, 1964", "Short title.")], "nln-repository", "act"
    )
    _, manifest = prepared_manifest(store, items)
    assert len(manifest["documents"]) == 1
    monkeypatch.setitem(ng_documents.VOLUMES, "e" * 64, {"what": "a compendium", "held": "a compendium"})
    counts, manifest = prepared_manifest(store, items)
    assert counts["held"] == 1 and manifest["documents"] == [] and len(manifest["held"]) == 1


def test_a_title_shared_by_some_of_a_group_gives_way_to_the_listing_however_it_is_written():
    store = MemoryStore()
    items = stored_files(
        store,
        [
            ("a", "BEDC tariff order", "TITLE", "Tariffs of one company"),
            ("b", "Ikeja tariff order", "Title:", "Tariffs of another company entirely"),
            ("c", "Meter prices", "TITLE ", "Prices of meters for all"),
        ],
    )
    _, manifest = prepared_manifest(store, items)
    assert sorted(d["title"] for d in manifest["documents"]) == [
        "BEDC tariff order",
        "Ikeja tariff order",
        "Meter prices",
    ]


def test_two_files_of_one_catalogued_judgment_stay_one_document_however_they_read():
    """The Supreme Court publishes each judgment as an original and a watermarked copy; the watermark shows
    in the reading, and its catalogue says they are one."""
    store = MemoryStore()
    items = stored_files(
        store,
        [
            ("a", "", "A v. B", "Judgment delivered by the court"),
            ("b", "", "A v. B", "WATERMARK Judgment of the court 2026"),
        ],
        "supreme-court",
        "judgment",
    )
    for item in items.values():
        item["listed"] = {"suit_no": "SC.1/2020", "judgment_date": "2026-01-16", "case_title": "A v. B"}
    _, manifest = prepared_manifest(store, items)
    assert [d["id"] for d in manifest["documents"]] == ["ng-sc-sc-1-2020-2026-01-16"]
    assert len(manifest["documents"][0]["other_sources"]) == 1


def test_every_page_of_a_file_reaches_a_document():
    """A schedule printed past the range the front page lists stays with its Act, named for the reviewer;
    a file whose listed ranges cannot be mapped is one instrument, its pages doubtful (before 2026-10-29
    such pages, or whole files, reached no document)."""
    reading = ng_documents.cloud_reading(gazette(TWO[:1]), None)
    extra = {
        **reading["pages"][-1],
        "page": reading["pages"][-1]["page"] + 1,
        "nodes": [{"kind": "heading", "text": "SCHEDULE", "page": 9}],
        "flags": [],
    }
    reading = {**reading, "pages": [*reading["pages"], extra]}
    record = {"source": "nass-acts", "type": "act", "url": "u", "listed": {}}
    [(document, part)] = ng_documents.documents(reading, record)
    assert document["pages"] == [1, extra["page"]] and document["pages_beyond_listed"] == [extra["page"]]
    assert any(f["kind"] == "pages_beyond_listed_range" for p in part["pages"] for f in p["flags"])
    unmapped = ng_documents.instruments(
        {"pages": [{"page": 1, "nodes": []}, {"page": 2, "nodes": []}]}, "act"
    )
    assert unmapped[0]["pages"] == [1, 2]


def test_only_a_task_that_finds_every_task_finished_builds_the_manifest(monkeypatch):
    """2026-10-31: each task built the manifest at its end, and one that began before the last indexes
    were written wrote after the others, its manifest missing 154 documents."""
    from ingestion import prepare_job

    store = MemoryStore()
    monkeypatch.setenv("CLOUD_RUN_EXECUTION", "corpus-preparer-x")
    assert [prepare_job.last_to_finish(store, "ng", task, 3) for task in (1, 0)] == [False, False]
    assert prepare_job.last_to_finish(store, "ng", 2, 3)  # the last to finish, after every index
    monkeypatch.delenv("CLOUD_RUN_EXECUTION")
    assert prepare_job.last_to_finish(MemoryStore(), "ng", 0, 3)  # a run on the workstation


def test_a_file_listed_twice_is_prepared_under_one_listing_however_tasks_are_shared(monkeypatch):
    """A source lists some files twice, at times under two types. Each listing was prepared, and the task
    that came first named the file's documents: two runs of one code over one set of readings differed in
    the item, link and listing, and one document in its id (2026-11-03: 4 of the 10 such files)."""
    from ingestion import prepare_job

    monkeypatch.setenv("PREPARE_SOURCES", "naicom")
    for name in ("PREPARE_COLLECTIONS", "PREPARE_LIMIT", "CLOUD_RUN_EXECUTION"):
        monkeypatch.delenv(name, raising=False)
    twice, once = "a" * 64, "b" * 64
    smallest = "naicom:https://x/study-2.pdf"
    listings = {
        smallest: (twice, "circular"),
        "naicom:https://x/study.pdf": (twice, "guideline"),
        "naicom:https://x/tariff.pdf": (once, "circular"),
    }

    def prepared(tasks, order):
        store = MemoryStore()
        for sha, heading in ((twice, "Mandatory Completion of the Study"), (once, "Tariff Notice")):
            store.objects[f"readings/ng/docai/{sha}.json"] = json.dumps(one_text(heading, LONG)).encode()
        ledger = {
            item: {
                "source": "naicom",
                "type": kind,
                "sha256": sha,
                "url": item.removeprefix("naicom:"),
                "stored": f"gs://b/sources/ng/naicom/{sha}.pdf",
                "listed": {"title": item},
            }
            for item, (sha, kind) in listings.items()
        }
        store.objects["state/ng/sync-ledger.json"] = json.dumps({"items": ledger}).encode()
        for task in order:
            prepare_job.prepare_nigeria(store, task, tasks)
        manifest = json.loads(store.objects["collections/ng/manifest.json"])
        files = {k: v for k, v in store.objects.items() if k.startswith("collections/ng/files/")}
        return [d["id"] for d in manifest["documents"]], files

    ids, files = prepared(1, [0])
    assert ids == ["ng-circular-mandatory-completion-of-the-study", "ng-circular-tariff-notice"]
    provenance = json.loads(files[f"collections/ng/files/{twice}/{ids[0]}.provenance.json"])
    assert provenance["item"] == smallest and provenance["url"] == "https://x/study-2.pdf"
    for tasks, order in ((2, [0, 1]), (2, [1, 0]), (3, [2, 1, 0]), (3, [1, 2, 0])):
        assert prepared(tasks, order) == (ids, files)


def test_the_listing_gives_the_kind_unless_the_file_says_otherwise_beyond_doubt():
    """Before 2026-11-05 a first heading naming an Act overrode any listing: an agency's guideline printed
    under the Act it is made under, or a regulation whose title ends with its Act, was filed as an Act."""
    kind = ng_documents.file_kind
    # The Act an agency's guideline or regulation is made under, printed at its head.
    assert (
        kind("EXAMPLE COMMUNICATIONS ACT, 2003", "guideline", "Guideline on Example Recovery") == "guideline"
    )
    assert (
        kind("EXAMPLE COMMUNICATIONS ACT, 2003", "regulation", "Draft Example Regulations 2025")
        == "regulation"
    )
    assert kind("EXAMPLE COMMUNICATIONS ACT, 2003", "regulation") == "regulation"
    # A title that names the Act it is made under.
    assert kind("Guidance on Sections 6 – 9 of the Example Securities Act, 2007", "guideline") == "guideline"
    assert (
        kind("ORDER ON THE PROCEDURE FOR EXAMPLE LICENCES UNDER THE EXAMPLE POWER ACT 2005", "order")
        == "order"
    )
    assert kind(
        "Revised Regulation on Example Annuity Pursuant to the Example Pension Act 2014", "regulation"
    ) == ("regulation")
    # An Act's own title, which the listing's title names as an Act too.
    assert (
        kind("EXAMPLE POWER SECTOR ACT, 2005", "regulation", "Example Power Sector Act (EPS), 2005") == "act"
    )
    # A Bill's listing gives way to the Act the file holds; a Gazette's listing does not.
    assert kind("EXAMPLE REVENUE BOARD ACT, 2025", "bill") == "act"
    assert kind("EXAMPLE REVENUE BOARD ACT, 2025", "gazette") == "gazette"
    # Listed twice, once as an Act and once as a circular, and nothing in it an Act's: a circular.
    assert (
        kind("2.0 Example Capital Requirement", "act", "Example Reform Act 2025", ["circular"]) == "circular"
    )
    assert kind("EXAMPLE REFORM ACT, 2025", "act", "Example Reform Act 2025", ["circular"]) == "act"
    # An instrument's own title of another kind than an Act, the listing's title naming none: the title's.
    assert kind("EXAMPLE REGULATIONS, 2024", "act") == "regulation"
    assert kind("EXAMPLE RULES AND REGULATIONS, 2013", "rules", "Consolidated Example Rules 2013") == "rules"


def test_a_guideline_under_an_act_takes_its_listings_title_and_id():
    reading = ng_documents.cloud_reading(
        one_text("EXAMPLE COMMUNICATIONS ACT, 2003", "1. Recovery plans."), None
    )
    record = {
        "source": "ncc",
        "type": "guideline",
        "url": "u",
        "listed": {"title": "Guideline on Example Recovery"},
    }
    ((document, _),) = ng_documents.documents(reading, record)
    assert (document["id"], document["type"], document["title"]) == (
        "ng-guideline-guideline-on-example-recovery",
        "guideline",
        "Guideline on Example Recovery",
    )


def test_the_central_banks_listing_suggests_its_number_date_and_publisher_and_other_sources_do_not():
    """Owner, 2026-12-08: the reference number and date the Central Bank lists are suggested in Details
    (the reviewer confirms them on the page); a source whose listing dates the web post suggests nothing."""
    reading = ng_documents.cloud_reading(
        one_text("CIRCULAR TO ALL BANKS", "1. Banks shall report daily."), None
    )
    listed = {
        "title": "Circular on Example Reporting",
        "ref_no": "BSD/DIR/PUB/LAB/001/001",
        "posted": "2026-12-02",
    }
    record = {
        "source": "cbn",
        "type": "circular",
        "url": "https://www.cbn.gov.ng/Out/x.pdf",
        "listed": listed,
    }
    ((document, _),) = ng_documents.documents(reading, record)
    assert document["suggested"] == {
        "identity.number.value": "BSD/DIR/PUB/LAB/001/001",
        "event:published.date": "2026-12-02",
        "identity.year": "2026",
        "issued_by": "Central Bank of Nigeria",
        "publication.kind": "official_website",
        "publication.publisher": "Central Bank of Nigeria",
        "publication.name": "Central Bank of Nigeria",
        "publication.url": "https://www.cbn.gov.ng/Out/x.pdf",
    }
    assert set(document["suggested_evidence"]) == set(document["suggested"])
    ((other, _),) = ng_documents.documents(reading, {**record, "source": "nerc"})
    assert "suggested" not in other


def test_a_regulation_under_an_act_cited_with_its_number_takes_its_listings_title():
    """Before 2026-12-08 an Act heading with its number ("ACT, NO, 3, 2020") was not an Act's title, so a
    regulation printed under it took the Act's name as its own (CAC's Persons with Significant Control
    Regulations, 2022)."""
    for heading in (
        "EXAMPLE COMPANIES ACT, NO, 3, 2020",
        "EXAMPLE COMPANIES ACT, NO. 3, 2020",
        "Example Companies Act No. 3 of 2020",
    ):
        assert ng_documents.own_kind(heading) == "act"
        reading = ng_documents.cloud_reading(one_text(heading, "1. Citation."), None)
        record = {
            "source": "cac",
            "type": "regulation",
            "url": "u",
            "listed": {"title": "Example PSC Regulations 2022"},
        }
        ((document, _),) = ng_documents.documents(reading, record)
        assert (document["type"], document["title"]) == ("regulation", "Example PSC Regulations 2022")
    # The Act's own copy, listed as an Act, keeps its heading.
    reading = ng_documents.cloud_reading(one_text("EXAMPLE COMPANIES ACT, NO. 3, 2020", "1. Citation."), None)
    ((document, _),) = ng_documents.documents(
        reading,
        {"source": "cac", "type": "act", "url": "u", "listed": {"title": "Example Companies Act 2020"}},
    )
    assert (document["type"], document["title"]) == ("act", "EXAMPLE COMPANIES ACT, NO. 3, 2020")


def contents_rows(docai, rows):
    """The Gazette's front page with its contents table replaced by these rows."""
    front = docai["pages"][0]
    front["nodes"] = [
        table(1, rows) if node["kind"] == "table" and node["header_rows"] else node for node in front["nodes"]
    ]
    return docai


def test_a_contents_title_printed_over_two_rows_is_one_supplement_and_the_cover_goes_with_it():
    """Three Gazette issues publishing one regulation each were filed as a Gazette record (their cover) and
    the regulation, its title the second row's alone ("Regulations, 2011"), before 2026-11-05."""
    rows = [
        ["S. I. No.", "Short Title", "Page"],
        ["18", "Example Environmental (Coastal Area)", ""],
        ["", "Regulations, 2024 .. ..", "A10-11"],
    ]
    reading = ng_documents.cloud_reading(contents_rows(gazette(TWO[:1]), rows), None)
    record = {"source": "nesrea", "type": "regulation", "url": "u", "listed": {}}
    ((document, _),) = ng_documents.documents(reading, record)
    assert (document["id"], document["type"], document["title"], document["pages"]) == (
        "ng-si-18-2024",
        "regulation",
        "Example Environmental (Coastal Area) Regulations, 2024",
        [1, 3],
    )
    # The second volume of two an issue published, not in this file: listed, but left out.
    rows = [
        ["S.I. No.", "Short Title", "Page"],
        ["73", "Example Part 1 Regulations .. ..", "A10-11"],
        ["", "Example Part 2 Regulations .. ..", "A13-90"],
    ]
    reading = ng_documents.cloud_reading(contents_rows(gazette(TWO[:1]), rows), None)
    ((document, _),) = ng_documents.documents(reading, record)
    assert (document["title"], document["pages"]) == ("Example Part 1 Regulations", [1, 3])


def test_a_gazette_of_many_issues_is_held_not_reviewed():
    store = MemoryStore()
    items = stored_files(
        store,
        [("g", "Example Regional Gazette 1960", "EXAMPLE TAXES ACT, 1960", LONG)],
        "nln-repository",
        "gazette",
    )
    counts, manifest = prepared_manifest(store, items)
    assert (counts["prepared"], counts["documents"], counts["held"]) == (1, 0, 1)
    assert manifest["documents"] == []
    (held,) = manifest["held"]
    assert (held["type"], held["title"], held["reason"]) == (
        "gazette",
        "Example Regional Gazette 1960",
        ng_documents.GAZETTE_HELD,
    )


def test_the_manifest_links_a_law_to_the_law_it_repeals_and_writes_nothing_else():
    """When the manifest is built each law's stored reading is read for what it repeals (ingestion.ng_cited)
    and the laws are linked, as Rwanda's are. Nothing prepared before is written again: no reading,
    provenance, details or index, and the pipeline's version stands, so no file is prepared again."""
    store = MemoryStore()
    repealing = "24. The Example Markets Act, 2004 is repealed. 25. This Act may be cited as the Example Markets Act, 2011."
    files = [
        ("a", "Example Markets Act, 2004", "EXAMPLE MARKETS ACT, 2004", f"1. Markets are regulated. {LONG}"),
        ("b", "Example Markets Act, 2011", "EXAMPLE MARKETS ACT, 2011", f"{repealing} {LONG}"),
    ]
    items = stored_files(store, files, source="nass-acts", kind="act")
    collection = nicn.BucketCollection(store, pipeline=ng_documents.PIPELINE)
    assert ng_documents.prepare_pdfs(store, items, list(items), collection)["documents"] == 2
    assert ng_documents.PIPELINE == "ng-pdf-2026-11-16.1"  # as the staged collection was prepared
    prepared = {name: data for name, data in store.objects.items() if name != "collections/ng/manifest.json"}
    assert (
        sum(name.endswith((".reading.json", ".provenance.json", ".document.json")) for name in prepared) == 6
    )
    index = json.loads(store.objects[f"collections/ng/issues/{'b' * 64}.json"])
    assert "cites" not in index["documents"][0] and "cited_as" not in index["documents"][0]
    collection.save_manifest()
    collection.save_manifest()  # built again: the same
    rest = {name: data for name, data in store.objects.items() if name != "collections/ng/manifest.json"}
    assert rest == prepared  # byte for byte: every reading, provenance, details and index as it was
    assert ng_documents.prepare_pdfs(store, items, list(items), collection)["skipped_done"] == 2
    manifest = json.loads(store.objects["collections/ng/manifest.json"])
    provision = {"words": "24. The Example Markets Act, 2004 is repealed.", "page": 1}
    earlier, later = manifest["documents"]
    assert later["cited_as"] == "Example Markets Act, 2011"
    assert later["cites"] == [
        {
            "kind": "repeals",
            "target": "Example Markets Act, 2004",
            "title": "Example Markets Act",
            "year": 2004,
        }
        | provision
    ]
    assert earlier["currency"] == {
        "status": "repealed",
        "basis": "text",
        "repealed_by": [{"work": later["id"], "title": "Example Markets Act, 2011"} | provision],
    }
    assert earlier["relations"] == [
        {"kind": "repealed_by", "target": "Example Markets Act, 2011", "target_id": later["id"]}
    ]
    assert later["relations"] == [
        {"kind": "repeals", "target": "Example Markets Act, 2004", "target_id": earlier["id"]}
    ]
    assert later["currency"] == {"status": "unknown"}  # never in force by this: Nigeria has no listing
    # A reading that cannot be read leaves its law unlinked and the manifest built.
    store.objects[f"collections/ng/files/{'b' * 64}/{later['id']}.reading.json"] = b"{"
    said = []
    documents = nicn.linked_laws([earlier, later], collection._stored_reading, said.append)
    assert documents[0]["currency"] == {"status": "unknown"} and said[0].startswith(
        f"not linked {later['id']}"
    )


def test_a_regulators_listing_names_who_made_each_document_not_always_the_regulator():
    """The NDIC, FCCPC, AMCON, PenCom and NFIU publish Acts the National Assembly made, and the NFIU
    two of the Central Bank's regulations: the listing proposes the maker only where it is the
    regulator's own rule or the title names another regulator (owner, 2026-12-12)."""

    def details(source, kind, title):
        record = {"source": source, "type": kind, "url": "https://x/f.pdf", "listed": {"title": title}}
        return ng_documents.listing_details(record)[0]

    act = details("nfiu", "act", "Money Laundering (Prevention and Prohibition) Act, 2022")
    assert "issued_by" not in act
    assert act["publication.publisher"] == "Nigerian Financial Intelligence Unit"
    cbn_rule = details(
        "nfiu", "regulation", "Central Bank of Nigeria (Administrative Sanctions) Regulations, 2018"
    )
    assert cbn_rule["issued_by"] == "Central Bank of Nigeria"
    assert cbn_rule["publication.publisher"] == "Nigerian Financial Intelligence Unit"
    own = details(
        "ndic", "guideline", "Approved Revised Framework for the Differential Premium Assessment System"
    )
    assert own["issued_by"] == "Nigeria Deposit Insurance Corporation"
    # A source whose listing dates only the web post proposes nothing.
    assert details("nesrea", "regulation", "National Environmental Regulations, 2009") == {}


def test_the_central_bank_and_five_regulators_are_prepared():
    assert {"cbn", "ndic", "fccpc", "amcon", "pencom", "nfiu"} <= ng_documents.PDF_SOURCES


def test_a_central_bank_file_takes_its_feeds_title_and_kind_not_its_first_heading():
    """Its first heading is often the Bank's name, "GUIDELINES" or "LETTER TO ALL BANKS"; the feed names
    the document (owner, 2026-12-12). A number printed as 0 is no number."""
    store = MemoryStore()
    items = stored_files(
        store, [("g", "Guidelines for Bureaux De Change", "GUIDELINES", "Scope.")], "cbn", "guideline"
    )
    counts, manifest = prepared_manifest(store, items)
    (document,) = manifest["documents"]
    assert document["id"] == "ng-guideline-guidelines-for-bureaux-de-change"
    assert document["title"] == "Guidelines for Bureaux De Change"
    # Another source keeps the reading's heading.
    store = MemoryStore()
    items = stored_files(store, [("h", "Listing", "WIDGET ORDER, 2020", "Scope.")], "nerc", "order")
    _, manifest = prepared_manifest(store, items)
    assert manifest["documents"][0]["title"] != "Listing"
    assert ng_documents.document_id(
        {"type": "regulation", "number": "0", "title": "X Regulations, 2025"}
    ) == ("ng-regulation-x-regulations-2025")


def test_a_central_bank_circular_whose_heading_names_an_act_stays_a_circular():
    store = MemoryStore()
    items = stored_files(
        store,
        [
            (
                "k",
                "Non-Compliance With Provisions of the Money Laundering Act",
                "MONEY LAUNDERING (PROHIBITION) ACT, 2011",
                "Banks are reminded.",
            )
        ],
        "cbn",
        "circular",
    )
    _, manifest = prepared_manifest(store, items)
    (document,) = manifest["documents"]
    assert document["type"] == "circular"
    assert document["id"] == "ng-circular-non-compliance-with-provisions-of-the-money-laundering-act"


def test_a_page_the_layout_parser_read_as_empty_is_named_and_flagged_and_the_front_page_is_not():
    """The Layout Parser read page 3 as empty where the OCR read the Act's section 1: the page is in the
    first Act's range, so no later step saw that its words were missing (before 2026-12-18). The issue's
    front page is held with its own reason and is not reported as left out."""
    store = MemoryStore()
    sha = "a" * 64
    items = {
        "nln:1": {
            "source": "nln-repository",
            "type": "gazette",
            "sha256": sha,
            "url": "https://x/gazette.pdf",
            "stored": f"gs://b/sources/ng/nln-repository/{sha}.pdf",
            "listed": {"title": "Gazette No. 12"},
        }
    }
    read = gazette(TWO)
    ocr = {"version": {}, "pages": [{"page": p["page"], "text": p["text"]} for p in read["pages"]]}
    read["pages"][2] = {**read["pages"][2], "nodes": [], "text": ""}
    store.objects[f"readings/ng/docai/{sha}.json"] = json.dumps(read).encode()
    store.objects[f"readings/ng/ocr/{sha}.json"] = json.dumps(ocr).encode()
    collection = nicn.BucketCollection(store, pipeline=ng_documents.PIPELINE)
    log = []
    counts = ng_documents.prepare_pdfs(store, items, list(items), collection, log=log.append)
    assert (counts["documents"], counts["held"], counts["pages_left_out"]) == (2, 1, 1)
    index = json.loads(store.objects[f"collections/ng/issues/{sha}.json"])
    assert [(p["page"], p["reason"]) for p in index["left_out"]] == [(3, "lost_in_layout")]
    reading = json.loads(store.objects[f"collections/ng/files/{sha}/ng-act-3-2024.reading.json"])
    assert "page_lost" in [f["kind"] for f in reading["pages"][1]["flags"]]
    assert log == ["Gazette No. 12: pages in no document (lost_in_layout): 3"]
    collection.save_manifest()
    manifest = json.loads(store.objects["collections/ng/manifest.json"])
    assert manifest["left_out"] == {"lost_in_layout": {sha: [3]}}
