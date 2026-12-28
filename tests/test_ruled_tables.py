"""Tables rebuilt from the ruling lines a PDF draws and the words of its text layer."""

import hashlib

from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, NameObject

from ingestion import ruled_tables


def drawn(content: str, tmp_path):
    """A one-page PDF (200 x 200 pt) whose content stream is `content`."""
    writer = PdfWriter()
    page = writer.add_blank_page(200, 200)
    stream = DecodedStreamObject()
    stream.set_data(content.encode())
    page[NameObject("/Contents")] = writer._add_object(stream)
    path = tmp_path / "ruled.pdf"
    with open(path, "wb") as handle:
        writer.write(handle)
    return PdfReader(path).pages[0]


def word(text, x, y):
    return {"xmin": x, "ymin": y, "xmax": x + 5 * len(text), "ymax": y + 8, "text": text}


def test_a_ruled_table_keeps_its_merged_heading_and_its_words_as_printed(tmp_path):
    # Three rows, two columns (x 20-80-140, y 20-40-60-80 from the top); the heading row has no
    # border between its columns. A clipping rectangle ("re W n") is not a rule.
    rules = " ".join(
        [
            "0 0 200 200 re W n",
            "20 179.75 120 0.5 re f",  # y 20
            "20 159.75 120 0.5 re f",  # y 40
            "20 139.75 120 0.5 re f",  # y 60
            "20 119.75 120 0.5 re f",  # y 80
            "19.75 120 0.5 60 re f",  # x 20, full height
            "139.75 120 0.5 60 re f",  # x 140, full height
            "79.75 120 0.5 40 re f",  # x 80, only below the heading
        ]
    )
    page = drawn(rules, tmp_path)
    found = ruled_tables.rules(page)
    assert len(found) == 7
    words = [
        word("Annual", 30, 25),
        word("income", 70, 25),
        word("From", 25, 45),
        word("0%", 90, 45),
        word("360,001", 25, 65),
        word("20%", 90, 65),
        word("outside", 150, 150),
    ]
    tables = ruled_tables.page_tables(page, words, 200)
    assert len(tables) == 1
    table = tables[0]
    assert table["header_rows"] == [[{"text": "Annual income", "row_span": 1, "col_span": 2}]]
    assert [[c["text"] for c in row] for row in table["body_rows"]] == [["From", "0%"], ["360,001", "20%"]]
    assert "outside" not in [w["text"] for w in table["words"]]


def test_the_frame_of_the_language_columns_is_not_a_table(tmp_path):
    frame = " ".join(
        [
            "5 10 190 0.5 re f",
            "5 190 190 0.5 re f",
            "5 10 0.5 180 re f",
            "70 10 0.5 180 re f",
            "130 10 0.5 180 re f",
            "195 10 0.5 180 re f",
        ]
    )
    page = drawn(frame, tmp_path)
    words = [word("Ingingo", 10, 20), word("Article", 75, 20), word("Article", 135, 20)]
    assert ruled_tables.page_tables(page, words, 200, language_columns=3) == []


def test_a_table_on_a_turned_page_is_read_where_the_text_layer_places_its_words(tmp_path):
    """Consolidated findings item 48: a page with /Rotate gave its rules unturned and its words turned
    (pdftotext places a turned page's words as it is shown), so its tables came out empty."""
    rules = " ".join(
        ["20 179.75 120 0.5 re f", "20 159.75 120 0.5 re f", "20 139.75 120 0.5 re f",
         "19.75 140 0.5 40 re f", "79.75 140 0.5 40 re f", "139.75 140 0.5 40 re f"]
    )  # fmt: skip
    writer = PdfWriter()
    writer.append(PdfReader(drawn(rules, tmp_path).pdf.stream))
    writer.pages[0].rotate(90)
    path = tmp_path / "turned.pdf"
    with open(path, "wb") as handle:
        writer.write(handle)
    page = PdfReader(path).pages[0]

    def shown(text, x, top):  # where pdftotext puts a word drawn at (x, top) on a page turned 90°
        return {
            "xmin": 200 - (top + 8),
            "ymin": x,
            "xmax": 200 - top,
            "ymax": x + 5 * len(text),
            "text": text,
        }

    words = [shown("Year", 30, 25), shown("Rate", 90, 25), shown("2024", 30, 45), shown("5%", 90, 45)]
    [table] = ruled_tables.page_tables(page, words, 200)
    assert sorted(w["text"] for w in table["words"]) == ["2024", "5%", "Rate", "Year"]


