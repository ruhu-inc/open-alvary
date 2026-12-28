"""Pages whose text is printed sideways on a page that is not itself turned (pdfinfo's rot 0): their words
are turned upright before columns are measured (gazette_layout.upright). The words are invented."""

from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, NameObject

from ingestion import gazette_layout, ruled_tables, rw_gazette

KIN = "Ingingo ya mbere Itegeko rigena ishyirwaho ry ikigo na mu Rwanda cyangwa kandi"
ENG = "Article One This Law determines the establishment of the institution and shall be"
FRA = "Article premier La présente loi porte création de la institution et des règles du"

# The page as it reads: landscape, three language columns side by side.
WIDE, HIGH = 840.0, 600.0
COLUMNS = (((40, 290), KIN), ((305, 555), ENG), ((570, 820), FRA))


def read_upright(lines: int = 12) -> list[dict]:
    """Words as they read on the landscape page, in reading order: each column, line by line."""
    out = []
    for (x0, x1), text in COLUMNS:
        for line in range(lines):
            y, x = 60 + line * 14, x0
            words = text.split()
            for word in words[line % 3 :] + words[: line % 3]:
                w = 6 * len(word)
                if x + w > x1:
                    break
                out.append({"xmin": x, "ymin": y, "xmax": x + w, "ymax": y + 10, "text": word})
                x += w + 4
    return out


def printed(words: list[dict], turn: int) -> str:
    """The same words as pdftotext gives them from a portrait page (600 x 840) on which the landscape page
    is printed sideways: `turn` is the quarter turn clockwise that sets the text upright again."""
    out = ['<doc><page width="600" height="840">']
    for w in words:
        # Back from the upright page (840 x 600) to the portrait one: the opposite turn.
        x0, y0, x1, y1 = gazette_layout.turn_box(
            (w["xmin"], w["ymin"], w["xmax"], w["ymax"]), 360 - turn, WIDE, HIGH
        )
        out.append(f'<word xMin="{x0}" yMin="{y0}" xMax="{x1}" yMax="{y1}">{w["text"]}</word>')
    return "".join(out) + "</page></doc>"


def test_text_printed_up_the_page_is_turned_upright_and_read_in_its_three_columns():
    upright = read_upright()
    # Each word stands taller than it is wide on the page as printed.
    [page] = gazette_layout.words(printed(upright, 90))
    assert page["upright"] == 90
    assert (page["width"], page["height"]) == (WIDE, HIGH)
    assert [(round(w["xmin"], 3), round(w["ymin"], 3), w["text"]) for w in page["words"]] == [
        (w["xmin"], w["ymin"], w["text"]) for w in upright
    ]
    [analysed] = gazette_layout.analyse([page])
    assert analysed["layout"] == "three_columns"
    assert analysed["languages"] == ["rw", "en", "fr"]


def test_text_printed_down_the_page_is_turned_the_other_way():
    upright = read_upright()
    [page] = gazette_layout.words(printed(upright, 270))
    assert page["upright"] == 270
    assert (page["width"], page["height"]) == (WIDE, HIGH)
    assert [(round(w["xmin"], 3), round(w["ymin"], 3), w["text"]) for w in page["words"]] == [
        (w["xmin"], w["ymin"], w["text"]) for w in upright
    ]
    assert gazette_layout.analyse([page])[0]["languages"] == ["rw", "en", "fr"]


def test_an_upright_page_and_one_with_a_few_words_up_its_margin_are_left_as_they_are():
    upright = read_upright()
    html = ['<doc><page width="840" height="600">']
    html += [
        f'<word xMin="{w["xmin"]}" yMin="{w["ymin"]}" xMax="{w["xmax"]}" yMax="{w["ymax"]}">{w["text"]}</word>'
        for w in upright
    ]
    # A stamp up the right margin: five words, each taller than wide, among some 300 upright ones.
    html += [
        f'<word xMin="826" yMin="{500 - 40 * k}" xMax="836" yMax="{536 - 40 * k}">Seal{k}</word>'
        for k in range(5)
    ]
    [page] = gazette_layout.words("".join(html) + "</page></doc>")
    assert "upright" not in page
    assert (page["width"], page["height"]) == (WIDE, HIGH)
    assert page["words"][0] == {**upright[0], "xmin": 40.0, "ymin": 60.0}
    # A page of a few short words (a page number, a mark) is never taken for a sideways one.
    [few] = gazette_layout.words(
        '<doc><page width="600" height="840"><word xMin="290" yMin="800" xMax="296" yMax="815">12</word></page></doc>'
    )
    assert "upright" not in few