def test_a_scan_wrapped_in_a_form_object_counts_as_a_scan(tmp_path):
    from pypdf.generic import ArrayObject, DictionaryObject, FloatObject, NumberObject

    writer = PdfWriter()
    page = writer.add_blank_page(200, 200)
    image = DecodedStreamObject()
    image.set_data(b"\\x00")
    image.update({NameObject("/Type"): NameObject("/XObject"), NameObject("/Subtype"): NameObject("/Image"),
                  NameObject("/Width"): NumberObject(1), NameObject("/Height"): NumberObject(1),
                  NameObject("/ColorSpace"): NameObject("/DeviceGray"), NameObject("/BitsPerComponent"): NumberObject(8)})  # fmt: skip
    form = DecodedStreamObject()
    form.set_data(b"q 200 0 0 200 0 0 cm /Im1 Do Q")
    form.update({NameObject("/Type"): NameObject("/XObject"), NameObject("/Subtype"): NameObject("/Form"),
                 NameObject("/BBox"): ArrayObject([FloatObject(0), FloatObject(0), FloatObject(200), FloatObject(200)]),
                 NameObject("/Resources"): DictionaryObject({NameObject("/XObject"): DictionaryObject(
                     {NameObject("/Im1"): writer._add_object(image)})})})  # fmt: skip
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/XObject"): DictionaryObject({NameObject("/Fm1"): writer._add_object(form)})}
    )
    content = DecodedStreamObject()
    content.set_data(b"/Fm1 Do")
    page[NameObject("/Contents")] = writer._add_object(content)
    path = tmp_path / "wrapped.pdf"
    with open(path, "wb") as handle:
        writer.write(handle)
    assert ruled_tables.image_coverage(PdfReader(path).pages[0]) == 1.0
    assert ruled_tables.image_pages(path) == {1}


def test_a_file_whose_words_are_small_pictures_is_a_scan_on_every_page(tmp_path, monkeypatch):
    """The National Bank of Rwanda's directive on micro-insurance: each run of words is its own picture, so
    no page is one picture and only the page number is text. The file is named by its fingerprint."""
    writer = PdfWriter()
    for _ in range(2):
        writer.add_blank_page(width=200, height=200)
    path = tmp_path / "strips.pdf"
    with open(path, "wb") as handle:
        writer.write(handle)
    assert ruled_tables.image_pages(path) == set()
    name = hashlib.sha256(path.read_bytes()).hexdigest()
    monkeypatch.setattr(ruled_tables, "WORDS_AS_PICTURES", {name})
    assert ruled_tables.image_pages(path) == {1, 2}


def a_file(tmp_path, *contents, size=(600, 800)):
    """A PDF of one page per content stream."""
    writer = PdfWriter()
    for content in contents:
        page = writer.add_blank_page(*size)
        stream = DecodedStreamObject()
        stream.set_data(content.encode())
        page[NameObject("/Contents")] = writer._add_object(stream)
    path = tmp_path / "file.pdf"
    with open(path, "wb") as handle:
        writer.write(handle)
    return path


def printed(*texts, y=60):
    words = []
    for k, text in enumerate(texts):
        x = 60
        for token in text.split():
            words.append(word(token, x, y + 14 * k))
            x += 5 * len(token) + 4
    return {"width": 600.0, "height": 800.0, "words": words}