def test_a_turned_box_turns_back():
    box = (40.0, 60.0, 100.0, 70.0)
    for turn in (90, 180, 270):
        there = gazette_layout.turn_box(box, turn, WIDE, HIGH)
        size = (HIGH, WIDE) if turn in (90, 270) else (WIDE, HIGH)
        assert gazette_layout.turn_box(there, 360 - turn, *size) == box
    assert gazette_layout.turn_box(box, 0, WIDE, HIGH) == box


def test_a_line_on_a_turned_page_is_placed_on_the_page_image_as_printed():
    # A line across the top left of the upright page (840 x 600) sits up the bottom left of the portrait
    # image when its text reads up the page (turned 90), and down its top right when it reads down (270).
    line = {"x0": 84.0, "y0": 60.0, "x1": 420.0, "y1": 70.0}
    assert rw_gazette._box([line], (WIDE, HIGH)) == [0.1, 0.1, 0.5, 0.1167]
    assert rw_gazette._box([line], (WIDE, HIGH, 90)) == [0.1, 0.5, 0.1167, 0.9]
    assert rw_gazette._box([line], (WIDE, HIGH, 270)) == [0.8833, 0.1, 0.9, 0.5]
    # The OCR's words on the image are placed on the upright page for the text layer's check.
    ocr = [{"x0": 0.1, "y0": 0.5, "x1": 0.1167, "y1": 0.9, "text": "Article"}]
    [placed] = rw_gazette._upright_words(ocr, 90)
    assert [round(v, 4) for v in (placed["x0"], placed["y0"], placed["x1"], placed["y1"])] == [
        0.1,
        0.1,
        0.5,
        0.1167,
    ]


def test_the_ocr_of_a_turned_page_is_placed_on_its_image_then_turned_as_its_own_words_say():
    [page] = gazette_layout.words(printed(read_upright(), 90))
    # The OCR read the page image (portrait) and gave each word's place as a share of it.
    sideways = [{"x0": 0.10, "y0": 0.60, "x1": 0.12, "y1": 0.70, "text": f"Itegeko{k}"} for k in range(4)] + [
        {"x0": 0.10, "y0": 0.45, "x1": 0.12, "y1": 0.55, "text": "rigena"}
    ]
    read = gazette_layout.from_ocr({"words": sideways}, page)
    assert read["upright"] == 90 and (read["width"], read["height"]) == (WIDE, HIGH)
    assert [round(read["words"][0][k], 1) for k in ("xmin", "ymin", "xmax", "ymax")] == [
        252.0,
        60.0,
        336.0,
        72.0,
    ]
    # Words the OCR read upright on that image (it turned them itself): the page is read as printed.
    level = [
        {"x0": 0.1 + 0.1 * k, "y0": 0.1, "x1": 0.18 + 0.1 * k, "y1": 0.12, "text": "Article"}
        for k in range(6)
    ]
    read = gazette_layout.from_ocr({"words": level}, page)
    assert "upright" not in read and (read["width"], read["height"]) == (600.0, 840.0)
    assert [round(read["words"][0][k], 1) for k in ("xmin", "ymin", "xmax", "ymax")] == [
        60.0,
        84.0,
        108.0,
        100.8,
    ]


def test_ruling_lines_are_turned_with_the_words_they_frame(tmp_path):
    writer = PdfWriter()
    page = writer.add_blank_page(200, 300)
    stream = DecodedStreamObject()
    stream.set_data(b"20 199.75 120 0.5 re f 19.75 200 0.5 60 re f")  # a rule across, one down
    page[NameObject("/Contents")] = writer._add_object(stream)
    path = tmp_path / "ruled.pdf"
    with open(path, "wb") as handle:
        writer.write(handle)
    drawn = PdfReader(path).pages[0]
    found = ruled_tables.rules(drawn)
    assert ruled_tables.rules(drawn, 90) == [ruled_tables.turned(rule, 90, 200, 300) for rule in found]
    assert ruled_tables.rules(drawn, 270) == [ruled_tables.turned(rule, 270, 200, 300) for rule in found]
    for rule in found:  # the same turn as the words', on the page as shown
        assert ruled_tables.turned(rule, 90, 200, 300) == gazette_layout.turn_box(rule, 90, 200, 300)