def test_a_frame_round_a_whole_page_is_not_a_table_and_a_note_in_a_box_still_is(tmp_path):
    # A constitution printed with a border round each page, its right side drawn twice: a row of two cells,
    # one of them holding all the page's words.
    sides = [f"{x} 40 0.5 720 re f" for x in (40, 552, 560)]
    frame = " ".join(["40 40 520 0.5 re f", "40 760 520 0.5 re f", *sides])
    text = ["Article 7 The Assembly meets once a year", "Article 8 The Bureau has a President"]
    page = printed(*text)
    found = ruled_tables.page_tables(PdfReader(a_file(tmp_path, frame)).pages[0], page["words"], 800)
    assert len(found) == 1 and len(found[0]["words"]) == len(page["words"])  # the frame reads as a table
    assert ruled_tables.document_tables(a_file(tmp_path, frame), [page], [1]) == {}
    # The same frame on a page with text outside it stays as it was: nothing is lost there.
    with_text = {**page, "words": page["words"] + printed("The rest of the page, outside it", y=775)["words"]}
    assert 1 in ruled_tables.document_tables(a_file(tmp_path, frame), [with_text], [1])


def test_lines_of_text_holding_a_whole_page_are_not_a_table_and_a_real_table_is(tmp_path):
    from test_aligned_tables import LAW_TEXT, ROWS, budget_page, lines_of_text

    text = {"width": 612.0, "height": 800.0, "words": lines_of_text(*LAW_TEXT)}
    assert ruled_tables.document_tables(a_file(tmp_path, ""), [text], [1]) == {}
    budget = {"width": 612.0, "height": 800.0, "words": budget_page(ROWS)}
    assert len(ruled_tables.document_tables(a_file(tmp_path, ""), [budget], [1])[1]) == 1


def test_lines_of_text_in_part_of_a_page_are_not_a_table_and_a_real_table_there_still_is(tmp_path):
    from test_aligned_tables import ROWS, budget_page, lines_of_text

    # Invented: a heading across the page, then two languages side by side, each paragraph ending in a
    # figure (a commune's population). Taken as a table, each row held the words of both languages.
    left = [
        "First commune: the commune of the town and the",
        "hill next to it, less the part that lies over the",
        "river and the market of the old town. 4.120",
        "Second commune: the commune of the hill alone",
        "with the two villages on the road to the south",
        "as far as the bridge over the small river. 3.108",
        "Third commune: the commune of the lake and of",
        "the hills on its shore, all as they were before",
        "the last order given by the prefect of it. 3.777",
        "Fourth commune: the two communes of the north",
        "joined, and the hill of the mission with them",
        "up to the road that goes along the border. 3.269",
    ]
    right = [
        "Komini ya mbere: komini y'umujyi n'umusozi",
        "uri hafi yayo, ukuyemo igice kiri hakurya",
        "y'uruzi n'isoko ryo mu mujyi wa kera. 4.120",
        "Komini ya kabiri: komini y'umusozi wonyine",
        "hamwe n'imidugudu ibiri yo ku muhanda",
        "ujya mu majyepfo kugeza ku kiraro. 3.108",
        "Komini ya gatatu: komini y'ikiyaga n'imisozi",
        "iri ku nkombe zacyo, byose uko byari biri",
        "mbere y'iteka rya nyuma rya perefe. 3.777",
        "Komini ya kane: komini ebyiri zo mu majyaruguru",
        "zihujwe, hamwe n'umusozi wa misiyoni",
        "kugeza ku muhanda ujya ku mupaka. 3.269",
    ]
    heading = lines_of_text("The communes of the prefecture are formed as follows from this day on")
    words = [{**w, "ymin": w["ymin"] - 40, "ymax": w["ymax"] - 40} for w in heading]
    words += lines_of_text(*left, left=40, right=290) + lines_of_text(*right, left=320, right=572)
    from ingestion import aligned_tables

    assert aligned_tables.page_table(words, 612) is not None  # its lines would be taken for a table
    page = {"width": 612.0, "height": 800.0, "words": words}
    assert ruled_tables.document_tables(a_file(tmp_path, ""), [page], [2]) == {}
    # A budget table with a paragraph of text under it keeps its table.
    note = lines_of_text("The amounts above are in Rwandan francs and are those voted by the Parliament")
    budget = budget_page(ROWS) + [{**w, "ymin": w["ymin"] + 300, "ymax": w["ymax"] + 300} for w in note]
    found = ruled_tables.document_tables(a_file(tmp_path, ""), [{**page, "words": budget}], [1])
    assert len(found[1]) == 1 and not ruled_tables.takes_whole_page(found[1], {**page, "words": budget})


def test_a_table_whose_cells_hold_words_stays_a_table_ruled_or_not(tmp_path):
    from test_aligned_tables import lines_of_text

    # Invented, set as a regulation's schedule: number, parameter, range, interval, accuracy. Few of its
    # figures stand alone in a column, but each line runs in five cells.
    cells = [
        ("12", "Pitch attitude", "plus or minus 75 degrees", "1", "2 per cent of range"),
        ("13", "Roll attitude", "plus or minus 180 degrees", "1", "2 per cent of range"),
        ("14", "Pilot input", "full range", "0.25", "as installed"),
        ("15", "Engine thrust", "full range", "1", "2 per cent of range"),
        ("16", "Hydraulic pressure", "low or normal", "2", "as installed"),
        ("17", "Outside air temperature", "sensor range", "2", "as installed"),
    ]
    starts = (40, 80, 200, 380, 450)
    words = lines_of_text("The parameters to be recorded are those set out in the table below as follows")
    for k, row in enumerate(cells):
        for x, text in zip(starts, row, strict=True):
            for token in text.split():
                words.append(
                    {
                        "xmin": x,
                        "xmax": x + 5 * len(token),
                        "ymin": 200 + 14 * k,
                        "ymax": 209 + 14 * k,
                        "text": token,
                    }
                )
                x += 5 * len(token) + 4
    # Two lines end in a figure at the right ("… 2 per cent of range" does not): more than four would be
    # taken for a table of amounts; give the last column figures on four lines.
    for k in (0, 1, 3, 4):
        words.append(
            {"xmin": 560, "xmax": 575, "ymin": 200 + 14 * k, "ymax": 209 + 14 * k, "text": str(k + 1)}
        )
    from ingestion import aligned_tables

    table = aligned_tables.page_table(words, 612)
    assert table is not None and not aligned_tables.lined_up(table)
    assert aligned_tables.set_in_cells(table, 1) >= 0.25
    page = {"width": 612.0, "height": 800.0, "words": words}
    assert 1 in ruled_tables.document_tables(a_file(tmp_path, ""), [page], [1])


def test_lines_drawn_with_rules_both_ways_are_a_table_in_part_of_a_page(tmp_path):
    # A table drawn with rules whose frame was set aside (page_tables, on a page measured in two columns):
    # its lines, read as lines of amounts, do not line up, but the rules say it is a table.
    from test_aligned_tables import LAW_TEXT, lines_of_text

    words = lines_of_text(*LAW_TEXT) + lines_of_text(
        "A last paragraph of the page, with no figure at its end"
    )
    words[-10:] = [{**w, "ymin": w["ymin"] + 300, "ymax": w["ymax"] + 300} for w in words[-10:]]
    page = {"width": 612.0, "height": 800.0, "words": words}
    assert ruled_tables.document_tables(a_file(tmp_path, ""), [page], [2]) == {}
    # Rules across at 95, 160 and 222 pt from the top, down at 55 and 555 pt (PDF space counts from the bottom).
    drawn = (
        "55 705 500 0.5 re f 55 640 500 0.5 re f 55 578 500 0.5 re f 55 578 0.5 127 re f 555 578 0.5 127 re f"
    )
    assert 1 in ruled_tables.document_tables(a_file(tmp_path, drawn), [page], [2])
